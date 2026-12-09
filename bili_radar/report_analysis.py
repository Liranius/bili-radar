"""跨视频报告：只汇总通过 L2 的分析，标题统计与 A4 分开呈现。"""

from __future__ import annotations

import csv
import copy
import json
import re
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from . import schema as schema_lib
from .artifacts import record_artifacts
from .analyze import load_schema
from .asr import (MIN_CHARS, MIN_COVERAGE, effective_metrics, transcript_reason,
                  transcript_state)
from .evidence import known_mapping, redact_text, register_known_names, restore_known_names
from .fetch import top_tokens
from .run import Run

SCORE_KEYS = ("hook", "structure", "evidence", "emotion")
A7_FORBIDDEN = ("前 3 秒", "前3秒", "留人", "上涨", "增长",
                "多数观众", "大多数观众", "证明了", "导致爆火", "剧情反转", "反转", "剧情")
# 有文稿且有锚点时，“剧情/反转”属于对内容的观察；仍禁止因果与“多数观众”类表述
A7_CONTENT_TERMS = ("剧情反转", "反转", "剧情")
QUANTITY_RE = re.compile(r"\d+|[一二三四五六七八九十]+(?:步|个|招|种|条|件)")
CLAIM_ISSUE_RE = re.compile(r"^\$\.highlights\[\d+\]$")


def _unsupported_title_quantities(formula: str, title_quotes: str) -> list[str]:
    return [token for token in QUANTITY_RE.findall(formula) if token not in title_quotes]


def _title_feature_issues(formula: str, title_quotes: str) -> list[str]:
    issues: list[str] = []
    title = title_quotes.strip()
    if re.search(r"问号|问句", formula) and not re.search(r"[?？]\s*$", title):
        issues.append("标题并非问句")
    if re.search(r"感叹", formula) and not re.search(r"[!！]\s*$", title):
        issues.append("标题并非感叹句")
    if "零成本" in formula and not re.search(r"零成本|免费|不要钱|不花钱", title):
        issues.append("标题未直接支持零成本")
    return issues


def _parse_ts(value: str) -> datetime | None:
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%S%z")
    except (TypeError, ValueError):
        return None


def _batch_state(run: Run, manifest: dict, *, has_jobs: bool) -> tuple[str, bool]:
    """返回 (最新任务书批次, 是否属于旧批次)。

    优先用收集阶段的 `jobs_batch`；旧格式没有该字段时，用执行历史推断：
    收集执行之前最近一次成功的 analyze_jobs 批次即它对应的批次。
    再退一步比较阶段摘要更新时间与最新任务书结束时间。
    """

    executions = manifest.get("executions") or []
    latest_exec = run.last_execution("analyze_jobs") or {}
    latest_batch = str(latest_exec.get("batch") or "")
    collect_stage = (manifest.get("stages") or {}).get("analyze_collect") or {}
    stage_batch = str(collect_stage.get("jobs_batch") or "")
    if stage_batch:
        return latest_batch, bool(has_jobs and latest_batch and stage_batch != latest_batch)
    collect_execs = [entry for entry in executions if entry.get("stage") == "analyze_collect"]
    jobs_execs = [entry for entry in executions
                  if entry.get("stage") == "analyze_jobs" and entry.get("batch")]
    if collect_execs:
        # 优先用收集执行记录里的批次；同一秒内也能区分
        exec_batch = str(collect_execs[-1].get("batch") or "")
        if exec_batch and latest_batch:
            return latest_batch, exec_batch != latest_batch
        # 再按执行顺序回退：收集执行之前最近的一次任务书批次
        last_collect_index = len(executions) - 1 - executions[::-1].index(collect_execs[-1])
        for entry in reversed(executions[:last_collect_index]):
            if entry.get("stage") == "analyze_jobs" and entry.get("batch") and latest_batch:
                return latest_batch, str(entry["batch"]) != latest_batch
    stage_updated = _parse_ts(collect_stage.get("updated_at", ""))
    if latest_batch:
        # 收集摘要写入之后任务书又被重新生成，说明旧摘要不属于当前批次；
        # 用文件修改时间判断，且优先用带小数的 updated_ts 避免秒级截断误判。
        jobs_dir = run.path / "analysis" / "jobs"
        files = list(jobs_dir.glob("*.final.md")) if jobs_dir.exists() else []
        if files:
            newest = max(path.stat().st_mtime for path in files)
            updated_ts = float(collect_stage.get("updated_ts") or 0)
            if updated_ts:
                return latest_batch, newest > updated_ts + 0.001
            if stage_updated is not None:
                return latest_batch, newest > stage_updated.timestamp() + 1.0
    jobs_ended = _parse_ts(latest_exec.get("ended_at", ""))
    if stage_updated is not None and jobs_ended is not None and latest_batch:
        return latest_batch, stage_updated < jobs_ended
    return latest_batch, False


