from __future__ import annotations

from archive_refs import archive_field
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
from bili_radar.limits import LimitStore  # noqa: E402
from bili_radar.reviews import _RunFileLock  # noqa: E402
from bili_radar.run import Run  # noqa: E402
from bili_radar.web.app import create_app  # noqa: E402
from bili_radar.web.tasks import TaskManager, TaskStore  # noqa: E402


def _client(tmp: Path, *, stub: bool = False):
    app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                     gui_dir=tmp / "gui", token="w3", test_mode=True, task_stub=stub)
    client = TestClient(app)
    assert client.get("/api/session?token=w3").status_code == 200
    return app, client


def _wait(client: TestClient, task_id: str, timeout: float = 8.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        task = client.get(f"/api/tasks/{task_id}").json()
        if task["status"] in {"succeeded", "failed", "canceled", "interrupted"}:
            return task
        time.sleep(0.04)
    raise AssertionError("task timeout")


def _wait_worker(manager: TaskManager, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while manager.in_flight and time.time() < deadline:
        time.sleep(0.01)
    assert not manager.in_flight


def _frozen_run(tmp: Path) -> Run:
    run = Run.create(tmp / "runs", "冻结榜单", {"mode": "ranking", "rid": 0})
    query = {"mode": "ranking", "source": "ranking", "rid": 0, "limit": 10,
             "snapshot_id": "snap-frozen"}
    run.write_json("manifest.json", {"schema_version": 1, "run_id": run.path.name,
                                     "mode": "ranking", "query": query, "stages": {},
                                     "executions": []})
    videos = {"run_id": run.path.name, "query": query,
              "coverage": {"value": "complete", "selected_count": 1, "returned": 1},
              "videos": [{"bvid": "BV1frozen001", "rank": 1, "title": "frozen"}]}
    run.write_json("videos.json", videos)
    run.write_json("discovery/ranking-0-snap-frozen.json", {"snapshot_id": "snap-frozen"})
    run.write_json("enrich/BV1frozen001.json", {"bvid": "BV1frozen001"})
    return run


def test_resume_frozen_does_not_rediscover(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_frozen_resume"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        run = _frozen_run(tmp)
        before = hashlib.sha256((run.path / "videos.json").read_bytes()).hexdigest()
        called = {"discover": 0, "fetch": 0, "transcribe": 0}

        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        def fail_discover(*args, **kwargs):
            called["discover"] += 1
            raise AssertionError("frozen discovery was called")

        def fake_fetch(client, run, options, log=None):
            called["fetch"] += 1
            return {"count": 1, "material_count": 1, "comments_total": 0, "danmaku_total": 0}

        def fake_transcribe(client, run, options, log=None):
            called["transcribe"] += 1
            return {"count": 1, "usable": 1, "chars_total": 10, "results": []}

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover_ranking", fail_discover)
        monkeypatch.setattr(task_module, "discover", fail_discover)
        monkeypatch.setattr(task_module, "fetch_run", fake_fetch)
        monkeypatch.setattr(task_module, "transcribe_run", fake_transcribe)
        store = app.state.task_store
        task = store.create(run.path.name, "pipeline",
                            {"mode": "ranking", "source": "ranking", "rid": 0, "limit": 10},
                            "old-failed")
        store.update(task["task_id"], status="failed")
        resumed = client.post(f"/api/tasks/{task['task_id']}/resume")
        assert resumed.status_code == 200
        final = _wait(client, resumed.json()["task"]["task_id"])
        assert final["status"] == "succeeded"
        assert called == {"discover": 0, "fetch": 1, "transcribe": 1}
        assert hashlib.sha256((run.path / "videos.json").read_bytes()).hexdigest() == before
        assert [item["bvid"] for item in run.read_json("videos.json")["videos"]] == ["BV1frozen001"]

        # 已有冻结榜单禁止通过新任务隐式 discover
        blocked = client.post("/api/tasks", json={"run_id": run.path.name, "type": "discover", "params": {}})
        assert blocked.status_code == 409
        assert hashlib.sha256((run.path / "videos.json").read_bytes()).hexdigest() == before
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_budget_precheck_and_partial_discovery(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_budget"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        LimitStore(tmp / "state" / "limits.json").mark_stopped("daily_budget")
        response = client.post("/api/runs", json={"mode": "keyword", "keyword": "blocked"})
        assert response.status_code == 409
        assert list((tmp / "runs").glob("*")) == []
        (tmp / "state" / "limits.json").unlink(missing_ok=True)
        LimitStore(tmp / "state" / "limits.json").consume(300)
        assert client.post("/api/runs", json={"mode": "keyword", "keyword": "full"}).status_code == 409
        assert list((tmp / "runs").glob("*")) == []

        # 清除预算状态（测试辅助：直接写空限额文件）
        (tmp / "state" / "limits.json").unlink(missing_ok=True)
        class FakeClient:
            stats = {"requests": 2}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        def partial_discover(client, options):
            return {"query": {"keyword": options.keyword, "source": "keyword"},
                    "coverage": {"value": "partial", "selected_count": 1,
                                 "stop_reason": "budget_exhausted"},
                    "videos": [{"bvid": "BV1budget001", "rank": 1, "title": "partial"}]}

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover", partial_discover)
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "partial"}).json()["task"]
        final = _wait(client, task["task_id"])
        assert final["status"] == "failed"
        assert final["phase"] == "blocked"
        run_id = final["run_id"]
        payload = json.loads((tmp / "runs" / run_id / "videos.json").read_text(encoding="utf-8"))
        assert payload["coverage"]["value"] == "partial"
        assert payload["videos"][0]["bvid"] == "BV1budget001"
        assert final["result"]["selected"] == 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_gui_artifacts_match_cli_contract(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_artifacts"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        class FakeClient:
            stats = {"requests": 3}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        def fake_ranking(client, options):
            return {"query": {"source": "ranking", "rid": 0, "snapshot_id": "snap-123456789abc",
                              "snapshot_at": "2026-12-12", "filter_rules": {}},
                    "ranking": {"note": "", "ranking_hash": "hash"},
                    "coverage": {"value": "complete", "returned": 2, "candidate_count": 2,
                                 "selected_count": 1},
                    "videos": [{"bvid": "BV1artifact01", "rank": 1, "title": "a"}],
                    "snapshot_items": [{"bvid": "BV1artifact01"}]}

        def fake_fetch(client, run, options, log=None):
            run.write_json("enrich/BV1artifact01.json", {"bvid": "BV1artifact01"})
            return {"count": 1, "material_count": 1, "comments_total": 1, "danmaku_total": 1}

        def fake_transcribe(client, run, options, log=None):
            run.write_json("transcripts/BV1artifact01.json", {"bvid": "BV1artifact01", "status": "ok"})
            return {"count": 1, "usable": 1, "chars_total": 20,
                    "results": [{"bvid": "BV1artifact01", "status": "ok", "chars": 20}]}

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover_ranking", fake_ranking)
        monkeypatch.setattr(task_module, "fetch_run", fake_fetch)
        monkeypatch.setattr(task_module, "transcribe_run", fake_transcribe)
        task = client.post("/api/runs", json={"mode": "ranking", "rid": 0, "limit": 1}).json()["task"]
        final = _wait(client, task["task_id"])
        assert final["status"] == "succeeded"
        run = Run(tmp / "runs" / final["run_id"])
        videos = run.read_json("videos.json")
        assert "snapshot_items" not in videos
        assert list((run.path / "discovery").glob("ranking-0-*.json"))
        manifest = run.read_json("manifest.json")
        assert manifest["stages"]["discover"]["snapshot_id"] == "snap-123456789abc"
        stages = [item["stage"] for item in manifest["executions"]]
        assert {"discover", "fetch", "transcribe"}.issubset(stages)
        assert all("duration_s" in item for item in manifest["executions"])
        assert final["result"]["selected"] == 1
        assert final["result"]["fetch"]["count"] == 1
        assert final["result"]["transcribe"]["usable"] == 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_idempotent_concurrent_creation_has_no_orphan_run():
    tmp = ROOT / "data" / "_test_w3_orphan"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        app.state.tasks.stub = False
        app.state.tasks.pipeline = lambda task_id, task: time.sleep(0.5)
        results = []
        lock = threading.Lock()

        def create(key):
            c = TestClient(app)
            c.get("/api/session?token=w3")
            response = c.post("/api/runs", json={"mode": "keyword", "keyword": "same"},
                              headers={"Idempotency-Key": key})
            with lock:
                results.append((response.status_code, response.json()))

        threads = [threading.Thread(target=create, args=("same-key",)) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        assert all(code == 200 for code, _ in results)
        assert len({body["task"]["task_id"] for _, body in results}) == 1
        assert len({body["run_id"] for _, body in results}) == 1
        assert len(list((tmp / "runs").glob("*"))) == 1

        # 不同键：首个仍在运行，第二个必须 409，且不新增运行
        other = client.post("/api/runs", json={"mode": "keyword", "keyword": "other"},
                            headers={"Idempotency-Key": "other-key"})
        assert other.status_code == 409
        assert len(list((tmp / "runs").glob("*"))) == 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_cancel_running_is_canceling_then_terminal(monkeypatch):
    tmp = ROOT / "data" / "_test_w3_canceling"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        app.state.tasks.stub = False
        app.state.tasks.pipeline = lambda task_id, task: time.sleep(0.6)
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "cancel"}).json()["task"]
        deadline = time.time() + 4
        while time.time() < deadline and client.get(f"/api/tasks/{task['task_id']}").json()["status"] != "running":
            time.sleep(0.02)
        canceled = client.post(f"/api/tasks/{task['task_id']}/cancel")
        assert canceled.json()["status"] == "canceling"
        assert client.get("/api/state/limits").json()["active_tasks"] == 1
        assert client.post("/api/runs", json={"mode": "keyword", "keyword": "blocked"}).status_code == 409
        final = _wait(client, task["task_id"], timeout=5)
        assert final["status"] == "canceled"
        events = client.get(f"/api/tasks/{task['task_id']}").json()
        assert events["status"] == "canceled"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_store_heartbeat_prevents_other_process_interrupt():
    tmp = ROOT / "data" / "_test_w3_heartbeat"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        store = TaskStore(tmp / "state" / "tasks.sqlite")
        manager = TaskManager(store, tmp / "runs", tmp / "state", stub=False)
        manager.pipeline = lambda task_id, task: time.sleep(1.5)
        task = manager.new_run("keyword", {"keyword": "heartbeat"}, "hb-key")
        deadline = time.time() + 4
        while time.time() < deadline and store.get(task["task_id"])["status"] != "running":
            time.sleep(0.02)
        assert store.get(task["task_id"])["status"] == "running"
        other = TaskStore(tmp / "state" / "tasks.sqlite")
        assert other.get(task["task_id"])["status"] == "running"
        with store._connect() as conn:
            conn.execute("UPDATE tasks SET heartbeat_epoch=0 WHERE task_id=?", (task["task_id"],))
            conn.commit()
        dead = TaskStore(tmp / "state" / "tasks.sqlite")
        assert dead.get(task["task_id"])["status"] == "interrupted"
        manager.shutdown()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_empty_ranking_completes_without_fetch(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_empty"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        called = {"fetch": 0}

        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover_ranking", lambda client, options: {
            "query": {"source": "ranking", "rid": 0, "snapshot_id": "empty-snap"},
            "ranking": {},
            "coverage": {"value": "empty", "selected_count": 0, "returned": 0},
            "videos": [],
        })
        monkeypatch.setattr(task_module, "fetch_run", lambda *args, **kwargs: called.__setitem__("fetch", called["fetch"] + 1))
        task = client.post("/api/runs", json={"mode": "ranking", "rid": 0, "limit": 10}).json()["task"]
        final = _wait(client, task["task_id"])
        assert final["status"] == "succeeded"
        assert final["result"]["status"] == "empty"
        assert called["fetch"] == 0
        manifest = Run(tmp / "runs" / final["run_id"]).read_json("manifest.json")
        discover = [item for item in manifest["executions"] if item["stage"] == "discover"]
        assert discover and discover[-1]["success"] is True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_cancel_during_stage_exception_stays_canceled():
    tmp = ROOT / "data" / "_test_w3_cancel_exception"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        app.state.tasks.stub = False

        def failing(task_id, task):
            time.sleep(0.3)
            raise RuntimeError("stage failed after cancel")

        app.state.tasks.pipeline = failing
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "cancel-error"}).json()["task"]
        deadline = time.time() + 4
        while time.time() < deadline and client.get(f"/api/tasks/{task['task_id']}").json()["status"] != "running":
            time.sleep(0.02)
        assert client.post(f"/api/tasks/{task['task_id']}/cancel").json()["status"] == "canceling"
        final = _wait(client, task["task_id"], timeout=5)
        assert final["status"] == "canceled"
        assert "stage failed" not in (final.get("error") or "")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_m4_frozen_run_rejects_empty_discover_params():
    tmp = ROOT / "data" / "_test_w3_m4_guard"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app = create_app(runs_dir=ROOT / "data" / "runs", state_dir=tmp / "state",
                         gui_dir=tmp / "gui", token="w3", test_mode=True)
        client = TestClient(app)
        client.get("/api/session?token=w3")
        run_id = archive_field("m4")
        path = ROOT / "data" / "runs" / run_id / "videos.json"
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        response = client.post("/api/tasks", json={"run_id": run_id, "type": "discover", "params": {}})
        assert response.status_code == 409
        assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_two_process_heartbeat_and_real_exit():
    tmp = ROOT / "data" / "_test_w3_process_heartbeat"
    shutil.rmtree(tmp, ignore_errors=True)
    process = None
    try:
        ready = tmp / "ready"
        task_file = tmp / "task"
        tmp.mkdir(parents=True)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        process = subprocess.Popen([
            sys.executable, str(ROOT / "tests" / "_w3_task_worker.py"),
            "--state", str(tmp / "state"), "--runs", str(tmp / "runs"),
            "--ready", str(ready), "--task", str(task_file),
        ], env=env)
        deadline = time.time() + 10
        while (not ready.exists() or not task_file.exists()) and time.time() < deadline:
            time.sleep(0.05)
        assert ready.exists() and task_file.exists()
        task_id = task_file.read_text(encoding="utf-8")
        first = TaskStore(tmp / "state" / "tasks.sqlite")
        deadline = time.time() + 5
        while time.time() < deadline and first.get(task_id)["status"] == "queued":
            time.sleep(0.05)
        assert first.get(task_id)["status"] == "running"
        # 第二个进程初始化不应中断仍有心跳的任务
        second = TaskStore(tmp / "state" / "tasks.sqlite")
        assert second.get(task_id)["status"] == "running"
        process.kill()
        process.wait(timeout=5)
        # 立即启动第二个 worker（不能手工改心跳），自然等待租约过期
        manager_b = TaskManager(second, tmp / "runs", tmp / "state", stub=True)
        deadline = time.time() + 14
        while time.time() < deadline and second.get(task_id)["status"] != "interrupted":
            time.sleep(0.1)
        assert second.get(task_id)["status"] == "interrupted"
        resumed = manager_b.resume(task_id)
        deadline = time.time() + 6
        while time.time() < deadline and second.get(resumed["task_id"])["status"] != "succeeded":
            time.sleep(0.1)
        assert second.get(resumed["task_id"])["status"] == "succeeded"
        manager_b.shutdown()
    finally:
        if process and process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)


