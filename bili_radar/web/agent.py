"""W4 Agent 交接与选题状态读取。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from ..run import Run


def job_items(run: Run) -> list[dict]:
    jobs_dir = run.path / "analysis" / "jobs"
    items = []
    for path in sorted(jobs_dir.glob("*.final.md")):
        items.append({"bvid": path.name[:-len(".final.md")],
                      "chars": path.stat().st_size if path.is_file() else 0})
    return items


def output_items(run: Run) -> list[dict]:
    out_dir = run.path / "analysis" / "out"
    items = []
    for path in sorted(out_dir.glob("*.json")) if out_dir.exists() else []:
        items.append({"bvid": path.stem,
                      "chars": path.stat().st_size if path.is_file() else 0})
    return items


def rejected_items(run: Run) -> list[dict]:
    rows = []
    for path in sorted((run.path / "rejected").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        rows.append({"bvid": path.stem, "data": data})
    return rows


def curation_path(gui_dir: Path, run_id: str) -> Path:
    return gui_dir / run_id / "curation.json"


def read_curation(gui_dir: Path, run_id: str) -> dict[str, dict]:
    path = curation_path(gui_dir, run_id)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_curation(gui_dir: Path, run_id: str, bvid: str, payload: dict) -> dict:
    path = curation_path(gui_dir, run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = read_curation(gui_dir, run_id)
    record = {"status": str(payload.get("status") or "shortlisted"),
              "note": str(payload.get("note") or ""),
              "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    data[bvid] = record
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record


def agent_status(run: Run, gui_dir: Path) -> dict[str, Any]:
    jobs = job_items(run)
    outputs = output_items(run)
    rejected = rejected_items(run)
    analysis = sorted((run.path / "analysis").glob("*.json"))
    q13_path = run.path / "analysis" / "q13-skipped.json"
    try:
        q13 = json.loads(q13_path.read_text(encoding="utf-8")) if q13_path.is_file() else []
    except (OSError, ValueError):
        q13 = []
    last_jobs = run.last_execution("analyze_jobs") or {}
    last_collect = run.last_execution("analyze_collect") or {}
    if not jobs:
        state = "jobs_missing"
    elif not outputs:
        state = "awaiting_agent"
    elif len(outputs) < len(jobs):
        state = "partial_return"
    elif last_collect.get("success") is False:
        state = "failed"
    elif rejected:
        state = "partial_rejected"
    elif analysis:
        state = "collected"
    else:
        state = "collect_ready"
    return {
        "run_id": run.path.name,
        "state": state,
        "jobs": {"count": len(jobs), "items": jobs, "directory": str(run.path / "analysis" / "jobs")},
        "outputs": {"count": len(outputs), "items": outputs,
                    "missing": sorted({item["bvid"] for item in jobs} - {item["bvid"] for item in outputs})},
        "rejected": {"count": len(rejected), "items": rejected},
        "q13_skipped": q13 if isinstance(q13, list) else [],
        "analysis_count": len(analysis),
        "batch": last_jobs.get("batch") or "",
        "last_collect": last_collect,
        "curation": read_curation(gui_dir, run.path.name),
    }