def _a6_metrics(manifest: dict) -> dict:
    executions = manifest.get("executions") or []
    stages = {str(entry.get("stage") or "") for entry in executions}
    base = {
        "status": "undetermined",
        "pass": False,
        "reason": "",
        "started_at": None,
        "ended_at": None,
        "wall_clock_s": 0.0,
        "agent_wait_s": 0.0,
        "wall_clock_excluding_agent_wait_s": 0.0,
        "cli_model_api_calls": 0,
        "external_api_cost_cny": 0,
        "executions": len(executions),
        "entries": [],
    }
    if not executions:
        base["reason"] = "缺少执行记录（discover 到 report）"
        return base
    required = ("discover", "fetch", "analyze_jobs", "analyze_collect", "report")
    latest: dict[str, dict] = {}
    for entry in executions:
        latest[str(entry.get("stage") or "")] = entry
    missing_exec = [stage for stage in required if stage not in latest]
    if missing_exec:
        base["reason"] = "缺少当前批次必要执行记录：" + "、".join(missing_exec)
        return base
    collect_entry = latest["analyze_collect"]
    if collect_entry.get("success") is False or int(collect_entry.get("accepted") or 0) <= 0:
        base["reason"] = "本次分析收集未成功"
        return base
    failed_exec = [stage for stage in required if latest[stage].get("success") is False]
    if failed_exec:
        base["reason"] = "当前批次执行失败：" + "、".join(failed_exec)
        return base
    fetch_entry = latest["fetch"]
    if "material_count" in fetch_entry:
        fetch_material = int(fetch_entry.get("material_count") or 0)
    elif "processed" in fetch_entry:
        fetch_material = int(fetch_entry.get("count") or 0)
    else:
        fetch_stage = (manifest.get("stages") or {}).get("fetch") or {}
        fetch_status = fetch_stage.get("status") or {}
        if not fetch_status:
            base["reason"] = "缺少同次采集状态明细"
            return base
        fetch_execs = [entry for entry in executions if entry.get("stage") == "fetch"]
        latest_fetch = fetch_execs[-1]
        stage_updated = _parse_ts(fetch_stage.get("updated_at", ""))
        fetch_started = _parse_ts(latest_fetch.get("started_at", ""))
        fetch_ended = _parse_ts(latest_fetch.get("ended_at", ""))
        if stage_updated is None or fetch_started is None or fetch_ended is None:
            base["reason"] = "采集状态明细缺少有效时间"
            return base
        if stage_updated != fetch_ended or stage_updated < fetch_started:
            base["reason"] = "采集状态明细不属于本次执行"
            return base
        for other in fetch_execs[:-1]:
            other_start = _parse_ts(other.get("started_at", ""))
            other_end = _parse_ts(other.get("ended_at", ""))
            if other_start is None or other_end is None:
                base["reason"] = "采集状态明细无法唯一归属最新一次执行"
                return base
            if other_start <= stage_updated <= other_end:
                base["reason"] = "采集状态明细无法唯一归属最新一次执行"
                return base
        fetch_material = sum(int(count or 0) for status, count in fetch_status.items()
                             if status in ("ok", "partial", "cached"))
    if fetch_material <= 0 or ("count" in latest["analyze_jobs"]
                               and int(latest["analyze_jobs"].get("count") or 0) <= 0):
        base["reason"] = "当前批次采集或任务书为空"
        return base
    jobs_batch = str(latest["analyze_jobs"].get("batch") or latest["analyze_jobs"].get("ended_at") or "")
    collect_batch = str(collect_entry.get("batch") or collect_entry.get("ended_at") or "")
    if jobs_batch and collect_batch != jobs_batch:
        base["reason"] = "当前批次任务书尚未收集"
        return base
    if any(not isinstance(entry.get("model_calls"), int) or
           not isinstance(entry.get("cost_cny"), (int, float)) for entry in executions):
        base["reason"] = "缺少模型调用次数或成本记录"
        return base
    parsed = []
    for entry in executions:
        started = _parse_ts(entry.get("started_at", ""))
        ended = _parse_ts(entry.get("ended_at", ""))
        duration = entry.get("duration_s")
        if started is None or ended is None or not isinstance(duration, (int, float)):
            base["reason"] = "执行记录缺少有效起止时间或耗时"
            return base
        parsed.append((entry, started, ended, float(duration)))
    started_at = min(item[1] for item in parsed)
    collect_end = max((item[2] for item in parsed
                       if item[0].get("stage") == "analyze_collect"), default=None)
    report_after = [item for item in parsed
                    if item[0].get("stage") == "report" and collect_end and item[2] >= collect_end]
    ended_at = min((item[2] for item in report_after), default=max(item[2] for item in parsed))
    wall = max(0.0, (ended_at - started_at).total_seconds())
    cli_intervals = [(item[1], item[2]) for item in parsed if item[0].get("stage") != "agent_wait"]
    recorded_wait = 0.0
    effective_wait = 0.0
    for item in parsed:
        if item[0].get("stage") != "agent_wait":
            continue
        if collect_end is not None and item[1] > collect_end:
            continue
        recorded_wait += item[3]
        overlap = 0.0
        for start, end in cli_intervals:
            overlap += max(0.0, (min(item[2], end) - max(item[1], start)).total_seconds())
        effective_wait += max(0.0, item[3] - overlap)
    excluding = max(0.0, wall - effective_wait)
    calls = sum(int(item[0].get("model_calls") or 0) for item in parsed)
    cost = round(sum(float(item[0].get("cost_cny") or 0) for item in parsed), 2)
    status = "pass" if excluding <= 300 and calls == 0 and cost == 0 else "fail"
    reasons = []
    if excluding > 300:
        reasons.append("扣除已记录 Agent 等待后超过 300 秒")
    if calls != 0:
        reasons.append(f"CLI 模型调用 {calls} 次")
    if cost != 0:
        reasons.append(f"外部成本 {cost} 元")
    return {
        **base,
        "status": status,
        "pass": status == "pass",
        "reason": "；".join(reasons),
        "started_at": started_at.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "ended_at": ended_at.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "wall_clock_s": round(wall, 1),
        "agent_wait_s": round(effective_wait, 1),
        "agent_wait_recorded_s": round(recorded_wait, 1),
        "wall_clock_excluding_agent_wait_s": round(excluding, 1),
        "cli_model_api_calls": calls,
        "external_api_cost_cny": cost,
        "entries": [{"stage": item[0].get("stage"), "duration_s": item[3],
                     "model_calls": item[0].get("model_calls"),
                     "cost_cny": item[0].get("cost_cny")} for item in parsed],
    }


def _human_seconds(value: float) -> str:
    if value >= 3600:
        return f"{value / 3600:.1f} 小时"
    if value >= 60:
        return f"{value / 60:.1f} 分钟"
    return f"{value:.1f} 秒"


def lint_report(text: str) -> list[str]:
    return [phrase for phrase in A7_FORBIDDEN if phrase in text]


