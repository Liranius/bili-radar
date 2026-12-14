from __future__ import annotations

from archive_refs import archive_field
import json
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from bili_radar.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data" / "runs" / archive_field("m4")
SOURCE_AI = ROOT / "data" / "runs" / archive_field("ai")


def _client(tmp: Path):
    app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                     gui_dir=tmp / "gui", token="w4", test_mode=True)
    client = TestClient(app, headers={"x-bili-radar-token": "w4"})
    client.get("/api/session?token=w4")
    return app, client


def test_w4_agent_report_curation_and_exports():
    tmp_path = ROOT / "data" / "_test_w4_api"
    shutil.rmtree(tmp_path, ignore_errors=True)
    shutil.copytree(SOURCE, tmp_path / "runs" / SOURCE.name)
    app, client = _client(tmp_path)
    run_id = SOURCE.name
    try:
        status = client.get(f"/api/runs/{run_id}/agent")
        assert status.status_code == 200
        body = status.json()
        assert body["run_id"] == run_id
        assert body["jobs"]["count"] >= 1
        assert body["state"] in {"collected", "partial_rejected", "collect_ready"}

        report = client.get(f"/api/runs/{run_id}/report")
        assert report.status_code == 200
        assert "A6" in report.json()["markdown"]

        exports = client.get(f"/api/runs/{run_id}/exports").json()["exports"]
        names = {item["name"] for item in exports}
        assert {"report.md", "summary.csv", "analysis.jsonl", "acceptance.csv"} <= names
        assert client.get(f"/api/runs/{run_id}/exports/report.md").status_code == 200
        assert client.get(f"/api/runs/{run_id}/exports/acceptance.csv").status_code == 200
        assert client.get(f"/api/runs/{run_id}/exports/..%2Fsecret").status_code in {404, 400}

        bvid = next(iter(body["curation"]), archive_field("m4Video4"))
        put = client.put(f"/api/runs/{run_id}/curation/{bvid}",
                         json={"status": "shortlisted", "note": "W4 test"})
        assert put.status_code == 200
        curation = client.get(f"/api/runs/{run_id}/curation").json()["curation"]
        assert curation[bvid]["status"] == "shortlisted"
        assert put.json()["record"]["revision"] == 1
        conflict = client.put(f"/api/runs/{run_id}/curation/{bvid}",
                              json={"status": "hold"},
                              headers={"If-Match": "99"})
        assert conflict.status_code == 409
        updated = client.put(f"/api/runs/{run_id}/curation/{bvid}",
                             json={"status": "hold"},
                             headers={"If-Match": "1"})
        assert updated.status_code == 200
        assert updated.json()["record"]["revision"] == 2
        export = client.get(f"/api/runs/{run_id}/curation/export")
        assert export.status_code == 200
        assert "bvid,status,note,updated_at" in export.text
        assert bvid in export.text

        emitted = client.post(f"/api/runs/{run_id}/agent/emit-jobs", json={})
        assert emitted.status_code == 200, emitted.text
        assert emitted.json()["summary"]["count"] >= 1
        assert client.get(f"/api/runs/{run_id}/agent").json()["jobs"]["count"] >= 1
        collected = client.post(f"/api/runs/{run_id}/agent/collect")
        assert collected.status_code == 200, collected.text
        assert collected.json()["summary"]["accepted"] >= 1
        assert client.get(f"/api/runs/{run_id}/agent").json()["state"] in {"collected", "partial_rejected"}

        generated = client.post(f"/api/runs/{run_id}/report", json={"formats": ["md", "csv"]})
        assert generated.status_code == 200, generated.text
        assert (tmp_path / "runs" / run_id / "report.md").is_file()
    finally:
        app.state.tasks.shutdown()


def test_w4_ai_run_report_and_agent_open():
    tmp_path = ROOT / "data" / "_test_w4_ai"
    shutil.rmtree(tmp_path, ignore_errors=True)
    shutil.copytree(SOURCE_AI, tmp_path / "runs" / SOURCE_AI.name)
    app, client = _client(tmp_path)
    try:
        run_id = SOURCE_AI.name
        agent = client.get(f"/api/runs/{run_id}/agent")
        assert agent.status_code == 200, agent.text
        assert agent.json()["jobs"]["count"] >= 1
        report = client.get(f"/api/runs/{run_id}/report")
        assert report.status_code == 200, report.text
        assert report.json()["markdown"]
        assert client.get(f"/api/runs/{run_id}/exports/report.md").status_code == 200
    finally:
        app.state.tasks.shutdown()


