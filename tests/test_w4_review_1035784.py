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


from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from threading import Event
from bili_radar.web.agent import agent_lock


def _listed(web, url):
    response = web.get(url + "/exports")
    assert response.status_code == 200
    return {x["name"] for x in response.json()["exports"]}


def _complete(web, url):
    _post(web, url + "/agent/emit-jobs")
    assert _post(web, url + "/agent/collect")["summary"]["accepted"] == 10


@pytest.mark.parametrize("mode", ["direct", "background"])
def test_guard_appears_while_waiting_for_lock(case, monkeypatch, mode):
    path, web, url = case
    lock = agent_lock(Run(path))
    marker = path / "discovery/stopped.json"
    marker.parent.mkdir(exist_ok=True)
    before = _json(path / "manifest.json")["executions"]
    contents = {name: (path / name).read_bytes() for name in ARTIFACTS}
    stopped = b'{"reason":"budget_exhausted"}'
    reached = Event()
    module = import_module("bili_radar.web." + ("tasks" if mode == "background" else "app"))

    def observed_lock(run):
        reached.set()
        return agent_lock(run)

    # Keep the real OS lock. The event locates the write request after its first guard check.
    monkeypatch.setattr(module, "agent_lock", observed_lock)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with lock:
            if mode == "direct":
                job = pool.submit(web.post, url + "/report", json=FORMATS)
            else:
                job = pool.submit(_task, web, path, "report")
            assert reached.wait(10), "did not reach the write lock"
            assert not job.done()
            marker.write_bytes(stopped)
        result = job.result(timeout=40)
    code = result.status_code if mode == "direct" else result["status"]
    now = _json(path / "manifest.json")["executions"]
    facts = dict(status=code, protected=marker.is_file() and marker.read_bytes() == stopped,
                 new_stages=[x["stage"] for x in now[len(before):]],
                 changed=[f for f in contents if (path / f).read_bytes() != contents[f]])
    assert (code in (409, "refused", "failed") and facts["protected"]
            and now == before and not facts["changed"]), facts


def test_empty_retry_keeps_a6_in_sync_with_cli(case):
    path, web, url = case
    _complete(web, url)
    _hold(path)
    peer = path.parents[1] / "cli" / path.name
    shutil.copytree(path, peer)
    assert web.post(url + "/agent/collect").status_code == 409
    cp = subprocess.run([sys.executable, "-B", "-m", "bili_radar", "analyze", "--collect",
                         "--quiet", "--runs-dir", str(peer.parent), "--run-dir", peer.name],
                        cwd=ROOT, capture_output=True, timeout=60)
    assert cp.returncode == 2
    _post(web, url + "/report", FORMATS)
    _cli(peer, "report")
    def facts(p):
        run = Run(p)
        jobs = run.last_execution("analyze_jobs")["batch"]
        entries = [x for x in _json(p / "manifest.json")["executions"] if x.get("batch") == jobs]
        metrics = _a6_metrics(_json(p / "manifest.json"))
        return ([x["success"] for x in entries if x["stage"] == "analyze_collect"],
                sum(x["stage"] == "agent_wait" for x in entries), metrics["status"], metrics["reason"])
    actual, expected = facts(path), facts(peer)
    assert expected[0] == [True, False] and expected[1] == 1
    assert actual == expected, (actual, expected)


@pytest.mark.parametrize("case", [M4, AI], indirect=True, ids=["M4", "AI"])
def test_evidence_budget_uses_emitted_text(case):
    _, web, url = case
    s = _post(web, url + "/agent/emit-jobs")["summary"]
    stored = web.get(url + "/agent").json()["jobs"]["items"]
    observed = {row["bvid"]: row["chars"] for row in stored}
    expected = {row["bvid"]: row["chars"] for row in s["results"]}
    assert len(expected) == 10 and sum(expected.values()) == s["chars_total"]
    assert observed == expected, (sum(observed.values()), s["chars_total"])