def lint_analysis_narratives(analyses: list[dict]) -> list[dict]:
    issues: list[dict] = []
    for analysis in analyses:
        bvid = str(analysis.get("bvid") or "")
        verified = [claim for claim in analysis.get("highlights") or []
                    if claim.get("verification") == "verified"]
        title_quotes = "".join(str(claim.get("quote") or "") for claim in verified
                               if claim.get("claim_type") == "title_claim")
        for claim in verified:
            why = str(claim.get("why") or "")
            hits = [phrase for phrase in A7_FORBIDDEN if phrase in why]
            if claim.get("evidence_source") == "transcript" and claim.get("time_anchor"):
                # 有锚点的文稿结论可以描述内容本身（例如“这里出现了反转”），
                # 但仍不得写因果、趋势或“多数观众”。
                hits = [phrase for phrase in hits if phrase not in A7_CONTENT_TERMS]
            if claim.get("evidence_source") == "danmaku":
                for term in ("剧情反转", "反转", "剧情", "讲了"):
                    if term in why:
                        hits.append(f"弹幕越界:{term}")
                anchor = claim.get("time_anchor") or {}
                expected = float(anchor.get("start_s") or 0)
                for seconds in re.findall(r"(\d+(?:\.\d+)?)\s*秒", why):
                    if abs(float(seconds) - expected) > 1:
                        hits.append(f"时间秒数与锚点不一致:{seconds}")
            if hits:
                issues.append({"bvid": bvid, "field": "highlights.why",
                               "evidence_source": claim.get("evidence_source"), "hits": hits})
        virality = analysis.get("virality") or {}
        for field in ("title_formula", "audience", "share_reason"):
            text = str(virality.get(field) or "")
            hits = [phrase for phrase in A7_FORBIDDEN if phrase in text]
            if hits:
                issues.append({"bvid": bvid, "field": f"virality.{field}", "hits": hits})
        formula = str(virality.get("title_formula") or "")
        unsupported = _unsupported_title_quantities(formula, title_quotes)
        feature_issues = _title_feature_issues(formula, title_quotes)
        if unsupported:
            issues.append({"bvid": bvid, "field": "virality.title_formula",
                           "hits": [f"数量词无标题证据:{token}" for token in unsupported]})
        if feature_issues:
            issues.append({"bvid": bvid, "field": "virality.title_formula", "hits": feature_issues})
        for emotion in virality.get("emotion") or []:
            hits = [phrase for phrase in A7_FORBIDDEN if phrase in str(emotion)]
            if hits:
                issues.append({"bvid": bvid, "field": "virality.emotion", "hits": hits})
    return issues


def _md_cell(value: Any) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")


def _num(value: Any) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value or "")


def _saved_display_quote(analysis: dict, path: str) -> str:
    return str(((analysis.get("provenance") or {}).get("display_quotes") or {})
               .get(path, {}).get("display_quote") or "")


def _display_quote(claim: dict, item: dict | None, display_quote: str = "") -> str:
    """把正式分析里的原始引文映射回脱敏展示文本。

    先按证据的 original_text 定位引文区间，再只替换与该区间相交的昵称/URL
    出现位置；不能用全局原字替换，否则普通同字会被误伤，部分引文也会漏脱敏。
    """

    if display_quote:
        return display_quote
    quote = str(claim.get("quote") or "")
    if not item:
        return quote
    original_text = str(item.get("original_text") or "")
    if not original_text or quote not in original_text:
        return quote
    if original_text.count(quote) > 1 and any(
            redaction.get("match") for redaction in item.get("redactions") or []):
        # 旧分析没有保存实际命中位置时，重复子串无法可靠区分普通文字与昵称；
        # 保守处理为占位符，避免回显原始昵称。
        return "[引文]"
    quote_start = original_text.find(quote)
    quote_end = quote_start + len(quote)
    replacements: list[tuple[int, int, str]] = []
    for redaction in item.get("redactions") or []:
        original = str(redaction.get("original") or "")
        sent = str(redaction.get("sent") or "")
        match = str(redaction.get("match") or "")
        if match and original:
            prefix = str(redaction.get("prefix") or "")
            start = 0
            while True:
                found = original_text.find(match, start)
                if found < 0:
                    break
                name_start = found + len(prefix)
                replacements.append((name_start, name_start + len(original), sent))
                start = found + len(match)
        elif original:
            start = 0
            while True:
                found = original_text.find(original, start)
                if found < 0:
                    break
                replacements.append((found, found + len(original), sent))
                start = found + len(original)
    if not replacements:
        return quote
    pieces: list[str] = []
    cursor = quote_start
    for start, end, sent in sorted(replacements):
        if end <= quote_start or start >= quote_end:
            continue
        start = max(start, quote_start)
        end = min(end, quote_end)
        pieces.append(original_text[cursor:start])
        pieces.append(sent)
        cursor = end
    pieces.append(original_text[cursor:quote_end])
    return "".join(pieces)


def _sanitize_export(analysis: dict, items: dict[str, dict]) -> dict:
    """导出前统一脱敏：作者移除，标题/分区/标签/why/传播假设按证据规则替换。"""

    display = copy.deepcopy(analysis)
    saved_display = copy.deepcopy((analysis.get("provenance") or {}).get("display_quotes") or {})
    provenance = display.get("provenance")
    if isinstance(provenance, dict):
        # display_quotes 里保留了原始引文用于回查，导出前必须移除
        provenance.pop("display_quotes", None)
    meta = display.get("meta") or {}
    meta.pop("author", None)
    for key in ("title", "partition"):
        if isinstance(meta.get(key), str):
            meta[key] = redact_text(meta[key])[0]
    if isinstance(meta.get("tags"), list):
        meta["tags"] = [redact_text(str(tag))[0] for tag in meta["tags"]]
    if meta:
        display["meta"] = meta
    for index, claim in enumerate(display.get("highlights") or []):
        claim["quote"] = _display_quote(
            claim, items.get(str(claim.get("evidence_id"))),
            str((saved_display.get(f"highlights[{index}]") or {}).get("display_quote") or ""))
        if isinstance(claim.get("why"), str):
            claim["why"] = redact_text(claim["why"])[0]
    hook = display.get("hook")
    if isinstance(hook, dict):
        hook["quote"] = _display_quote(
            hook, items.get(str(hook.get("evidence_id"))),
            str((saved_display.get("hook") or {}).get("display_quote") or ""))
        if isinstance(hook.get("why"), str):
            hook["why"] = redact_text(hook["why"])[0]
    virality = display.get("virality") or {}
    for key in ("title_formula", "audience", "share_reason", "cover_text"):
        if isinstance(virality.get(key), str):
            virality[key] = redact_text(virality[key])[0]
    if isinstance(virality.get("emotion"), list):
        virality["emotion"] = [redact_text(str(emotion))[0] for emotion in virality["emotion"]]
    return display


