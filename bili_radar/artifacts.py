"""报告/验收表与有效分析批次的绑定记录。

GUI 只读校验；CLI 在生成 report.md / acceptance.csv 时写入本记录。
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from .batch import batch_state
from .run import Run

VALIDITY_PATH = "analysis/artifact-validity.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def current_batch(run: Run) -> dict:
    manifest = run.read_json("manifest.json", {}) or {}
    collect = (manifest.get("stages") or {}).get("analyze_collect") or {}
    jobs_dir = run.path / "analysis" / "jobs"
    has_jobs = jobs_dir.exists()
    latest_batch, stale = batch_state(run, manifest, has_jobs=has_jobs)
    latest_exec = run.last_execution("analyze_jobs") or {}
    batch_id = str(latest_batch or latest_exec.get("batch")
                   or collect.get("jobs_batch") or "")
    jobs = sorted(jobs_dir.glob("*.final.md")) if has_jobs else []
    current_jobs = {item.name[:-len(".final.md")] for item in jobs}
    job_hashes = {item.name: _sha256(item) for item in jobs}
    jobs_fingerprint = hashlib.sha256(
        json.dumps(job_hashes, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    accepted = collect.get("accepted_bvids")
    raw_accepted = sorted({str(v) for v in accepted}) if isinstance(accepted, list) else []
    # 与 report_analysis._load 的有效分析口径一致：批次未换且任务书覆盖。
    if not has_jobs:
        accepted_bvids = raw_accepted
    elif isinstance(accepted, list):
        accepted_bvids = [bvid for bvid in raw_accepted if bvid in current_jobs]
    else:
        accepted_bvids = sorted(current_jobs)
    empty_batch = has_jobs and not jobs
    if stale or empty_batch:
        batch_id = str(latest_batch or latest_exec.get("batch") or "")
        accepted_bvids = []
    hashes = {}
    for bvid in accepted_bvids:
        path = run.path / "analysis" / f"{bvid}.json"
        if path.is_file():
            hashes[bvid] = _sha256(path)
    fingerprint = hashlib.sha256(
        json.dumps(hashes, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return {"batch_id": batch_id, "accepted_bvids": accepted_bvids,
            "analysis_fingerprint": fingerprint, "jobs_fingerprint": jobs_fingerprint,
            "empty_batch": empty_batch}


def invalidate_legacy_artifacts(run: Run) -> None:
    """Legacy archives have no registry; first mutation makes old artifacts unbound."""

    path = run.path / VALIDITY_PATH
    if not path.is_file():
        run.write_json(VALIDITY_PATH, {})


def record_artifacts(run: Run, names: list[str]) -> None:
    path = run.path / VALIDITY_PATH
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = {}
    batch = current_batch(run)
    for name in names:
        artifact = run.path / name
        if artifact.is_file():
            record[name] = {
                **batch,
                "sha256": _sha256(artifact),
                "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            }
    if record:
        run.write_json(VALIDITY_PATH, record)


def validate_artifact(path: Path, name: str) -> tuple[bool | None, str]:
    """返回 (是否有效, 原因)；None 表示旧格式没有绑定记录，由调用方兼容处理。"""

    record_path = path / VALIDITY_PATH
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "legacy"
    entry = record.get(name)
    if not isinstance(entry, dict):
        return None, "legacy"
    artifact = path / name
    if not artifact.is_file():
        return False, "missing_artifact"
    if _sha256(artifact) != str(entry.get("sha256") or ""):
        return False, "artifact_hash_mismatch"
    run = Run(path)
    batch = current_batch(run)
    if batch.get("empty_batch"):
        return False, "empty_batch"
    if str(entry.get("batch_id") or "") != str(batch["batch_id"]):
        return False, "batch_id_mismatch"
    if list(entry.get("accepted_bvids") or []) != list(batch["accepted_bvids"]):
        return False, "accepted_bvids_mismatch"
    if str(entry.get("analysis_fingerprint") or "") != str(batch["analysis_fingerprint"]):
        return False, "analysis_fingerprint_mismatch"
    if str(entry.get("jobs_fingerprint") or "") != str(batch["jobs_fingerprint"]):
        return False, "jobs_fingerprint_mismatch"
    return True, "current"
