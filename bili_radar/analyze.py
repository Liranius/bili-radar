"""analyze：任务书生成、结构校验（L1）与证据校验（L2）。

v0 由 Agent 执行分析：CLI 产出任务书，Agent 写 JSON，CLI 收集并校验。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from . import schema as schema_lib
from .asr import effective_metrics, has_transcript, valid_segments
from .evidence import (build_evidence, known_mapping, known_name_leaks,
                       reconstructs_transcript, reduce_for_sent_text, redact_text,
                       refresh_stats, register_known_names, reset_known_names,
                       restore_known_names, renumber_items, save_evidence)
from .log import EventLog
from .run import Run

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = REPO_ROOT / "schemas" / "analysis.schema.json"
PACKAGED_SCHEMA = Path(__file__).resolve().parent / "data" / "analysis.schema.json"

CLAIM_SOURCES = {
    "title_claim": {"title", "description", "cover"},
    "audience_reaction": {"comment", "danmaku"},
    "transcript_observation": {"transcript"},
}
CLAIM_ISSUE_RE = re.compile(r"^\$\.highlights\[\d+\]$")
HOOK_MAX_START_S = 20.0


def _quote_failure_count(issues: list[dict]) -> int:
    return sum(1 for issue in issues if CLAIM_ISSUE_RE.match(str(issue.get("path") or "")))


def load_schema() -> dict:
    path = PACKAGED_SCHEMA if PACKAGED_SCHEMA.exists() else SCHEMA_PATH
    return json.loads(path.read_text(encoding="utf-8"))


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _as_float(value, default: float = -1.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- 引文匹配
def _is_normalized_char(char: str) -> bool:
    return not char.isspace() and (char.isalnum() or "\u4e00" <= char <= "\u9fff")


def _norm_with_index(text: str) -> tuple[str, list[int]]:
    chars: list[str] = []
    index: list[int] = []
    for position, char in enumerate(text):
        if char.isspace() or not (char.isalnum() or "\u4e00" <= char <= "\u9fff"):
            continue
        chars.append(char.lower())
        index.append(position)
    return "".join(chars), index


def find_span(quote: str, text: str) -> Optional[tuple[int, int, str]]:
    quote = str(quote or "")
    if not quote:
        return None
    position = text.find(quote)
    if position >= 0:
        return position, position + len(quote), "exact"
    needle, _ = _norm_with_index(quote)
    haystack, mapping = _norm_with_index(text)
    if not needle:
        return None
    found = haystack.find(needle)
    if found < 0:
        return None
    start = mapping[found]
    end = mapping[found + len(needle) - 1] + 1
    # 归一化会忽略边界标点；把引文首尾自带的标点补回，避免截断 [UP短1] 这类占位符
    first = next((index for index, char in enumerate(quote) if _is_normalized_char(char)), None)
    last = next((index for index in range(len(quote) - 1, -1, -1)
                 if _is_normalized_char(quote[index])), None)
    if first is not None and last is not None:
        for index in range(first - 1, -1, -1):
            if start - 1 >= 0 and text[start - 1] == quote[index]:
                start -= 1
            else:
                break
        for index in range(last + 1, len(quote)):
            if end < len(text) and text[end] == quote[index]:
                end += 1
            else:
                break
    return start, end, "normalized"


def _apply_redactions(text: str, redactions: list[dict]) -> str:
    for redaction in sorted(redactions, key=lambda entry: -len(str(entry.get("original") or ""))):
        original = str(redaction.get("original") or "")
        sent = str(redaction.get("sent") or "")
        match = str(redaction.get("match") or "")
        if match:
            # 单字昵称：只替换明确语境中的那一处，普通同字保留
            text = text.replace(match, str(redaction.get("prefix") or "") + sent)
        elif original:
            text = text.replace(original, sent)
    return text


def _inverse_redactions(text: str, item: dict) -> str:
    for redaction in item.get("redactions") or []:
        text = text.replace(redaction.get("sent", ""), redaction.get("original", ""))
    return text


def match_quote(quote: str, item: dict) -> Optional[dict]:
    span = find_span(quote, str(item.get("sent_text") or ""))
    if span is None:
        return None
    start, end, match = span
    actual = item["sent_text"][start:end]
    original = _inverse_redactions(actual, item)
    original_text = str(item.get("original_text") or "")
    if not original_text or original not in original_text:
        # 原始证据缺失/为空，或逆映射后无法确认原文，不能标记 verified
        return None
    return {"quote": original, "match": match, "sent_quote": actual,
            "sent_span": [start, end]}


# ---------------------------------------------------------------- L2 证据校验
def _check_claim(claim: dict, items: dict[str, dict],
                 sent_items: Optional[dict[str, dict]] = None) -> tuple[bool, str, dict]:
    evidence_id = str(claim.get("evidence_id") or "")
    item = items.get(evidence_id)
    if item is None:
        return False, f"evidence_id {evidence_id!r} 不存在", claim
    if sent_items is not None:
        # 必须同时命中“本次任务书实际发送的片段”
        record = sent_items.get(evidence_id)
        if record is None:
            return False, f"evidence_id {evidence_id} 未在本次任务书中发送", claim
        if find_span(str(claim.get("quote") or ""), str(record.get("text") or "")) is None:
            return False, "引文未在本次发送的片段中命中", claim
    claim_type = str(claim.get("claim_type") or "")
    source = str(claim.get("evidence_source") or "")
    if source not in CLAIM_SOURCES.get(claim_type, set()):
        return False, f"claim_type={claim_type} 不能引用 {source}", claim
    if source != item.get("source"):
        return False, f"evidence_source={source} 与证据来源 {item.get('source')} 不一致", claim

    matched = match_quote(claim.get("quote") or "", item)
    if matched is None:
        return False, "引文未在已发送片段中命中", claim

    anchor = claim.get("time_anchor")
    if claim_type == "transcript_observation":
        if not isinstance(anchor, dict):
            return False, "文稿结论缺少 time_anchor", claim
        page = int(anchor.get("page") or 0)
        start_s = float(anchor.get("start_s") or 0)
        end_s = float(anchor.get("end_s") or 0)
        if page != int(item.get("page") or 1):
            return False, "time_anchor 的分 P 与证据不一致", claim
        if end_s < start_s:
            return False, "time_anchor 的 end_s 小于 start_s", claim
        item_start = float(item.get("start_s") or 0)
        item_end = float(item.get("end_s") or 0)
        if start_s < item_start or end_s > item_end:
            return False, "time_anchor 超出证据片段的时间范围", claim
    elif source == "danmaku":
        if not isinstance(anchor, dict):
            return False, "弹幕结论缺少 time_anchor", claim
        time_s = float(anchor.get("start_s") or 0)
        if abs(time_s - float(item.get("time_s") or 0)) > 1.0:
            return False, "弹幕时间锚点与证据时间不一致", claim
        if int(anchor.get("page") or 1) != int(item.get("page") or 1):
            return False, "弹幕 time_anchor 的分 P 与证据不一致", claim
        if float(anchor.get("end_s") or 0) < time_s:
            return False, "time_anchor 的 end_s 小于 start_s", claim
    else:
        if anchor not in (None, {}):
            return False, "该结论类型不允许带时间锚点", claim

    updated = dict(claim)
    updated["quote"] = matched["quote"]
    updated["match"] = matched["match"]
    updated["_display_quote"] = matched.get("sent_quote") or ""
    updated["_sent_span"] = matched.get("sent_span") or []
    updated["verification"] = "verified"
    return True, "", updated


def _expected_levels(transcript: dict, evidence: Optional[dict] = None) -> set[str]:
    if has_transcript(transcript):
        return {"transcript"}
    sources = {str(item.get("source") or "") for item in (evidence or {}).get("items") or []}
    if sources & {"comment", "danmaku"}:
        return {"comments"}
    return {"metadata_only"}


def _sent_transcript_ranges(items: dict[str, dict]) -> dict[int, list[tuple[float, float]]]:
    ranges: dict[int, list[tuple[float, float]]] = {}
    for item in items.values():
        if item.get("source") != "transcript":
            continue
        page = int(item.get("page") or 1)
        ranges.setdefault(page, []).append((float(item.get("start_s") or 0),
                                            float(item.get("end_s") or 0)))
    return ranges


def _covered_by(ranges: list[tuple[float, float]], start_s: float, end_s: float) -> bool:
    """区间并集是否覆盖 [start_s, end_s]（容忍 0.05s 的取整误差）。"""

    covered = 0.0
    cursor = start_s
    for start, end in sorted(ranges):
        if end <= cursor:
            continue
        if start > cursor + 0.05:
            break
        covered += max(0.0, end - max(start, cursor))
        cursor = max(cursor, end)
        if cursor >= end_s - 0.05:
            return True
    return covered >= max(0.0, end_s - start_s) - 0.05


def _check_structure(structure: list[dict], transcript: dict,
                     ranges: dict[int, list[tuple[float, float]]]) -> tuple[list[dict], list[dict]]:
    """结构块必须有已发送文稿片段支撑；越界或没有支撑的块直接丢弃并记问题。"""

    issues: list[dict] = []
    kept: list[dict] = []
    pages = {int(page.get("page") or 0): page for page in transcript.get("pages") or []
             if page.get("source") != "none"}
    for index, block in enumerate(structure or []):
        page = int(block.get("page") or 1)
        start_s = float(block.get("start_s") or 0)
        end_s = float(block.get("end_s") or 0)
        if page not in pages:
            issues.append({"path": f"$.structure[{index}].page",
                           "message": f"分 P {page} 没有可用文稿"})
            continue
        duration = float(pages[page].get("duration_s") or 0)
        if end_s < start_s:
            issues.append({"path": f"$.structure[{index}]", "message": "end_s 小于 start_s"})
            continue
        if duration and end_s > duration + 1:
            issues.append({"path": f"$.structure[{index}]",
                           "message": f"时间区间超出该 P 时长 {duration:.0f}s"})
            continue
        if not _covered_by(ranges.get(page) or [], start_s, end_s):
            issues.append({"path": f"$.structure[{index}]",
                           "message": "该时间区间没有已发送的文稿片段支撑"})
            continue
        kept.append(block)
    return kept, issues


def _stale_transcript_items(items: dict[str, dict], transcript: dict) -> list[str]:
    """证据里的文稿片段必须仍能在当前文稿里找到同分 P、同区间的原文。"""

    segments = valid_segments(transcript)
    stale: list[str] = []
    for item_id, item in items.items():
        if item.get("source") != "transcript":
            continue
        page = int(item.get("page") or 1)
        start = round(float(item.get("start_s") or 0), 2)
        end = round(float(item.get("end_s") or 0), 2)
        sent_text = str(item.get("sent_text") or "")
        original = str(item.get("original_text") or sent_text)
        matched = False
        # 混合取段会把相邻两句合并成一条证据：按区间覆盖的连续片段拼接后再比对
        first = next((segment for segment in segments
                      if segment["page"] == page
                      and abs(segment["start"] - start) <= 0.05), None)
        if first is not None:
            covered = [segment for segment in segments
                       if segment["page"] == page
                       and segment["start"] >= first["start"] - 0.05
                       and segment["end"] <= end + 0.05]
            covered.sort(key=lambda segment: segment["start"])
            if (covered and abs(covered[0]["start"] - start) <= 0.05
                    and abs(covered[-1]["end"] - end) <= 0.05):
                # 必须按任务书相同的合并顺序拼回原文，再整体应用映射；
                # 逐段脱敏会看不到跨段的“UP主：王”身份语境。
                raw = " ".join(segment["text"] for segment in covered)
                current = _apply_redactions(raw, item.get("redactions") or [])
                # 脱敏后文本相同不代表原句相同：还必须能对上本地原文
                if sent_text and sent_text in current and original in raw:
                    matched = True
        if not matched:
            stale.append(item_id)
    return stale


def _transcript_segment_at(transcript: dict, page: int, start: float, end: float) -> Optional[dict]:
    for segment in valid_segments(transcript):
        if segment["page"] != page:
            continue
        if abs(segment["start"] - round(start, 2)) <= 0.05 and abs(segment["end"] - round(end, 2)) <= 0.05:
            return segment
    return None


def _verify_local_quote(claim: dict, item: dict, transcript: dict) -> tuple[bool, str]:
    """还原后的引文必须出现在当前本地、同一分 P 与时间区间的原句里。"""

    if item.get("source") != "transcript":
        return True, ""
    page = int(item.get("page") or 1)
    start = float(item.get("start_s") or 0)
    end = float(item.get("end_s") or 0)
    segments = [segment for segment in valid_segments(transcript)
                if segment["page"] == page
                and segment["start"] >= start - 0.05
                and segment["end"] <= end + 0.05]
    if not segments:
        return False, "当前文稿没有该时间区间的片段"
    segments.sort(key=lambda segment: segment["start"])
    if abs(segments[0]["start"] - start) > 0.05 or abs(segments[-1]["end"] - end) > 0.05:
        return False, "当前文稿没有该时间区间的片段"
    # claim.quote 已在 match_quote 中逆映射为原始文本；这里必须对本地原稿比对，
    # 不能再套一次脱敏映射，否则脱敏引文会被误删。
    joined = " ".join(segment["text"] for segment in segments)
    if str(claim.get("quote") or "") not in joined:
        return False, "引文不在当前本地该时间区间的原句里"
    return True, ""


def validate_analysis(data: dict, video: dict, evidence: dict, transcript: dict,
                      sent_items: Optional[dict[str, str]] = None) -> tuple[Optional[dict], list[dict]]:
    issues: list[dict] = []
    data = copy.deepcopy(data)
    items = {item["id"]: item for item in evidence.get("items") or [] if item.get("id")}
    local_has = has_transcript(transcript)
    local_source = str(transcript.get("source") or "none")

    if sent_items is not None:
        # 证据映射必须与本次任务书逐条一致：E-ID、来源、分 P、起止时间、文本缺一不可
        for item_id, item in items.items():
            record = sent_items.get(item_id)
            if record is None:
                return None, [{"path": "$.evidence",
                               "message": f"证据 {item_id} 未在本次任务书中发送"}]
            if str(record.get("source") or "") != str(item.get("source") or ""):
                return None, [{"path": "$.evidence",
                               "message": f"证据 {item_id} 的来源与任务书不一致"}]
            if str(item.get("sent_text") or "") != str(record.get("text") or ""):
                return None, [{"path": "$.evidence",
                               "message": f"证据 {item_id} 的文本与任务书不一致"}]
            if item.get("source") == "transcript":
                if (int(record.get("page") or 0) != int(item.get("page") or 0)
                        or abs(_as_float(record.get("start_s")) - _as_float(item.get("start_s"))) > 0.01
                        or abs(_as_float(record.get("end_s")) - _as_float(item.get("end_s"))) > 0.01):
                    return None, [{"path": "$.evidence",
                                   "message": f"证据 {item_id} 的时间锚点与任务书不一致"}]
            elif item.get("source") == "danmaku":
                if abs(_as_float(record.get("time_s")) - _as_float(item.get("time_s"))) > 0.01:
                    return None, [{"path": "$.evidence",
                                   "message": f"证据 {item_id} 的弹幕时间与任务书不一致"}]
    stale = _stale_transcript_items(items, transcript)
    if stale:
        return None, [{"path": "$.evidence",
                       "message": f"证据与当前文稿不一致（{', '.join(stale)}），需重新生成任务书"}]

    if data.get("evidence_level") == "transcript" and not local_has:
        return None, [{"path": "$.evidence_level", "message": "本地无可用文稿，不能声明 transcript"}]
    if data.get("evidence_level") not in _expected_levels(transcript, evidence):
        return None, [{"path": "$.evidence_level",
                       "message": f"与本地素材不符（应为 {_expected_levels(transcript, evidence)}）"}]

    if not local_has:
        if data.get("hook") is not None:
            return None, [{"path": "$.hook", "message": "无文稿时 hook 必须为 null"}]
        if data.get("structure"):
            return None, [{"path": "$.structure", "message": "无文稿时 structure 必须为空数组"}]
        scores = data.get("scores") or {}
        if scores.get("hook") is not None or scores.get("structure") is not None:
            return None, [{"path": "$.scores", "message": "无文稿时 hook/structure 评分必须为 null"}]
    else:
        kept_structure, structure_issues = _check_structure(
            data.get("structure") or [], transcript, _sent_transcript_ranges(items))
        data["structure"] = kept_structure
        issues.extend(structure_issues)

    meta: dict = {}
    for key, source_key in (("title", "title"), ("author", "author"), ("pubdate", "pubdate_iso"),
                            ("duration_s", "duration_s"), ("play", "play"), ("like", "like"),
                            ("coin", "coin"), ("favorite", "favorite"), ("share", "share"),
                            ("reply", "reply"), ("danmaku", "danmaku"), ("tags", "tags"),
                            ("partition", "partition"), ("url", "url")):
        value = video.get(source_key)
        if value is not None and value != "":
            meta[key] = value
    if not meta.get("duration_s"):
        return None, [{"path": "$.meta.duration_s", "message": "本地时长缺失，无法生成有效分析"}]
    data["meta"] = meta
    data["bvid"] = str(video.get("bvid") or data.get("bvid"))
    metrics = effective_metrics(transcript)
    data["transcript"] = {
        "source": local_source,
        "chars": int(metrics["chars"]),
        "coverage": float(metrics["coverage"]),
    }

    hook = data.get("hook")
    if hook is not None:
        ok, message, updated = _check_claim(hook, items, sent_items)
        if ok:
            anchor = updated.get("time_anchor") or {}
            if float(anchor.get("start_s") or 0) > HOOK_MAX_START_S:
                ok, message = False, f"hook 的时间锚点必须落在开头 {HOOK_MAX_START_S:.0f} 秒内"
            else:
                ok, message = _verify_local_quote(updated, items[str(updated.get("evidence_id"))],
                                                  transcript)
        if ok:
            data["hook"] = updated
        else:
            issues.append({"path": "$.hook", "message": message})
            data["hook"] = None

    kept: list[dict] = []
    for index, claim in enumerate(data.get("highlights") or []):
        ok, message, updated = _check_claim(claim, items, sent_items)
        if ok:
            ok, message = _verify_local_quote(updated, items[str(updated.get("evidence_id"))],
                                              transcript)
        if ok:
            kept.append(updated)
        else:
            issues.append({"path": f"$.highlights[{index}]", "message": message})
    if not kept:
        issues.append({"path": "$.highlights", "message": "没有通过证据校验的结论"})
        return None, issues
    data["highlights"] = kept
    display_quotes: dict[str, dict] = {}
    if isinstance(data.get("hook"), dict):
        hook = data["hook"]
        display_quotes["hook"] = {
            "quote": hook.get("quote") or "",
            "display_quote": hook.pop("_display_quote", ""),
            "sent_span": hook.pop("_sent_span", []),
            "match": hook.get("match") or "",
        }
    for index, claim in enumerate(data["highlights"]):
        display_quotes[f"highlights[{index}]"] = {
            "quote": claim.get("quote") or "",
            "display_quote": claim.pop("_display_quote", ""),
            "sent_span": claim.pop("_sent_span", []),
            "match": claim.get("match") or "",
        }
    provenance = dict(data.get("provenance") or {})
    provenance["display_quotes"] = display_quotes
    data["provenance"] = provenance
    return data, issues


# ---------------------------------------------------------------- 任务书
PROMPT_TEMPLATE = """你是一名 B站内容分析师。请只根据下面的素材输出一份 JSON 分析，不要写任何解释。

