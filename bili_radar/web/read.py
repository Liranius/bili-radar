"""只读运行视图：所有 GUI 读取都经过这里，避免写运行目录。"""

from __future__ import annotations

import csv
import json
import threading
from pathlib import Path

import re

from .. import schema as schema_lib
from ..analyze import load_schema
from ..asr import effective_metrics, transcript_state
from ..limits import read_limit_snapshot
from ..report_analysis import build_stats, load_run_readonly
from ..batch import batch_state
from ..run import Run
from .safe import ensure_safe_run

_READ_LOCK = threading.RLock()
_SCHEMA = load_schema()
BVID_RE = re.compile(r"^[A-Za-z0-9]{1,32}$")


def _counts(stats: dict) -> dict:
    counts = stats.get("counts") or {}
    return {
        "videos": counts.get("videos", 0),
        "attempted": counts.get("attempted", 0),
        "accepted": counts.get("accepted", 0),
        "rejected": counts.get("rejected", 0),
        "insufficient": counts.get("insufficient", 0),
        "pending": counts.get("pending", 0),
        "unattempted": counts.get("unattempted", 0),
        "a1": counts.get("a1", 0),
        "a2": counts.get("a2", 0),
        "a3_valid": counts.get("a3_valid", 0),
        "a3_total": counts.get("a3_total", 0),
        "a4": counts.get("a4", 0),
        "a8": counts.get("a8", 0),
    }


