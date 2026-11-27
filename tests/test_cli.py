"""命令级回归：拦截后中止、保存部分产物、非零退出、不跑窗口探测。"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import bili_radar.cli as cli
from bili_radar.http import BiliClient, BlockedStop
from bili_radar.limits import LimitStore

ROOT = Path(__file__).resolve().parents[1]


class FakeLimits:
    def snapshot(self) -> dict:
        return {"date": "2026-11-27", "used": 1, "daily_limit": 5, "remaining": 4,
                "stopped": True, "stop_reason": "blocked", "stopped_at": None}


class BlockedDuringDiscoverClient:
    def __init__(self) -> None:
        self.stats = {"requests": 1, "retries": 0, "cache_hits": 0, "blocked": 1, "errors": 1, "bytes": 0}
        self.limits = FakeLimits()
        self.closed = False

    def get_json(self, *args, **kwargs):
        raise BlockedStop()

    def close(self) -> None:
        self.closed = True


class BlockedDuringProbeClient:
    def __init__(self) -> None:
        self.stats = {"requests": 1, "retries": 0, "cache_hits": 0, "blocked": 0, "errors": 0, "bytes": 0}
        self.limits = FakeLimits()
        self.calls = 0
        self.closed = False

    def get_json(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            now = int(time.time())
            item = {
                "type": "video", "bvid": "BV1000000999", "aid": 1, "author": "up", "mid": 1,
                "title": "测试视频", "pic": "//x/y.jpg", "play": 100000,
                "video_review": 10, "favorites": 5, "review": 2, "pubdate": now - 86400,
                "duration": "5:00", "typename": "软件应用", "tag": "AI工具",
                "description": "", "like": 5000, "is_union_video": 0,
            }
            return {"code": 0, "data": {"result": [item], "numResults": 1, "numPages": 1}}
        raise BlockedStop()

    def close(self) -> None:
        self.closed = True


def _run_dir(root: Path) -> Path:
    return next((root / "runs").glob("*"))


def test_blocked_discover_aborts_before_probes(monkeypatch):
    root = ROOT / "data" / "_test_cli_blocked"
    shutil.rmtree(root, ignore_errors=True)
    client = BlockedDuringDiscoverClient()
    monkeypatch.setattr(cli, "_make_client", lambda args, log: client)
    calls = {"probe": 0}

    def forbidden(*args, **kwargs):
        calls["probe"] += 1
        raise AssertionError("拦截后不应发起时间窗探测")

    monkeypatch.setattr(cli, "probe_window", forbidden)
    try:
        code = cli.main(["phase0", "--keyword", "X", "--runs-dir", str(root / "runs"),
                         "--state-dir", str(root / "state")])
        assert code == 3
        assert calls["probe"] == 0
        assert client.closed is True

        run = _run_dir(root)
        videos = json.loads((run / "videos.json").read_text(encoding="utf-8"))
        assert videos["coverage"]["stop_reason"] == "blocked"
        phase0 = json.loads((run / "phase0.json").read_text(encoding="utf-8"))
        assert phase0["window_probe"] is None
        assert phase0["stopped"]["reason"] == "blocked"
        assert not (run / "report.md").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_blocked_probe_aborts_and_saves_partial(monkeypatch):
    root = ROOT / "data" / "_test_cli_probe"
    shutil.rmtree(root, ignore_errors=True)
    client = BlockedDuringProbeClient()
    monkeypatch.setattr(cli, "_make_client", lambda args, log: client)
    try:
        code = cli.main(["phase0", "--keyword", "X", "--runs-dir", str(root / "runs"),
                         "--state-dir", str(root / "state")])
        assert code == 3
        assert client.closed is True
        run = _run_dir(root)
        phase0 = json.loads((run / "phase0.json").read_text(encoding="utf-8"))
        assert phase0["discover"]["coverage"]["value"] in ("complete", "partial")
        assert phase0["window_probe"] is None
        assert phase0["stopped"]["reason"] == "blocked"
        assert not (run / "report.md").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_same_day_restart_inherits_stop_state(monkeypatch):
    root = ROOT / "data" / "_test_cli_restart"
    shutil.rmtree(root, ignore_errors=True)
    state = root / "state"
    state.mkdir(parents=True, exist_ok=True)
    store = LimitStore(state / "limits.json", 5)
    store.consume(3)
    store.mark_stopped("blocked")

    calls: list[str] = []

    def make_client(args, log):
        client = BiliClient(args.state_dir, min_interval=0, daily_limit=5)

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append(url)
            raise AssertionError("当日已停止，不应再发请求")

        client.session.get = fake_get
        return client

    probes = {"count": 0}

    def forbidden(*args, **kwargs):
        probes["count"] += 1
        raise AssertionError("停止状态下不应发起窗口探测")

    monkeypatch.setattr(cli, "_make_client", make_client)
    monkeypatch.setattr(cli, "probe_window", forbidden)
    try:
        code = cli.main(["phase0", "--keyword", "X", "--runs-dir", str(root / "runs"),
                         "--state-dir", str(state), "--daily-limit", "5"])
        assert code == 3
        assert calls == []
        assert probes["count"] == 0
        run = _run_dir(root)
        videos = json.loads((run / "videos.json").read_text(encoding="utf-8"))
        assert videos["coverage"]["stop_reason"] == "blocked"
        phase0 = json.loads((run / "phase0.json").read_text(encoding="utf-8"))
        assert phase0["stopped"]["reason"] == "blocked"
        snapshot = json.loads((state / "limits.json").read_text(encoding="utf-8"))
        assert snapshot["used"] == 3
    finally:
        shutil.rmtree(root, ignore_errors=True)