def test_resume_failed_canceled_interrupted_keeps_frozen_videos(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_resume_states"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        run = _frozen_run(tmp)
        before = hashlib.sha256((run.path / "videos.json").read_bytes()).hexdigest()

        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        def no_discover(*args, **kwargs):
            raise AssertionError("frozen discovery was called")

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover_ranking", no_discover)
        monkeypatch.setattr(task_module, "discover", no_discover)
        monkeypatch.setattr(task_module, "fetch_run", lambda *args, **kwargs: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *args, **kwargs: {"count": 1, "usable": 1, "results": []})
        store = app.state.task_store
        for status in ("failed", "canceled", "interrupted"):
            old = store.create(run.path.name, "pipeline",
                               {"mode": "ranking", "source": "ranking", "rid": 0, "limit": 10},
                               f"key-{status}")
            store.update(old["task_id"], status=status)
            resumed = client.post(f"/api/tasks/{old['task_id']}/resume")
            assert resumed.status_code == 200
            final = _wait(client, resumed.json()["task"]["task_id"])
            assert final["status"] == "succeeded"
            assert hashlib.sha256((run.path / "videos.json").read_bytes()).hexdigest() == before
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_concurrent_different_keys_only_one_run():
    tmp = ROOT / "data" / "_test_w3_different_keys"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        app.state.tasks.stub = False
        app.state.tasks.pipeline = lambda task_id, task: time.sleep(0.6)
        results = []
        lock = threading.Lock()

        def create(key, word):
            c = TestClient(app)
            c.get("/api/session?token=w3")
            response = c.post("/api/runs", json={"mode": "keyword", "keyword": word},
                              headers={"Idempotency-Key": key})
            with lock:
                results.append(response.status_code)

        threads = [threading.Thread(target=create, args=("a", "one")),
                   threading.Thread(target=create, args=("b", "two"))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        assert sorted(results) == [200, 409]
        assert len(list((tmp / "runs").glob("*"))) == 1
        assert len(client.get("/api/tasks").json()["tasks"]) == 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_existing_run_duplicate_idempotency_while_running():
    tmp = ROOT / "data" / "_test_w3_existing_running"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        app.state.tasks.stub = False
        app.state.tasks.pipeline = lambda task_id, task: time.sleep(0.6)
        run = Run.create(tmp / "runs", "已有运行", {"mode": "keyword", "keyword": "existing"})
        run.write_json("manifest.json", {"run_id": run.path.name, "mode": "keyword",
                                         "query": {"mode": "keyword", "source": "keyword",
                                                   "keyword": "existing", "limit": 10}})
        run.write_json("videos.json", {"run_id": run.path.name,
                                      "query": {"mode": "keyword", "source": "keyword",
                                                "keyword": "existing", "limit": 10},
                                      "coverage": {"value": "queued"}, "videos": []})
        first = client.post("/api/tasks", json={"run_id": run.path.name, "type": "fetch", "params": {}},
                            headers={"Idempotency-Key": "same-running"})
        assert first.status_code == 200
        task_id = first.json()["task"]["task_id"]
        second = client.post("/api/tasks", json={"run_id": run.path.name, "type": "fetch", "params": {}},
                             headers={"Idempotency-Key": "same-running"})
        assert second.status_code == 200
        assert second.json()["task"]["task_id"] == task_id
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_zero_candidate_failure_is_not_success_and_can_rediscover(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_zero_candidate"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        called = {"discover": 0, "fetch": 0}

        class FakeClient:
            stats = {"requests": 2}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        def failed_discover(client, options):
            called["discover"] += 1
            return {"query": {"keyword": options.keyword, "source": "keyword"},
                    "coverage": {"value": "partial", "stop_reason": "page_failed",
                                 "selected_count": 0},
                    "videos": []}

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover", failed_discover)
        monkeypatch.setattr(task_module, "fetch_run", lambda *args, **kwargs: called.__setitem__("fetch", called["fetch"] + 1))
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "zero"}).json()["task"]
        failed = _wait(client, task["task_id"])
        assert failed["status"] == "failed"
        assert failed["phase"] == "failed"
        assert failed["result"]["requests"] >= 2
        failed_manifest = json.loads((tmp / "runs" / failed["run_id"] / "manifest.json").read_text(encoding="utf-8"))
        failed_discover_exec = [item for item in failed_manifest["executions"] if item["stage"] == "discover"]
        assert failed_discover_exec[-1]["success"] is False
        assert called["discover"] == 1
        assert called["fetch"] == 0
        run = Run(tmp / "runs" / failed["run_id"])
        assert (run.read_json("videos.json") or {}).get("coverage", {}).get("value") == "partial"

        # 恢复时零候选 partial 不能被当作冻结榜单，必须重新发现
        def good_discover(client, options):
            called["discover"] += 1
            return {"query": {"keyword": options.keyword, "source": "keyword"},
                    "coverage": {"value": "complete", "stop_reason": "natural_end",
                                 "selected_count": 1},
                    "videos": [{"bvid": "BV1zero0001", "rank": 1, "title": "ok"}]}

        monkeypatch.setattr(task_module, "discover", good_discover)
        monkeypatch.setattr(task_module, "fetch_run", lambda *args, **kwargs: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run",
                            lambda *args, **kwargs: {"count": 1, "usable": 1, "results": []})
        resumed = client.post(f"/api/tasks/{task['task_id']}/resume")
        assert resumed.status_code == 200
        final = _wait(client, resumed.json()["task"]["task_id"])
        assert final["status"] == "succeeded"
        assert called["discover"] >= 2
        assert (run.read_json("videos.json") or {}).get("videos")[0]["bvid"] == "BV1zero0001"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_failed_fetch_has_execution_record(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_failed_execution"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        def fake_discover(client, options):
            return {"query": {"keyword": options.keyword, "source": "keyword"},
                    "coverage": {"value": "complete", "stop_reason": "natural_end", "selected_count": 1},
                    "videos": [{"bvid": "BV1fail00001", "rank": 1}]}

        def failing_fetch(*args, **kwargs):
            raise RuntimeError("fetch exploded")

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover", fake_discover)
        monkeypatch.setattr(task_module, "fetch_run", failing_fetch)
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "fetchfail"}).json()["task"]
        final = _wait(client, task["task_id"])
        assert final["status"] == "failed"
        run = Run(tmp / "runs" / final["run_id"])
        manifest = run.read_json("manifest.json")
        fetch = [item for item in manifest["executions"] if item["stage"] == "fetch"]
        assert fetch and fetch[-1]["success"] is False
        assert "fetch exploded" in fetch[-1]["error"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_unfrozen_run_inherits_all_query_fields():
    tmp = ROOT / "data" / "_test_w3_inherit_query"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp, stub=True)
        run = Run.create(tmp / "runs", "继承", {"mode": "keyword", "keyword": "inherit",
                                                  "days": 7, "limit": 2})
        query = {"mode": "keyword", "source": "keyword", "keyword": "inherit",
                 "days": 7, "limit": 2}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query})
        run.write_json("videos.json", {"query": query, "coverage": {"value": "queued"},
                                      "videos": []})
        first = client.post("/api/tasks", json={"run_id": run.path.name, "type": "discover",
                                                "params": {"mode": "keyword"}},
                            headers={"Idempotency-Key": "inherit-one"})
        assert first.status_code == 200
        params = first.json()["task"]["params"]
        assert params["days"] == 7 and params["limit"] == 2 and params["keyword"] == "inherit"
        conflict = client.post("/api/tasks", json={"run_id": run.path.name, "type": "discover",
                                                   "params": {"keyword": "inherit", "days": 60, "limit": 5}},
                               headers={"Idempotency-Key": "inherit-two"})
        assert conflict.status_code == 400
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_cancel_at_success_boundary_finishes_canceled():
    tmp = ROOT / "data" / "_test_w3_boundary"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        app.state.tasks.stub = False
        app.state.tasks.pipeline = lambda task_id, task: None
        store = app.state.task_store
        original = store.finish

        def finish_with_cancel(task_id, status, phase, **kwargs):
            if status == "succeeded":
                store.cancel(task_id)
            return original(task_id, status, phase, **kwargs)

        store.finish = finish_with_cancel
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "boundary"}).json()["task"]
        final = _wait(client, task["task_id"])
        assert final["status"] == "canceled"
        assert client.get("/api/state/limits").json()["active_tasks"] == 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_discover_stop_records_failed_execution(monkeypatch):
    import bili_radar.web.tasks as task_module
    from bili_radar.limits import StopSignal

    tmp = ROOT / "data" / "_test_w3_discover_record"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover", lambda client, options: (_ for _ in ()).throw(
            StopSignal("blocked", "platform blocked")))
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "discover-stop"}).json()["task"]
        final = _wait(client, task["task_id"])
        assert final["status"] == "failed"
        run = Run(tmp / "runs" / final["run_id"])
        manifest = run.read_json("manifest.json")
        discover = [item for item in manifest["executions"] if item["stage"] == "discover"]
        assert discover and discover[-1]["success"] is False
        assert "discover" in manifest["stages"], manifest
        assert manifest["stages"]["discover"].get("stopped") == "blocked", manifest["stages"]
        assert (run.path / "discovery" / "stopped.json").is_file()
        cli = subprocess.run([sys.executable, "-m", "bili_radar", "report",
                              "--run-dir", run.path.name, "--runs-dir", str(tmp / "runs"),
                              "--format", "md", "--quiet"],
                             cwd=ROOT, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=30)
        assert cli.returncode == 2
        cli_jobs = subprocess.run([sys.executable, "-m", "bili_radar", "analyze",
                                   "--run-dir", run.path.name, "--runs-dir", str(tmp / "runs"),
                                   "--emit-jobs", "--quiet"],
                                  cwd=ROOT, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=30)
        assert cli_jobs.returncode == 2
        assert not (run.path / "report.md").exists()
        assert not list((run.path / "analysis" / "jobs").glob("*.final.md"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _http_json(url, *, method="GET", token="", payload=None):
    import urllib.request
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("X-Bili-Radar-Token", token)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def test_real_web_service_exit_and_immediate_restart():
    import socket
    import urllib.request

    tmp = ROOT / "data" / "_test_w3_web_restart"
    shutil.rmtree(tmp, ignore_errors=True)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    processes = []
    try:
        tmp.mkdir(parents=True)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)

        def start(mode):
            process = subprocess.Popen([
                sys.executable, str(ROOT / "tests" / "_w3_web_server.py"),
                "--port", str(port), "--state", str(tmp / "state"),
                "--runs", str(tmp / "runs"), "--gui", str(tmp / "gui"), "--mode", mode,
            ], env=env)
            deadline = time.time() + 15
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as response:
                        if response.status == 200:
                            return process
                except Exception:
                    time.sleep(0.05)
            process.kill()
            raise AssertionError("web service did not start")

        first = start("hold")
        processes.append(first)
        created = _http_json(f"http://127.0.0.1:{port}/api/runs", method="POST",
                             token="w3-test", payload={"mode": "keyword", "keyword": "restart"})
        task_id = created["task"]["task_id"]
        deadline = time.time() + 6
        while time.time() < deadline:
            task = _http_json(f"http://127.0.0.1:{port}/api/tasks/{task_id}", token="w3-test")
            if task["status"] == "running":
                break
            time.sleep(0.05)
        assert task["status"] == "running"
        first.kill()
        first.wait(timeout=5)

        second = start("fast")
        processes.append(second)
        # 不手工修改心跳；等待服务内 reaper 自然回收
        deadline = time.time() + 15
        while time.time() < deadline:
            old = _http_json(f"http://127.0.0.1:{port}/api/tasks/{task_id}", token="w3-test")
            if old["status"] == "interrupted":
                break
            time.sleep(0.2)
        assert old["status"] == "interrupted"
        resumed = _http_json(f"http://127.0.0.1:{port}/api/tasks/{task_id}/resume",
                             method="POST", token="w3-test")
        new_id = resumed["task"]["task_id"]
        deadline = time.time() + 8
        while time.time() < deadline:
            new = _http_json(f"http://127.0.0.1:{port}/api/tasks/{new_id}", token="w3-test")
            if new["status"] == "succeeded":
                break
            time.sleep(0.1)
        assert new["status"] == "succeeded"
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)