## 可发送字段清单（只允许使用这些）
- 标题（≤200 字）
- 证据片段：每条 ≤120 字，每视频最多 8 条
- 统计值：播放、点赞、时长、分区、标签
- 不包含：作者/评论者昵称、rpid、完整评论、完整文稿

## 视频元数据
{meta}

## 证据片段（引用时必须逐字取自对应片段）
{evidence}

## 输出契约（JSON Schema）
```json
{schema}
```

## 硬规则
1. 只输出一个 JSON 对象，不要 markdown 代码块或解释文字。
2. 每个 `quote` 必须逐字来自对应 `evidence_id` 的片段；不得改写、拼接、编造。
3. 本视频没有文稿：`hook` 必须为 `null`，`structure` 必须为 `[]`，`scores.hook` 与 `scores.structure` 必须为 `null`。
4. `evidence_level` 只能是 `comments` 或 `metadata_only`。
5. `claim_type` 与 `evidence_source` 必须匹配：`title_claim`→title/description；`audience_reaction`→comment/danmaku。
6. 热评只能支持“有观众这样说”，不能推断多数观众或传播原因；传播动因写在 `virality` 且 `status` 固定为 `hypothesis`。
7. 输出写入：`{output_path}`。

现在输出 JSON。
"""


PROMPT_TEMPLATE_TRANSCRIPT = """你是一名 B站内容分析师。请只根据下面的素材输出一份 JSON 分析，不要写任何解释。