def test_w4_gui_and_cli_artifacts_match():
    import hashlib
    import subprocess
    import sys

    tmp = ROOT / "data" / "_test_w4_parity"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        from bili_radar.web.app import create_app
        from fastapi.testclient import TestClient
        shutil.copytree(SOURCE, tmp / "runs" / SOURCE.name)
        shutil.copytree(SOURCE, tmp / "cli-runs" / SOURCE.name)
        app = create_app(runs_dir=tmp / "runs", state_dir=tmp / "state",
                         gui_dir=tmp / "gui", token="w4", test_mode=True)
        client = TestClient(app, headers={"x-bili-radar-token": "w4"})
        client.get("/api/session?token=w4")
        assert client.post(f"/api/runs/{SOURCE.name}/agent/emit-jobs", json={}).status_code == 200
        assert client.post(f"/api/runs/{SOURCE.name}/agent/collect").status_code == 200
        assert client.post(f"/api/runs/{SOURCE.name}/report", json={"formats": ["md"]}).status_code == 200

        for args in (
            ["analyze", "--run-dir", SOURCE.name, "--runs-dir", str(tmp / "cli-runs"),
             "--emit-jobs", "--quiet"],
            ["analyze", "--run-dir", SOURCE.name, "--runs-dir", str(tmp / "cli-runs"),
             "--collect", "--quiet"],
            ["report", "--run-dir", SOURCE.name, "--runs-dir", str(tmp / "cli-runs"),
             "--format", "md", "--quiet"],
        ):
            result = subprocess.run([sys.executable, "-m", "bili_radar", *args],
                                    cwd=ROOT, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=60)
            assert result.returncode == 0, result.stderr

        gui_jobs = tmp / "runs" / SOURCE.name / "analysis" / "jobs"
        cli_jobs = tmp / "cli-runs" / SOURCE.name / "analysis" / "jobs"
        gui_names = sorted(p.name for p in gui_jobs.glob("*.final.md"))
        cli_names = sorted(p.name for p in cli_jobs.glob("*.final.md"))
        assert gui_names == cli_names
        for name in gui_names:
            gui_text = (gui_jobs / name).read_text(encoding="utf-8")
            cli_text = (cli_jobs / name).read_text(encoding="utf-8")
            gui_ids = [line.split()[1] for line in gui_text.splitlines() if line.startswith("- [E")]
            cli_ids = [line.split()[1] for line in cli_text.splitlines() if line.startswith("- [E")]
            assert gui_ids == cli_ids
        assert (tmp / "runs" / SOURCE.name / "report.md").is_file()
        assert (tmp / "cli-runs" / SOURCE.name / "report.md").is_file()
        app.state.tasks.shutdown()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_w4_agent_task_types_run():
    import time
    tmp_path = ROOT / "data" / "_test_w4_tasks"
    shutil.rmtree(tmp_path, ignore_errors=True)
    try:
        shutil.copytree(SOURCE, tmp_path / "runs" / SOURCE.name)
        app, client = _client(tmp_path)
        try:
            task = client.post("/api/tasks", json={"run_id": SOURCE.name,
                                                   "type": "emit_jobs"}).json()["task"]
            deadline = time.time() + 20
            final = None
            while time.time() < deadline:
                final = client.get(f"/api/tasks/{task['task_id']}").json()
                if final["status"] in {"succeeded", "failed", "canceled", "interrupted"}:
                    break
                time.sleep(0.05)
            assert final and final["status"] == "succeeded"
            assert client.get(f"/api/runs/{SOURCE.name}/agent").json()["jobs"]["count"] >= 1
        finally:
            app.state.tasks.shutdown()
    finally:
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_w4_partial_rejection_and_retry():
    tmp_path = ROOT / "data" / "_test_w4_reject"
    shutil.rmtree(tmp_path, ignore_errors=True)
    try:
        shutil.copytree(SOURCE, tmp_path / "runs" / SOURCE.name)
        app, client = _client(tmp_path)
        try:
            run_dir = tmp_path / "runs" / SOURCE.name
            jobs = sorted((run_dir / "analysis" / "jobs").glob("*.final.md"))
            bvid = jobs[0].name[:-len(".final.md")]
            out = run_dir / "analysis" / "out" / f"{bvid}.json"
            original = out.read_bytes()
            out.write_text("{}", encoding="utf-8")
            response = client.post(f"/api/runs/{SOURCE.name}/agent/collect")
            assert response.status_code == 200, response.text
            summary = response.json()["summary"]
            assert summary["accepted"] >= 1
            assert summary["rejected"] >= 1
            assert response.json()["agent"]["state"] == "partial_rejected"
            rejected = client.get(f"/api/runs/{SOURCE.name}/agent/rejected/{bvid}")
            assert rejected.status_code == 200
            assert rejected.json()["record"]["issues"]

            out.write_bytes(original)
            retry = client.post(f"/api/runs/{SOURCE.name}/agent/collect")
            assert retry.status_code == 200, retry.text
            assert retry.json()["summary"]["rejected"] == 0
            assert retry.json()["agent"]["state"] == "collected"
        finally:
            app.state.tasks.shutdown()
    finally:
        shutil.rmtree(tmp_path, ignore_errors=True)