def test_queued_placeholder_cannot_be_treated_as_empty(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_placeholder"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        run = Run.create(tmp / "runs", "占位", {"mode": "keyword", "keyword": "placeholder"})
        query = {"mode": "keyword", "source": "keyword", "keyword": "placeholder", "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query})
        run.write_json("videos.json", {"query": query, "coverage": {"value": "queued"},
                                      "videos": []})

        class FakeClient:
            stats = {"requests": 0}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        task = client.post("/api/tasks", json={"run_id": run.path.name, "type": "fetch"}).json()["task"]
        final = _wait(client, task["task_id"])
        assert final["status"] == "failed"
        assert final["phase"] == "failed"
        assert "尚未完成发现" in final["error"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_old_success_execution_does_not_mask_new_fetch_failure(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_old_success"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        def fake_discover(client, options):
            return {"query": {"keyword": options.keyword, "source": "keyword"},
                    "coverage": {"value": "complete", "stop_reason": "natural_end",
                                 "selected_count": 1},
                    "videos": [{"bvid": "BV1oldsuccess", "rank": 1}]}

        def good_fetch(*args, **kwargs):
            return {"count": 1, "material_count": 1}

        def good_transcribe(*args, **kwargs):
            return {"count": 1, "usable": 1, "results": []}

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover", fake_discover)
        monkeypatch.setattr(task_module, "fetch_run", good_fetch)
        monkeypatch.setattr(task_module, "transcribe_run", good_transcribe)
        first = client.post("/api/runs", json={"mode": "keyword", "keyword": "old-success"}).json()["task"]
        assert _wait(client, first["task_id"])["status"] == "succeeded"
        run_id = first["run_id"]

        def bad_fetch(*args, **kwargs):
            raise RuntimeError("second fetch failed")

        monkeypatch.setattr(task_module, "fetch_run", bad_fetch)
        second = client.post("/api/tasks", json={"run_id": run_id, "type": "fetch"}).json()["task"]
        final = _wait(client, second["task_id"])
        assert final["status"] == "failed"
        manifest = Run(tmp / "runs" / run_id).read_json("manifest.json")
        fetch = [item for item in manifest["executions"] if item["stage"] == "fetch"]
        assert fetch[-1]["success"] is False
        assert any(item["success"] is True for item in fetch[:-1])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_resume_clears_stop_marker_and_cli_can_emit_jobs(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_stop_marker"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        calls = {"discover": 0}

        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        def stopped_discover(client, options):
            calls["discover"] += 1
            return {"query": {"keyword": options.keyword, "source": "keyword"},
                    "coverage": {"value": "partial", "stop_reason": "budget_exhausted",
                                 "selected_count": 0},
                    "videos": []}

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover", stopped_discover)
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "stop-marker"}).json()["task"]
        failed = _wait(client, task["task_id"])
        assert failed["status"] == "failed"
        run = Run(tmp / "runs" / failed["run_id"])
        assert (run.path / "discovery" / "stopped.json").is_file()

        def good_discover(client, options):
            calls["discover"] += 1
            return {"query": {"keyword": options.keyword, "source": "keyword"},
                    "coverage": {"value": "complete", "stop_reason": "natural_end",
                                 "selected_count": 1},
                    "videos": [{"bvid": "BV1marker001", "rank": 1, "title": "resume"}]}

        monkeypatch.setattr(task_module, "discover", good_discover)
        monkeypatch.setattr(task_module, "fetch_run", lambda *args, **kwargs: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *args, **kwargs: {"count": 1, "usable": 1, "results": []})
        resumed = client.post(f"/api/tasks/{task['task_id']}/resume")
        assert resumed.status_code == 200
        final = _wait(client, resumed.json()["task"]["task_id"])
        assert final["status"] == "succeeded"
        assert not (run.path / "discovery" / "stopped.json").exists()
        assert list((run.path / "discovery" / "stopped-history").glob("*.json"))
        manifest = run.read_json("manifest.json")
        assert "stopped" not in manifest["stages"]["discover"], manifest["stages"]["discover"]
        assert manifest["stages"]["discover"].get("recovered_at")

        cli = subprocess.run([sys.executable, "-m", "bili_radar", "analyze",
                              "--run-dir", run.path.name, "--runs-dir", str(tmp / "runs"),
                              "--emit-jobs", "--quiet"],
                             cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        assert cli.returncode == 0, cli.stderr
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_partial_frozen_recovery_clears_stop_but_keeps_partial(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_partial_stop"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        run = Run.create(tmp / "runs", "部分恢复", {"mode": "ranking", "rid": 0})
        query = {"mode": "ranking", "source": "ranking", "rid": 0, "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query,
                                         "stages": {"discover": {"coverage": "partial", "stopped": "budget_exhausted"}}})
        run.write_json("videos.json", {"query": query,
                                      "coverage": {"value": "partial", "stop_reason": "budget_exhausted",
                                                   "selected_count": 1},
                                      "videos": [{"bvid": "BV1624BD3A64", "rank": 1, "title": "视频样本 D3A64", "author": "样本作者 7eef1", "duration_s": 356}]})
        run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})
        before = hashlib.sha256((run.path / "videos.json").read_bytes()).hexdigest()

        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover_ranking", lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("partial frozen discovery rerun")))
        monkeypatch.setattr(task_module, "discover", lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("partial frozen discovery rerun")))
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {"count": 1, "usable": 1, "results": []})
        old = app.state.task_store.create(run.path.name, "pipeline", query, "partial-old")
        app.state.task_store.update(old["task_id"], status="failed")
        resumed = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert resumed.status_code == 200
        final = _wait(client, resumed.json()["task"]["task_id"])
        assert final["status"] == "succeeded"
        assert not (run.path / "discovery" / "stopped.json").exists()
        assert hashlib.sha256((run.path / "videos.json").read_bytes()).hexdigest() == before
        assert run.read_json("videos.json")["coverage"]["value"] == "partial"
        manifest = run.read_json("manifest.json")
        discover = [item for item in manifest["executions"] if item["stage"] == "discover"]
        assert discover[-1]["success"] is True
        assert discover[-1].get("reused_frozen") is True
        assert final["result"]["status"] == "partial"
        _prepare_analysis_inputs(run)
        _run_cli_analysis(run, tmp)

        failed_old = app.state.task_store.create(run.path.name, "pipeline", query, "partial-blocked")
        app.state.task_store.update(failed_old["task_id"], status="failed")
        LimitStore(tmp / "state" / "limits.json").mark_stopped("daily_budget")
        blocked = client.post(f"/api/tasks/{failed_old['task_id']}/resume")
        assert blocked.status_code == 409
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_ranking_budget_exception_writes_stop_and_failed_execution(monkeypatch):
    import bili_radar.web.tasks as task_module
    from bili_radar.http import BudgetExceeded

    tmp = ROOT / "data" / "_test_w3_ranking_budget"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        class FakeClient:
            stats = {"requests": 0}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover_ranking", lambda *a, **k: (_ for _ in ()).throw(
            BudgetExceeded("ranking budget exceeded")))
        task = client.post("/api/runs", json={"mode": "ranking", "rid": 0, "limit": 10}).json()["task"]
        final = _wait(client, task["task_id"])
        assert final["status"] == "failed"
        run = Run(tmp / "runs" / final["run_id"])
        assert (run.path / "discovery" / "stopped.json").is_file()
        manifest = run.read_json("manifest.json")
        discover = [item for item in manifest["executions"] if item["stage"] == "discover"]
        assert discover and discover[-1]["success"] is False

        def good_ranking(client, options):
            return {"query": {"source": "ranking", "rid": 0, "snapshot_id": "recover-snap"},
                    "ranking": {}, "coverage": {"value": "complete", "selected_count": 1},
                    "videos": [{"bvid": "BV1rankrec01", "rank": 1}]}

        monkeypatch.setattr(task_module, "discover_ranking", good_ranking)
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {"count": 1, "usable": 1, "results": []})
        resumed = client.post(f"/api/tasks/{task['task_id']}/resume")
        assert resumed.status_code == 200
        recovered = _wait(client, resumed.json()["task"]["task_id"])
        assert recovered["status"] == "succeeded", recovered.get("error")
        assert not (run.path / "discovery" / "stopped.json").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_source_conflict_rejected():
    tmp = ROOT / "data" / "_test_w3_source"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        assert client.post("/api/runs", json={"mode": "keyword", "keyword": "x",
                                              "source": "ranking"}).status_code == 400
        run = Run.create(tmp / "runs", "源", {"mode": "keyword", "keyword": "x"})
        query = {"mode": "keyword", "source": "keyword", "keyword": "x", "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query})
        run.write_json("videos.json", {"query": query, "coverage": {"value": "queued"}, "videos": []})
        assert client.post("/api/tasks", json={"run_id": run.path.name, "type": "discover",
                                               "params": {"source": "ranking"}}).status_code == 400
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_cancel_preserves_partial_result_and_requests(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_cancel_result"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        def discover(client, options):
            client.stats["requests"] += 1
            return {"query": {"keyword": options.keyword, "source": "keyword"},
                    "coverage": {"value": "complete", "stop_reason": "natural_end",
                                 "selected_count": 1},
                    "videos": [{"bvid": "BV1cancel001", "rank": 1}]}

        def slow_fetch(client, run, options, log=None):
            client.stats["requests"] += 1
            time.sleep(0.5)
            return {"count": 1, "material_count": 1}

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover", discover)
        monkeypatch.setattr(task_module, "fetch_run", slow_fetch)
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "cancel-result"}).json()["task"]
        deadline = time.time() + 5
        while time.time() < deadline and client.get(f"/api/tasks/{task['task_id']}").json()["phase"] != "fetch":
            time.sleep(0.02)
        assert client.post(f"/api/tasks/{task['task_id']}/cancel").status_code == 200
        final = _wait(client, task["task_id"])
        assert final["status"] == "canceled"
        assert final["result"]["selected"] == 1
        assert final["result"]["requests"] >= 2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_partial_fetch_result_is_partial_and_retryable(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_partial_result"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover", lambda client, options: {
            "query": {"keyword": options.keyword, "source": "keyword"},
            "coverage": {"value": "complete", "stop_reason": "natural_end", "selected_count": 2},
            "videos": [{"bvid": "BV1ok000001", "rank": 1}, {"bvid": "BV1bad00001", "rank": 2}]})
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {
            "count": 2, "material_count": 1, "status": {"ok": 1, "failed": 1},
            "results": [{"bvid": "BV1ok000001", "status": "ok"},
                        {"bvid": "BV1bad00001", "status": "failed", "error": "network"}]})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {
            "count": 2, "usable": 1, "results": [
                {"bvid": "BV1ok000001", "status": "ok"},
                {"bvid": "BV1bad00001", "status": "failed", "reason": "asr"}]})
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "partial"}).json()["task"]
        final = _wait(client, task["task_id"])
        assert final["status"] == "succeeded"
        assert final["result"]["status"] == "partial"
        stages = {item["stage"] for item in final["result"]["retryable"]}
        assert "fetch" in stages and "transcribe" in stages
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_discover_cancel_after_result_records_execution_and_stop(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_discover_cancel_record"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        def slow_budget_discover(client, options):
            time.sleep(0.3)
            return {"query": {"keyword": options.keyword, "source": "keyword"},
                    "coverage": {"value": "partial", "stop_reason": "budget_exhausted",
                                 "selected_count": 0},
                    "videos": []}

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover", slow_budget_discover)
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "cancel-discover"}).json()["task"]
        time.sleep(0.1)
        client.post(f"/api/tasks/{task['task_id']}/cancel")
        final = _wait(client, task["task_id"])
        assert final["status"] == "canceled"
        run = Run(tmp / "runs" / final["run_id"])
        manifest = run.read_json("manifest.json")
        discover = [item for item in manifest["executions"] if item["stage"] == "discover"]
        assert discover and discover[-1]["success"] is False
        stopped = run.read_json("discovery/stopped.json")
        assert stopped["reason"] == "budget_exhausted"
        for command in (["report", "--format", "md"], ["analyze", "--emit-jobs"]):
            cli = subprocess.run([sys.executable, "-m", "bili_radar", *command,
                                  "--run-dir", run.path.name, "--runs-dir", str(tmp / "runs"),
                                  "--quiet"],
                                 cwd=ROOT, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=30)
            assert cli.returncode == 2
        assert not (run.path / "report.md").exists()
        assert not list((run.path / "analysis" / "jobs").glob("*.final.md"))

        def good_discover(client, options):
            return {"query": {"keyword": options.keyword, "source": "keyword"},
                    "coverage": {"value": "complete", "stop_reason": "natural_end",
                                 "selected_count": 1},
                    "videos": [{"bvid": "BV1624BD3A64", "rank": 1}]}

        monkeypatch.setattr(task_module, "discover", good_discover)
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {"count": 1, "usable": 1, "results": []})
        resumed = client.post(f"/api/tasks/{task['task_id']}/resume")
        assert resumed.status_code == 200
        recovered = _wait(client, resumed.json()["task"]["task_id"])
        assert recovered["status"] == "succeeded"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_discover_cancel_normal_result_recorded_and_resumable(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_discover_cancel_normal"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        def slow_discover(client, options):
            time.sleep(0.3)
            return {"query": {"keyword": options.keyword, "source": "keyword"},
                    "coverage": {"value": "complete", "stop_reason": "natural_end",
                                 "selected_count": 1},
                    "videos": [{"bvid": "BV1624BD3A64", "rank": 1, "title": "视频样本 D3A64", "author": "样本作者 7eef1", "duration_s": 356}]}

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover", slow_discover)
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {"count": 1, "usable": 1, "results": []})
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "cancel-normal"}).json()["task"]
        time.sleep(0.1)
        client.post(f"/api/tasks/{task['task_id']}/cancel")
        final = _wait(client, task["task_id"])
        assert final["status"] == "canceled"
        run = Run(tmp / "runs" / final["run_id"])
        manifest = run.read_json("manifest.json")
        discover = [item for item in manifest["executions"] if item["stage"] == "discover"]
        assert discover and discover[-1]["success"] is True
        assert not (run.path / "discovery" / "stopped.json").exists()

        resumed = client.post(f"/api/tasks/{task['task_id']}/resume")
        assert resumed.status_code == 200
        recovered = _wait(client, resumed.json()["task"]["task_id"])
        assert recovered["status"] == "succeeded"
        manifest = run.read_json("manifest.json")
        discover = [item for item in manifest["executions"] if item["stage"] == "discover"]
        assert discover[-1]["success"] is True and discover[-1].get("reused_frozen") is True
        _prepare_analysis_inputs(run)
        _run_cli_analysis(run, tmp)
        cli = subprocess.run([sys.executable, "-m", "bili_radar", "analyze",
                              "--run-dir", run.path.name, "--runs-dir", str(tmp / "runs"),
                              "--emit-jobs", "--quiet"],
                             cwd=ROOT, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=30)
        assert cli.returncode == 0, cli.stderr
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_success_commit_failure_keeps_stop_and_cli_rejects(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_commit_failure"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        run = Run.create(tmp / "runs", "提交失败", {"mode": "ranking", "rid": 0})
        query = {"mode": "ranking", "source": "ranking", "rid": 0, "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query,
                                         "stages": {"discover": {"stopped": "budget_exhausted"}}})
        run.write_json("videos.json", {"query": query,
                                      "coverage": {"value": "partial", "stop_reason": "budget_exhausted",
                                                   "selected_count": 1},
                                      "videos": [{"bvid": "BV1commitfail", "rank": 1}]})
        run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})

        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {"count": 1, "usable": 1, "results": []})
        old = app.state.task_store.create(run.path.name, "pipeline", query, "commit-old")
        app.state.task_store.update(old["task_id"], status="failed")
        original_finish = app.state.task_store.finish

        def fail_success(*args, **kwargs):
            if len(args) > 1 and args[1] == "succeeded":
                raise RuntimeError("sqlite commit failed")
            return original_finish(*args, **kwargs)

        monkeypatch.setattr(app.state.task_store, "finish", fail_success)
        resumed = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert resumed.status_code == 200
        final = _wait(client, resumed.json()["task"]["task_id"])
        assert final["status"] == "failed"
        assert (run.path / "discovery" / "stopped.json").is_file()
        assert (run.path / "discovery" / "recovery-pending.json").is_file()
        cli = subprocess.run([sys.executable, "-m", "bili_radar", "report",
                              "--run-dir", run.path.name, "--runs-dir", str(tmp / "runs"),
                              "--format", "md", "--quiet"],
                             cwd=ROOT, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=30)
        assert cli.returncode == 2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_stop_history_write_failure_keeps_stop(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_history_failure"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        run = Run.create(tmp / "runs", "历史失败", {"mode": "keyword", "keyword": "history"})
        query = {"mode": "keyword", "source": "keyword", "keyword": "history", "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query,
                                         "stages": {"discover": {"stopped": "budget_exhausted"}}})
        run.write_json("videos.json", {"query": query,
                                      "coverage": {"value": "partial", "stop_reason": "budget_exhausted",
                                                   "selected_count": 1},
                                      "videos": [{"bvid": "BV1histfail", "rank": 1}]})
        run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})
        original_write_text = Path.write_text
        history_writes = []

        def fail_history(self, data, *args, **kwargs):
            if self.parent.name == "stopped-history":
                history_writes.append(str(self))
                raise OSError("history disk full")
            return original_write_text(self, data, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", fail_history)

        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {"count": 1, "usable": 1, "results": []})
        old = app.state.task_store.create(run.path.name, "pipeline", query, "history-old")
        app.state.task_store.update(old["task_id"], status="failed")
        resumed = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert resumed.status_code == 200
        final = _wait(client, resumed.json()["task"]["task_id"])
        assert final["status"] == "failed"
        assert (run.path / "discovery" / "stopped.json").is_file()
        assert len(history_writes) == 1
        assert "stopped-history" in history_writes[0]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_manifest_cleanup_failure_keeps_stop(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_manifest_failure"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        run = Run.create(tmp / "runs", "清单失败", {"mode": "keyword", "keyword": "manifest"})
        query = {"mode": "keyword", "source": "keyword", "keyword": "manifest", "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query,
                                         "stages": {"discover": {"stopped": "budget_exhausted"}}})
        run.write_json("videos.json", {"query": query,
                                      "coverage": {"value": "partial", "stop_reason": "budget_exhausted",
                                                   "selected_count": 1},
                                      "videos": [{"bvid": "BV1manfail", "rank": 1}]})
        run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})

        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {"count": 1, "usable": 1, "results": []})
        old = app.state.task_store.create(run.path.name, "pipeline", query, "manifest-old")
        app.state.task_store.update(old["task_id"], status="failed")
        original_write = task_module.Run.write_json

        hits = []

        def fail_manifest(self, name, data):
            if (name == "manifest.json" and isinstance(data, dict)
                    and (data.get("stages") or {}).get("discover", {}).get("recovered_at")):
                hits.append(name)
                raise RuntimeError("manifest write failed")
            return original_write(self, name, data)

        monkeypatch.setattr(task_module.Run, "write_json", fail_manifest)
        resumed = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert resumed.status_code == 200
        final = _wait(client, resumed.json()["task"]["task_id"])
        assert final["status"] == "failed"
        assert (run.path / "discovery" / "stopped.json").is_file()
        assert hits == ["manifest.json"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


ANALYSIS_BV = "BV1624BD3A64"
ANALYSIS_TITLE = "视频样本 D3A64"


def _prepare_analysis_inputs(run):
    run.write_json(f"transcripts/{ANALYSIS_BV}.json",
                   {"source": "none", "chars": 0, "coverage": 0.0})
    run.write_json(f"enrich/{ANALYSIS_BV}.json", {
        "stat": {"view": 688819, "like": 14833, "coin": 170, "favorite": 4149,
                 "share": 95, "reply": 262, "danmaku": 219},
        "comments": [], "danmaku": {"total": 0, "peaks": [], "top_tokens": []},
        "sources": {"comments": "empty", "danmaku": "empty"},
    })
    evidence = {
        "bvid": ANALYSIS_BV, "keyword": "AI工具",
        "items": [
            {"id": "E0", "source": "title", "sent_text": ANALYSIS_TITLE,
             "original_text": ANALYSIS_TITLE, "original_span": [0, len(ANALYSIS_TITLE)],
             "redactions": []},
            {"id": "E1", "source": "comment", "sent_text": "找不到信息就喜欢瞎编",
             "original_text": "找不到信息就喜欢瞎编", "original_span": [0, 10],
             "redactions": [], "rpid": 1},
            {"id": "E3", "source": "danmaku", "sent_text": "这也太真实了",
             "original_text": "这也太真实了", "original_span": [0, 6],
             "time_s": 8.0, "page": 1, "redactions": []},
        ],
        "stats": {"items": 3},
    }
    run.write_json(f"evidence/{ANALYSIS_BV}.json", evidence)


def _run_cli_analysis(run, tmp):
    import json
    for args in (
        ["analyze", "--run-dir", run.path.name, "--runs-dir", str(tmp / "runs"),
         "--emit-jobs", "--quiet"],
    ):
        result = subprocess.run([sys.executable, "-m", "bili_radar", *args],
                                cwd=ROOT, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=30)
        assert result.returncode == 0, result.stderr
    vector = json.loads((ROOT / "schemas/vectors/title-only.json").read_text(encoding="utf-8"))
    vector["bvid"] = ANALYSIS_BV
    (run.path / "analysis" / "out").mkdir(parents=True, exist_ok=True)
    (run.path / "analysis" / "out" / f"{ANALYSIS_BV}.json").write_text(
        json.dumps(vector, ensure_ascii=False), encoding="utf-8")
    jobs = list((run.path / "analysis" / "jobs").glob("*.final.md"))
    assert len(jobs) == 1
    collect = subprocess.run([sys.executable, "-m", "bili_radar", "analyze",
                              "--run-dir", run.path.name, "--runs-dir", str(tmp / "runs"),
                              "--collect", "--quiet"],
                             cwd=ROOT, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=30)
    assert collect.returncode == 0, collect.stderr
    assert "通过 1 条" in collect.stdout
    assert "整份拒绝 0 条" in collect.stdout
    assert (run.path / "analysis" / f"{ANALYSIS_BV}.json").is_file()
    report = subprocess.run([sys.executable, "-m", "bili_radar", "report",
                             "--run-dir", run.path.name, "--runs-dir", str(tmp / "runs"),
                             "--format", "md", "--quiet"],
                            cwd=ROOT, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=30)
    assert report.returncode == 0, report.stderr
    text = (run.path / "report.md").read_text(encoding="utf-8")
    a6_lines = [line for line in text.splitlines() if "A6 运行" in line]
    assert a6_lines, text
    assert "无法判定" not in a6_lines[0]
    assert "（目标 ≤300 秒，通过）" in a6_lines[0]
    assert "通过 0 条" not in text


def test_pending_for_other_owner_survives_startup():
    from bili_radar.web.app import create_app as make_app

    tmp = ROOT / "data" / "_test_w3_pending_owner"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = Run.create(tmp / "runs", "pending-owner", {"mode": "keyword", "keyword": "p"})
        run.write_json("manifest.json", {"run_id": run.path.name,
                                         "stages": {"discover": {"stopped": "budget_exhausted"}}})
        run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})
        pending = run.path / "discovery" / "recovery-pending.json"
        pending.write_text(json.dumps({"task_id": "not-in-task-db",
                                       "stop_data": {"reason": "budget_exhausted"},
                                       "stage_backup": {"stopped": "budget_exhausted"}}),
                           encoding="utf-8")
        app = make_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                       gui_dir=tmp / "gui", token="t", test_mode=True)
        assert pending.is_file()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_failed_owner_pending_restores_stop_on_startup():
    from bili_radar.web.app import create_app as make_app
    from bili_radar.web.tasks import TaskStore

    tmp = ROOT / "data" / "_test_w3_pending_restore"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = Run.create(tmp / "runs", "pending-restore", {"mode": "keyword", "keyword": "p"})
        query = {"mode": "keyword", "source": "keyword", "keyword": "p", "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query,
                                         "stages": {"discover": {"stopped": "budget_exhausted"}}})
        store = TaskStore(tmp / "state" / "tasks.sqlite")
        task = store.create(run.path.name, "pipeline", query, "pending-restore")
        store.update(task["task_id"], status="failed")
        pending = run.path / "discovery" / "recovery-pending.json"
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.write_text(json.dumps({"task_id": task["task_id"],
                                       "stop_data": {"reason": "budget_exhausted"},
                                       "stage_backup": {"stopped": "budget_exhausted"}}),
                           encoding="utf-8")
        make_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                 gui_dir=tmp / "gui", token="t", test_mode=True)
        assert not pending.exists()
        assert (run.path / "discovery" / "stopped.json").is_file()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_page_failed_and_cancel_records_failed_execution(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_page_failed_cancel"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        def failed_discover(client, options):
            time.sleep(0.3)
            return {"query": {"keyword": options.keyword, "source": "keyword"},
                    "coverage": {"value": "partial", "stop_reason": "page_failed",
                                 "selected_count": 0},
                    "videos": []}

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover", failed_discover)
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "page-failed"}).json()["task"]
        time.sleep(0.1)
        client.post(f"/api/tasks/{task['task_id']}/cancel")
        final = _wait(client, task["task_id"])
        assert final["status"] == "canceled"
        manifest = Run(tmp / "runs" / final["run_id"]).read_json("manifest.json")
        discover = [item for item in manifest["executions"] if item["stage"] == "discover"]
        assert discover and discover[-1]["success"] is False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_legacy_pending_cleanup_failure_does_not_leave_running(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_pending_failure_loop"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        run = Run.create(tmp / "runs", "pending-loop", {"mode": "keyword", "keyword": "p"})
        query = {"mode": "keyword", "source": "keyword", "keyword": "p", "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query,
                                         "stages": {"discover": {"stopped": "budget_exhausted"}}})
        run.write_json("videos.json", {"query": query,
                                      "coverage": {"value": "partial", "stop_reason": "budget_exhausted",
                                                   "selected_count": 1},
                                      "videos": [{"bvid": "BV1624BD3A64", "rank": 1}]})
        run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})
        class FakeClient:
            stats = {"requests": 1}
            def __init__(self, *args, **kwargs):
                pass
            def close(self):
                pass
        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {"count": 1, "usable": 1, "results": []})
        old = app.state.task_store.create(run.path.name, "pipeline", query, "pending-loop-old")
        app.state.task_store.update(old["task_id"], status="failed")
        original = app.state.tasks._consume_legacy_pending
        monkeypatch.setattr(app.state.tasks, "_consume_legacy_pending",
                            lambda *a, **k: (_ for _ in ()).throw(PermissionError("pending locked")))
        first = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert first.status_code == 200
        failed = _wait(client, first.json()["task"]["task_id"])
        assert failed["status"] == "failed"
        _wait_worker(app.state.tasks)
        assert not app.state.task_store.active(run.path.name)
        assert (run.path / "discovery" / "stopped.json").is_file()

        monkeypatch.setattr(app.state.tasks, "_consume_legacy_pending", original)
        third = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert third.status_code == 200
        recovered = _wait(client, third.json()["task"]["task_id"])
        assert recovered["status"] == "succeeded", recovered.get("error")
        assert not (run.path / "discovery" / "stopped.json").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _run_race_worker(tmp, db, task_id, mode, marker, release, result):
    return subprocess.Popen([sys.executable, str(ROOT / "tests" / "_w3_reap_race.py"),
                             "--db", str(db), "--task", task_id, "--mode", mode,
                             "--marker", str(marker), "--release", str(release),
                             "--result", str(result)], cwd=ROOT)