## 可发送字段清单（只允许使用这些）
- 标题（≤200 字）
- 证据片段：每条 ≤120 字，每视频最多 8 条；文稿片段带分 P 与时间区间
- 统计值：播放、点赞、时长、分区、标签
- 不包含：作者/评论者昵称、rpid、完整评论、完整文稿、音视频文件

## 视频元数据
{meta}

## 本地文稿（ASR 转写，可能有错字；这里只是抽样片段，不是全文）
{transcript_note}

## 证据片段（引用时必须逐字取自对应片段）
{evidence}

## 输出契约（JSON Schema）
```json
{schema}
```

## 硬规则
1. 只输出一个 JSON 对象，不要 markdown 代码块或解释文字。
2. 每个 `quote` 必须逐字来自对应 `evidence_id` 的片段；不得改写、拼接、编造。
3. 本视频有文稿：`evidence_level` 必须为 `transcript`。
4. `transcript_observation` 必须带 `time_anchor`，`page` 与所引片段一致，且 `start_s`/`end_s` 落在该片段的区间内。
5. `hook` 只描述开头 0–20 秒；没有可引用的开头片段时置 `null`。
6. `structure` 只按已发送的文稿片段切片，`start_s`/`end_s` 不得超出视频时长。
7. 不得声称看过完整文稿，也不得把片段外的内容写进 `quote`。
8. 观众反应只能引用 comments/danmaku 证据（如果给了）；传播动因写在 `virality`，`status` 固定为 `hypothesis`。
9. 输出写入：`{output_path}`。

