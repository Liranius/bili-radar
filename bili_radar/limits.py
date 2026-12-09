"""日预算与停止状态：跨命令、跨进程共享。

每次读-改-写都在同一把文件锁内完成，避免两个客户端同时启动时
一个把另一个的 `stopped` 覆盖回 `false`。
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

CN_TZ = timezone(timedelta(hours=8))
LOCK_TIMEOUT = 10.0
LOCK_STALE = 30.0


class StopSignal(Exception):
    def __init__(self, reason: str, message: str = "") -> None:
        self.reason = reason
        super().__init__(message or f"运行已停止（{reason}）")


class RunStopped(StopSignal):
    pass


class DailyBudgetExceeded(StopSignal):
    pass


def _today() -> str:
    return datetime.now(CN_TZ).strftime("%Y-%m-%d")


def read_limit_snapshot(path: str | Path, daily_limit: int = 300, *, today=None) -> dict:
    """只读预算快照：不创建/重置/写入 state 文件，供 Web 浏览使用。"""

    current = str(today) if today is not None else _today()
    record: dict = {}
    file = Path(path)
    try:
        record = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = {}
    used = int(record.get("used") or 0) if record.get("date") == current else 0
    return {
        "date": current,
        "used": used,
        "daily_limit": max(0, int(daily_limit)),
        "remaining": max(0, int(daily_limit) - used),
        "stopped": bool(record.get("stopped")) if record.get("date") == current else False,
        "stop_reason": record.get("stop_reason") if record.get("date") == current else None,
        "stopped_at": record.get("stopped_at") if record.get("date") == current else None,
    }


class LimitStore:
    def __init__(self, path: str | Path, daily_limit: int = 300, *, today=None) -> None:
        self.path = Path(path)
        self.daily_limit = max(0, int(daily_limit))
        if today is None:
            self._clock = lambda: _today()
        elif callable(today):
            self._clock = today
        else:
            self._clock = lambda: str(today)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.path.with_name(self.path.name + ".lock")
        with self._locked():
            self._load_locked()

    # ---------------------------------------------------------------- 锁
    class _Lock:
        def __init__(self, store: "LimitStore") -> None:
            self.store = store
            self.fd: Optional[int] = None

        def __enter__(self) -> "LimitStore._Lock":
            deadline = time.monotonic() + LOCK_TIMEOUT
            while True:
                try:
                    self.fd = os.open(self.store._lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
                    return self
                except FileExistsError:
                    try:
                        if time.time() - self.store._lock_path.stat().st_mtime > LOCK_STALE:
                            self.store._lock_path.unlink(missing_ok=True)
                            continue
                    except OSError:
                        pass
                    if time.monotonic() > deadline:
                        raise RuntimeError("等待限额文件锁超时")
                    time.sleep(0.02)

        def __exit__(self, *args) -> None:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
            try:
                self.store._lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _locked(self) -> "LimitStore._Lock":
        return LimitStore._Lock(self)

    # ---------------------------------------------------------------- 读写
    def _default(self, current: str) -> dict:
        return {
            "date": current,
            "used": 0,
            "daily_limit": self.daily_limit,
            "stopped": False,
            "stop_reason": None,
            "stopped_at": None,
            "updated_at": None,
        }

    def _load_locked(self) -> dict:
        current = self._clock()
        record: dict = {}
        if self.path.exists():
            try:
                record = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                record = {}
        if record.get("date") != current:
            record = self._default(current)
            self._save_locked(record)
        record["daily_limit"] = self.daily_limit
        record.setdefault("used", 0)
        record.setdefault("stopped", False)
        record.setdefault("stop_reason", None)
        record.setdefault("stopped_at", None)
        return record

    def _save_locked(self, record: dict) -> None:
        record["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    # ---------------------------------------------------------------- 对外
    def snapshot(self) -> dict:
        with self._locked():
            record = self._load_locked()
        used = int(record.get("used") or 0)
        return {
            "date": record.get("date"),
            "used": used,
            "daily_limit": self.daily_limit,
            "remaining": max(0, self.daily_limit - used),
            "stopped": bool(record.get("stopped")),
            "stop_reason": record.get("stop_reason"),
            "stopped_at": record.get("stopped_at"),
        }

    def consume(self, n: int = 1) -> None:
        with self._locked():
            record = self._load_locked()
            if record.get("stopped"):
                raise RunStopped(str(record.get("stop_reason") or "stopped"),
                                 f"当日已停止（{record.get('stop_reason')}），拒绝继续请求")
            used = int(record.get("used") or 0)
            if used + n > self.daily_limit:
                record["stopped"] = True
                record["stop_reason"] = "daily_budget"
                record["stopped_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
                self._save_locked(record)
                raise DailyBudgetExceeded("daily_budget", f"当日请求预算 {self.daily_limit} 次已用尽")
            record["used"] = used + n
            self._save_locked(record)

    def mark_stopped(self, reason: str) -> None:
        with self._locked():
            record = self._load_locked()
            record["stopped"] = True
            record["stop_reason"] = reason
            record["stopped_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            self._save_locked(record)
