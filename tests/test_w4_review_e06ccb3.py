"""W4 e06ccb3 review. Run from the repository root using python -m pytest -q <file>.
Uses two ranking/keyword runs and two legacy AI tool runs. Uses only temporary run copies, local CLI and TestClient.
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


OLD_TEN = archive_field("legacyTen")
OLD_ONE = archive_field("legacySingle")


@pytest.mark.parametrize("case", [M4, AI], indirect=True, ids=["M4", "AI"])
def test_current_rejection_set_excludes_previous_batch(case):
    """One rejection in each batch, but for different BVs. The original remains unreturned."""
    from bili_radar.report_analysis import build_stats

    path, web, url = case
    out = path / "analysis" / "out"
    files = sorted(out.glob("*.json"))
    assert len(files) == 10
    a, b, c = files[:3]
    saved = {f.name: f.read_bytes() for f in files}

    _post(web, url + "/agent/emit-jobs")
    a.write_bytes(b"{}")
    previous = _post(web, url + "/agent/collect")["summary"]
    assert previous["accepted"] == 9
    assert [x["bvid"] for x in previous["rejected_items"]] == [a.stem]
    for f in files:
        f.unlink()
    _cli(path, "analyze", "--emit-jobs")
    current = web.get(url + "/agent").json()
    assert current["rejected"]["count"] == 0
    assert current["outputs"]["count"] == 0
    b.write_bytes(b"{}")
    c.write_bytes(saved[c.name])

    observations = {}
    for method in ("cli", "web"):
        if method == "cli":
            _cli(path, "analyze", "--collect")
        else:
            direct = _post(web, url + "/agent/collect")["summary"]
            assert [x["bvid"] for x in direct["rejected_items"]] == [b.stem]
        info = web.get(url + "/agent").json()
        stats = build_stats(Run(path))["counts"]
        assert (stats["accepted"], stats["rejected"], stats["pending"]) == (1, 1, 8)
        assert a.stem in info["outputs"]["missing"]
        rows = [x["bvid"] for x in info["rejected"]["items"]]
        observations[method] = (info["summary"]["rejected"], info["rejected"]["count"], rows)

    # Returning A later, before collecting it, must not make its old rejection current.
    a.write_bytes(saved[a.name])
    info = web.get(url + "/agent").json()
    observations["later_return"] = (info["summary"]["rejected"], info["rejected"]["count"],
                                    [x["bvid"] for x in info["rejected"]["items"]])
    assert all(x == (1, 1, [b.stem]) for x in observations.values()), observations


@pytest.mark.parametrize("case", [OLD_TEN, OLD_ONE], indirect=True, ids=["legacy10", "legacy1"])
def test_fresh_emit_excludes_unbatched_historical_acceptances(case):
    from bili_radar.report_analysis import build_stats

    path, web, url = case
    original = _json(path / "manifest.json")["stages"]["analyze_collect"]
    assert not original.get("jobs_batch") and not original.get("batch")
    assert original["accepted"] > 0
    for f in (path / "analysis/out").glob("*.json"):
        f.unlink()
    generated = _post(web, url + "/agent/emit-jobs")
    n = generated["summary"]["count"]
    assert n == original["accepted"]
    data = web.get(url + "/agent").json()
    stats = build_stats(Run(path))["counts"]
    assert (stats["accepted"], stats["pending"]) == (0, n)
    observed = (data["state"], data["outputs"]["count"], data["analysis_count"],
                data["summary"]["accepted"], data["rejected"]["count"])
    assert observed == ("awaiting_agent", 0, 0, 0, 0), observed
