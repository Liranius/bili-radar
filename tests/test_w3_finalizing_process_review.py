"""Two W3 process-interleaving regressions for 861092a. Copy into tests/.

Run from repository root with python -m pytest -q <file>. Only the upstream
pipeline is stubbed. Both processes use the same SQLite file and run directory.
The barrier pauses before reading the marker. No filesystem error is injected.
"""
from __future__ import annotations

import json
import multiprocessing
import os
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

import pytest
from fastapi.testclient import TestClient

from bili_radar.cli import _ensure_valid_run
from bili_radar.run import Run
from bili_radar.web.app import create_app
from bili_radar.web.tasks import TaskStore


@pytest.fixture
def case():
    with TemporaryDirectory(prefix="w3-fin-") as name:
        root = Path(name)
        query = {"mode": "keyword", "source": "keyword", "keyword": "p", "limit": 1}
        run = Run.create(root / "runs", "p", query)
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query,
                                        "stages": {"discover": {}}})
        run.write_json("videos.json", {"query": query,
                                       "videos": [{"bvid": "BV1624BD3A64", "rank": 1}]})
        store = TaskStore(root / "state" / "tasks.sqlite")
        yield root, run, query, store, run.path / "discovery/recovery-finalizing.json"


@contextmanager
def _web(root):
    app = create_app(runs_dir=root / "runs", state_dir=root / "state",
                     gui_dir=root / "gui", token="w3", test_mode=True)
    manager = app.state.tasks
    manager.pipeline = lambda tid, task: {"selected": 1}
    try:
        with TestClient(app, headers={"x-bili-radar-token": "w3"}) as client:
            yield manager, client
    finally:
        manager.shutdown()
        manager.executor.shutdown(wait=True)
        manager._heartbeat_thread.join(timeout=4)



def _peer(root, marker, channel):
    with channel, _web(root) as (manager, client):
        channel.send((os.getpid(), manager.worker_id, marker.exists()))
        if not channel.poll(25):
            raise TimeoutError("reader did not receive a task")
        tid = channel.recv()
        if tid is None:
            return
        detail = client.get("/api/tasks/" + tid).json()
        tasks = client.get("/api/tasks").json()["tasks"]
        listed = next(item for item in tasks if item["task_id"] == tid)
        channel.send((detail["status"], listed["status"]))


def _report_code(run):
    cp = subprocess.run(
        [sys.executable, "-B", "-m", "bili_radar", "report", "--format", "md",
         "--runs-dir", str(run.path.parent), "--run-dir", run.path.name, "--quiet"],
        capture_output=True, timeout=12,
    )
    return cp.returncode


@pytest.mark.parametrize("when", ["already_running", "start_during_cleanup"])
def test_peer_cannot_take_live_finalizing(case, monkeypatch, when):
    root, run, query, store, marker = case
    run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})
    old = store.create(run.path.name, "pipeline", query, "first")["task_id"]
    store.update(old, status="failed")
    entered, release = Event(), Event()
    original = Path.read_text
    ctx = multiprocessing.get_context("spawn")
    channel, child = ctx.Pipe()
    peer = ctx.Process(target=_peer, args=(root, marker, child))
    with _web(root) as (manager, client):
        def start_peer():
            peer.start()
            child.close()
            assert channel.poll(12), "second process did not start"
            pid, wid, present = channel.recv()
            assert pid != os.getpid() and wid != manager.worker_id
            return present

        def pause_owner(path, *args, **kwargs):
            # Real _end_finalizing has already checked is_file(). Pause only
            # its worker thread. HTTP observations and the peer run normally.
            if (path == marker and not entered.is_set()
                    and threading.current_thread().name.startswith("bili-task")):
                entered.set()
                if not release.wait(40):
                    raise TimeoutError("reader did not complete")
            return original(path, *args, **kwargs)

        sent = False
        try:
            if when == "already_running":
                assert not start_peer()
            monkeypatch.setattr(Path, "read_text", pause_owner)
            response = client.post(f"/api/tasks/{old}/resume")
            assert response.status_code == 200
            tid = response.json()["task"]["task_id"]
            assert entered.wait(6), "fixture did not reach finalizing"
            data = json.loads(marker.read_text(encoding="utf-8"))
            assert (data["task_id"], data["worker_id"]) == (tid, manager.worker_id)
            assert tid in manager.in_flight and not _ensure_valid_run(run)
            assert client.get("/api/tasks/" + tid).json()["status"] == "running"
            startup_kept = start_peer() if when == "start_during_cleanup" else marker.exists()
            channel.send(tid)
            sent = True
            assert channel.poll(8), "reader hung during owner cleanup"
            detail, listed = channel.recv()
            observed = {
                "protected_before_peer_GET": startup_kept,
                "peer_detail": detail,
                "peer_list": listed,
                "protected_after_peer_GET": marker.exists(),
                "owner_detail": client.get("/api/tasks/" + tid).json()["status"],
                "cli_valid": _ensure_valid_run(run),
                "report_rc": _report_code(run),
            }
            assert tid in manager.in_flight
        finally:
            release.set()
            if peer.pid is not None:
                if not sent:
                    try:
                        channel.send(None)
                    except (BrokenPipeError, OSError):
                        pass
                peer.join(6)
                if peer.is_alive():
                    peer.terminate()
                    peer.join(4)
            channel.close()
            child.close()
        assert peer.exitcode == 0
        manager.executor.submit(lambda: None).result(timeout=5)
        assert tid not in manager.in_flight
        observed["final"] = client.get("/api/tasks/" + tid).json()["status"]
        observed["cli_valid_after_finish"] = _ensure_valid_run(run)
        assert observed == {
            "protected_before_peer_GET": True,
            "peer_detail": "running",
            "peer_list": "running",
            "protected_after_peer_GET": True,
            "owner_detail": "running",
            "cli_valid": False,
            "report_rc": 2,
            "final": "succeeded",
            "cli_valid_after_finish": True,
        }, observed
        assert not marker.exists()
