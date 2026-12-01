"""带限速、退避、缓存与匿名身份初始化的 B站客户端（Phase 0）。

只实现只读 GET。平台拦截（HTTP 412/429、业务码 -412/-352）按设计文档 §4.4
退避 60/180/300 秒；其它瞬时错误 20/45/90 秒。所有请求经过同一个限速器。
"""

from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from pathlib import Path
from typing import Any, Mapping, Optional

import requests

from .limits import DailyBudgetExceeded, LimitStore, RunStopped, StopSignal
from .log import EventLog

API_ROOT = "https://api.bilibili.com"
HOME_URL = "https://www.bilibili.com/"
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

# 业务码：平台风控 / 瞬时
BLOCKED_CODES = {-412, -352}
TRANSIENT_CODES = BLOCKED_CODES | {-500, -503, -504, -509, -799}


class ApiError(Exception):
    def __init__(self, code: Any, message: str = "", *, http_status: Optional[int] = None) -> None:
        self.code = code
        self.message = message or ""
        self.http_status = http_status
        super().__init__(self._render())

    def _render(self) -> str:
        parts = [f"code={self.code}"]
        if self.http_status is not None:
            parts.append(f"http={self.http_status}")
        if self.message:
            parts.append(self.message[:120])
        return " ".join(parts)

    @property
    def blocked(self) -> bool:
        return self.http_status in (412, 429) or self.code in BLOCKED_CODES

    @property
    def transient(self) -> bool:
        if self.http_status in (412, 429) or (self.http_status or 0) >= 500:
            return True
        return self.code in TRANSIENT_CODES


class BudgetExceeded(Exception):
    """本次运行请求数达到 --max-requests。"""


class BlockedStop(StopSignal):
    """平台拦截重试耗尽，应中止整条命令。"""

    def __init__(self) -> None:
        super().__init__("blocked", "平台拦截（412/429/-352）重试耗尽，本次运行停止")


class RateLimiter:
    def __init__(self, min_interval: float = 2.0, *, jitter: float = 0.5) -> None:
        self.min_interval = max(0.0, float(min_interval))
        self.jitter = max(0.0, float(jitter))
        self._lock = threading.Lock()
        self._next_at = 0.0
        self._penalty_until = 0.0

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            ready = max(self._next_at, self._penalty_until, now)
            wait = ready - now
            self._next_at = ready + self.min_interval + random.uniform(0, self.jitter)
        if wait > 0:
            time.sleep(wait)

    def penalize(self, seconds: float) -> None:
        with self._lock:
            self._penalty_until = max(self._penalty_until, time.monotonic() + max(0.0, seconds))


class HttpCache:
    def __init__(self, root: Path, *, enabled: bool = True) -> None:
        self.root = Path(root)
        self.enabled = enabled
        if self.enabled:
            self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _key(url: str, params: Mapping[str, Any]) -> str:
        raw = json.dumps({"url": url, "params": sorted((str(k), str(v)) for k, v in params.items())},
                         ensure_ascii=False, sort_keys=True)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def get(self, url: str, params: Mapping[str, Any], ttl: float) -> Optional[dict]:
        if not self.enabled or ttl <= 0:
            return None
        path = self.root / self._key(url, params)[:2] / f"{self._key(url, params)}.json"
        if not path.exists():
            return None
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if time.time() - float(record.get("saved_at", 0)) > ttl:
            return None
        return record.get("payload")

    def put(self, url: str, params: Mapping[str, Any], payload: dict) -> None:
        if not self.enabled:
            return
        key = self._key(url, params)
        path = self.root / key[:2] / f"{key}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.write_text(json.dumps({"saved_at": time.time(), "payload": payload}, ensure_ascii=False),
                            encoding="utf-8")
        except OSError:
            pass


