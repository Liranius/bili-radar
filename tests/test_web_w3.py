from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
from bili_radar.web.app import create_app


def _app(tmp: Path, *, stub: bool = True):
    app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                     gui_dir=tmp / "gui", token="w3-token", test_mode=True,
                     task_stub=stub)
    client = TestClient(app)
    assert client.get("/api/session?token=w3-token").status_code == 200
    return app, client


def _wait(client: TestClient, task_id: str, timeout: float = 8.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        task = client.get(f"/api/tasks/{task_id}").json()
        if task["status"] in {"succeeded", "failed", "canceled", "interrupted"}:
            return task
        time.sleep(0.05)
    raise AssertionError(f"task timeout: {task_id}")


def test_create_run_idempotency_and_artifacts():
    tmp = ROOT / "data" / "_test_w3_create"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _app(tmp)
        payload = {"mode": "keyword", "keyword": "W3测试", "days": 30, "limit": 10}
        first = client.post("/api/runs", json=payload,
                            headers={"Idempotency-Key": "same-key"})
        assert first.status_code == 200
        run_id = first.json()["run_id"]
        task = _wait(client, first.json()["task"]["task_id"])
        assert task["status"] == "succeeded"
        assert (tmp / "runs" / run_id / "videos.json").is_file()
        r = client.get(f"/api/runs/{run_id}"); assert r.status_code == 200, (r.status_code, r.text); assert r.json()["mode"] == "keyword"
        cli = subprocess.run([sys.executable, "-m", "bili_radar", "metrics",
                              "--run-dir", run_id, "--runs-dir", str(tmp / "runs"),
                              "--gui-dir", str(tmp / "gui"), "--quiet"],
                             cwd=ROOT, capture_output=True, text=True, timeout=30)
        assert cli.returncode == 0, cli.stderr
        cli_metrics = json.loads(cli.stdout)
        assert "numerator" in cli_metrics and "denominator" in cli_metrics
        second = client.post("/api/runs", json=payload,
                             headers={"Idempotency-Key": "same-key"})
        assert second.status_code == 200
        assert second.json()["task"]["task_id"] == first.json()["task"]["task_id"]
        assert second.json()["run_id"] == run_id
        assert client.get(f"/api/tasks/{task['task_id']}").json()["status"] == "succeeded"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_cancel_and_resume_task():
    tmp = ROOT / "data" / "_test_w3_cancel"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _app(tmp)
        response = client.post("/api/runs", json={"mode": "ranking", "rid": 0, "limit": 10})
        task_id = response.json()["task"]["task_id"]
        canceled = client.post(f"/api/tasks/{task_id}/cancel")
        assert canceled.status_code == 200
        assert canceled.json()["status"] in {"canceled", "canceling"}
        assert _wait(client, task_id)["status"] == "canceled"
        resumed = client.post(f"/api/tasks/{task_id}/resume")
        assert resumed.status_code == 200
        new_id = resumed.json()["task"]["task_id"]
        assert new_id != task_id
        assert _wait(client, new_id)["status"] == "succeeded"
        r = client.get(f"/api/runs/{response.json()['run_id']}"); assert r.status_code == 200, (r.status_code, r.text); assert r.json()["mode"] == "ranking"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_task_sse_progress_and_end():
    tmp = ROOT / "data" / "_test_w3_sse"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _app(tmp)
        response = client.post("/api/runs", json={"mode": "keyword", "keyword": "SSE", "limit": 1})
        task_id = response.json()["task"]["task_id"]
        events = []
        with client.stream("GET", f"/api/tasks/{task_id}/events") as stream:
            for line in stream.iter_lines():
                if line.startswith("event:"):
                    events.append(line.split(":", 1)[1].strip())
        assert "progress" in events
        assert events[-1] == "end"
        last_id = 0
        with client.stream("GET", f"/api/tasks/{task_id}/events") as stream:
            for line in stream.iter_lines():
                if line.startswith("id: "):
                    last_id = max(last_id, int(line[4:]))
        replay = []
        with client.stream("GET", f"/api/tasks/{task_id}/events", headers={"Last-Event-ID": str(last_id)}) as stream:
            for line in stream.iter_lines():
                if line.startswith("event:"):
                    replay.append(line.split(":", 1)[1].strip())
        assert replay == ["end"]
        task = client.get(f"/api/tasks/{task_id}").json()
        assert task["status"] == "succeeded"
        assert client.get("/api/state/limits").status_code == 200
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_single_heavy_task_conflict_and_failure_status():
    tmp = ROOT / "data" / "_test_w3_conflict"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _app(tmp)
        first = client.post("/api/runs", json={"mode": "keyword", "keyword": "one"})
        assert first.status_code == 200
        second = client.post("/api/runs", json={"mode": "keyword", "keyword": "two"})
        assert second.status_code == 409
        task_id = first.json()["task"]["task_id"]
        assert _wait(client, task_id)["status"] == "succeeded"

        # 失败状态：注入一个直接抛出业务异常的流水线
        app.state.tasks.stub = False
        app.state.tasks.pipeline = lambda task_id, task: (_ for _ in ()).throw(RuntimeError("offline failure"))
        failed = client.post("/api/runs", json={"mode": "keyword", "keyword": "fail"})
        failed_task = _wait(client, failed.json()["task"]["task_id"])
        assert failed_task["status"] == "failed"
        assert "offline failure" in failed_task["error"]

        from bili_radar.limits import StopSignal
        app.state.tasks.pipeline = lambda task_id, task: (_ for _ in ()).throw(
            StopSignal("blocked", "platform blocked"))
        blocked = client.post("/api/runs", json={"mode": "keyword", "keyword": "blocked"})
        blocked_task = _wait(client, blocked.json()["task"]["task_id"])
        assert blocked_task["status"] == "failed"
        assert blocked_task["phase"] == "blocked"
        assert "platform blocked" in blocked_task["error"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_running_task_interrupted_on_app_start():
    tmp = ROOT / "data" / "_test_w3_interrupted"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _app(tmp)
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "crash"}).json()["task"]
        # 模拟进程退出时任务仍为 running
        store = app.state.task_store
        store.update(task["task_id"], status="running")
        with store._connect() as conn:
            conn.execute("UPDATE tasks SET heartbeat_epoch=0 WHERE task_id=?", (task["task_id"],))
            conn.commit()
        from bili_radar.web.tasks import TaskManager, TaskStore
        task_store = TaskStore(tmp / "state" / "tasks.sqlite")
        TaskManager(task_store, tmp / "runs", tmp / "state", stub=True)
        assert task_store.get(task["task_id"])["status"] in {"interrupted", "succeeded"}
        interrupted = [item for item in task_store.list() if item["status"] == "interrupted"]
        assert interrupted or task_store.get(task["task_id"])["status"] == "succeeded"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_real_pipeline_calls_discover_fetch_transcribe(monkeypatch):
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_real_pipeline"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _app(tmp, stub=False)
        calls = []

        class FakeClient:
            stats = {"requests": 1}

            def __init__(self, *args, **kwargs):
                calls.append("client")

            def close(self):
                calls.append("close")

        def fake_discover(client, options):
            calls.append("discover")
            return {"query": {"keyword": options.keyword},
                    "coverage": {"value": "complete", "selected_count": 1},
                    "videos": [{"bvid": "BV1w3test001", "rank": 1, "title": "fake"}]}

        def fake_fetch(client, run, options, log=None):
            calls.append("fetch")
            run.write_json("enrich/BV1w3test001.json", {"bvid": "BV1w3test001"})
            return {"count": 1, "material_count": 1}

        def fake_transcribe(client, run, options, log=None):
            calls.append("transcribe")
            run.write_json("transcripts/BV1w3test001.json", {"bvid": "BV1w3test001", "status": "ok", "pages": [], "segments": []})
            return {"count": 1}

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover", fake_discover)
        monkeypatch.setattr(task_module, "fetch_run", fake_fetch)
        monkeypatch.setattr(task_module, "transcribe_run", fake_transcribe)
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "真实流水线", "limit": 1}).json()["task"]
        final = _wait(client, task["task_id"], timeout=10)
        assert final["status"] == "succeeded", final
        assert calls.count("discover") == 1 and calls.count("fetch") == 1 and calls.count("transcribe") == 1
        assert (tmp / "runs" / final["run_id"] / "transcripts" / "BV1w3test001.json").is_file()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_invalid_task_parameters():
    tmp = ROOT / "data" / "_test_w3_invalid"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _app(tmp)
        assert client.post("/api/runs", json={"mode": "other"}).status_code == 400
        assert client.post("/api/runs", json={"mode": "keyword", "keyword": "  "}).status_code == 400
        assert client.post("/api/runs", json={"mode": "keyword", "keyword": "x", "days": 0}).status_code == 400
        assert client.post("/api/runs", json={"mode": "ranking", "rid": 0, "limit": 11}).status_code == 400
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_cancel_running_task_does_not_become_success():
    tmp = ROOT / "data" / "_test_w3_cancel_running"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _app(tmp, stub=False)
        app.state.tasks.pipeline = lambda task_id, task: time.sleep(0.5)
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "cancel-running"}).json()["task"]
        deadline = time.time() + 5
        while time.time() < deadline and client.get(f"/api/tasks/{task['task_id']}").json()["status"] != "running":
            time.sleep(0.02)
        assert client.post(f"/api/tasks/{task['task_id']}/cancel").status_code == 200
        time.sleep(0.8)
        assert client.get(f"/api/tasks/{task['task_id']}").json()["status"] == "canceled"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_create_task_for_existing_run_and_idempotency():
    tmp = ROOT / "data" / "_test_w3_existing_task"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        app, client = _app(tmp)
        created = client.post("/api/runs", json={"mode": "keyword", "keyword": "existing"}).json()
        run_id = created["run_id"]
        assert _wait(client, created["task"]["task_id"])["status"] == "succeeded"
        first = client.post("/api/tasks", json={"run_id": run_id, "type": "discover", "params": {}},
                            headers={"Idempotency-Key": "existing-task"})
        assert first.status_code == 200
        task_id = first.json()["task"]["task_id"]
        assert _wait(client, task_id)["status"] == "succeeded"
        second = client.post("/api/tasks", json={"run_id": run_id, "type": "discover", "params": {}},
                             headers={"Idempotency-Key": "existing-task"})
        assert second.status_code == 200
        assert second.json()["task"]["task_id"] == task_id
        assert client.post("/api/tasks", json={"run_id": "../../bad", "type": "discover"}).status_code == 400
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
