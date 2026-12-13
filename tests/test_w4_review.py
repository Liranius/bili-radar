"""W4 review. Run from the repository root using python -m pytest -q <file>.
Needs both local archives. Uses only temporary run copies, local CLI and TestClient.
Results in analysis/out are fixture data, never sent to a model.
"""
from __future__ import annotations

from archive_refs import archive_field
import csv
import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient

from bili_radar.report_analysis import _a6_metrics
from bili_radar.run import Run
from bili_radar.web.app import create_app

ROOT = Path.cwd()
M4 = archive_field("m4")
AI = archive_field("ai")
FORMATS = {"formats": ["md", "csv", "jsonl"]}
ARTIFACTS = ("report.md", "acceptance.csv", "summary.csv", "analysis.jsonl")


def _json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


@pytest.fixture
def case(request):
    ref = getattr(request, "param", M4)
    source = ROOT / "data" / "runs" / ref
    assert (source / "videos.json").exists(), f"Missing local fixture: {source}"
    with TemporaryDirectory(prefix="br4-") as tmp:
        root = Path(tmp)
        path = root / "web" / ref
        shutil.copytree(source, path)
        app = create_app(runs_dir=root / "web", state_dir=root / "state",
                         gui_dir=root / "gui", token="w4-review", test_mode=True)
        try:
            with TestClient(app, headers={"x-bili-radar-token": "w4-review"}) as web:
                yield path, web, "/api/runs/" + ref
        finally:
            manager = app.state.tasks
            manager.shutdown()
            manager.executor.shutdown(wait=True)
            manager._heartbeat_thread.join(timeout=5)


def _cli(path, *args):
    cp = subprocess.run(
        [sys.executable, "-B", "-m", "bili_radar", *args, "--quiet",
         "--runs-dir", str(path.parent), "--run-dir", path.name],
        cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace",
        timeout=90, env=dict(os.environ, PYTHONIOENCODING="utf-8"),
    )
    assert cp.returncode == 0, cp.stderr[-350:]


def _post(web, url, body=None):
    response = web.post(url, json=body or {})
    assert response.status_code == 200, (url, response.status_code)
    return response.json()


def _hold(path):
    out = path / "analysis/out"
    data = {x.name: x.read_bytes() for x in out.glob("*.json")}
    assert len(data) == 10
    for name in data:
        (out / name).unlink()
    return out, data


def _restore(out, data):
    for name, payload in data.items():
        (out / name).write_bytes(payload)


