from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
from bili_radar.cli import _run_discover  # noqa: E402
from bili_radar.web.app import create_app  # noqa: E402


class FakeLimits:
    def snapshot(self):
        return {"used": 1, "daily_limit": 300}


class FakeCliClient:
    def __init__(self):
        self.stats = {"requests": 2, "retries": 0, "cache_hits": 0,
                      "blocked": 0, "errors": 0, "bytes": 0}
        self.limits = FakeLimits()

    def close(self):
        pass


def _discovery(keyword: str) -> dict:
    return {
        "query": {"keyword": keyword, "source": "keyword", "days": 7, "limit": 2},
        "coverage": {"value": "complete", "stop_reason": "natural_end",
                     "candidate_count": 1, "returned": 1, "selected_count": 1},
        "videos": [{"bvid": "BV1parity001", "rank": 1, "title": "parity"}],
    }


def test_cli_and_gui_discovery_artifact_contract(monkeypatch):
    import bili_radar.cli as cli
    import bili_radar.web.tasks as task_module

    tmp = ROOT / "data" / "_test_w3_cli_parity"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        monkeypatch.setattr(cli, "_make_client", lambda args, log: FakeCliClient())
        monkeypatch.setattr(cli, "discover", lambda client, options, log=None: _discovery(options.keyword))
        args = argparse.Namespace(
            keyword="parity", days=7, limit=2, pages=3, page_size=20, exhaustive=False,
            hot=False, partition=None, runs_dir=str(tmp / "cli-runs"),
            state_dir=str(tmp / "cli-state"), min_interval=0, no_cache=True,
            max_requests=10, daily_limit=300, verbose=False, quiet=True,
        )
        assert _run_discover(args) == 0
        cli_run = next((tmp / "cli-runs").iterdir())

        class FakeClient:
            stats = {"requests": 2}

            def __init__(self, *args, **kwargs):
                pass

            def close(self):
                pass

        monkeypatch.setattr(task_module, "BiliClient", FakeClient)
        monkeypatch.setattr(task_module, "discover",
                            lambda client, options: _discovery(options.keyword))
        monkeypatch.setattr(task_module, "fetch_run", lambda *args, **kwargs: {"count": 1, "material_count": 1})
        monkeypatch.setattr(task_module, "transcribe_run", lambda *args, **kwargs: {"count": 1, "usable": 1, "results": []})
        app = create_app(runs_dir=tmp / "gui-runs", state_dir=tmp / "gui-state",
                         gui_dir=tmp / "gui", token="t", test_mode=True, task_stub=False)
        client = TestClient(app)
        client.get("/api/session?token=t")
        task = client.post("/api/runs", json={"mode": "keyword", "keyword": "parity",
                                             "days": 7, "limit": 2}).json()["task"]
        import time
        deadline = time.time() + 8
        final = None
        while time.time() < deadline:
            final = client.get(f"/api/tasks/{task['task_id']}").json()
            if final["status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.05)
        assert final and final["status"] == "succeeded"
        gui_run = next((tmp / "gui-runs").iterdir())

        for run in (cli_run, gui_run):
            payload = json.loads((run / "videos.json").read_text(encoding="utf-8"))
            assert payload["coverage"]["value"] == "complete"
            assert payload["videos"][0]["bvid"] == "BV1parity001"
            manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
            stage = manifest["stages"]["discover"]
            assert stage["coverage"] == "complete"
            assert stage["stop_reason"] == "natural_end"
            assert stage["selected"] == 1
            execution = next(item for item in manifest["executions"] if item["stage"] == "discover")
            assert execution["success"] is True
            assert execution["duration_s"] >= 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
