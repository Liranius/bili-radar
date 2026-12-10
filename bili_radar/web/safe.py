"""Web 只读文件访问的最终路径校验。"""

from __future__ import annotations

import json
import re
from pathlib import Path

BVID_RE = re.compile(r"^[A-Za-z0-9]{1,32}$")

CRITICAL_READS = (
    "videos.json", "manifest.json", "transcripts", "evidence", "analysis",
    "enrich", "rejected", "insufficient", "covers", "report.md", "acceptance.csv",
)


class UnsafeRunPath(RuntimeError):
    pass


def ensure_safe_run(path: Path) -> None:
    """任何关键文件的最终解析路径越出 run 根目录即拒绝。"""

    root = path.resolve()
    videos_file = path / "videos.json"
    if videos_file.exists():
        try:
            payload = json.loads(videos_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise UnsafeRunPath("videos.json 无法解析") from None
        for video in (payload.get("videos") or []) if isinstance(payload, dict) else []:
            if isinstance(video, dict) and not BVID_RE.match(str(video.get("bvid") or "")):
                raise UnsafeRunPath("videos.json 含非法 BV")
    manifest_file = path / "manifest.json"
    if manifest_file.exists():
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise UnsafeRunPath("manifest.json 无法解析") from None
        collect = (manifest.get("stages") or {}).get("analyze_collect") or {}
        for bvid in collect.get("accepted_bvids") or []:
            if not BVID_RE.match(str(bvid or "")):
                raise UnsafeRunPath("收集记录含非法 BV")
    for relative in CRITICAL_READS:
        target = path / relative
        if not target.exists():
            continue
        resolved = target.resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            raise UnsafeRunPath(f"运行文件越界：{relative}") from None
        if target.is_dir():
            for child in target.rglob("*"):
                if not child.is_file():
                    continue
                try:
                    child.resolve().relative_to(root)
                except ValueError:
                    raise UnsafeRunPath(f"运行文件越界：{relative}/{child.name}") from None
