"""限速器与缓存的最小回归。"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from bili_radar.http import HttpCache, RateLimiter

ROOT = Path(__file__).resolve().parents[1]


def test_rate_limiter_enforces_interval():
    limiter = RateLimiter(0.05, jitter=0)
    started = time.monotonic()
    for _ in range(3):
        limiter.acquire()
    elapsed = time.monotonic() - started
    assert elapsed >= 0.09, f"三次请求耗时 {elapsed:.3f}s，限速未生效"


def test_cache_roundtrip():
    # 用工作区内目录，避免 pytest 临时目录在沙箱下的权限问题
    root = ROOT / "data" / "_test_cache"
    shutil.rmtree(root, ignore_errors=True)
    try:
        cache = HttpCache(root)
        cache.put("https://api.example/x", {"page": 1}, {"code": 0, "data": {"ok": True}})
        assert cache.get("https://api.example/x", {"page": 1}, ttl=60) == {"code": 0, "data": {"ok": True}}
        assert cache.get("https://api.example/x", {"page": 2}, ttl=60) is None
    finally:
        shutil.rmtree(root, ignore_errors=True)
