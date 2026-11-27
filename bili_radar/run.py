"""运行目录：一次运行一个目录，写入参数、产物与阶段状态。"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Optional

DEFAULT_RUNS_ROOT = Path("data") / "runs"
_SLUG_BAD = re.compile(r'[<>:"/\\|?*\s]+')


def make_run_id(keyword: str, params: dict, *, now: Optional[time.struct_time] = None) -> str:
    stamp = time.strftime("%Y%m%dT%H%M%S", now or time.localtime())
    slug = _SLUG_BAD.sub("-", keyword).strip("-") or "run"
    digest = hashlib.sha1(json.dumps(params, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]
    return f"{stamp}-{slug[:24]}-{digest}"


class Run:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    @classmethod
    def create(cls, root: str | Path, keyword: str, params: dict) -> "Run":
        run = cls(Path(root) / make_run_id(keyword, params))
        run.ensure(keyword=keyword, params=params)
        return run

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

    def write_json(self, relative: str, payload: Any) -> Path:
        path = self.path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path

    def write_text(self, relative: str, text: str) -> Path:
        path = self.path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def record_stage(self, stage: str, **fields: Any) -> None:
        manifest = self.read_json("manifest.json", {}) or {}
        record = manifest.setdefault("stages", {}).setdefault(stage, {})
        record.update(fields)
        record["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        self.write_json("manifest.json", manifest)
