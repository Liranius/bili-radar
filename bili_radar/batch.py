"""任务书批次与收集阶段的统一判定。"""

from __future__ import annotations

from datetime import datetime

from .run import Run


def parse_ts(value: str) -> datetime | None:
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%S%z")
    except (TypeError, ValueError):
        return None


def batch_state(run: Run, manifest: dict, *, has_jobs: bool) -> tuple[str, bool]:
    """返回 (最新任务书批次, 是否属于旧批次)。"""

    executions = manifest.get("executions") or []
    latest_exec = run.last_execution("analyze_jobs") or {}
    latest_batch = str(latest_exec.get("batch") or "")
    collect_stage = (manifest.get("stages") or {}).get("analyze_collect") or {}
    stage_batch = str(collect_stage.get("jobs_batch") or "")
    if stage_batch:
        return latest_batch, bool(has_jobs and latest_batch and stage_batch != latest_batch)
    collect_execs = [entry for entry in executions if entry.get("stage") == "analyze_collect"]
    if collect_execs:
        exec_batch = str(collect_execs[-1].get("batch") or "")
        if exec_batch and latest_batch:
            return latest_batch, exec_batch != latest_batch
        last_collect_index = len(executions) - 1 - executions[::-1].index(collect_execs[-1])
        for entry in reversed(executions[:last_collect_index]):
            if entry.get("stage") == "analyze_jobs" and entry.get("batch") and latest_batch:
                return latest_batch, str(entry["batch"]) != latest_batch
    stage_updated = parse_ts(collect_stage.get("updated_at", ""))
    if latest_batch:
        jobs_dir = run.path / "analysis" / "jobs"
        files = list(jobs_dir.glob("*.final.md")) if jobs_dir.exists() else []
        if files:
            newest = max(path.stat().st_mtime for path in files)
            updated_ts = float(collect_stage.get("updated_ts") or 0)
            if updated_ts:
                return latest_batch, newest > updated_ts + 0.001
            if stage_updated is not None:
                return latest_batch, newest > stage_updated.timestamp() + 1.0
    jobs_ended = parse_ts(latest_exec.get("ended_at", ""))
    if stage_updated is not None and jobs_ended is not None and latest_batch:
        return latest_batch, stage_updated < jobs_ended
    return latest_batch, False