def test_reaper_cross_process_race_conditions():
    from bili_radar.web.tasks import TaskStore

    tmp = ROOT / "data" / "_test_w3_reap_race2"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        db = tmp / "state" / "tasks.sqlite"
        store = TaskStore(db)
        run = Run.create(tmp / "runs", "race", {"mode": "keyword", "keyword": "race"})
        task = store.create(run.path.name, "pipeline", {}, "race-task")
        store.update(task["task_id"], status="running", worker_id="w-old")
        store.update(task["task_id"], heartbeat_epoch=0)

        # 心跳先拿写锁：回收必须等待；提交后不得回收。
        marker, release, result = tmp / "h.lock", tmp / "h.release", tmp / "h.json"
        hold = _run_race_worker(tmp, db, task["task_id"], "heartbeat", marker, release, result)
        deadline = time.time() + 5
        while time.time() < deadline and not marker.exists():
            time.sleep(0.01)
        assert marker.exists()
        reap = _run_race_worker(tmp, db, task["task_id"], "reap", tmp / "r.lock", release, result)
        time.sleep(0.2)
        release.write_text("go", encoding="utf-8")
        assert hold.wait(timeout=5) == 0
        assert reap.wait(timeout=5) == 0
        assert json.loads(result.read_text(encoding="utf-8"))["ids"] == []
        assert store.get(task["task_id"])["status"] == "running"

        # 成功先拿写锁：回收不得覆盖 succeeded。
        store.update(task["task_id"], status="running", worker_id="w-old")
        store.update(task["task_id"], heartbeat_epoch=0)
        marker2, release2, result2 = tmp / "s.lock", tmp / "s.release", tmp / "s.json"
        hold2 = _run_race_worker(tmp, db, task["task_id"], "success", marker2, release2, result2)
        deadline = time.time() + 5
        while time.time() < deadline and not marker2.exists():
            time.sleep(0.01)
        reap2 = _run_race_worker(tmp, db, task["task_id"], "reap", tmp / "r2.lock", release2, result2)
        time.sleep(0.2)
        release2.write_text("go", encoding="utf-8")
        assert hold2.wait(timeout=5) == 0
        assert reap2.wait(timeout=5) == 0
        assert json.loads(result2.read_text(encoding="utf-8"))["ids"] == []
        assert store.get(task["task_id"])["status"] == "succeeded"

    finally:
        for path in tmp.glob("*.release"):
            path.write_text("go", encoding="utf-8")
        shutil.rmtree(tmp, ignore_errors=True)