def _current_effective_bvids(path: Path) -> set[str] | None:
    """按 report_analysis._load 的口径计算当前有效分析 BV 集合。"""

    run = Run(path)
    payload = run.read_json("videos.json", {}) or {}
    videos = {str(v.get("bvid")) for v in payload.get("videos") or [] if v.get("bvid")}
    analyses = set()
    for item in sorted((path / "analysis").glob("*.json")):
        try:
            data = json.loads(item.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        bvid = str((data or {}).get("bvid") or "")
        if BVID_RE.match(bvid) and bvid in videos:
            analyses.add(bvid)
    jobs_dir = path / "analysis" / "jobs"
    if not jobs_dir.exists():
        return analyses
    jobs = {item.name[:-len(".final.md")] for item in jobs_dir.glob("*.final.md")}
    if not jobs:
        return set()
    manifest = run.read_json("manifest.json", {}) or {}
    _, stale = batch_state(run, manifest, has_jobs=True)
    if stale:
        return set()
    collect = (manifest.get("stages") or {}).get("analyze_collect") or {}
    accepted = collect.get("accepted_bvids")
    effective = (set(str(v) for v in accepted) if isinstance(accepted, list) else set(jobs))
    return effective & jobs & analyses


def _artifact_bvids(path: Path, name: str) -> set[str] | None:
    """从旧版 Markdown 卡片或验收 CSV 回查产物内的接受 BV 集合。"""

    artifact = path / name
    if not artifact.is_file():
        return None
    if name == "report.md":
        try:
            text = artifact.read_text(encoding="utf-8")
        except OSError:
            return None
        marker = "## 4. 逐条卡片"
        if marker not in text:
            return None
        section = text.split(marker, 1)[1]
        found = set(re.findall(r"^- (BV[A-Za-z0-9]+) ·", section, re.M))
        return found
    if name == "acceptance.csv":
        try:
            with artifact.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
        except (OSError, csv.Error):
            return None
        if not rows or "analysis" not in rows[0]:
            return None
        return {str(row.get("bvid") or "") for row in rows
                if str(row.get("analysis") or "").strip().lower() in ("true", "1", "yes")
                and BVID_RE.match(str(row.get("bvid") or ""))}
    return None


def artifact_status(path: Path, name: str = "report.md") -> tuple[bool, str]:
    """报告/验收表独立校验；有绑定记录时严格按批次内容，旧记录才回退 mtime。"""

    ensure_safe_run(path)
    from ..artifacts import validate_artifact

    bound, reason = validate_artifact(path, name)
    if bound is not None:
        return bound, reason
    jobs_dir = path / "analysis" / "jobs"
    if not jobs_dir.exists():
        return True, "legacy"
    jobs = list(jobs_dir.glob("*.final.md"))
    if not jobs:
        return False, "empty_batch"
    manifest = Run(path).read_json("manifest.json", {}) or {}
    _, stale_batch = batch_state(Run(path), manifest, has_jobs=True)
    if stale_batch:
        return False, "batch_id_mismatch"
    collect = (manifest.get("stages") or {}).get("analyze_collect") or {}
    if not collect:
        return False, "not_collected"
    accepted = collect.get("accepted_bvids")
    current_bvids = {item.name[:-len(".final.md")] for item in jobs}
    if isinstance(accepted, list):
        if not accepted:
            return False, "empty_batch"
        if any(str(bvid) not in current_bvids for bvid in accepted):
            return False, "accepted_job_missing"
    expected_jobs = (manifest.get("stages") or {}).get("analyze_jobs", {}).get("count")
    if not isinstance(expected_jobs, int):
        expected_jobs = (Run(path).last_execution("analyze_jobs") or {}).get("count")
    if isinstance(expected_jobs, int) and expected_jobs != len(jobs):
        return False, "jobs_count_mismatch"
    if not isinstance(accepted, list):
        observed = _artifact_bvids(path, name)
        current = _current_effective_bvids(path)
        if observed is None or current is None:
            return False, "cannot_verify_batch"
        if observed != current:
            return False, f"{name}_bvid_mismatch"
    updated = float(collect.get("updated_ts") or 0)
    artifact = path / name
    if not artifact.is_file():
        return False, "missing_artifact"
    # 旧格式没有内容绑定；任务书集合/数量已核对，恢复同集合不应因复制 mtime 被误判。
    if updated and artifact.stat().st_mtime + 0.001 < updated:
        return False, f"{name}_older_than_batch"
    return True, "current"


def report_status(path: Path) -> tuple[bool, str]:
    return artifact_status(path, "report.md")


def acceptance_status(path: Path) -> tuple[bool, str]:
    return artifact_status(path, "acceptance.csv")



def run_summary(run_id: str, path: Path) -> dict:
    ensure_safe_run(path)
    run = Run(path)
    with _READ_LOCK:
        stats = build_stats(run, persist_redactions=False)
    # build_stats 已经读出 videos.json；这里再用只读加载拿批次与快照元数据。
    with _READ_LOCK:
        loaded = load_run_readonly(run)
    payload = loaded["payload"]
    coverage = payload.get("coverage") or {}
    query = payload.get("query") or {}
    mode = "ranking" if query.get("source") == "ranking" else "keyword"
    counts = _counts(stats)
    jobs = loaded["jobs"]
    analyses = loaded["analyses"]
    accepted = {str(a.get("bvid")) for a in analyses}
    current = {p.name[:-len(".final.md")] for p in jobs}
    workflow = "draft"
    if loaded["jobs"]:
        if not analyses:
            workflow = "awaiting_agent" if len(accepted) < len(current) else "collected"
        elif len(accepted) < len(current):
            workflow = "partial"
        else:
            workflow = "complete"
    elif counts["accepted"]:
        workflow = "complete"
    report_valid, report_reason = report_status(path)
    acceptance_valid, acceptance_reason = acceptance_status(path)
    raw_rid = query.get("rid")
    rid = int(raw_rid) if (mode == "ranking" and raw_rid not in (None, "")) else None
    a8l_applicable = mode == "ranking" and rid == 0
    return {
        "run_id": run_id,
        "mode": mode,
        "query": query,
        "coverage": coverage,
        "created_at": payload.get("created_at") or "",
        "snapshot_at": coverage.get("snapshot_at") or query.get("snapshot_at") or "",
        "workflow": workflow,
        "counts": counts,
        "metrics": {
            "a1": counts["a1"], "a2": counts["a2"], "a3": counts["a3_valid"],
            "a3_total": counts["a3_total"],
            "a4": counts["a4"], "a8": counts["a8"], "videos": counts["videos"],
            "a8l": {
                "applicable": a8l_applicable,
                "status": "not_integrated" if a8l_applicable else "not_applicable",
                "message": ("W2 接入人工复核后计算" if a8l_applicable
                            else "仅全站排行榜 rid=0 适用"),
            },
        },
        "has_report": (path / "report.md").exists(),
        "report_valid": report_valid,
        "report_reason": report_reason,
        "acceptance_valid": acceptance_valid,
        "acceptance_reason": acceptance_reason,
        "stages": (Run(path).read_json("manifest.json", {}) or {}).get("stages") or {},
    }


def video_rows(run_id: str, path: Path) -> list[dict]:
    ensure_safe_run(path)
    run = Run(path)
    with _READ_LOCK:
        loaded = load_run_readonly(run)
    by_analysis = {str(a.get("bvid")): a for a in loaded["analyses"]}
    rows = []
    for video in loaded["videos"]:
        bvid = str(video.get("bvid") or "")
        if not BVID_RE.match(bvid):
            continue
        analysis = by_analysis.get(bvid)
        transcript = run.read_json(f"transcripts/{bvid}.json", {}) or {}
        metrics = effective_metrics(transcript)
        state = transcript_state(transcript)
        schema_valid = None
        analysis_state = "not_analyzed"
        if analysis is not None:
            schema_valid = not schema_lib.validate(analysis, _SCHEMA)
            analysis_state = "valid" if schema_valid else "invalid"
        title_claims = sum(1 for c in (analysis or {}).get("highlights") or []
                           if c.get("claim_type") == "title_claim")
        non_title = sum(1 for c in (analysis or {}).get("highlights") or []
                        if c.get("claim_type") != "title_claim")
        rows.append({
            "bvid": bvid,
            "rank": video.get("rank"),
            "title": video.get("title") or "",
            "author": video.get("author") or "",
            "duration_s": video.get("duration_s") or 0,
            "play": video.get("play") or 0,
            "like": video.get("like") or 0,
            "partition": video.get("partition") or "",
            "cover_url": f"/api/runs/{run_id}/covers/{bvid}" if (path / "covers" / f"{bvid}.jpg").exists() else "",
            "transcript_state": state,
            "transcript_chars": metrics["chars"],
            "transcript_coverage": metrics["coverage"],
            "analysis": analysis is not None,
            "analysis_state": analysis_state,
            "schema_valid": schema_valid,
            "evidence_level": (analysis or {}).get("evidence_level", ""),
            "title_claims": title_claims,
            "non_title_claims": non_title,
            "review_status": "not_integrated",
            "degraded": [] if analysis else ["analysis"],
        })
    return rows


def video_detail(run_id: str, path: Path, bvid: str) -> dict | None:
    if not BVID_RE.match(str(bvid or "")):
        return None
    ensure_safe_run(path)
    run = Run(path)
    with _READ_LOCK:
        loaded = load_run_readonly(run)
    video = loaded["by_bvid"].get(bvid)
    if video is None:
        return None
    analysis = next((a for a in loaded["analyses"] if str(a.get("bvid")) == bvid), None)
    transcript = run.read_json(f"transcripts/{bvid}.json", {}) or {}
    evidence = loaded["evidence"].get(bvid) or {}
    metrics = effective_metrics(transcript)
    degraded = []
    if analysis is None:
        degraded.append("analysis")
    if not transcript:
        degraded.append("transcript")
    if not (path / "audio" / f"{bvid}-p1.m4a").exists():
        degraded.append("audio")
    if not (path / "covers" / f"{bvid}.jpg").exists():
        degraded.append("cover")
    return {
        "video": {
            "bvid": bvid, "rank": video.get("rank"), "title": video.get("title") or "",
            "author": video.get("author") or "", "duration_s": video.get("duration_s") or 0,
            "play": video.get("play") or 0, "like": video.get("like") or 0,
            "pubdate": video.get("pubdate_iso") or "", "url": video.get("url") or "",
            "partition": video.get("partition") or "",
            "cover_url": f"/api/runs/{run_id}/covers/{bvid}" if (path / "covers" / f"{bvid}.jpg").exists() else "",
        },
        "transcript": {
            "state": transcript_state(transcript),
            "chars": metrics["chars"],
            "coverage": metrics["coverage"],
            "pages": transcript.get("pages") or [],
            "segments": transcript.get("segments") or [],
        },
        "analysis": analysis,
        "analysis_state": ("valid" if analysis and not schema_lib.validate(analysis, _SCHEMA)
                           else "invalid" if analysis else "not_analyzed"),
        "schema_valid": (not schema_lib.validate(analysis, _SCHEMA)) if analysis else None,
        "evidence": evidence.get("items") or [],
        "review": {"language": None, "quality": None, "status": "not_integrated"},
        "degraded": degraded,
    }


def budget_summary(state_dir: Path, daily_limit: int = 300) -> dict:
    return read_limit_snapshot(state_dir / "limits.json", daily_limit=daily_limit)