def _task(web, run, kind):
    response = web.post("/api/tasks", json={"type": kind, "run_id": run.name},
                        headers={"Idempotency-Key": "review-" + kind})
    if response.status_code == 409:
        return {"status": "refused"}
    assert response.status_code == 200
    tid = response.json()["task"]["task_id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        obj = web.get("/api/tasks/" + tid).json()
        if obj["status"] in ("succeeded", "failed", "canceled", "interrupted"):
            return obj
        time.sleep(.04)
    pytest.fail("task timeout")


def _jobs(path):
    return {p.name: p.read_bytes() for p in (path / "analysis/jobs").glob("*.final.md")}


def _meaningful_jsonl(path):
    rows = [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines() if s]
    for row in rows:
        for field in ("generated_at", "batch", "collect_version", "reanalyzed_from"):
            row.get("provenance", {}).pop(field, None)
    return rows


@pytest.mark.parametrize("case", [M4, AI], indirect=True, ids=["M4", "AI"])
def test_default_jobs_and_reports_match_cli(case):
    path, web, url = case
    other = path.parents[1] / "cli" / path.name
    shutil.copytree(path, other)
    original = (path / "videos.json").read_bytes()
    out, saved = _hold(path)
    other_out, other_saved = _hold(other)
    assert saved == other_saved
    _post(web, url + "/agent/emit-jobs")
    _cli(other, "analyze", "--emit-jobs")
    a, b = _jobs(path), _jobs(other)
    assert len(a) == len(b) == 10
    different = sorted(n for n in set(a) | set(b) if a.get(n) != b.get(n))
    _restore(out, saved)
    _restore(other_out, saved)
    r = _post(web, url + "/agent/collect")["summary"]
    _cli(other, "analyze", "--collect")
    gui = _post(web, url + "/report", FORMATS)
    _cli(other, "report")
    stage = _json(other / "manifest.json")["stages"]["analyze_collect"]
    assert original == (path / "videos.json").read_bytes() == (other / "videos.json").read_bytes()
    for name in ARTIFACTS:
        download = web.get(url + "/exports/" + name)
        assert download.status_code == 200
        assert download.content == (path / name).read_bytes()
    facts = {
        "different_jobs": len(different),
        "accepted": r["accepted"],
        "quote_failures": r["failed_claims"],
        "A4": gui["counts"]["a4"],
        "same_summary": (path / "summary.csv").read_bytes() == (other / "summary.csv").read_bytes(),
        "same_acceptance": (path / "acceptance.csv").read_bytes() == (other / "acceptance.csv").read_bytes(),
        "same_jsonl": _meaningful_jsonl(path / "analysis.jsonl") == _meaningful_jsonl(other / "analysis.jsonl"),
    }
    from bili_radar.report_analysis import build_stats
    assert facts == dict(different_jobs=0, accepted=stage["accepted"],
                         quote_failures=stage["failed_claims"], A4=build_stats(Run(other))["counts"]["a4"],
                         same_summary=True, same_acceptance=True, same_jsonl=True), facts


@pytest.mark.parametrize("case", [M4, AI], indirect=True, ids=["M4", "AI"])
def test_collect_tracks_batch_and_wait_for_a6(case):
    path, web, url = case
    out, saved = _hold(path)
    _post(web, url + "/agent/emit-jobs", {"strategy": "hybrid"})
    batch = Run(path).last_execution("analyze_jobs")["batch"]
    time.sleep(1.1)
    _restore(out, saved)
    for _ in range(2):
        r = _post(web, url + "/agent/collect")["summary"]
        assert (r["accepted"], r["failed_claims"]) == (10, 0)
    _post(web, url + "/report", FORMATS)
    manifest = _json(path / "manifest.json")
    matches = [e["stage"] for e in manifest["executions"] if e.get("batch") == batch]
    a6 = _a6_metrics(manifest)
    assert (matches.count("analyze_collect"), matches.count("agent_wait"),
            a6["status"] in {"pass", "fail"}) == (2, 1, True), (matches, a6["reason"])


@pytest.mark.parametrize("case", [M4, AI], indirect=True, ids=["M4", "AI"])
def test_handoff_counts_only_current_jobs(case):
    path, web, url = case
    out, saved = _hold(path)
    _post(web, url + "/agent/emit-jobs", {"strategy": "hybrid"})
    statuses = []
    def check():
        data = web.get(url + "/agent").json()
        statuses.append((data["state"], len(data["outputs"]["missing"])))
    check()
    missing = next(iter(saved))
    _restore(out, {k: v for k, v in saved.items() if k != missing})
    extra = out / "BV1abcdefg01.json"
    extra.write_text("{}", encoding="utf-8")
    check()
    extra.unlink()
    _restore(out, {missing: saved[missing]})
    check()
    _post(web, url + "/agent/collect")
    check()
    assert statuses == [("awaiting_agent", 10), ("partial_return", 1),
                        ("collect_ready", 0), ("collected", 0)], statuses


@pytest.mark.parametrize("case", [M4, AI], indirect=True, ids=["M4", "AI"])
def test_all_four_exports_invalidate_together_and_retry(case):
    path, web, url = case
    mismatches = []
    def check(phase, expected):
        listed = {e["name"] for e in web.get(url + "/exports").json()["exports"]}
        for name in ARTIFACTS:
            resp = web.get(url + "/exports/" + name)
            if ((name in listed) != (name in expected)
                    or resp.status_code != (200 if name in expected else 409)):
                mismatches.append((phase, name, name in listed, resp.status_code))
    out, saved = _hold(path)
    _post(web, url + "/agent/emit-jobs", {"strategy": "hybrid"})
    check("emit", set())
    bad = next(iter(saved))
    _restore(out, {**saved, bad: b"{}"})
    r = _post(web, url + "/agent/collect")["summary"]
    assert (r["accepted"], r["rejected"]) == (9, 1)
    assert web.get(url + "/agent/rejected/" + bad[:-5]).json()["record"]["issues"]
    check("rejected", set())
    _post(web, url + "/report", FORMATS)
    check("report", ARTIFACTS)
    rows = _meaningful_jsonl(path / "analysis.jsonl")
    assert len(rows) == 9 and bad[:-5] not in [r["bvid"] for r in rows]
    _restore(out, {bad: saved[bad]})
    r = _post(web, url + "/agent/collect")["summary"]
    assert (r["accepted"], r["rejected"]) == (10, 0)
    assert web.get(url + "/agent/rejected/" + bad[:-5]).status_code == 404
    check("retry", set())
    _post(web, url + "/report", {"formats": ["md"]})
    check("md-only", {"report.md"})
    _post(web, url + "/report", FORMATS)
    check("final", ARTIFACTS)
    assert len(_meaningful_jsonl(path / "analysis.jsonl")) == 10
    assert not mismatches, mismatches


@pytest.mark.parametrize("kind", ["emit_jobs", "collect", "report"])
@pytest.mark.parametrize("marker", ["stopped.json", "recovery-pending.json", "recovery-finalizing.json"])
def test_short_tasks_respect_run_state(case, marker, kind):
    path, web, url = case
    f = path / "discovery" / marker
    f.parent.mkdir(exist_ok=True)
    content = {"reason": "budget_exhausted"} if marker == "stopped.json" else {
        "task_id": "previous", "worker_id": "other",
    }
    f.write_text(json.dumps(content), encoding="utf-8")
    stage, route = {"emit_jobs": ("analyze_jobs", "/agent/emit-jobs"),
                    "collect": ("analyze_collect", "/agent/collect"),
                    "report": ("report", "/report")}[kind]
    before = Run(path).last_execution(stage)
    assert web.post(url + route, json={}).status_code == 409
    result = _task(web, path, kind)
    facts = (result["status"], f.exists() and _json(f) == content,
             Run(path).last_execution(stage) == before)
    assert facts[0] in ("refused", "failed") and all(facts[1:]), facts


def test_partial_rejection_task_semantics(case):
    path, web, url = case
    out, saved = _hold(path)
    _post(web, url + "/agent/emit-jobs", {"strategy": "hybrid"})
    _restore(out, {**saved, next(iter(saved)): b"{}"})
    t = _task(web, path, "collect")
    assert t["status"] == "succeeded"
    result = t["result"]
    assert (result["selected"], result["rejected"], result["status"]) == (9, 1, "partial")


def test_curation_status_only_preserves_note(case):
    path, web, url = case
    bv = _json(path / "videos.json")["videos"][0]["bvid"]
    note = '复核, "双引号"\n保留原备注'
    target = url + "/curation/" + bv
    assert web.put(target, json={"status": "shortlisted", "note": note}).status_code == 200
    assert web.put(target, json={"status": "hold"}).status_code == 200
    data = web.get(url + "/curation/export").content.decode("utf-8-sig")
    row = next(r for r in csv.DictReader(io.StringIO(data)) if r["bvid"] == bv)
    assert (row["status"], row["note"]) == ("hold", note)