def test_pending_three_recovery_sequence(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_pending_three"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        run = Run.create(tmp / "runs", "pending-three", {"mode": "keyword", "keyword": "p"})
        query = {"mode": "keyword", "source": "keyword", "keyword": "p", "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query,
                                         "stages": {"discover": {"stopped": "budget_exhausted"}}})
        run.write_json("videos.json", {"query": query,
                                      "coverage": {"value": "partial", "stop_reason": "budget_exhausted",
                                                   "selected_count": 1},
                                      "videos": [{"bvid": "BV1624BD3A64", "rank": 1}]})
        run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})
        class FakeClient:
            stats = {"requests": 1}
            def __init__(self, *args, **kwargs):
                pass
            def close(self):
                pass
        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {"count": 1, "usable": 1, "results": []})
        old = app.state.task_store.create(run.path.name, "pipeline", query, "three-old")
        app.state.task_store.update(old["task_id"], status="failed")
        real_end = app.state.tasks._end_recovery
        real_restore = app.state.tasks._restore_pending

        def fail_end(*args, **kwargs):
            raise PermissionError("end recovery delete failed")

        monkeypatch.setattr(app.state.tasks, "_end_recovery", fail_end)
        first = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert first.status_code == 200
        first_final = _wait(client, first.json()["task"]["task_id"])
        assert first_final["status"] == "failed"
        pending = run.path / "discovery" / "recovery-pending.json"
        assert (run.path / "discovery" / "stopped.json").is_file()
        assert pending.is_file()

        monkeypatch.setattr(app.state.tasks, "_end_recovery", real_end)

        def fail_restore(*args, **kwargs):
            raise PermissionError("legacy pending delete failed")

        monkeypatch.setattr(app.state.tasks, "_restore_pending", fail_restore)
        second = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert second.status_code == 200
        second_final = _wait(client, second.json()["task"]["task_id"])
        assert second_final["status"] == "failed"
        _wait_worker(app.state.tasks)
        assert not app.state.task_store.active(run.path.name)
        assert pending.is_file()

        monkeypatch.setattr(app.state.tasks, "_restore_pending", real_restore)
        third = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert third.status_code == 200
        third_final = _wait(client, third.json()["task"]["task_id"])
        assert third_final["status"] == "succeeded", third_final.get("error")
        assert not pending.exists()
        assert not (run.path / "discovery" / "stopped.json").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_legacy_reaper_is_detected_by_synchronized_race():
    from bili_radar.web.tasks import TaskStore

    tmp = ROOT / "data" / "_test_w3_legacy_reap2"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        db = tmp / "state" / "tasks.sqlite"
        store = TaskStore(db)
        run = Run.create(tmp / "runs", "legacy", {"mode": "keyword", "keyword": "legacy"})
        task = store.create(run.path.name, "pipeline", {}, "legacy-task")
        store.update(task["task_id"], status="running", worker_id="w-old")
        store.update(task["task_id"], heartbeat_epoch=0)
        marker = tmp / "legacy.lock"
        release = tmp / "legacy.release"
        result = tmp / "legacy.json"
        legacy = _run_race_worker(tmp, db, task["task_id"], "legacy", marker, release, result)
        deadline = time.time() + 5
        while time.time() < deadline and not marker.exists():
            time.sleep(0.01)
        assert marker.exists()
        hold_marker = tmp / "heartbeat.lock"
        hold_release = tmp / "heartbeat.release"
        hold = _run_race_worker(tmp, db, task["task_id"], "heartbeat",
                                hold_marker, hold_release, tmp / "heartbeat.json")
        deadline = time.time() + 5
        while time.time() < deadline and not hold_marker.exists():
            time.sleep(0.01)
        assert hold_marker.exists()
        release.write_text("go", encoding="utf-8")
        hold_release.write_text("go", encoding="utf-8")
        assert hold.wait(timeout=5) == 0
        assert legacy.wait(timeout=5) == 0
        assert json.loads(result.read_text(encoding="utf-8"))["ids"] == [task["task_id"]]
    finally:
        for path in tmp.glob("*.release"):
            path.write_text("go", encoding="utf-8")
        shutil.rmtree(tmp, ignore_errors=True)