现在输出 JSON。
"""


def _transcript_note(transcript: dict) -> str:
    pages = transcript.get("pages") or []
    span = "、".join(f"P{page.get('page')} {float(page.get('duration_s') or 0):.0f}s"
                    for page in pages if page.get("source") != "none")
    return (f"- 来源：{transcript.get('source')}（{transcript.get('detail') or '本地 ASR'}）\n"
            f"- 覆盖：{span or '—'}；全稿 {int(transcript.get('chars') or 0)} 字，"
            f"语音覆盖 {float(transcript.get('coverage') or 0):.0%}\n"
            f"- 注意：只允许引用下面列出的证据片段，不得引用未列出的文稿内容。")


def build_job(run: Run, video: dict, evidence: dict, transcript: dict, schema_text: str) -> str:
    bvid = video.get("bvid")
    restore_known_names(run)
    if not known_mapping()["names"] and not known_mapping()["short_names"]:
        register_known_names([str(item.get("author") or "")
                              for item in (run.read_json("videos.json", {}) or {}).get("videos") or []])
        run.write_json("evidence/redaction_map.json", known_mapping())
    safe_title, _ = redact_text(str(video.get("title") or ""))
    safe_partition, _ = redact_text(str(video.get("partition") or ""))
    safe_tags = [redact_text(str(tag))[0] for tag in video.get("tags") or []]
    meta_lines = [
        f"- 标题：{safe_title}",
        f"- 时长：{video.get('duration_s')} 秒",
        f"- 播放：{video.get('play')}；点赞：{video.get('like')}",
        f"- 分区：{safe_partition}；标签：{', '.join(safe_tags)}",
    ]
    evidence_lines = []
    for item in evidence.get("items") or []:
        anchor = ""
        if item.get("source") == "danmaku":
            anchor = f" | 时间：{item.get('time_s')}s"
        elif item.get("source") == "transcript":
            anchor = f" | P{item.get('page')} {item.get('start_s')}–{item.get('end_s')}s"
        evidence_lines.append(f"- [{item['id']}] source={item['source']}{anchor} | {item['sent_text']}")
    if not evidence_lines:
        evidence_lines.append("- （没有可用片段）")
    output_path = f"analysis/out/{bvid}.json"
    if has_transcript(transcript):
        return PROMPT_TEMPLATE_TRANSCRIPT.format(
            meta="\n".join(meta_lines),
            transcript_note=_transcript_note(transcript),
            evidence="\n".join(evidence_lines),
            schema=schema_text,
            output_path=output_path,
        )
    return PROMPT_TEMPLATE.format(
        meta="\n".join(meta_lines),
        evidence="\n".join(evidence_lines),
        schema=schema_text,
        output_path=output_path,
    )


def job_business_text(job: str) -> str:
    """任务书里真正发给模型的部分（schema 之前），供 Q13 终检使用。"""

    return str(job or "").split("## 输出契约")[0]


def reduce_job_metadata(video: dict, transcript: dict) -> bool:
    """撤掉标签与分区（只剩标题时仍可能由调用方跳过该条任务书）。"""

    changed = False
    if video.get("tags"):
        video["tags"] = []
        changed = True
    if video.get("partition"):
        video["partition"] = ""
        changed = True
    return changed


def emit_jobs(run: Run, *, limit: int = 0, log: Optional[EventLog] = None,
              strategy: str = "default") -> dict:
    from .artifacts import invalidate_legacy_artifacts
    invalidate_legacy_artifacts(run)
    log = log or EventLog()
    payload = run.read_json("videos.json", {}) or {}
    videos = list(payload.get("videos") or [])
    if limit:
        videos = videos[:limit]
    if not videos:
        raise RuntimeError("videos.json 里没有视频，先执行 discover")
    schema_text = json.dumps(load_schema(), ensure_ascii=False, indent=2)
    results = []
    q13_skipped: list[dict] = []
    jobs_dir = run.path / "analysis" / "jobs"
    shutil.rmtree(jobs_dir, ignore_errors=True)
    jobs_dir.mkdir(parents=True, exist_ok=True)
    keyword = str((payload.get("query") or {}).get("keyword") or "")
    per_video = min(8, max(0, 40 // len(videos))) if videos else 0
    remaining_items, remaining_chars = 40, 4000
    for video in videos:
        bvid = str(video.get("bvid") or "")
        transcript = run.read_json(f"transcripts/{bvid}.json", {}) or {"source": "none", "chars": 0, "coverage": 0.0}
        allowance = min(per_video, max(0, remaining_items))
        evidence = build_evidence(run, video, max_items=allowance, max_chars=remaining_chars,
                                  strategy=strategy)
        sent_video = copy.deepcopy(video)
        job = build_job(run, sent_video, evidence, transcript, schema_text)
        # 标题、标签与各来源摘录全部组装后再查：最终拟发送内容不能拼回全文。
        # 终检通过才写任务书；缩减证据与元数据后仍可还原的，整条跳过并记录原因。
        q13_reason = ""
        for attempt in range(4):
            if not has_transcript(transcript):
                break
            # 终检看完整任务书：输出契约、Schema、固定规则里的文字同样会被模型看到
            if not reconstructs_transcript(job, transcript):
                break
            changed = reduce_for_sent_text(evidence["items"], transcript, keyword,
                                           allow_window=(attempt == 0))
            if changed:
                renumber_items(evidence["items"])
                refresh_stats(evidence)
            else:
                changed = reduce_job_metadata(sent_video, transcript)
            if not changed:
                q13_reason = "最终拟发送内容仍能拼回完整文稿（标题本身包含全文）"
                break
            job = build_job(run, sent_video, evidence, transcript, schema_text)
        if q13_reason:
            q13_skipped.append({"bvid": bvid, "reason": q13_reason})
            log.warn("analyze.q13_skip", f"{bvid}: {q13_reason}")
            continue
        leaks = known_name_leaks(job_business_text(job))
        if leaks:
            raise RuntimeError(f"Q13 脱敏终检失败：{bvid} 任务书仍包含已知昵称 {leaks}")
        remaining_items -= len(evidence.get("items") or [])
        remaining_chars -= int(evidence.get("stats", {}).get("chars") or 0)
        save_evidence(run, evidence)
        run.write_text(f"analysis/jobs/{bvid}.md", job)
        run.write_text(f"analysis/jobs/{bvid}.final.md", job)
        results.append({"bvid": bvid, "evidence": len(evidence.get("items") or []),
                        "chars": evidence.get("stats", {}).get("chars", 0)})
        log.info("analyze.job", f"{bvid}: 证据 {len(evidence.get('items') or [])} 条")
    if q13_skipped:
        run.write_json("analysis/q13-skipped.json", q13_skipped)
    else:
        stale_skip = run.path / "analysis" / "q13-skipped.json"
        if stale_skip.exists():
            stale_skip.unlink()
    summary = {"count": len(results), "results": results,
               "evidence_total": sum(item["evidence"] for item in results),
               "chars_total": sum(item["chars"] for item in results),
               "skipped_q13": q13_skipped}
    run.record_stage("analyze_jobs", count=len(results), evidence_total=summary["evidence_total"],
                     chars_total=summary["chars_total"])
    return summary


_JOB_ITEM_RE = re.compile(r"^- \[(E\d+)\] (.*)$", re.M)
_JOB_ANCHOR_RE = re.compile(r"^P(\d+) ([\d.]+)–([\d.]+)s$")
_JOB_TIME_RE = re.compile(r"^时间：([\d.]+)s$")


def job_sent_items(job_text: str) -> dict[str, dict]:
    """从最终任务书解析“本次实际发送”的 E-ID → {source, 锚点, 文本}。"""

    sent: dict[str, dict] = {}
    for match in _JOB_ITEM_RE.finditer(job_text or ""):
        # 只按“来源 | 锚点 | 文本”的固定结构切分；标题里的 " | " 属于文本
        header, separator, body = match.group(2).partition(" | ")
        source = header.removeprefix("source=")
        record: dict = {"source": source, "text": body if separator else ""}
        if separator and source in ("transcript", "danmaku"):
            anchor_text, anchor_sep, text = body.partition(" | ")
            if anchor_sep:
                anchor = _JOB_ANCHOR_RE.match(anchor_text)
                if anchor:
                    record.update(page=int(anchor.group(1)), start_s=float(anchor.group(2)),
                                  end_s=float(anchor.group(3)), text=text)
                else:
                    timing = _JOB_TIME_RE.match(anchor_text)
                    if timing:
                        record.update(time_s=float(timing.group(1)), page=1, text=text)
        sent[match.group(1)] = record
    return sent


def _record_reanalysis(run: Run, bvid: str, old_bytes: bytes, old: dict,
                       jobs_batch: str, collect_version: str) -> str:
    """原样归档旧字节并返回 reanalyzed_from；同一批次内也按版本区分。"""

    provenance = old.get("provenance") or {}
    old_batch = str(provenance.get("batch") or "unknown-old")
    old_version = str(provenance.get("collect_version") or old_batch)
    safe_batch = re.sub(r"[^A-Za-z0-9_.-]+", "_", old_batch)[:16] or "unknown-old"
    old_sha = hashlib.sha256(old_bytes).hexdigest()
    archive = f"analysis/history/{safe_batch}/{bvid}-{old_sha[:12]}.json"
    if not (run.path / archive).exists():
        run.write_bytes(archive, old_bytes)
    history = run.read_json("analysis/history.json", {}) or {}
    history.setdefault(bvid, []).append({
        "batch": jobs_batch,
        "collect_version": collect_version,
        "reanalyzed_from": old_version,
        "archived": archive,
        "old_sha256": old_sha,
        "outcome": "pending",
    })
    run.write_json("analysis/history.json", history)
    return old_version


def collect(run: Run, *, log: Optional[EventLog] = None) -> dict:
    log = log or EventLog()
    jobs_exec = run.last_execution("analyze_jobs") or {}
    jobs_batch = str(jobs_exec.get("batch") or "")
    collect_version = f"collect-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"
    out_dir = run.path / "analysis" / "out"
    files = sorted(out_dir.glob("*.json")) if out_dir.exists() else []
    if not files:
        raise RuntimeError(f"{out_dir} 里没有模型输出")
    from .artifacts import invalidate_legacy_artifacts
    invalidate_legacy_artifacts(run)
    videos = {str(v.get("bvid")): v for v in (run.read_json("videos.json", {}) or {}).get("videos") or []}
    schema = load_schema()
    jobs_dir = run.path / "analysis" / "jobs"
    job_bvids = {path.name[:-len(".final.md")] for path in jobs_dir.glob("*.final.md")} if jobs_dir.exists() else set()
    accepted: list[str] = []
    rejected: list[dict] = []
    insufficient: list[str] = []
    failed_claims = 0
    skipped_old = 0
    for path in files:
        bvid = path.stem
        if bvid not in videos:
            issues = [{"path": "$.bvid", "message": "该 BV 不在本次冻结榜单内"}]
            run.write_json(f"rejected/{bvid}.json",
                           {"bvid": bvid, "layer": "L0", "issues": issues})
            rejected.append({"bvid": bvid, "issues": issues})
            continue
        if not job_bvids or bvid not in job_bvids:
            skipped_old += 1
            continue
        # 先归档旧正式分析，再撤掉旧结果；新结果被拒绝/不足时仍可追溯
        old_path = run.path / "analysis" / f"{bvid}.json"
        reanalyzed_from = ""
        if old_path.exists():
            old_bytes = old_path.read_bytes()
            try:
                old_analysis = json.loads(old_bytes)
            except (TypeError, ValueError):
                old_analysis = {}
            reanalyzed_from = _record_reanalysis(
                run, bvid, old_bytes, old_analysis if isinstance(old_analysis, dict) else {},
                jobs_batch, collect_version)
        for stale in (run.path / "analysis" / f"{bvid}.json", run.path / "rejected" / f"{bvid}.json",
                      run.path / "insufficient" / f"{bvid}.json"):
            if stale.exists():
                stale.unlink()
        try:
            raw_text = ""
            raw_text = path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except (OSError, ValueError) as exc:
            issues = [{"path": "$", "message": f"JSON 解析失败：{exc}"}]
            run.write_json(f"rejected/{bvid}.json",
                           {"bvid": bvid, "layer": "L0", "issues": issues, "raw_text": raw_text[:2000]})
            rejected.append({"bvid": bvid, "issues": issues})
            continue
        if not isinstance(data, dict):
            issues = [{"path": "$", "message": "输出必须是 JSON 对象"}]
            run.write_json(f"rejected/{bvid}.json", {"bvid": bvid, "layer": "L0", "issues": issues, "raw": data})
            rejected.append({"bvid": bvid, "issues": issues})
            continue
        if str(data.get("bvid") or "") != bvid:
            issues = [{"path": "$.bvid", "message": f"输出内容 BV {data.get('bvid')!r} 与文件名 {bvid!r} 不一致"}]
            run.write_json(f"rejected/{bvid}.json", {"bvid": bvid, "layer": "L0", "issues": issues, "raw": data})
            rejected.append({"bvid": bvid, "issues": issues})
            continue
        video = videos.get(bvid)
        if video is None:
            issues = [{"path": "$.bvid", "message": "该 BV 不在本次冻结榜单内"}]
            run.write_json(f"rejected/{bvid}.json",
                           {"bvid": bvid, "layer": "L0", "issues": issues, "raw": data})
            rejected.append({"bvid": bvid, "issues": issues})
            continue
        issues = schema_lib.validate(data, schema)
        if issues:
            run.write_json(f"rejected/{bvid}.json", {"bvid": bvid, "layer": "L1", "issues": issues, "raw": data})
            rejected.append({"bvid": bvid, "issues": issues})
            continue
        # 证据映射只能来自本批任务书，缺失时不再重建（重建会绕过“实际发送”校验）
        evidence = run.read_json(f"evidence/{bvid}.json", {}) or {}
        if not evidence.get("items"):
            issues = [{"path": "$.evidence", "message": "证据映射缺失，需重新生成任务书"}]
            run.write_json(f"rejected/{bvid}.json", {"bvid": bvid, "layer": "L2", "issues": issues, "raw": data})
            rejected.append({"bvid": bvid, "issues": issues})
            continue
        if str(evidence.get("bvid") or "") != bvid:
            issues = [{"path": "$.evidence", "message": "证据归属与视频不一致"}]
            run.write_json(f"rejected/{bvid}.json", {"bvid": bvid, "layer": "L2", "issues": issues, "raw": data})
            rejected.append({"bvid": bvid, "issues": issues})
            continue
        job_path = jobs_dir / f"{bvid}.final.md"
        try:
            job_text = job_path.read_text(encoding="utf-8")
        except OSError:
            job_text = ""
        sent_items = job_sent_items(job_text)
        if not sent_items:
            issues = [{"path": "$.evidence", "message": "任务书里没有可发送片段，无法复核"}]
            run.write_json(f"rejected/{bvid}.json", {"bvid": bvid, "layer": "L2", "issues": issues, "raw": data})
            rejected.append({"bvid": bvid, "issues": issues})
            continue
        transcript = run.read_json(f"transcripts/{bvid}.json", {}) or {"source": "none", "chars": 0, "coverage": 0.0}
        enrich = run.read_json(f"enrich/{bvid}.json", {}) or {}
        local_video = dict(video)
        stat = enrich.get("stat") or {}
        for key in ("play", "like", "coin", "favorite", "share", "reply", "danmaku"):
            if stat.get(key) is not None:
                local_video[key] = stat[key]
        local_video["tags"] = video.get("tags") or []
        local_video["partition"] = video.get("partition") or ""
        local_video["url"] = f"https://www.bilibili.com/video/{bvid}"
        normalized, issues = validate_analysis(data, local_video, evidence, transcript,
                                               sent_items=sent_items)
        if normalized is None:
            fatal_paths = {"$.evidence_level", "$.hook", "$.structure", "$.scores",
                           "$.meta.duration_s", "$.evidence"}
            fatal = any(issue.get("path") in fatal_paths for issue in issues)
            if fatal:
                run.write_json(f"rejected/{bvid}.json", {"bvid": bvid, "layer": "L2", "issues": issues, "raw": data})
                rejected.append({"bvid": bvid, "issues": issues})
            else:
                count = _quote_failure_count(issues)
                failed_claims += count
                run.write_json(f"insufficient/{bvid}.json",
                               {"bvid": bvid, "status": "insufficient_material",
                                "layer": "L2", "issues": issues, "failed_claims": count, "raw": data})
                insufficient.append(bvid)
            continue
        claim_failures = _quote_failure_count(issues)
        failed_claims += claim_failures
        provenance = dict(normalized.get("provenance") or {})
        provenance.update({
            "backend": "agent",
            "model": "session",
            "generated_at": now_iso(),
            "schema_sha": schema.get("$id", ""),
            "failed_claims": claim_failures,
            "batch": jobs_batch,
            "collect_version": collect_version,
            "reanalyzed_from": reanalyzed_from,
        })
        normalized["provenance"] = provenance
        final_issues = schema_lib.validate(normalized, schema)
        if final_issues:
            run.write_json(f"rejected/{bvid}.json",
                           {"bvid": bvid, "layer": "L2-final", "issues": final_issues, "raw": normalized})
            rejected.append({"bvid": bvid, "issues": final_issues})
            continue
        run.write_json(f"analysis/{bvid}.json", normalized)
        accepted.append(bvid)
        log.info("analyze.collected", f"{bvid}: 通过（{len(normalized.get('highlights') or [])} 条结论）")
    history = run.read_json("analysis/history.json", {}) or {}
    rejected_bvids = {item["bvid"] for item in rejected}
    for bvid, entries in history.items():
        for entry in entries:
            if entry.get("collect_version") != collect_version or entry.get("outcome") != "pending":
                continue
            if bvid in accepted:
                entry["outcome"] = "accepted"
            elif bvid in rejected_bvids:
                entry["outcome"] = "rejected"
            elif bvid in insufficient:
                entry["outcome"] = "insufficient"
            else:
                entry["outcome"] = "skipped"
    if history:
        run.write_json("analysis/history.json", history)
    summary = {"accepted": len(accepted), "rejected": len(rejected),
               "insufficient": len(insufficient), "insufficient_bvids": insufficient,
               "failed_claims": failed_claims, "skipped_old_outputs": skipped_old,
               "accepted_bvids": accepted, "rejected_items": rejected,
               "collect_version": collect_version}
    run.record_stage("analyze_collect", accepted=len(accepted), rejected=len(rejected),
                     insufficient=len(insufficient), failed_claims=failed_claims,
                     skipped_old_outputs=skipped_old, jobs_batch=jobs_batch,
                     accepted_bvids=accepted, rejected_bvids=sorted(rejected_bvids),
                     insufficient_bvids=sorted(insufficient))
    return summary