def _one_then_remaining(case):
    path, web, url = case
    out, data = _hold(path)
    _post(web, url + "/agent/emit-jobs")
    one = next(iter(data))
    _restore(out, {one: data.pop(one)})
    assert _post(web, url + "/agent/collect")["summary"]["accepted"] == 1
    partial = web.get(url + "/agent").json()
    _restore(out, data)
    ready = web.get(url + "/agent").json()
    counts = _post(web, url + "/report", FORMATS)["counts"]
    assert counts["accepted"] == 1 and counts["pending"] == 9
    return partial, ready, one[:-5]


@pytest.mark.parametrize("case", [M4, AI], indirect=True, ids=["M4", "AI"])
def test_later_returns_do_not_mean_collected(case):
    partial, ready, _ = _one_then_remaining(case)
    actual = [(s["state"], s["outputs"]["count"], s["analysis_count"]) for s in (partial, ready)]
    assert actual == [("partial_return", 1, 1), ("collect_ready", 10, 1)], actual


@pytest.mark.parametrize("case", [M4, AI], indirect=True, ids=["M4", "AI"])
def test_partial_collection_has_downloadable_one_row_exports(case):
    path, web, url = case
    _, _, bv = _one_then_remaining(case)
    rows = [json.loads(x) for x in (path / "analysis.jsonl").read_bytes().splitlines()]
    assert [x["bvid"] for x in rows] == [bv]
    with (path / "summary.csv").open(encoding="utf-8-sig", newline="") as f:
        assert [x["bvid"] for x in csv.DictReader(f)] == [bv]
    listed = _listed(web, url)
    downloads = {f: web.get(url + "/exports/" + f) for f in ARTIFACTS}
    assert (listed == set(ARTIFACTS) and
            all(r.status_code == 200 and r.content == (path / f).read_bytes()
                for f, r in downloads.items())), (listed, {f:r.status_code for f,r in downloads.items()})


@pytest.mark.parametrize("fmt,name", [("jsonl", "analysis.jsonl"), ("csv", "summary.csv")])
def test_individual_format_download_independent_of_md(case, fmt, name):
    path, web, url = case
    _complete(web, url)
    _post(web, url + "/report", {"formats": [fmt]})
    assert web.get(url + "/exports/report.md").status_code == 409
    response = web.get(url + "/exports/" + name)
    observed = (name in _listed(web, url), response.status_code, response.content == (path/name).read_bytes())
    assert observed == (True, 200, True), observed


@pytest.mark.parametrize("case", [M4, AI], indirect=True, ids=["M4", "AI"])
def test_cli_md_after_new_batch_does_not_revive_same_ids(case):
    path, web, url = case
    _complete(web, url)
    _post(web, url + "/report", FORMATS)
    old = {f:(path / f).read_bytes() for f in ("summary.csv", "analysis.jsonl")}
    old_batch = Run(path).last_execution("analyze_collect")["batch"]
    _complete(web, url)
    assert old_batch != Run(path).last_execution("analyze_collect")["batch"]
    _cli(path, "report", "--format", "md")
    assert web.get(url + "/exports/report.md").status_code == 200
    listing = _listed(web, url)
    observations = [(f, f in listing, web.get(url + "/exports/" + f).status_code)
                    for f in old if (path/f).is_file() and (path/f).read_bytes() == old[f]]
    assert all(not listed and code == 409 for _, listed, code in observations), observations


@pytest.mark.parametrize("name", ["analysis.jsonl", "summary.csv"])
def test_duplicate_row_not_current(case, name):
    path, web, url = case
    _complete(web, url)
    _post(web, url + "/report", FORMATS)
    assert name in _listed(web, url)
    f = path / name
    raw = f.read_bytes()
    if name == "analysis.jsonl":
        f.write_bytes(raw + raw.splitlines(keepends=True)[-1])
    else:
        with f.open(encoding="utf-8-sig", newline="") as reader:
            records = list(csv.reader(reader))
        with f.open("a", encoding="utf-8", newline="") as dest:
            csv.writer(dest).writerow(records[-1])
    observed = (name in _listed(web, url), web.get(url + "/exports/" + name).status_code)
    assert observed == (False, 409), observed
