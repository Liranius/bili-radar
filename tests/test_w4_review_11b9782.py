"""Regression check for reopening W4 partial runs with earlier manifest layouts.
Run from the repository root. Only copies are edited. No network or models.
"""
from archive_refs import archive_field
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient

from bili_radar.web.app import create_app


M4 = archive_field("m4")
AI = archive_field("ai")


@pytest.mark.parametrize("ref", [M4, AI], ids=["M4", "AI"])
@pytest.mark.parametrize("layout", ["e06ccb3", "82638aa", "current"])
def test_older_partial_report_does_not_recount_previous_batch(ref, layout):
    with TemporaryDirectory(prefix="w4u-") as tmp:
        root = Path(tmp)
        path = root / "runs" / ref
        shutil.copytree(Path.cwd() / "data" / "runs" / ref, path)
        app = create_app(runs_dir=root / "runs", state_dir=root / "state",
                         gui_dir=root / "gui", token="review", test_mode=True)
        url = "/api/runs/" + ref
        try:
            with TestClient(app, headers={"x-bili-radar-token": "review"}) as web:
                def post(route, body=None):
                    response = web.post(url + route, json=body or {})
                    assert response.status_code == 200, response.text[:160]
                    return response.json()

                out = path / "analysis/out"
                files = sorted(out.glob("*.json"))
                assert len(files) == 10
                weak = out / ((archive_field("m4Video9") + ".json") if ref == M4 else (archive_field("aiVideo3") + ".json"))
                broken, good = [f for f in files if f != weak][:2]
                saved = good.read_bytes()

                post("/agent/emit-jobs")
                analysis = json.loads(weak.read_bytes())
                for claim in analysis["highlights"]:
                    claim["quote"] = "这是一段绝不会出现的文字"
                weak.write_text(json.dumps(analysis, ensure_ascii=False), encoding="utf-8")
                broken.write_bytes(b"{}")
                first = post("/agent/collect")["summary"]
                assert (first["accepted"], first["rejected"], first["insufficient"]) == (8, 1, 1)
                for file in files:
                    file.unlink()
                post("/agent/emit-jobs")
                good.write_bytes(saved)
                latest = post("/agent/collect")["summary"]
                assert (latest["accepted"], latest["rejected"], latest["insufficient"]) == (1, 0, 0)
                assert (path / "rejected" / broken.name).is_file()
                assert (path / "insufficient" / weak.name).is_file()

                # Simulate the two earlier layouts without depending on a Git checkout.
                manifest = path / "manifest.json"
                if layout != "current":
                    data = json.loads(manifest.read_bytes())
                    stage = data["stages"]["analyze_collect"]
                    stage.pop("insufficient_bvids")
                    if layout == "e06ccb3":
                        stage.pop("rejected_bvids")
                    manifest.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

                state = web.get(url + "/agent").json()
                assert len(state["outputs"]["missing"]) == 9
                counts = post("/report", {"formats": ["md", "csv", "jsonl"]})["counts"]
                lines = web.get(url + "/exports/analysis.jsonl").content.splitlines()
                assert [json.loads(line)["bvid"] for line in lines if line] == [good.stem]
                keys = ("accepted", "rejected", "insufficient")
                assert tuple(state["summary"][k] for k in keys) == (1, 0, 0)
                assert tuple(counts[k] for k in (*keys, "pending")) == (1, 0, 0, 9)
        finally:
            manager = app.state.tasks
            manager.shutdown()
            manager.executor.shutdown(wait=True)
            manager._heartbeat_thread.join(timeout=5)


@pytest.mark.parametrize("ref", [M4, AI], ids=["M4", "AI"])
def test_legacy_l0_rejection_is_not_a_returned_task(ref):
    """When only an outsider was rejected, all nine outstanding tasks remain pending."""
    with TemporaryDirectory(prefix="w4o-") as tmp:
        root = Path(tmp)
        path = root / "runs" / ref
        shutil.copytree(Path.cwd() / "data" / "runs" / ref, path)
        app = create_app(runs_dir=root / "runs", state_dir=root / "state",
                         gui_dir=root / "gui", token="review", test_mode=True)
        url = "/api/runs/" + ref
        try:
            with TestClient(app, headers={"x-bili-radar-token": "review"}) as web:
                out = path / "analysis/out"
                files = sorted(out.glob("*.json"))
                valid = files[2].read_bytes()
                for f in files:
                    f.unlink()
                assert web.post(url + "/agent/emit-jobs", json={}).status_code == 200
                files[2].write_bytes(valid)
                (out / "BV9999999999.json").write_bytes(b"{}")
                assert web.post(url + "/agent/collect", json={}).status_code == 200
                manifest = path / "manifest.json"
                data = json.loads(manifest.read_bytes())
                stage = data["stages"]["analyze_collect"]
                assert stage["rejected_bvids"] == ["BV9999999999"]
                stage.pop("rejected_bvids")
                stage.pop("insufficient_bvids")
                manifest.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                counts = web.post(url + "/report", json={"formats": ["md"]}).json()["counts"]
                assert (counts["accepted"], counts["pending"]) == (1, 9)
        finally:
            manager = app.state.tasks
            manager.shutdown()
            manager.executor.shutdown(wait=True)
            manager._heartbeat_thread.join(timeout=5)
