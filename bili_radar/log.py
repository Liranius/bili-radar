"""轻量事件日志：stderr 摘要 + ``events.jsonl`` 明细。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Optional


class EventLog:
    def __init__(self, path: Optional[Path] = None, *, verbose: bool = False, quiet: bool = False) -> None:
        self.path = Path(path) if path else None
        self.verbose_enabled = verbose
        self.quiet = quiet
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def _record(self, level: str, event: str, message: str, fields: dict) -> None:
        if self.path is None:
            return
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "level": level, "event": event, "message": message}
        row.update(fields)
        try:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _emit(self, level: str, message: str, fields: dict) -> None:
        prefix = {"debug": "…", "info": "·", "warn": "!", "error": "×"}[level]
        extra = " ".join(f"{k}={v}" for k, v in fields.items())
        line = f"{prefix} {message}" + (f"  ({extra})" if extra and level in ("debug", "warn", "error") else "")
        print(line, file=sys.stderr, flush=True)

    def debug(self, event: str, message: str, **fields: Any) -> None:
        self._record("debug", event, message, fields)
        if self.verbose_enabled and not self.quiet:
            self._emit("debug", message, fields)

    def info(self, event: str, message: str, **fields: Any) -> None:
        self._record("info", event, message, fields)
        if not self.quiet:
            self._emit("info", message, fields)

    def warn(self, event: str, message: str, **fields: Any) -> None:
        self._record("warn", event, message, fields)
        self._emit("warn", message, fields)

    def error(self, event: str, message: str, **fields: Any) -> None:
        self._record("error", event, message, fields)
        self._emit("error", message, fields)