class BiliClient:
    def __init__(
        self,
        state_dir: str | Path,
        *,
        min_interval: float = 2.0,
        jitter: float = 0.5,
        max_attempts: int = 4,
        block_backoff: tuple[float, ...] = (60, 180, 300),
        transient_backoff: tuple[float, ...] = (20, 45, 90),
        timeout: float = 25,
        cache_enabled: bool = True,
        max_requests: int = 300,
        daily_limit: int = 300,
        limits: Optional[LimitStore] = None,
        log: Optional[EventLog] = None,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.log = log or EventLog()
        self.timeout = timeout
        self.max_attempts = max(1, int(max_attempts))
        self.block_backoff = list(block_backoff)
        self.transient_backoff = list(transient_backoff)
        self.max_requests = max(1, int(max_requests))
        self.limits = limits or LimitStore(self.state_dir / "limits.json", daily_limit)

        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": DEFAULT_UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": HOME_URL,
        })
        self.cookie_path = self.state_dir / "cookies.json"
        self.cache = HttpCache(self.state_dir / "http-cache", enabled=cache_enabled)
        self.limiter = RateLimiter(min_interval, jitter=jitter)
        self.stats = {"requests": 0, "retries": 0, "cache_hits": 0, "errors": 0, "blocked": 0, "bytes": 0}
        self._bootstrap_done = False
        self._load_cookies()

    # ---------------------------------------------------------------- Cookie
    def _load_cookies(self) -> None:
        if not self.cookie_path.exists():
            return
        try:
            record = json.loads(self.cookie_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for item in record.get("cookies", []):
            try:
                self.session.cookies.set(item["name"], item.get("value", ""),
                                         domain=item.get("domain") or ".bilibili.com",
                                         path=item.get("path") or "/")
            except (KeyError, TypeError):
                continue

    def save_cookies(self) -> None:
        cookies = [{"name": c.name, "value": c.value, "domain": c.domain or ".bilibili.com",
                    "path": c.path or "/"} for c in self.session.cookies]
        try:
            self.cookie_path.write_text(
                json.dumps({"saved_at": time.time(), "cookies": cookies}, ensure_ascii=False, indent=2),
                encoding="utf-8")
        except OSError as exc:
            self.log.warn("cookie.save_failed", f"Cookie 保存失败：{exc}")

    def cookie_value(self, name: str) -> Optional[str]:
        for cookie in self.session.cookies:
            if cookie.name == name:
                return cookie.value
        return None

    @property
    def has_buvid(self) -> bool:
        return bool(self.cookie_value("buvid3"))

    def _count_request(self) -> None:
        if self.stats["requests"] >= self.max_requests:
            raise BudgetExceeded(f"已达到本次运行请求上限 {self.max_requests}")
        self.limits.consume()
        self.stats["requests"] += 1

    def bootstrap(self) -> None:
        """匿名身份：首页下发 buvid3；缺失时用 finger/spi 兜底。"""

        if self._bootstrap_done or self.has_buvid:
            self._bootstrap_done = True
            return
        self._bootstrap_done = True
        try:
            self._count_request()
            self.limiter.acquire()
            response = self.session.get(HOME_URL, timeout=self.timeout)
            self.stats["bytes"] += len(response.content or b"")
        except (requests.RequestException, BudgetExceeded) as exc:
            self.log.warn("http.bootstrap_failed", f"首页访问失败：{exc}")
        if self.has_buvid:
            return
        try:
            self._count_request()
            self.limiter.acquire()
            response = self.session.get(f"{API_ROOT}/x/frontend/finger/spi", timeout=self.timeout)
            payload = response.json()
            data = payload.get("data") or {}
            if data.get("b_3"):
                self.session.cookies.set("buvid3", data["b_3"], domain=".bilibili.com")
            if data.get("b_4"):
                self.session.cookies.set("buvid4", data["b_4"], domain=".bilibili.com")
        except (requests.RequestException, ValueError, BudgetExceeded) as exc:
            self.log.warn("http.bootstrap_failed", f"获取 buvid 失败：{exc}")
        if self.has_buvid:
            self.log.info("http.bootstrap", "已获得匿名 buvid3")
        self.save_cookies()

    # ------------------------------------------------------------------ 请求
    def _backoff_for(self, error: ApiError) -> float:
        table = self.block_backoff if error.blocked else self.transient_backoff
        index = min(self.stats["retries"] - 1 if self.stats["retries"] else 0, len(table) - 1)
        return float(table[max(0, index)])

    def get_json(
        self,
        path: str,
        params: Optional[Mapping[str, Any]] = None,
        *,
        referer: Optional[str] = None,
        cache_ttl: float = 0.0,
        strict: bool = True,
    ) -> dict:
        """strict=False 时允许业务码非 0（仍拦 412/429/-352），用于 nav 这类匿名返回 -101 的接口。"""

        self.bootstrap()
        url = path if path.startswith("http") else API_ROOT + (path if path.startswith("/") else "/" + path)
        clean = {k: v for k, v in dict(params or {}).items() if v is not None}

        if cache_ttl:
            cached = self.cache.get(url, clean, cache_ttl)
            if cached is not None:
                self.stats["cache_hits"] += 1
                return cached

        last_error: Optional[ApiError] = None
        attempt = 0
        while attempt < self.max_attempts:
            attempt += 1
            self._count_request()
            self.limiter.acquire()
            try:
                response = self.session.get(url, params=clean,
                                            headers={"Referer": referer} if referer else None,
                                            timeout=self.timeout)
            except requests.RequestException as exc:
                last_error = ApiError("network", str(exc))
            else:
                self.stats["bytes"] += len(response.content or b"")
                if response.status_code != 200:
                    last_error = ApiError(response.status_code, response.text[:120],
                                          http_status=response.status_code)
                else:
                    try:
                        payload = response.json()
                    except ValueError:
                        last_error = ApiError("-412", "响应非 JSON，可能触发风控",
                                              http_status=response.status_code)
                    else:
                        code = payload.get("code", 0)
                        if code == 0:
                            if cache_ttl:
                                self.cache.put(url, clean, payload)
                            return payload
                        if not strict and code not in BLOCKED_CODES:
                            return payload
                        last_error = ApiError(code, str(payload.get("message", "")))

            if last_error is not None and last_error.blocked:
                self.stats["blocked"] += 1
            if last_error is None or not last_error.transient or attempt >= self.max_attempts:
                self.stats["errors"] += 1
                if last_error is not None and last_error.blocked:
                    self.limits.mark_stopped("blocked")
                    raise BlockedStop() from None
                raise last_error or ApiError("unknown", "请求失败")

            self.stats["retries"] += 1
            delay = self._backoff_for(last_error)
            if last_error.blocked:
                self.limiter.penalize(min(delay, 30))
            self.log.warn("http.retry", f"{last_error}；{delay:.0f}s 后重试（第 {attempt} 次）",
                          code=str(last_error.code), backoff=delay)
            time.sleep(delay)

        raise last_error or ApiError("unknown", "请求失败")

    def get_bytes(self, path: str, params: Optional[Mapping[str, Any]] = None,
                  *, referer: Optional[str] = None, max_attempts: int = 0,
                  timeout: Optional[float] = None) -> bytes:
        """取原始字节（弹幕、封面、音频）。同样经过限速、预算与拦截停止。

        `max_attempts` 可为单个 CDN 地址单独降低重试次数（音频有备用地址）。
        """

        self.bootstrap()
        attempts_allowed = max(1, int(max_attempts or self.max_attempts))
        url = path if path.startswith("http") else API_ROOT + (path if path.startswith("/") else "/" + path)
        clean = {k: v for k, v in dict(params or {}).items() if v is not None}
        last_error: Optional[ApiError] = None
        attempt = 0
        while attempt < attempts_allowed:
            attempt += 1
            self._count_request()
            self.limiter.acquire()
            try:
                response = self.session.get(url, params=clean,
                                            headers={"Referer": referer} if referer else None,
                                            timeout=self.timeout)
            except requests.RequestException as exc:
                last_error = ApiError("network", str(exc))
            else:
                self.stats["bytes"] += len(response.content or b"")
                if response.status_code != 200:
                    last_error = ApiError(response.status_code, response.text[:120],
                                          http_status=response.status_code)
                else:
                    return response.content or b""

            if last_error is not None and last_error.blocked:
                self.stats["blocked"] += 1
            if last_error is None or not last_error.transient or attempt >= attempts_allowed:
                self.stats["errors"] += 1
                if last_error is not None and last_error.blocked:
                    self.limits.mark_stopped("blocked")
                    raise BlockedStop() from None
                raise last_error or ApiError("unknown", "请求失败")

            self.stats["retries"] += 1
            delay = self._backoff_for(last_error)
            if last_error.blocked:
                self.limiter.penalize(min(delay, 30))
            self.log.warn("http.retry", f"{last_error}；{delay:.0f}s 后重试（第 {attempt} 次）",
                          code=str(last_error.code), backoff=delay)
            time.sleep(delay)

        raise last_error or ApiError("unknown", "请求失败")

    def close(self) -> None:
        self.save_cookies()
        try:
            self.session.close()
        except Exception:  # pragma: no cover
            pass
