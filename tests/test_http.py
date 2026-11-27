"""限速、缓存、拦截重试与日预算的回归。"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest

from bili_radar.http import BiliClient, BlockedStop, HttpCache, RateLimiter
from bili_radar.limits import DailyBudgetExceeded, RunStopped

ROOT = Path(__file__).resolve().parents[1]


class Fake429Response:
    status_code = 429
    text = "429"
    content = b""


def _client(root: Path, **kwargs) -> BiliClient:
    client = BiliClient(root, min_interval=0, block_backoff=(0,), max_attempts=2,
                        daily_limit=kwargs.pop("daily_limit", 10), **kwargs)
    # 预置 buvid3，跳过首页初始化请求
    client.session.cookies.set("buvid3", "test", domain=".bilibili.com")
    return client


def test_rate_limiter_enforces_interval():
    limiter = RateLimiter(0.05, jitter=0)
    started = time.monotonic()
    for _ in range(3):
        limiter.acquire()
    elapsed = time.monotonic() - started
    assert elapsed >= 0.09, f"三次请求耗时 {elapsed:.3f}s，限速未生效"


def test_cache_roundtrip():
    root = ROOT / "data" / "_test_cache"
    shutil.rmtree(root, ignore_errors=True)
    try:
        cache = HttpCache(root)
        cache.put("https://api.example/x", {"page": 1}, {"code": 0, "data": {"ok": True}})
        assert cache.get("https://api.example/x", {"page": 1}, ttl=60) == {"code": 0, "data": {"ok": True}}
        assert cache.get("https://api.example/x", {"page": 2}, ttl=60) is None
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_blocked_retries_exhausted_stops_and_shares_state():
    root = ROOT / "data" / "_test_http_blocked"
    shutil.rmtree(root, ignore_errors=True)
    client = _client(root)
    calls: list[str] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(url)
        return Fake429Response()

    client.session.get = fake_get
    try:
        with pytest.raises(BlockedStop):
            client.get_json("/x")
        assert client.stats["requests"] == 2
        snapshot = client.limits.snapshot()
        assert snapshot["stopped"] is True
        assert snapshot["stop_reason"] == "blocked"

        before = len(calls)
        with pytest.raises(RunStopped):
            client.get_json("/x")
        assert len(calls) == before, "停止后不应再发请求"
    finally:
        client.close()
        shutil.rmtree(root, ignore_errors=True)


def test_daily_budget_blocks_before_request():
    root = ROOT / "data" / "_test_http_daily"
    shutil.rmtree(root, ignore_errors=True)
    client = _client(root, daily_limit=0)
    calls: list[str] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(url)
        return Fake429Response()

    client.session.get = fake_get
    try:
        with pytest.raises(DailyBudgetExceeded):
            client.get_json("/x")
        assert calls == [], "预算耗尽时不应发请求"
        assert client.limits.snapshot()["stop_reason"] == "daily_budget"
    finally:
        client.close()
        shutil.rmtree(root, ignore_errors=True)
