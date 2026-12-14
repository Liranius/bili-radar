"""W4 96310cd review. Run from the repository root using python -m pytest -q <file>.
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


from unittest.mock import patch


@pytest.mark.parametrize("kind", ["pending", "finalizing"])
def test_resume_of_failed_short_task_leaves_recovery_to_w3(case, kind):
    path, web, url = case
    _hold(path)
    old = _task(web, path, "collect")
    assert old["status"] == "failed"
    m = web.app.state.tasks
    owner = m.store.create(path.name, "pipeline", {}, "prior-w3")["task_id"]
    run = Run(path)
    assert m.store.start(owner, "discover", m.worker_id)
    m._write_discover_stopped(run, "budget_exhausted", "offline test", 1)
    m._begin_recovery(run, owner)
    m._clear_stop_marker(run)
    pending = path / "discovery/recovery-pending.json"
    marker = path / f"discovery/recovery-{kind}.json"
    if kind == "finalizing":
        # Simulate an orphaned owner with no running PID or active lock.
        marker.write_bytes(pending.read_bytes())
        pending.unlink()
    assert m.store.finish(owner, "failed", "failed", worker_id=m.worker_id)
    before = marker.read_bytes(), (path/"manifest.json").read_bytes()
    r = web.post("/api/tasks/" + old["task_id"] + "/resume")
    assert r.status_code in (200, 409), r.status_code
    final = "refused"
    if r.status_code == 200:
        key = r.json()["task"]["task_id"]
        for _ in range(500):
            final = web.get("/api/tasks/" + key).json()["status"]
            if final in {"failed", "succeeded", "interrupted", "canceled"}:
                break
            time.sleep(.04)
    facts = (final, marker.is_file() and marker.read_bytes() == before[0],
             (path/"manifest.json").read_bytes() == before[1],
             (path/"discovery/stopped.json").exists())
    assert final in ("refused", "failed") and facts[1:] == (True, True, False), facts


def test_background_report_cannot_clear_a_late_stop(case):
    path, web, url = case
    m = web.app.state.tasks
    marker = path/"discovery/stopped.json"
    original = m._clear_stop_marker
    contents = b'{"reason":"budget_exhausted"}'

    def at_w3_cleanup(run):
        marker.write_bytes(contents)
        return original(run)

    with patch.object(m, "_clear_stop_marker", side_effect=at_w3_cleanup) as called:
        result = _task(web, path, "report")
    protected = marker.is_file() and marker.read_bytes() == contents
    assert not called.call_count or protected, (result["status"], called.call_count, protected)
    if not called.call_count:
        assert result["status"] == "succeeded"


def _listed(web, url):
    response = web.get(url + "/exports")
    assert response.status_code == 200
    return {item["name"] for item in response.json()["exports"]}


def _complete(web, url):
    _post(web, url + "/agent/emit-jobs")
    assert _post(web, url + "/agent/collect")["summary"]["accepted"] == 10
    _post(web, url + "/report", FORMATS)


BOTH = pytest.mark.parametrize("case", [M4, AI], indirect=True, ids=["M4", "AI"])


@BOTH
def test_existing_and_cli_generated_jobs_match_emitter_budget(case):
    path, web, url = case
    observations = []
    for step in ("archive", "CLI"):
        if step == "CLI":
            _cli(path, "analyze", "--emit-jobs")
        jobs = web.get(url + "/agent").json()["jobs"]["items"]
        actual = {x["bvid"]: x["chars"] for x in jobs}
        expected = {bv: _json(path/"evidence"/(bv + ".json"))["stats"]["chars"] for bv in actual}
        total = _json(path/"manifest.json")["stages"]["analyze_jobs"]["chars_total"]
        assert len(jobs) == 10 and sum(expected.values()) == total
        observations.append((step, sum(actual.values()), total, actual == expected))
    assert all(o[-1] for o in observations), observations


@BOTH
def test_empty_new_batch_has_no_acceptances_from_previous_batch(case):
    path, web, url = case
    _hold(path)
    _post(web, url + "/agent/emit-jobs")
    a = web.get(url + "/agent").json()
    assert (a["state"], a["outputs"]["count"], a["analysis_count"]) == ("awaiting_agent", 0, 0)


@BOTH
def test_cli_partial_collection_then_other_returns(case):
    path, web, url = case
    out, data = _hold(path)
    _cli(path, "analyze", "--emit-jobs")
    one = next(iter(data))
    _restore(out, {one: data.pop(one)})
    _cli(path, "analyze", "--collect")
    _restore(out, data)
    _cli(path, "report")
    stage = _json(path/"manifest.json")["stages"]["analyze_collect"]
    assert stage["accepted_bvids"] == [one[:-5]]
    assert len((path/"analysis.jsonl").read_bytes().splitlines()) == 1
    a = web.get(url + "/agent").json()
    status = [web.get(url+"/exports/"+name).status_code for name in ("summary.csv", "analysis.jsonl")]
    actual = (a["state"], a["outputs"]["count"], a["analysis_count"], status)
    assert actual == ("collect_ready", 10, 1, [200, 200]), actual


@BOTH
def test_rescore_same_batch_invalidates_downloads(case):
    path, web, url = case
    _complete(web, url)
    old_batch = Run(path).last_execution("analyze_collect")["batch"]
    f = next(x for x in sorted((path/"analysis/out").glob("*.json"))
             if isinstance(_json(x)["scores"].get("hook"), int))
    data = _json(f)
    new_score = data["scores"]["hook"] - 1
    data["scores"]["hook"] = new_score
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
    s = _post(web, url+"/agent/collect")["summary"]
    assert s["accepted"] == 10 and Run(path).last_execution("analyze_collect")["batch"] == old_batch
    current = _json(path/"analysis"/f.name)
    assert current["scores"]["hook"] == new_score
    assert current["provenance"]["collect_version"] == s["collect_version"]
    bad = []
    for step in ("collect", "cli_md"):
        if step == "cli_md":
            _cli(path, "report", "--format", "md")
        listing = _listed(web, url)
        for name in ("analysis.jsonl", "summary.csv"):
            r = web.get(url+"/exports/"+name)
            if r.status_code == 200:
                if name == "analysis.jsonl":
                    rows = [json.loads(t) for t in r.content.splitlines()]
                    row = next(x for x in rows if x["bvid"] == f.stem)
                    correct = (row["scores"]["hook"] == new_score and
                               row["provenance"]["collect_version"] == s["collect_version"])
                else:
                    rows = csv.DictReader(io.StringIO(r.content.decode("utf-8-sig")))
                    row = next(x for x in rows if x["bvid"] == f.stem)
                    correct = int(row["hook"]) == new_score
                if not correct or name not in listing:
                    bad.append((step, name, r.status_code, "stale or unlisted"))
            elif name in listing or r.status_code not in (404, 409):
                bad.append((step, name, r.status_code))
    assert not bad, bad


@BOTH
def test_cli_full_after_web_full_remains_downloadable(case):
    path, web, url = case
    _complete(web, url)
    _cli(path, "analyze", "--emit-jobs")
    _cli(path, "analyze", "--collect")
    _cli(path, "report")
    assert len((path/"analysis.jsonl").read_bytes().splitlines()) == 10
    listing = _listed(web, url)
    reads = {f: web.get(url + "/exports/" + f) for f in ARTIFACTS}
    assert listing == set(ARTIFACTS) and all(
        r.status_code == 200 and r.content == (path/f).read_bytes() for f, r in reads.items()
    ), (listing, {f: r.status_code for f, r in reads.items()})


def test_valid_formats_remain_available_when_another_is_refreshed(case):
    path, web, url = case
    _complete(web, url)
    observations = []
    for fmt in ("jsonl", "csv"):
        _post(web, url + "/report", {"formats": [fmt]})
        listing = _listed(web, url)
        codes = [web.get(url + "/exports/" + name).status_code for name in ARTIFACTS]
        observations.append((fmt, listing, codes))
    assert all(ls == set(ARTIFACTS) and codes == [200]*4 for _, ls, codes in observations), observations
