"""W4 Agent 交接、批次与选题状态。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from ..run import Run
from ..reviews import _RunFileLock


def agent_lock(run: Run) -> _RunFileLock:
    return _RunFileLock(run.path / "analysis" / ".write.lock")


def job_items(run: Run) -> list[dict]:
    jobs_dir = run.path / "analysis" / "jobs"
    items = []
    index = run.read_json("analysis/jobs/index.json", {}) or {}
    results = {str(item.get("bvid") or ""): item
               for item in index.get("results") or []}
    for path in sorted(jobs_dir.glob("*.final.md")):
        bvid = path.name[:-len(".final.md")]
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            text = ""
        lines = [line for line in text.splitlines() if line.startswith("- [E")]
        fallback_chars = sum(len(line.split(" | ", 1)[-1]) for line in lines)
        item = results.get(bvid) or {}
        evidence = run.read_json(f"evidence/{bvid}.json", {}) or {}
        evidence_chars = int((evidence.get("stats") or {}).get("chars") or 0)
        items.append({"bvid": bvid,
                      "evidence": int(item.get("evidence", len(lines))),
                      "chars": int(item.get("chars", evidence_chars or fallback_chars))})
    return items


def output_items(run: Run, job_bvids: set[str]) -> list[dict]:
    out_dir = run.path / "analysis" / "out"
    items = []
    if not out_dir.exists():
        return items
    for path in sorted(out_dir.glob("*.json")):
        if path.stem not in job_bvids:
            continue
        items.append({"bvid": path.stem,
                      "chars": path.stat().st_size if path.is_file() else 0})
    return items


def rejected_items(run: Run, job_bvids: set[str] | None = None) -> list[dict]:
    rows = []
    for path in sorted((run.path / "rejected").glob("*.json")):
        if job_bvids is not None and path.stem not in job_bvids:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        rows.append({"bvid": path.stem, "data": data})
    return rows


def curation_path(gui_dir: Path, run_id: str) -> Path:
    return gui_dir / run_id / "curation.json"


def curation_lock(gui_dir: Path, run_id: str) -> _RunFileLock:
    return _RunFileLock(gui_dir / run_id / "curation.lock")


def read_curation(gui_dir: Path, run_id: str) -> dict[str, dict]:
    path = curation_path(gui_dir, run_id)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


CURATION_STATUSES = {"shortlisted", "hold", "rejected"}


class CurationConflict(RuntimeError):
    pass


def write_curation(gui_dir: Path, run_id: str, bvid: str, payload: dict,
                   expected_revision: int | None = None) -> dict:
    status = str(payload.get("status") or "")
    if status not in CURATION_STATUSES:
        raise ValueError("非法选题状态")
    path = curation_path(gui_dir, run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = read_curation(gui_dir, run_id)
    previous = data.get(bvid) or {}
    if expected_revision is not None and int(previous.get("revision") or 0) != expected_revision:
        raise CurationConflict("选题已被其他操作修改，请刷新后重试")
    record = {"status": status,
              "revision": int(previous.get("revision") or 0) + 1,
              "note": str(payload["note"]) if "note" in payload else str(previous.get("note") or ""),
              "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    data[bvid] = record
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record


def _analysis_bvids(run: Run, job_bvids: set[str]) -> set[str]:
    accepted = set()
    for bvid in job_bvids:
        if (run.path / "analysis" / f"{bvid}.json").is_file():
            accepted.add(bvid)
    return accepted


def agent_status(run: Run, gui_dir: Path) -> dict[str, Any]:
    jobs = job_items(run)
    job_bvids = {item["bvid"] for item in jobs}
    outputs = output_items(run, job_bvids)
    rejected = rejected_items(run, job_bvids)
    foreign_rejected = [row for row in rejected_items(run) if row["bvid"] not in job_bvids]
    q13_path = run.path / "analysis" / "q13-skipped.json"
    try:
        q13 = json.loads(q13_path.read_text(encoding="utf-8")) if q13_path.is_file() else []
    except (OSError, ValueError):
        q13 = []
    last_jobs = run.last_execution("analyze_jobs") or {}
    last_collect = run.last_execution("analyze_collect") or {}
    manifest = run.read_json("manifest.json", {}) or {}
    stage_collect = (manifest.get("stages") or {}).get("analyze_collect") or {}
    jobs_batch = str(last_jobs.get("batch") or "")
    collect_batch = str(last_collect.get("batch") or "")
    from ..batch import batch_state
    _, stale = batch_state(run, manifest, has_jobs=(run.path / "analysis/jobs").exists())
    batch_valid = not stale
    summary = {"accepted": 0, "rejected": 0, "insufficient": 0, "failed_claims": 0}
    accepted_list = stage_collect.get("accepted_bvids")
    if batch_valid:
        for key in summary:
            value = stage_collect.get(key)
            if value is None:
                value = last_collect.get(key)
            summary[key] = int(value or 0)
        if not isinstance(accepted_list, list):
            accepted_list = last_collect.get("accepted_bvids")
    else:
        accepted_list = []
    if isinstance(accepted_list, list):
        analyses = {str(bvid) for bvid in accepted_list} & job_bvids
    else:
        analyses = _analysis_bvids(run, job_bvids)
    if not batch_valid:
        analyses = set()
        rejected = []
    else:
        ids = stage_collect.get("rejected_bvids")
        if isinstance(ids, list):
            rejected = [row for row in rejected if row["bvid"] in ids]
        elif not summary["rejected"]:
            rejected = []
        summary["rejected"] = len(rejected)
    current_outputs = len(outputs)
    if not jobs:
        state = "jobs_missing"
    elif not current_outputs:
        state = "awaiting_agent"
    elif current_outputs < len(jobs):
        state = "partial_return"
    elif not batch_valid:
        state = "collect_ready"
    elif summary["rejected"] or summary["insufficient"]:
        state = "partial_rejected"
    elif len(analyses) < current_outputs:
        state = "collect_ready"
    elif last_collect.get("success") is False:
        state = "failed"
    elif analyses:
        state = "collected"
    else:
        state = "collect_ready"
    return {
        "run_id": run.path.name,
        "state": state,
        "jobs": {"count": len(jobs), "items": jobs, "directory": str(run.path / "analysis" / "jobs")},
        "outputs": {"count": current_outputs, "items": outputs,
                    "missing": sorted(job_bvids - {item["bvid"] for item in outputs})},
        "rejected": {"count": len(rejected), "items": rejected},
        "foreign_rejected": {"count": len(foreign_rejected), "items": foreign_rejected},
        "q13_skipped": q13 if isinstance(q13, list) else [],
        "analysis_count": len(analyses),
        "summary": summary,
        "batch": jobs_batch,
        "collect_batch": collect_batch,
        "last_collect": last_collect,
        "curation": read_curation(gui_dir, run.path.name),
    }
