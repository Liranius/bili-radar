"""analyze：任务书生成、结构校验（L1）与证据校验（L2）。

v0 由 Agent 执行分析：CLI 产出任务书，Agent 写 JSON，CLI 收集并校验。
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Optional

from . import schema as schema_lib
from .evidence import build_evidence, redact_text, save_evidence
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


def _quote_failure_count(issues: list[dict]) -> int:
    return sum(1 for issue in issues if CLAIM_ISSUE_RE.match(str(issue.get("path") or "")))


def load_schema() -> dict:
    path = PACKAGED_SCHEMA if PACKAGED_SCHEMA.exists() else SCHEMA_PATH
    return json.loads(path.read_text(encoding="utf-8"))


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


# ---------------------------------------------------------------- 引文匹配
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
    return start, end, "normalized"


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
    if original not in str(item.get("original_text") or ""):
        original = actual
    return {"quote": original, "match": match}


# ---------------------------------------------------------------- L2 证据校验
def _check_claim(claim: dict, items: dict[str, dict]) -> tuple[bool, str, dict]:
    evidence_id = str(claim.get("evidence_id") or "")
    item = items.get(evidence_id)
    if item is None:
        return False, f"evidence_id {evidence_id!r} 不存在", claim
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
    updated["verification"] = "verified"
    return True, "", updated


def _expected_levels(transcript: dict) -> set[str]:
    return {"transcript"} if (transcript.get("source") or "none") != "none" else {"comments", "metadata_only"}


def validate_analysis(data: dict, video: dict, evidence: dict, transcript: dict) -> tuple[Optional[dict], list[dict]]:
    issues: list[dict] = []
    data = copy.deepcopy(data)
    items = {item["id"]: item for item in evidence.get("items") or [] if item.get("id")}
    local_source = str(transcript.get("source") or "none")

    if data.get("evidence_level") == "transcript" and local_source == "none":
        return None, [{"path": "$.evidence_level", "message": "本地无文稿，不能声明 transcript"}]
    if data.get("evidence_level") not in _expected_levels(transcript):
        return None, [{"path": "$.evidence_level", "message": f"与本地素材不符（应为 {_expected_levels(transcript)}）"}]

    if local_source == "none":
        if data.get("hook") is not None:
            return None, [{"path": "$.hook", "message": "无文稿时 hook 必须为 null"}]
        if data.get("structure"):
            return None, [{"path": "$.structure", "message": "无文稿时 structure 必须为空数组"}]
        scores = data.get("scores") or {}
        if scores.get("hook") is not None or scores.get("structure") is not None:
            return None, [{"path": "$.scores", "message": "无文稿时 hook/structure 评分必须为 null"}]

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
    data["transcript"] = {
        "source": local_source,
        "chars": int(transcript.get("chars") or 0),
        "coverage": float(transcript.get("coverage") or 0),
    }

    hook = data.get("hook")
    if hook is not None:
        ok, message, updated = _check_claim(hook, items)
        if ok:
            data["hook"] = updated
        else:
            issues.append({"path": "$.hook", "message": message})
            data["hook"] = None

    kept: list[dict] = []
    for index, claim in enumerate(data.get("highlights") or []):
        ok, message, updated = _check_claim(claim, items)
        if ok:
            kept.append(updated)
        else:
            issues.append({"path": f"$.highlights[{index}]", "message": message})
    if not kept:
        issues.append({"path": "$.highlights", "message": "没有通过证据校验的结论"})
        return None, issues
    data["highlights"] = kept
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


def build_job(run: Run, video: dict, evidence: dict, transcript: dict, schema_text: str) -> str:
    bvid = video.get("bvid")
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
        evidence_lines.append(f"- [{item['id']}] source={item['source']}{anchor} | {item['sent_text']}")
    if not evidence_lines:
        evidence_lines.append("- （没有可用片段）")
    output_path = f"analysis/out/{bvid}.json"
    return PROMPT_TEMPLATE.format(
        meta="\n".join(meta_lines),
        evidence="\n".join(evidence_lines),
        schema=schema_text,
        output_path=output_path,
    )


def emit_jobs(run: Run, *, limit: int = 0, log: Optional[EventLog] = None) -> dict:
    log = log or EventLog()
    payload = run.read_json("videos.json", {}) or {}
    videos = list(payload.get("videos") or [])
    if limit:
        videos = videos[:limit]
    if not videos:
        raise RuntimeError("videos.json 里没有视频，先执行 discover")
    schema_text = json.dumps(load_schema(), ensure_ascii=False, indent=2)
    results = []
    jobs_dir = run.path / "analysis" / "jobs"
    shutil.rmtree(jobs_dir, ignore_errors=True)
    jobs_dir.mkdir(parents=True, exist_ok=True)
    per_video = min(8, max(0, 40 // len(videos))) if videos else 0
    remaining_items, remaining_chars = 40, 4000
    for video in videos:
        bvid = str(video.get("bvid") or "")
        transcript = run.read_json(f"transcripts/{bvid}.json", {}) or {"source": "none", "chars": 0, "coverage": 0.0}
        allowance = min(per_video, max(0, remaining_items))
        evidence = build_evidence(run, video, max_items=allowance, max_chars=remaining_chars)
        remaining_items -= len(evidence.get("items") or [])
        remaining_chars -= int(evidence.get("stats", {}).get("chars") or 0)
        save_evidence(run, evidence)
        job = build_job(run, video, evidence, transcript, schema_text)
        run.write_text(f"analysis/jobs/{bvid}.md", job)
        run.write_text(f"analysis/jobs/{bvid}.final.md", job)
        results.append({"bvid": bvid, "evidence": len(evidence.get("items") or []),
                        "chars": evidence.get("stats", {}).get("chars", 0)})
        log.info("analyze.job", f"{bvid}: 证据 {len(evidence.get('items') or [])} 条")
    summary = {"count": len(results), "results": results,
               "evidence_total": sum(item["evidence"] for item in results),
               "chars_total": sum(item["chars"] for item in results)}
    run.record_stage("analyze_jobs", count=len(results), evidence_total=summary["evidence_total"],
                     chars_total=summary["chars_total"])
    return summary


def collect(run: Run, *, log: Optional[EventLog] = None) -> dict:
    log = log or EventLog()
    out_dir = run.path / "analysis" / "out"
    files = sorted(out_dir.glob("*.json")) if out_dir.exists() else []
    if not files:
        raise RuntimeError(f"{out_dir} 里没有模型输出")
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
        # 重新收集时先撤掉该视频的旧结果，避免“通过 + 拒绝”同时留存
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
        evidence = run.read_json(f"evidence/{bvid}.json", {}) or build_evidence(run, video)
        if str(evidence.get("bvid") or "") != bvid:
            issues = [{"path": "$.evidence", "message": "证据归属与视频不一致"}]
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
        normalized, issues = validate_analysis(data, local_video, evidence, transcript)
        if normalized is None:
            fatal_paths = {"$.evidence_level", "$.hook", "$.structure", "$.scores", "$.meta.duration_s"}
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
        normalized["provenance"] = {
            "backend": "agent",
            "model": "session",
            "generated_at": now_iso(),
            "schema_sha": schema.get("$id", ""),
            "failed_claims": claim_failures,
        }
        final_issues = schema_lib.validate(normalized, schema)
        if final_issues:
            run.write_json(f"rejected/{bvid}.json",
                           {"bvid": bvid, "layer": "L2-final", "issues": final_issues, "raw": normalized})
            rejected.append({"bvid": bvid, "issues": final_issues})
            continue
        run.write_json(f"analysis/{bvid}.json", normalized)
        accepted.append(bvid)
        log.info("analyze.collected", f"{bvid}: 通过（{len(normalized.get('highlights') or [])} 条结论）")
    summary = {"accepted": len(accepted), "rejected": len(rejected),
               "insufficient": len(insufficient), "insufficient_bvids": insufficient,
               "failed_claims": failed_claims, "skipped_old_outputs": skipped_old,
               "accepted_bvids": accepted, "rejected_items": rejected}
    run.record_stage("analyze_collect", accepted=len(accepted), rejected=len(rejected),
                     insufficient=len(insufficient), failed_claims=failed_claims,
                     skipped_old_outputs=skipped_old)
    return summary
