"""运行目录：一次运行一个目录，写入参数、产物与阶段状态。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Optional

DEFAULT_RUNS_ROOT = Path("data") / "runs"
_SLUG_BAD = re.compile(r'[<>:"/\\|?*\s]+')


def make_run_id(keyword: str, params: dict, *, now: Optional[time.struct_time] = None) -> str:
    stamp = time.strftime("%Y%m%dT%H%M%S", now or time.localtime())
    slug = _SLUG_BAD.sub("-", keyword).strip("-") or "run"
    digest = hashlib.sha1(json.dumps(params, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]
    # 同一秒、同参数也必须能各自落盘，不能互相覆盖
    return f"{stamp}-{slug[:24]}-{digest}-{uuid.uuid4().hex[:4]}"


def _iso(ts: Optional[float] = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(ts if ts is not None else time.time()))


class Run:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    @classmethod
    def create(cls, root: str | Path, keyword: str, params: dict) -> "Run":
        base = Path(root)
        for _ in range(5):
            run = cls(base / make_run_id(keyword, params))
            if not run.path.exists():
                run.ensure(keyword=keyword, params=params)
                return run
        raise RuntimeError("无法生成唯一的运行目录")

    @classmethod
    def latest(cls, root: str | Path = DEFAULT_RUNS_ROOT) -> "Run":
        base = Path(root)
        candidates = [p for p in base.glob("*") if (p / "manifest.json").exists()] if base.exists() else []
        if not candidates:
            raise FileNotFoundError(f"{base} 下还没有任何运行记录，先执行 bili-radar discover")
        return cls(max(candidates, key=lambda p: (p / "manifest.json").stat().st_mtime))

    @classmethod
    def resolve(cls, location: str | Path | None = None,
                root: str | Path = DEFAULT_RUNS_ROOT) -> "Run":
        if not location or str(location) in ("latest", ""):
            return cls.latest(root)
        path = Path(location)
        if not path.exists():
            candidate = Path(root) / str(location)
            if candidate.exists():
                path = candidate
        if not path.exists():
            raise FileNotFoundError(f"运行目录不存在：{path}")
        return cls(path)

    def ensure(self, *, keyword: str = "", params: Optional[dict] = None) -> "Run":
        self.path.mkdir(parents=True, exist_ok=True)
        if not (self.path / "manifest.json").exists():
            self.write_json("manifest.json", {
                "schema_version": 1,
                "run_id": self.path.name,
                "keyword": keyword,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "params": params or {},
                "stages": {},
                "executions": [],
            })
        return self

    def read_json(self, relative: str, default: Any = None) -> Any:
        path = self.path / relative
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def _atomic_write(self, relative: str, text: str) -> Path:
        path = self.path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
        return path

    def write_json(self, relative: str, payload: Any) -> Path:
        return self._atomic_write(relative, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")

    def write_text(self, relative: str, text: str) -> Path:
        return self._atomic_write(relative, text)

    def write_bytes(self, relative: str, data: bytes) -> Path:
        path = self.path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        return path

    def record_stage(self, stage: str, **fields: Any) -> None:
        manifest = self.read_json("manifest.json", {}) or {}
        record = manifest.setdefault("stages", {}).setdefault(stage, {})
        record.update(fields)
        record["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        record["updated_ts"] = time.time()
        self.write_json("manifest.json", manifest)

    def record_execution(self, stage: str, duration_s: float, *,
                         started_at: Optional[str] = None,
                         ended_at: Optional[str] = None, **extra: Any) -> None:
        manifest = self.read_json("manifest.json", {}) or {}
        now = time.time()
        ended_at = ended_at or _iso(now)
        started_at = started_at or _iso(now - max(0.0, float(duration_s)))
        entry = {
            "stage": stage,
            "started_at": started_at,
            "ended_at": ended_at,
            "duration_s": round(max(0.0, float(duration_s)), 3),
            "model_calls": int(extra.pop("model_calls", 0)),
            "cost_cny": float(extra.pop("cost_cny", 0.0)),
            "success": bool(extra.pop("success", True)),
            **extra,
        }
        if stage == "analyze_jobs" and not entry.get("batch"):
            entry["batch"] = f"jobs-{ended_at}-{uuid.uuid4().hex[:6]}"
        manifest.setdefault("executions", []).append(entry)
        manifest["updated_at"] = ended_at
        self.write_json("manifest.json", manifest)

    def record_agent_wait(self, duration_s: float, *, started_at: str, ended_at: str,
                          batch: str = "") -> None:
        if batch and self.has_agent_wait(batch):
            return
        self.record_execution("agent_wait", duration_s, started_at=started_at,
                              ended_at=ended_at, batch=batch)

    def has_agent_wait(self, batch: str) -> bool:
        manifest = self.read_json("manifest.json", {}) or {}
        return any(entry.get("stage") == "agent_wait" and entry.get("batch") == batch
                   for entry in manifest.get("executions") or [])

    def last_execution(self, stage: str) -> Optional[dict]:
        manifest = self.read_json("manifest.json", {}) or {}
        entries = [entry for entry in manifest.get("executions") or [] if entry.get("stage") == stage]
        return entries[-1] if entries else None