def _load(run: Run, *, persist_redactions: bool = True) -> dict:
    payload = run.read_json("videos.json", {}) or {}
    videos = [video for video in payload.get("videos") or [] if video.get("bvid")]
    restore_known_names(run, persist=persist_redactions)
    if not known_mapping()["names"] and not known_mapping()["short_names"]:
        register_known_names([str(video.get("author") or "") for video in videos])
    by_bvid = {str(video["bvid"]): video for video in videos}
    analyses = []
    for path in sorted((run.path / "analysis").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("bvid"):
            analyses.append(data)
    rejected = []
    if (run.path / "rejected").exists():
        for path in sorted((run.path / "rejected").glob("*.json")):
            rejected.append(path)
    insufficient = []
    if (run.path / "insufficient").exists():
        for path in sorted((run.path / "insufficient").glob("*.json")):
            insufficient.append(path)
    jobs_dir = run.path / "analysis" / "jobs"
    jobs = sorted(jobs_dir.glob("*.final.md")) if jobs_dir.exists() else []
    # 本轮统计与导出只认本轮任务书覆盖的分析；任务书目录存在但为空，就是“本轮 0 份”
    current_bvids = {path.name[:-len(".final.md")] for path in jobs}
    manifest = run.read_json("manifest.json", {}) or {}
    collect_stage = (manifest.get("stages") or {}).get("analyze_collect") or {}
    _, batch_stale = _batch_state(run, manifest, has_jobs=jobs_dir.exists())
    # 换稿后重新出任务书、还没跑本批收集：旧分析一律不导出、不计入
    if batch_stale:
        analyses = []
    elif jobs_dir.exists() and collect_stage:
        # 本批收集记录里列出实际通过的 BV；未被本批收集的旧分析不算“通过”
        accepted_bvids = collect_stage.get("accepted_bvids")
        if isinstance(accepted_bvids, list):
            analyses = [analysis for analysis in analyses
                        if str(analysis.get("bvid") or "") in set(accepted_bvids)]
    if jobs_dir.exists():
        analyses = [analysis for analysis in analyses
                    if str(analysis.get("bvid") or "") in current_bvids]
        # 拒收/素材不足/引文失败同样按本轮任务书过滤；空批次一律清零，
        # 不在冻结榜单内的 BV 拒收记录属于本轮 collect 的即时结果，保留
        if current_bvids:
            rejected = [path for path in rejected
                        if path.stem in current_bvids or path.stem not in by_bvid]
            insufficient = [path for path in insufficient
                            if path.stem in current_bvids or path.stem not in by_bvid]
        else:
            rejected, insufficient = [], []
    evidence = {bvid: run.read_json(f"evidence/{bvid}.json", {}) or {} for bvid in by_bvid}
    return {
        "payload": payload,
        "videos": videos,
        "by_bvid": by_bvid,
        "analyses": analyses,
        "rejected": rejected,
        "insufficient": insufficient,
        "jobs": jobs,
        "evidence": evidence,
    }


def load_run_readonly(run: Run) -> dict:
    """GUI 只读视图：沿用报告的有效批次判定，但不写脱敏/运行目录。"""

    return _load(run, persist_redactions=False)


def build_stats(run: Run, *, persist_redactions: bool = True) -> dict:
    loaded = _load(run, persist_redactions=persist_redactions)
    videos = loaded["videos"]
    analyses = loaded["analyses"]
    by_bvid = loaded["by_bvid"]
    evidence = loaded["evidence"]
    payload = loaded["payload"]

    manifest = run.read_json("manifest.json", {}) or {}
    asr_fingerprint = (manifest.get("params") or {}).get("asr_fingerprint") or {}
    min_chars = int(asr_fingerprint.get("min_chars") or MIN_CHARS)
    min_coverage = float(asr_fingerprint.get("min_coverage") or MIN_COVERAGE)

    rows: list[dict] = []
    audit_rows: list[dict] = []
    claim_types: Counter = Counter()
    sources: Counter = Counter()
    title_formulas: Counter = Counter()
    emotions: Counter = Counter()
    appendix: list[dict] = []
    hypotheses: list[dict] = []
    a4 = 0
    a8 = 0
    transcript_chars = 0
    transcript_reasons: Counter = Counter()
    title_n = 0
    a1 = 0
    a2 = 0
    a3_valid = 0
    claims_total = 0
    partition_counts: Counter = Counter()
    danmaku_buckets: Counter = Counter()
    danmaku_sum = 0
    danmaku_peak_covered = 0
    comment_texts: list[str] = []
    score_values: dict[str, list[int]] = {key: [] for key in SCORE_KEYS}
    schema = load_schema()
    analysis_by_bvid = {str(analysis["bvid"]): analysis for analysis in analyses}
    analyses.sort(key=lambda analysis: int(by_bvid.get(str(analysis["bvid"]), {}).get("rank") or 999))

    for analysis in analyses:
        bvid = str(analysis["bvid"])
        video = by_bvid.get(bvid, {})
        transcript = run.read_json(f"transcripts/{bvid}.json", {}) or {}
        metrics = effective_metrics(transcript)
        items = {item["id"]: item for item in evidence.get(bvid, {}).get("items") or []}
        verified = [claim for claim in analysis.get("highlights") or []
                    if claim.get("verification") == "verified"]
        claims_total += len(verified)
        title_claims = sum(1 for claim in verified if claim.get("claim_type") == "title_claim")
        non_title = len(verified) - title_claims
        if title_claims:
            title_n += 1
        if non_title:
            a4 += 1
        hook = analysis.get("hook")
        if isinstance(hook, dict) and hook.get("verification") == "verified":
            hook_anchor = hook.get("time_anchor") or {}
            appendix.append({
                "bvid": bvid,
                "evidence_id": hook.get("evidence_id", ""),
                "claim_type": "hook",
                "evidence_source": hook.get("evidence_source"),
                "time": (f'P{hook_anchor.get("page")} {hook_anchor.get("start_s")}–'
                         f'{hook_anchor.get("end_s")}s' if hook_anchor else ""),
                "quote": _display_quote(hook, items.get(str(hook.get("evidence_id"))),
                                        _saved_display_quote(analysis, "hook")),
                "match": hook.get("match", ""),
                "why": hook.get("why", ""),
            })
        for index, claim in enumerate(analysis.get("highlights") or []):
            if claim.get("verification") != "verified":
                continue
            claim_types[str(claim.get("claim_type"))] += 1
            sources[str(claim.get("evidence_source"))] += 1
            anchor = claim.get("time_anchor") or {}
            appendix.append({
                "bvid": bvid,
                "evidence_id": claim.get("evidence_id", ""),
                "claim_type": claim.get("claim_type"),
                "evidence_source": claim.get("evidence_source"),
                "time": (f'P{anchor.get("page")} {anchor.get("start_s")}–{anchor.get("end_s")}s'
                         if anchor else ""),
                "quote": _display_quote(claim, items.get(str(claim.get("evidence_id"))),
                                        _saved_display_quote(analysis, f"highlights[{index}]")),
                "match": claim.get("match", ""),
                "why": claim.get("why", ""),
            })
        virality = analysis.get("virality") or {}
        formula, _ = redact_text(str(virality.get("title_formula") or "").strip())
        title_quotes = "".join(str(claim.get("quote") or "") for claim in verified
                               if claim.get("claim_type") == "title_claim")
        formula_supported = not _unsupported_title_quantities(formula, title_quotes) \
            and not _title_feature_issues(formula, title_quotes)
        if title_claims and formula and formula_supported:
            title_formulas[formula] += 1
        if formula or virality.get("emotion"):
            hypotheses.append({
                "bvid": bvid,
                "title_formula": formula if formula_supported else "",
                "emotion": [redact_text(str(emotion))[0] for emotion in virality.get("emotion") or []],
                "audience": redact_text(str(virality.get("audience") or ""))[0],
                "share_reason": redact_text(str(virality.get("share_reason") or ""))[0],
            })
        scores = analysis.get("scores") or {}
        if verified:
            for key in SCORE_KEYS:
                value = scores.get(key)
                if isinstance(value, int):
                    score_values[key].append(value)

        play = int(video.get("play") or 0)
        like = int(video.get("like") or 0)
        safe_title, _ = redact_text(str(video.get("title") or (analysis.get("meta") or {}).get("title", "")))
        rows.append({
            "rank": video.get("rank", ""),
            "bvid": bvid,
            "title": safe_title,
            "author": video.get("author", ""),
            "pubdate": video.get("pubdate_iso", ""),
            "duration_s": int(video.get("duration_s") or 0),
            "play": play,
            "like": like,
            "like_rate": round(like / play, 6) if play else 0.0,
            "evidence_level": analysis.get("evidence_level", ""),
            "claims": len(verified),
            "title_claims": title_claims,
            "non_title_claims": non_title,
            # 榜单、总览、CSV 统一取当前文稿的复算值，不用分析文件里的历史快照
            "transcript_source": transcript.get("source", "none"),
            "transcript_state": transcript_state(transcript, min_chars=min_chars,
                                                 min_coverage=min_coverage),
            "transcript_chars": metrics["chars"],
            "transcript_coverage": metrics["coverage"],
            "transcript_reason": transcript_reason(transcript, min_chars=min_chars,
                                                   min_coverage=min_coverage),
            "review_flags": list(analysis.get("review_flags") or []),
            **{key: (analysis.get("scores") or {}).get(key) for key in SCORE_KEYS},
        })

    means = {}
    for key in SCORE_KEYS:
        values = score_values[key]
        means[key] = {"mean": round(sum(values) / len(values), 2) if values else None, "n": len(values)}

    coverage = payload.get("coverage") or {}
    attempted = len(loaded["jobs"])
    rejected_count = len(loaded["rejected"])
    insufficient_count = len(loaded["insufficient"])
    accepted = len(analyses)
    # 有本轮的收集记录时，以收集记录为准（历史拒收文件保留，但不再计入）
    manifest = run.read_json("manifest.json", {}) or {}
    collect_stage = (manifest.get("stages") or {}).get("analyze_collect") or {}
    has_batch = bool(loaded["jobs"])
    _, stale_batch = _batch_state(run, manifest, has_jobs=has_batch)
    use_collect = (bool(collect_stage) and has_batch and "rejected" in collect_stage
                   and not stale_batch)
    if use_collect:
        rejected_count = int(collect_stage.get("rejected") or 0)
        insufficient_count = int(collect_stage.get("insufficient") or 0)
    elif stale_batch:
        # 任务书已换新批次但尚未收集：上一批的拒收/不足/失败计数不适用
        rejected_count = 0
        insufficient_count = 0
    pending = max(0, attempted - accepted - rejected_count - insufficient_count)
    unattempted = max(0, len(videos) - attempted)
    failing_quotes = 0
    for path in loaded["insufficient"]:
        record = run.read_json(f"insufficient/{path.stem}.json", {}) or {}
        if isinstance(record.get("failed_claims"), int):
            failing_quotes += int(record["failed_claims"])
        else:
            failing_quotes += sum(1 for issue in record.get("issues") or []
                                  if CLAIM_ISSUE_RE.match(str(issue.get("path") or "")))
    failed_claims = sum(int((analysis.get("provenance") or {}).get("failed_claims") or 0)
                        for analysis in analyses) + failing_quotes
    if use_collect and "failed_claims" in collect_stage:
        failed_claims = int(collect_stage.get("failed_claims") or 0)
    elif stale_batch:
        failed_claims = 0

    for video in videos:
        bvid = str(video.get("bvid") or "")
        enrich = run.read_json(f"enrich/{bvid}.json", {}) or {}
        stat = enrich.get("stat") or {}
        nine = {
            "play": video.get("play") or stat.get("view"),
            "like": video.get("like") or stat.get("like"),
            "coin": stat.get("coin"),
            "favorite": video.get("favorite") or stat.get("favorite"),
            "share": stat.get("share"),
            "reply": video.get("reply") or stat.get("reply"),
            "danmaku": video.get("danmaku") or stat.get("danmaku"),
            "duration_s": video.get("duration_s"),
            "pubdate": video.get("pubdate_iso"),
        }
        complete = all(value not in (None, "") for value in nine.values())
        try:
            complete = complete and int(nine["duration_s"] or 0) > 0
        except (TypeError, ValueError):
            complete = False
        a1 += 1 if complete else 0
        comments = enrich.get("comments") or []
        danmaku_total = int((enrich.get("danmaku") or {}).get("total") or 0)
        source_status = enrich.get("sources") or {}
        missing_status = "未采集" if (not enrich or enrich.get("status") == "failed") else "unknown"
        signal_ok = bool(enrich) and (len(comments) >= 20 or danmaku_total >= 50)
        a2 += 1 if signal_ok else 0
        analysis = analysis_by_bvid.get(bvid)
        schema_valid = None
        if analysis is not None:
            schema_valid = not schema_lib.validate(analysis, schema)
            a3_valid += 1 if schema_valid else 0
        transcript = run.read_json(f"transcripts/{bvid}.json", {}) or {}
        # 条数、字数、覆盖率统一取自同一次“按有效文段”的复算
        metrics = effective_metrics(transcript)
        t_state = transcript_state(transcript, min_chars=min_chars, min_coverage=min_coverage)
        t_reason = transcript_reason(transcript, min_chars=min_chars,
                                     min_coverage=min_coverage)
        a8 += 1 if t_state == "ok" else 0
        transcript_chars += metrics["chars"]
        if t_state != "ok":
            transcript_reasons[t_reason] += 1
        pagination = enrich.get("comment_pagination") or {}
        audit_rows.append({
            "bvid": bvid,
            "rank": video.get("rank", ""),
            "play": nine["play"], "like": nine["like"], "coin": nine["coin"],
            "favorite": nine["favorite"], "share": nine["share"], "reply": nine["reply"],
            "danmaku": nine["danmaku"], "duration_s": nine["duration_s"], "pubdate": nine["pubdate"],
            "nine_complete": complete,
            "comments": len(comments),
            "comments_status": source_status.get("comments") or missing_status,
            "comment_sub_status": pagination.get("status", "未记录"),
            "comment_sub_reason": pagination.get("reason", ""),
            "comment_sub_pages": pagination.get("pages", ""),
            "comment_sub_failed": pagination.get("failed_requests", ""),
            "danmaku_total": danmaku_total,
            "danmaku_status": source_status.get("danmaku") or missing_status,
            "transcript_source": transcript.get("source", "未采集"),
            "transcript_state": t_state,
            "transcript_reason": t_reason,
            "transcript_chars": metrics["chars"],
            "transcript_coverage": metrics["coverage"],
            "review_flags": ";".join((analysis or {}).get("review_flags") or []) if analysis else "",
            "analysis": analysis is not None,
            "schema_valid": schema_valid,
            "a2_signal": signal_ok,
        })

    for video in videos:
        bvid = str(video.get("bvid") or "")
        partition_counts[redact_text(str(video.get("partition") or "未分区"))[0]] += 1
        enrich = run.read_json(f"enrich/{bvid}.json", {}) or {}
        comment_texts.extend(str(comment.get("message") or "") for comment in enrich.get("comments") or [])
        danmaku_sum += int((enrich.get("danmaku") or {}).get("total") or 0)
        for peak in (enrich.get("danmaku") or {}).get("peaks") or []:
            start = int(float(peak.get("start_s") or 0) // 30) * 30
            count = int(peak.get("count") or 0)
            danmaku_buckets[start] += count
            danmaku_peak_covered += count

    return {
        "run_id": run.path.name,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "query": payload.get("query") or {},
        "coverage": coverage,
        "discover_stage": (manifest.get("stages") or {}).get("discover") or {},
        "counts": {
            "videos": len(videos),
            "attempted": attempted,
            "accepted": accepted,
            "rejected": rejected_count,
            "insufficient": insufficient_count,
            "pending": pending,
            "unattempted": unattempted,
            "failed_claims": failed_claims,
            "a1": a1,
            "a2": a2,
            "a3_valid": a3_valid,
            "a3_total": accepted,
            "a4": a4,
            "a8": a8,
            "transcript_chars": transcript_chars,
            "transcript_reasons": dict(transcript_reasons),
            "title_claims_videos": title_n,
            "claims": claims_total,
        },
        "means": means,
        "claim_types": dict(claim_types),
        "sources": dict(sources),
        "title_formulas": title_formulas.most_common(5),
        "hypotheses": hypotheses,
        "emotions": emotions.most_common(8),
        "partitions": partition_counts.most_common(8),
        "comment_topics": top_tokens(comment_texts, limit=8),
        "danmaku_buckets": sorted(danmaku_buckets.items()),
        "danmaku_total": danmaku_sum,
        "danmaku_peak_covered": danmaku_peak_covered,
        "rows": rows,
        "audit": audit_rows,
        "appendix": appendix,
        "a7": {"issues": lint_analysis_narratives(analyses)},
        "a6": _a6_metrics(run.read_json("manifest.json", {}) or {}),
    }


def _coverage_label(coverage: dict, total: int) -> str:
    if coverage.get("mode") == "ranking":
        return f"平台排行榜快照中筛选入选的 {total} 条"
    prefix = "本次查询全量候选中的前" if coverage.get("value") == "complete" else "已取候选中的前"
    return f"{prefix} {total}"


def render_markdown(stats: dict) -> str:
    counts = stats["counts"]
    coverage = stats["coverage"]
    query = stats["query"]
    lines: list[str] = []
    lines.append("# bili-radar 分析报告")
    lines.append("")
    lines.append(f"> 生成时间：{stats['generated_at']} · 运行：`{stats['run_id']}` · 模式：匿名只读")
    lines.append("")

    lines.append("## 1. 速读")
    lines.append("")
    if query.get("source") == "ranking":
        partition = query.get("partition_name") or f"rid={query.get('rid')}"
        lines.append(f"- 榜单：**{('全站' if query.get('rid') == 0 else '分区')}排行榜快照**"
                     f"（{partition}）；快照：{query.get('snapshot_at')}；排序：平台原始名次。")
        lines.append(f"- 数量：返回 {coverage.get('returned')} 条 → 合格候选 "
                     f"{coverage.get('candidate_count')} 条 → 入选 {coverage.get('selected_count')} 条。")
        stage = stats.get("discover_stage") or {}
        if stage.get("business_requests") is not None:
            lines.append(f"- 请求：榜单业务 {stage.get('business_requests')} 次；"
                         f"实际总请求 {stage.get('requests')} 次（含初始化/重试）。")
        if query.get("rid") != 0:
            lines.append("- 注意：分区排行榜时效性待验证，当前结果仅作快照参考。")
    else:
        lines.append(f"- 关键词：**{query.get('keyword')}**；窗口：{query.get('window_begin_iso')} → {query.get('window_end_iso')}。")
    lines.append(f"- 榜单标签：**{_coverage_label(coverage, counts['videos'])}**"
                 f"（coverage=`{coverage.get('value')}`，stop_reason=`{coverage.get('stop_reason')}`）。")
    lines.append(f"- 样本：视频 {counts['videos']} 条；任务书 {counts['attempted']} 份；通过 {counts['accepted']} 份；"
                 f"待处理 {counts['pending']}；整份拒绝 {counts['rejected']}；素材不足 {counts['insufficient']}；"
                 f"单条引文失败 {counts['failed_claims']}。")
    if counts["videos"] == 0:
        a2_text = "无样本，无法判定"
    else:
        a2_needed = (counts["videos"] * 4 + 4) // 5
        a2_status = "达标" if counts["a2"] >= a2_needed else "未达标"
        a2_text = f"{counts['a2']}/{counts['videos']}（{a2_status}，目标 80% = {a2_needed}/{counts['videos']}）"
    a4_text = ("无样本，无法判定" if counts["videos"] == 0
               else f"{counts['a4']}/{counts['videos']}")
    lines.append(f"- A1 元数据完整：**{counts['a1']}/{counts['videos']}**；"
                 f"A2 增强信号：**{a2_text}**；"
                 f"A3 结构校验：**{counts['a3_valid']}/{counts['a3_total']}**；"
                 f"A4 非标题证据：**{a4_text}**。")
    if counts["videos"] == 0:
        a8_text = "无样本，无法判定"
    else:
        a8_needed = (counts["videos"] * 7 + 9) // 10
        a8_status = "达标" if counts["a8"] >= a8_needed else "未达标"
        a8_text = f"{counts['a8']}/{counts['videos']}（{a8_status}，目标 ≥{a8_needed}/{counts['videos']}）"
    lines.append(f"- A8 文稿覆盖：**{a8_text}**；有文稿字符合计 **{counts.get('transcript_chars', 0)}**。")
    lines.append(f"- 标题统计：**{counts['title_claims_videos']}** 份（标题类结论不满足 A4）。")
    means_text = "、".join(
        f"{key} {item['mean'] if item['mean'] is not None else '—'}（n={item['n']}）"
        for key, item in stats["means"].items()
    )
    lines.append(f"- 评分均值：{means_text}。")
    lines.append("")

    lines.append("## 2. 榜单")
    lines.append("")
    lines.append("| # | 播放 | 点赞率 | 结论 | 标题/非标题 | 证据等级 | 文稿 | 标题 |")
    lines.append("| ---: | ---: | ---: | ---: | --- | --- | --- | --- |")
    for row in stats["rows"]:
        minutes, seconds = divmod(row["duration_s"], 60)
        transcript_text = (f"{row['transcript_chars']} 字 / {row['transcript_coverage']:.0%}"
                           if row.get("transcript_chars") else "—")
        lines.append(
            f"| {row['rank']} | {_num(row['play'])} | {row['like_rate']:.2%} | {row['claims']} | "
            f"{row['title_claims']}/{row['non_title_claims']} | {row['evidence_level']} | "
            f"{transcript_text} | {_md_cell(row['title'])} |"
        )
    lines.append("")

    lines.append("## 3. 跨视频观察")
    lines.append("")
    if stats["claim_types"]:
        lines.append("- 结论类型分布：" + "、".join(f"{k} {v}" for k, v in stats["claim_types"].items()) + "。")
    else:
        lines.append("- 结论类型分布：无。")
    if stats["sources"]:
        lines.append("- 证据来源分布：" + "、".join(f"{k} {v}" for k, v in stats["sources"].items()) + "。")
    if stats["title_formulas"]:
        lines.append("- 标题公式（Top 5，仅采用有 verified 标题证据的样本）：")
        for formula, count in stats["title_formulas"]:
            lines.append(f"  - {formula}（{count}）")
    if stats["partitions"]:
        lines.append("- 题材/分区频次（分母：入选 "
                 f"{counts['videos']} 条）：" + "、".join(
                     f"{name} {count}" for name, count in stats["partitions"]) + "。")
    if stats["comment_topics"]:
        lines.append("- 热评主题（2–4 字高频词，仅描述本次样本）："
                     + "、".join(f"{item['token']} {item['count']}" for item in stats["comment_topics"]) + "。")
    if stats["danmaku_buckets"]:
        total = stats.get("danmaku_total", 0)
        covered = stats.get("danmaku_peak_covered", 0)
        lines.append(f"- 弹幕时间分布（30 秒桶，覆盖 {covered}/{total} 条峰值样本）："
                     + "、".join(f"{start}–{start + 30}s {count}" for start, count in stats["danmaku_buckets"]) + "。")
    if stats["hypotheses"]:
        lines.append("- 传播假设（单列，不计入统计）：")
        for item in stats["hypotheses"][:10]:
            lines.append(f"  - {item['bvid']}：{item['title_formula'] or '—'}；"
                         f"情绪 {', '.join(item['emotion']) or '—'}；受众 {item['audience'] or '—'}；"
                         f"分享理由 {item['share_reason'] or '—'}")
    lines.append("- 说明：本节只描述本次样本中观察到的频次，不做因果断言。")
    lines.append("")

    lines.append("## 4. 逐条卡片")
    lines.append("")
    for row in stats["rows"]:
        lines.append(f"### {row['rank']}. {row['title']}")
        lines.append("")
        lines.append(f"- {row['bvid']} · {row['pubdate']} · {row['duration_s']} 秒 · "
                     f"{_num(row['play'])} 播放 · {_num(row['like'])} 点赞 · 证据等级 `{row['evidence_level']}`")
        scores_text = "、".join(
            f"{key}={row[key] if row[key] is not None else '—'}" for key in SCORE_KEYS)
        lines.append(f"- 评分：{scores_text}")
        if "title_topic_mismatch" in (row.get("review_flags") or []):
            lines.append("- ⚠ 标题与口播主题不一致：该条只保留标题结论与可回查短句，口播内容不计入题材归纳。")
        if "manual_review" in (row.get("review_flags") or []):
            lines.append("- ⚠ 标记为需要人工复核。")
        lines.append("")

    lines.append("## 5. 证据附录")
    lines.append("")
    lines.append("| BV | E-ID | 结论类型 | 证据来源 | 时间锚点 | 引文 | 匹配 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for item in stats["appendix"]:
        lines.append(f"| {_md_cell(item['bvid'])} | {_md_cell(item['evidence_id'])} | "
                     f"{_md_cell(item['claim_type'])} | {_md_cell(item['evidence_source'])} | "
                     f"{_md_cell(item['time'] or '—')} | {_md_cell(item['quote'])} | "
                     f"{_md_cell(item['match'])} |")
    lines.append("")

    lines.append("## 6. 数据质量")
    lines.append("")
    lines.append(f"- coverage：`{coverage.get('value')}` / `{coverage.get('stop_reason')}`；"
                 f"平台截断：{'是' if coverage.get('platform_truncated') else '否'}；"
                 f"排序异常：{'是' if coverage.get('ordering_anomaly') else '否'}。")
    lines.append(f"- 任务书 {counts['attempted']} 份；通过 {counts['accepted']}；待处理 {counts['pending']}；"
                 f"整份拒绝 {counts['rejected']}；素材不足 {counts['insufficient']}；"
                 f"单条引文失败 {counts['failed_claims']}。")
    if counts["videos"] == 0:
        lines.append("- A1/A2/A4/A8：无样本，无法判定；A3 无结构化结论可校验。")
    else:
        lines.append(f"- A1 {counts['a1']}/{counts['videos']}；A2 {counts['a2']}/{counts['videos']}；"
                     f"A3 {counts['a3_valid']}/{counts['a3_total']}；A4 {counts['a4']}/{counts['videos']}；"
                     f"A8 {counts.get('a8', 0)}/{counts['videos']}。")
    reasons = counts.get("transcript_reasons") or {}
    if reasons:
        lines.append("- 文稿未达标原因：" + "、".join(f"{reason} {count}" for reason, count in reasons.items()) + "。")
    a6 = stats.get("a6") or {}
    if a6.get("status") == "undetermined":
        lines.append(f"- A6 运行：无法判定（{a6.get('reason')}）。")
    else:
        lines.append(f"- A6 运行：扣除 Agent 等待 {_human_seconds(a6.get('wall_clock_excluding_agent_wait_s', 0))}"
                     f"（目标 ≤300 秒，{'通过' if a6.get('pass') else '未通过'}）；"
                     f"CLI 模型调用 {a6.get('cli_model_api_calls', 0)} 次；外部成本 {a6.get('external_api_cost_cny', 0)} 元；"
                     f"总墙钟 {_human_seconds(a6.get('wall_clock_s', 0))}，其中 Agent 等待 "
                     f"{_human_seconds(a6.get('agent_wait_s', 0))}。")
        entries = a6.get("entries") or []
        if entries:
            lines.append("- A6 执行记录：" + "；".join(
                f"{entry.get('stage')} {float(entry.get('duration_s') or 0):.1f}s" for entry in entries[:12]))
    lines.append(f"- 空值评分不计入均值：每条均值的 n 已单独标注。")
    lines.append("")

    lines.append("## 7. 方法与局限")
    lines.append("")
    lines.append("- 只汇总通过结构校验与证据校验的结论；被拒结论不进入统计。")
    flagged = [row["bvid"] for row in stats["rows"]
               if "title_topic_mismatch" in (row.get("review_flags") or [])]
    if flagged:
        lines.append(f"- 标题与口播主题不一致、未纳入题材归纳的样本：{'、'.join(flagged)}。")
    if counts.get("transcript_chars"):
        lines.append("- 文稿来自本地 ASR（faster-whisper），可能有错字；引文一律以本地稿件为准，"
                     "进入统计的引文均已按分 P 与时间锚点回查。")
        lines.append("- 只向模型发送 ≤8 条短片段，完整文稿留在本地；模型不得声称看过完整文稿。")
    else:
        lines.append("- 本阶段未采集字幕：`hook`/`structure` 恒为空，相关评分为 null。")
    lines.append("- 标题统计与非标题证据分开计数：标题类结论不能满足 A4。")
    lines.append("- 榜单是本次运行冻结的快照；平台结果集可能被截断。")
    lines.append("- 传播动因（`virality`）是假设，不计入已验证统计。")
    lines.append("")
    lines.append("## 8. 文本检查")
    lines.append("")
    a7_issues = (stats.get("a7") or {}).get("issues") or []
    if a7_issues:
        lines.append(f"- A7：命中 {len(a7_issues)} 条分析叙述，需复核。")
    else:
        lines.append("- A7：通过（未命中分析叙述禁用表述）。")
    lines.append("")
    return "\n".join(lines)


def write_outputs(run: Run, *, formats: set[str] | None = None) -> dict:
    formats = formats or {"md", "csv", "jsonl"}
    stats = build_stats(run)
    outputs = {}
    if "md" in formats:
        run.write_text("report.md", render_markdown(stats))
        record_artifacts(run, ["report.md"])
        outputs["md"] = str(run.path / "report.md")
    if "jsonl" in formats:
        lines = []
        loaded = _load(run)
        by_bvid = loaded["by_bvid"]
        ordered = sorted(loaded["analyses"],
                         key=lambda analysis: int(by_bvid.get(str(analysis["bvid"]), {}).get("rank") or 999))
        for analysis in ordered:
            items = {item["id"]: item for item in (run.read_json(f"evidence/{analysis['bvid']}.json", {}) or {}).get("items") or []}
            display = _sanitize_export(analysis, items)
            lines.append(json.dumps(display, ensure_ascii=False))
        run.write_text("analysis.jsonl", "\n".join(lines) + ("\n" if lines else ""))
        outputs["jsonl"] = str(run.path / "analysis.jsonl")
    if "csv" in formats:
        path = run.path / "summary.csv"
        columns = ["rank", "bvid", "title", "pubdate", "duration_s", "play", "like",
                   "like_rate", "evidence_level", "claims", "title_claims", "non_title_claims",
                   "transcript_source", "transcript_state", "transcript_reason",
                   "transcript_chars", "transcript_coverage", "review_flags", *SCORE_KEYS]
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            for row in stats["rows"]:
                writer.writerow({**row, "review_flags": ";".join(row.get("review_flags") or [])})
        outputs["csv"] = str(path)

        acceptance = run.path / "acceptance.csv"
        audit_columns = ["bvid", "rank", "play", "like", "coin", "favorite", "share", "reply",
                         "danmaku", "duration_s", "pubdate", "nine_complete",
                         "comments", "comments_status", "comment_sub_status",
                         "comment_sub_reason", "comment_sub_pages", "comment_sub_failed",
                         "danmaku_total", "danmaku_status",
                         "transcript_source", "transcript_state", "transcript_reason",
                         "transcript_chars", "transcript_coverage", "review_flags",
                         "analysis", "schema_valid", "a2_signal"]
        with acceptance.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=audit_columns, extrasaction="ignore")
            writer.writeheader()
            for row in stats["audit"]:
                writer.writerow(row)
        record_artifacts(run, ["acceptance.csv"])
        outputs["acceptance"] = str(acceptance)
    return {"stats": stats, "outputs": outputs}