def test_success_is_not_published_before_pending_cleanup(monkeypatch):
    import threading
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_success_publish"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        run = Run.create(tmp / "runs", "publish", {"mode": "keyword", "keyword": "p"})
        query = {"mode": "keyword", "source": "keyword", "keyword": "p", "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query,
                                         "stages": {"discover": {"stopped": "budget_exhausted"}}})
        run.write_json("videos.json", {"query": query,
                                      "coverage": {"value": "partial", "stop_reason": "budget_exhausted",
                                                   "selected_count": 1},
                                      "videos": [{"bvid": "BV1624BD3A64", "rank": 1}]})
        run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})
        class FakeClient:
            stats = {"requests": 1}
            def __init__(self, *args, **kwargs):
                pass
            def close(self):
                pass
        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {"count": 1, "usable": 1, "results": []})
        old = app.state.task_store.create(run.path.name, "pipeline", query, "publish-old")
        app.state.task_store.update(old["task_id"], status="failed")
        entered = threading.Event()
        release = threading.Event()
        original = app.state.tasks._end_recovery

        def blocked_end(*args, **kwargs):
            entered.set()
            assert release.wait(timeout=5)
            return original(*args, **kwargs)

        monkeypatch.setattr(app.state.tasks, "_end_recovery", blocked_end)
        resumed = client.post(f"/api/tasks/{old['task_id']}/resume",
                              headers={"idempotency-key": "finalizing-resume"})
        assert resumed.status_code == 200
        new_id = resumed.json()["task"]["task_id"]
        assert entered.wait(timeout=5)
        snapshot = client.get(f"/api/tasks/{new_id}").json()
        assert snapshot["status"] == "running"
        listed = client.get("/api/tasks").json()["tasks"]
        assert next(item for item in listed if item["task_id"] == new_id)["status"] == "running"
        assert (run.path / "discovery" / "recovery-pending.json").is_file()
        release.set()
        final = _wait(client, new_id)
        assert final["status"] == "succeeded", final.get("error")
        assert not (run.path / "discovery" / "recovery-pending.json").exists()
        assert not (run.path / "discovery" / "stopped.json").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_real_pending_delete_failures_then_third_recovery(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_real_pending_three"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        run = Run.create(tmp / "runs", "real-pending", {"mode": "keyword", "keyword": "p"})
        query = {"mode": "keyword", "source": "keyword", "keyword": "p", "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query,
                                         "stages": {"discover": {"stopped": "budget_exhausted"}}})
        run.write_json("videos.json", {"query": query,
                                      "coverage": {"value": "partial", "stop_reason": "budget_exhausted",
                                                   "selected_count": 1},
                                      "videos": [{"bvid": "BV1624BD3A64", "rank": 1}]})
        run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})
        class FakeClient:
            stats = {"requests": 1}
            def __init__(self, *args, **kwargs):
                pass
            def close(self):
                pass
        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {"count": 1, "usable": 1, "results": []})
        old = app.state.task_store.create(run.path.name, "pipeline", query, "real-three-old")
        app.state.task_store.update(old["task_id"], status="failed")
        pending = run.path / "discovery" / "recovery-pending.json"
        real_unlink = Path.unlink
        hits = []
        def fail_pending_unlink(self, *args, **kwargs):
            if self.name == "recovery-pending.json":
                hits.append(str(self))
                raise PermissionError("pending locked")
            return real_unlink(self, *args, **kwargs)
        monkeypatch.setattr(Path, "unlink", fail_pending_unlink)
        first = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert first.status_code == 200
        first_final = _wait(client, first.json()["task"]["task_id"])
        assert first_final["status"] == "failed"
        assert pending.is_file()
        assert (run.path / "discovery" / "stopped.json").is_file()
        second = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert second.status_code == 200
        second_final = _wait(client, second.json()["task"]["task_id"])
        assert second_final["status"] == "failed"
        assert pending.is_file()
        _wait_worker(app.state.tasks)
        assert not app.state.task_store.active(run.path.name)
        assert len(hits) == 2

        monkeypatch.setattr(Path, "unlink", real_unlink)
        third = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert third.status_code == 200
        third_final = _wait(client, third.json()["task"]["task_id"])
        assert third_final["status"] == "succeeded"
        assert not pending.exists()
        assert not (run.path / "discovery" / "stopped.json").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_finalizing_marker_blocks_cli_before_success(monkeypatch):
    import threading
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_finalizing_gap"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _client(tmp)
        run = Run.create(tmp / "runs", "finalizing", {"mode": "keyword", "keyword": "p"})
        query = {"mode": "keyword", "source": "keyword", "keyword": "p", "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query,
                                         "stages": {"discover": {"stopped": "budget_exhausted"}}})
        run.write_json("videos.json", {"query": query,
                                      "coverage": {"value": "partial", "stop_reason": "budget_exhausted",
                                                   "selected_count": 1},
                                      "videos": [{"bvid": "BV1624BD3A64", "rank": 1}]})
        run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})
        class FakeClient:
            stats = {"requests": 1}
            def __init__(self, *args, **kwargs):
                pass
            def close(self):
                pass
        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "fetch_run", lambda *a, **k: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *a, **k: {"count": 1, "usable": 1, "results": []})
        old = app.state.task_store.create(run.path.name, "pipeline", query, "finalizing-old")
        app.state.task_store.update(old["task_id"], status="failed")
        entered = threading.Event()
        release = threading.Event()
        real_finish = app.state.task_store.finish

        def blocked_finish(*args, **kwargs):
            if len(args) > 1 and args[1] == "succeeded":
                entered.set()
                assert release.wait(timeout=5)
            return real_finish(*args, **kwargs)

        monkeypatch.setattr(app.state.task_store, "finish", blocked_finish)
        resumed = client.post(f"/api/tasks/{old['task_id']}/resume")
        assert resumed.status_code == 200
        new_id = resumed.json()["task"]["task_id"]
        assert entered.wait(timeout=5)
        assert client.get(f"/api/tasks/{new_id}").json()["status"] == "running"
        listed = client.get("/api/tasks").json()["tasks"]
        assert next(item for item in listed if item["task_id"] == new_id)["status"] == "running"
        assert (run.path / "discovery" / "recovery-finalizing.json").is_file()
        cli = subprocess.run([sys.executable, "-m", "bili_radar", "report",
                              "--run-dir", run.path.name, "--runs-dir", str(tmp / "runs"),
                              "--format", "md", "--quiet"],
                             cwd=ROOT, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=30)
        assert cli.returncode == 2
        release.set()
        assert _wait(client, new_id)["status"] == "succeeded"
        assert not (run.path / "discovery" / "recovery-finalizing.json").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_startup_survives_busy_finalizing_file(monkeypatch):
    from bili_radar.web.app import create_app as make_app
    from bili_radar.web.tasks import TaskStore

    tmp = ROOT / "data" / "_test_w3_finalizing_busy"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        run = Run.create(tmp / "runs", "busy", {"mode": "keyword", "keyword": "p"})
        query = {"mode": "keyword", "source": "keyword", "keyword": "p", "limit": 10}
        run.write_json("manifest.json", {"run_id": run.path.name, "query": query,
                                         "stages": {"discover": {"stopped": "budget_exhausted"}}})
        run.write_json("discovery/stopped.json", {"reason": "budget_exhausted"})
        store = TaskStore(tmp / "state" / "tasks.sqlite")
        task = store.create(run.path.name, "pipeline", query, "busy-old")
        store.update(task["task_id"], status="failed")
        finalizing = run.path / "discovery" / "recovery-finalizing.json"
        finalizing.write_text(json.dumps({"task_id": task["task_id"],
                                          "stop_data": {"reason": "budget_exhausted"},
                                          "stage_backup": {"stopped": "budget_exhausted"}}),
                              encoding="utf-8")
        real_unlink = Path.unlink
        def busy_unlink(self, *args, **kwargs):
            if self.name == "recovery-finalizing.json":
                raise PermissionError("file busy")
            return real_unlink(self, *args, **kwargs)
        monkeypatch.setattr(Path, "unlink", busy_unlink)
        app = make_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                       gui_dir=tmp / "gui", token="t", test_mode=True)
        assert finalizing.is_file()
        cli = subprocess.run([sys.executable, "-m", "bili_radar", "report",
                              "--run-dir", run.path.name, "--runs-dir", str(tmp / "runs"),
                              "--format", "md", "--quiet"],
                             cwd=ROOT, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=30)
        assert cli.returncode == 2
        monkeypatch.setattr(Path, "unlink", real_unlink)
        make_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                 gui_dir=tmp / "gui", token="t", test_mode=True)
        assert (run.path / "discovery" / "stopped.json").is_file()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
