"""运行目录冻结与原子写的回归。"""

from __future__ import annotations

import shutil
from pathlib import Path

from bili_radar.run import Run

ROOT = Path(__file__).resolve().parents[1]


def test_same_params_and_same_second_are_isolated():
    root = ROOT / "data" / "_test_runs"
    shutil.rmtree(root, ignore_errors=True)
    try:
        params = {"keyword": "AI工具", "days": 30, "limit": 10}
        first = Run.create(root, "AI工具", params)
        second = Run.create(root, "AI工具", params)

        assert first.path != second.path
        first.write_json("videos.json", {"videos": [{"bvid": "BV_FIRST"}], "coverage": {"value": "partial"}})
        second.write_json("videos.json", {"videos": [{"bvid": "BV_SECOND"}], "coverage": {"value": "partial"}})

        assert first.read_json("videos.json")["videos"][0]["bvid"] == "BV_FIRST"
        assert second.read_json("videos.json")["videos"][0]["bvid"] == "BV_SECOND"
        assert not list(first.path.glob("*.tmp"))
        assert not list(second.path.glob("*.tmp"))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_atomic_write_leaves_no_partial_file():
    root = ROOT / "data" / "_test_runs_atomic"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root, "AI工具", {"days": 30})
        run.write_json("phase0.json", {"ok": True})
        assert run.read_json("phase0.json") == {"ok": True}
        assert sorted(p.name for p in run.path.glob("*.tmp")) == []
    finally:
        shutil.rmtree(root, ignore_errors=True)
