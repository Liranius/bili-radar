"""W4 56e1892 review. Run from the repository root using python -m pytest -q <file>.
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


from threading import Event


@pytest.mark.parametrize("name", ["pending", "finalizing"])
@pytest.mark.parametrize("kind", ["emit_jobs", "collect", "report"])
def test_guard_after_queue_before_worker(case, kind, name):
    path, web, url = case
    m = web.app.state.tasks
    prior = m.store.create(path.name, "pipeline", {}, "old-pipeline")["task_id"]
    assert m.store.start(prior, "discover", m.worker_id)
    assert m.store.finish(prior, "failed", "failed", worker_id=m.worker_id)
    entered, release = Event(), Event()

    def hold_executor():
        entered.set()
        assert release.wait(20)

    # Wait for actual queue admission. No calls to the recovery handler are mocked.
    blocker = m.executor.submit(hold_executor)
    marker = path / "discovery" / ("recovery-" + name + ".json")
    stopped = path / "discovery/stopped.json"
    assert not marker.exists() and not stopped.exists()
    before = (path / "manifest.json").read_bytes()
    try:
        assert entered.wait(10)
        res = web.post("/api/tasks", json={"type": kind, "run_id": path.name},
                       headers={"Idempotency-Key": kind + "-" + name})
        assert res.status_code == 200
        tid = res.json()["task"]["task_id"]
        assert m.store.get(tid)["status"] == "queued"
        # Simulate an orphaned recovery marker arriving after admission.
        payload = {"task_id": prior, "worker_id": m.worker_id, "run_id": path.name,
                   "stop_data": {"reason": "budget_exhausted"},
                   "stage_backup": _json(path / "manifest.json")["stages"]["discover"]}
        marker.write_text(json.dumps(payload), encoding="utf8")
        original = marker.read_bytes()
    finally:
        release.set()
    blocker.result(timeout=10)
    for _ in range(500):
        info = web.get("/api/tasks/" + tid).json()
        if info["status"] in ("failed", "canceled", "interrupted", "succeeded"):
            break
        time.sleep(.04)
    facts = (info["status"], marker.is_file() and marker.read_bytes() == original,
             stopped.exists(), (path / "manifest.json").read_bytes() == before)
    assert facts == ("failed", True, False, True), facts


@pytest.mark.parametrize("case", [M4, AI], indirect=True, ids=["M4", "AI"])
@pytest.mark.parametrize("emit", ["web", "cli"])
def test_legacy_first_recollect_must_not_resurrect_unbound_scores(case, emit):
    path, web, url = case
    # Do not prime legacy runs with a report before exercising the first edit.
    assert not (path / "analysis/artifact-validity.json").is_file()
    listing = lambda: {r["name"] for r in web.get(url + "/exports").json()["exports"]}
    get = lambda name: web.get(url + "/exports/" + name)
    assert listing() == set(ARTIFACTS)
    for name in ARTIFACTS:
        r = get(name)
        assert r.status_code == 200 and r.content == (path/name).read_bytes()
    raw = next(f for f in sorted((path/"analysis/out").glob("*.json"))
               if isinstance(_json(f)["scores"].get("hook"), int))
    old = _json(raw)
    prev = old["scores"]["hook"]
    if emit == "web":
        _post(web, url + "/agent/emit-jobs")
    else:
        _cli(path, "analyze", "--emit-jobs")
    assert not listing()
    old["scores"]["hook"] = prev - 1
    raw.write_text(json.dumps(old, ensure_ascii=False), encoding="utf8")
    if emit == "web":
        _cli(path, "analyze", "--collect")
    else:
        _post(web, url + "/agent/collect")
    current = _json(path / "analysis" / raw.name)
    assert _json(path/"manifest.json")["stages"]["analyze_collect"]["accepted"] == 10
    assert current["scores"]["hook"] == prev-1

    def score(name, body):
        if name.endswith("jsonl"):
            rows = (json.loads(line) for line in body.splitlines())
            row = next(x for x in rows if x["bvid"] == raw.stem)
            return row["scores"]["hook"], row["provenance"].get("collect_version")
        rows = csv.DictReader(io.StringIO(body.decode("utf-8-sig")))
        return int(next(x for x in rows if x["bvid"] == raw.stem)["hook"]), None

    bad = []
    names = ("analysis.jsonl", "summary.csv")
    visible = listing()
    for name in names:
        r = get(name)
        if r.status_code == 200:
            value, version = score(name, r.content)
            if (name not in visible or value != prev-1 or
                    (name.endswith("jsonl") and version != current["provenance"]["collect_version"])):
                bad.append((name, value, prev-1, version))
        elif name in visible or r.status_code not in (404, 409):
            bad.append((name, r.status_code))

    if emit == "web":
        _post(web, url+"/report", {"formats": ["jsonl"]})
        _cli(path, "report", "--format", "csv")
    else:
        _cli(path, "report", "--format", "jsonl")
        _post(web, url+"/report", {"formats": ["csv"]})
    for name in names:
        r = get(name)
        assert r.status_code == 200 and name in listing()
        value, version = score(name, r.content)
        assert value == prev-1
        if name.endswith("jsonl"):
            assert version == current["provenance"]["collect_version"]
    assert not bad, bad
