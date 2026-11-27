"""日预算与停止状态：跨命令、跨运行共享。

`state/limits.json` 记录当天已用请求数、是否已停止及原因。任何一次请求
都先经过这里；停止后同日再启动会直接拒绝，不再打接口。
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

CN_TZ = timezone(timedelta(hours=8))


class StopSignal(Exception):
    """应当中止整条命令的信号。"""

    def __init__(self, reason: str, message: str = "") -> None:
        self.reason = reason
        super().__init__(message or f"运行已停止（{reason}）")


class RunStopped(StopSignal):
    """当日已处于停止状态。"""


class DailyBudgetExceeded(StopSignal):
    """当日请求预算耗尽。"""


def _today() -> str:
    return datetime.now(CN_TZ).strftime("%Y-%m-%d")


class LimitStore:
    def __init__(self, path: str | Path, daily_limit: int = 300, *, today: Optional[str] = None) -> None:
        self.path = Path(path)
        self.daily_limit = max(0, int(daily_limit))
        self.today = today or _today()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._record = self._load()

    # ------------------------------------------------------------------ 持久化
    def _default(self) -> dict:
        return {
            "date": self.today,
            "used": 0,
            "daily_limit": self.daily_limit,
            "stopped": False,
            "stop_reason": None,
            "stopped_at": None,
            "updated_at": None,
        }

    def _load(self) -> dict:
        record: dict = {}
        if self.path.exists():
            try:
                record = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                record = {}
        if record.get("date") != self.today:
            record = self._default()
            self._save(record)
        record["daily_limit"] = self.daily_limit
        record.setdefault("used", 0)
        record.setdefault("stopped", False)
        record.setdefault("stop_reason", None)
        record.setdefault("stopped_at", None)
        return record

    def _save(self, record: Optional[dict] = None) -> None:
        payload = dict(record if record is not None else self._record)
        payload["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------ 对外
    def snapshot(self) -> dict:
        return {
            "date": self._record.get("date"),
            "used": int(self._record.get("used") or 0),
            "daily_limit": self.daily_limit,
            "remaining": max(0, self.daily_limit - int(self._record.get("used") or 0)),
            "stopped": bool(self._record.get("stopped")),
            "stop_reason": self._record.get("stop_reason"),
            "stopped_at": self._record.get("stopped_at"),
        }

    def consume(self, n: int = 1) -> None:
        if self._record.get("stopped"):
            raise RunStopped(str(self._record.get("stop_reason") or "stopped"),
                             f"当日已停止（{self._record.get('stop_reason')}），拒绝继续请求")
        used = int(self._record.get("used") or 0)
        if used + n > self.daily_limit:
            self.mark_stopped("daily_budget")
            raise DailyBudgetExceeded("daily_budget", f"当日请求预算 {self.daily_limit} 次已用尽")
        self._record["used"] = used + n
        self._save()

    def mark_stopped(self, reason: str) -> None:
        self._record["stopped"] = True
        self._record["stop_reason"] = reason
        self._record["stopped_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        self._save()
