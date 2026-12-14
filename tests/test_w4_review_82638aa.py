"""W4 review of 82638aa. Uses only temporary copies of two local frozen runs.
Run from the repo root with python -m pytest -q tests/test_w4_review_82638aa.py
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
EXPORTS = ("report.md", "summary.csv", "analysis.jsonl", "acceptance.csv")


@pytest.fixture(params=[M4, AI], ids=["M4", "AI"])
def archive_copy(request):
    run_id = request.param
    with TemporaryDirectory(prefix="w4s-") as tmp:
        root = Path(tmp)
        path = root / "runs" / run_id
        shutil.copytree(Path.cwd() / "data" / "runs" / run_id, path)
        app = create_app(runs_dir=root / "runs", state_dir=root / "state",
                         gui_dir=root / "gui", token="review", test_mode=True)
        try:
            with TestClient(app, headers={"x-bili-radar-token": "review"}) as web:
                yield path, web, "/api/runs/" + run_id
        finally:
            manager = app.state.tasks
            manager.shutdown()
            manager.executor.shutdown(wait=True)
            manager._heartbeat_thread.join(timeout=5)


def test_empty_collect_preserves_legacy_downloads_and_views(archive_copy):
    path, web, url = archive_copy
    assert not (path / "analysis/artifact-validity.json").exists()
    for file in (path / "analysis/out").glob("*.json"):
        file.unlink()

    def read_exports():
        for name in ("report", "acceptance"):
            assert web.get(url + "/" + name).status_code == 200
        result = {}
        for name in EXPORTS:
            response = web.get(url + "/exports/" + name)
            assert response.status_code == 200, name
            result[name] = response.content
        return result

    before = read_exports()
    assert web.post(url + "/agent/collect", json={}).status_code == 409
    assert read_exports() == before


def test_foreign_file_must_not_consume_a_pending_job(archive_copy):
    path, web, url = archive_copy
    out = path / "analysis/out"
    files = sorted(out.glob("*.json"))
    assert len(files) == 10
    valid = files[2].read_bytes()
    for file in files:
        file.unlink()
    assert web.post(url + "/agent/emit-jobs", json={}).status_code == 200
    files[2].write_bytes(valid)
    outside = "BV9999999999"
    (out / (outside + ".json")).write_text(json.dumps({"bvid": outside}), encoding="utf-8")
    response = web.post(url + "/agent/collect", json={})
    assert response.status_code == 200
    immediate = response.json()["summary"]
    assert immediate["accepted_bvids"] == [files[2].stem]
    record = json.loads((path / "rejected" / (outside + ".json")).read_text("utf-8"))
    assert record["layer"] == "L0" and record["bvid"] == outside
    state = web.get(url + "/agent").json()
    assert len(state["outputs"]["missing"]) == 9
    generation = web.post(url + "/report", json={"formats": ["md", "csv", "jsonl"]})
    assert generation.status_code == 200
    counts = generation.json()["counts"]
    print("valid", counts["accepted"], "missing", len(state["outputs"]["missing"]),
          "pending", counts["pending"], "report rejected", counts["rejected"],
          "agent summary", state["summary"]["rejected"], "shown", state["rejected"]["count"])
    # A foreign file may be logged separately. It cannot stand in for any of the 9 missing jobs.
    assert counts["accepted"] == 1 and counts["pending"] == 9
    assert state["summary"]["rejected"] == state["rejected"]["count"]
