"""W3 offline regressions. Copy to tests/ and run python -m pytest -q <file>.

The first two cases start from durable state after a successful SQLite commit
and before deletion of recovery-finalizing.json. The last two hold the real
worker at that same boundary. Only the upstream data pipeline is stubbed.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep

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


def _states(client, tid):
    item = client.get("/api/tasks/" + tid).json()
    items = client.get("/api/tasks").json()["tasks"]
    listed = next(t for t in items if t["task_id"] == tid)
    return item["status"], listed["status"]


@contextmanager
def _restart_busy(case, monkeypatch):
    root, run, query, store, marker = case
    # Same run, two distinct successful tasks. Only the second owns the marker.
    older = store.create(run.path.name, "fetch", query, "prior")["task_id"]
    assert store.start(older, "fetch", "previous")
    assert store.finish(older, "succeeded", "done", worker_id="previous")
    store.event(older, "succeeded", {"status": "succeeded"})
    owner = store.create(run.path.name, "pipeline", query, "resume")["task_id"]
    assert store.start(owner, "fetch", "gone")
    run.write_json("discovery/recovery-finalizing.json", {
        "task_id": owner, "worker_id": "gone", "run_id": run.path.name,
        "stop_data": {"reason": "budget_exhausted"},
        "stage_backup": {"stopped": "budget_exhausted"},
    })
    assert store.finish(owner, "succeeded", "done", worker_id="gone")
    assert not store.active()
    assert not (marker.parent / "stopped.json").exists()
    assert not (marker.parent / "recovery-pending.json").exists()
    unlocked, hit = Event(), Event()
    real_unlink = Path.unlink

    def busy(path, *args, **kwargs):
        if path == marker and not unlocked.is_set():
            hit.set()
            raise PermissionError("test: finalizing busy")
        return real_unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", busy)
        with _web(root) as (_, client):
            try:
                assert _states(client, owner) == ("running", "running")
                assert hit.wait(3), "the injected failure was never exercised"
                assert marker.is_file() and not _ensure_valid_run(run)
                yield client, owner, older, unlocked
            finally:
                unlocked.set()


@pytest.mark.parametrize("outcome", ["released", "still_busy", "new_owner"])
def test_finalizing_retries_only_while_marker_still_belongs_to_worker(case, monkeypatch, outcome):
    root, run, _, _, marker = case
    original_unlink = Path.unlink
    attempts = []

    def busy(path, *args, **kwargs):
        if path != marker:
            return original_unlink(path, *args, **kwargs)
        attempts.append(path)
        if outcome == "released" and len(attempts) > 1:
            return original_unlink(path, *args, **kwargs)
        if outcome == "new_owner":
            run.write_json("discovery/recovery-finalizing.json", {"task_id": "other"})
        error = PermissionError("sharing violation")
        error.winerror = 32
        raise error

    with _web(root) as (manager, _), monkeypatch.context() as patch:
        run.write_json("discovery/recovery-finalizing.json", {"task_id": "owner"})
        patch.setattr(Path, "unlink", busy)
        if outcome == "released":
            manager._end_finalizing(run, "owner")
            assert len(attempts) == 2 and not marker.exists()
        elif outcome == "still_busy":
            with pytest.raises(PermissionError):
                manager._end_finalizing(run, "owner")
            assert len(attempts) == 4 and marker.exists()
        else:
            with pytest.raises(RuntimeError, match="属于其他任务"):
                manager._end_finalizing(run, "owner")
            assert len(attempts) == 1 and marker.exists()


def test_finalizing_does_not_mask_other_success_in_same_run(case, monkeypatch):
    with _restart_busy(case, monkeypatch) as (client, _, older, _unlock):
        assert _states(client, older) == ("succeeded", "succeeded")


def test_finalizing_retries_after_unlock_without_another_restart(case, monkeypatch):
    _, run, _, store, marker = case
    with _restart_busy(case, monkeypatch) as (client, owner, _, unlock):
        unlock.set()
        deadline = monotonic() + 10
        while True:
            observed = _states(client, owner)
            if observed == ("succeeded", "succeeded") or monotonic() >= deadline:
                break
            sleep(0.1)
        assert (observed, marker.exists()) == (("succeeded", "succeeded"), False)
        assert store.get(owner)["status"] == "succeeded"
        assert _ensure_valid_run(run)


@pytest.mark.parametrize("fail_cleanup", [False, True])
def test_active_finalizing_is_not_taken_over_by_public_reads(case, monkeypatch, fail_cleanup):
    root, run, query, store, marker = case
    run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})
    old = store.create(run.path.name, "pipeline", query, "old")["task_id"]
    store.update(old, status="failed")
    entered, release = Event(), Event()
    real_unlink = Path.unlink

    def hold_worker(path, *args, **kwargs):
        # Block only the first deletion. Any extra deletion by a reader would
        # remove the marker and fail the assertions below.
        if path == marker and not entered.is_set():
            entered.set()
            if not release.wait(10):
                raise TimeoutError("review barrier")
            if fail_cleanup:
                raise PermissionError("test: finalizing busy")
        return real_unlink(path, *args, **kwargs)

    with _web(root) as (manager, client):
        monkeypatch.setattr(Path, "unlink", hold_worker)
        url = f"/api/tasks/{old}/resume"
        key = {"Idempotency-Key": "same-resume"}
        try:
            tid = client.post(url, headers=key).json()["task"]["task_id"]
            assert entered.wait(5)
            assert store.get(tid)["status"] == "succeeded"
            assert _states(client, tid) == ("running", "running")
            replay = client.post(url, headers=key).json()["task"]
            assert (replay["task_id"], replay["status"]) == (tid, "running")
            assert client.post(f"/api/tasks/{tid}/cancel").json()["status"] == "running"
            assert marker.is_file() and not _ensure_valid_run(run)
        finally:
            release.set()
        manager.executor.submit(lambda: None).result(timeout=5)
        assert tid not in manager.in_flight
        expected = "failed" if fail_cleanup else "succeeded"
        assert _states(client, tid) == (expected, expected)
        assert _ensure_valid_run(run) == (not fail_cleanup)
