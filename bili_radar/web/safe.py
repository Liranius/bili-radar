"""Web 只读文件访问的最终路径校验。"""

from __future__ import annotations

from pathlib import Path

CRITICAL_READS = (
    "videos.json", "manifest.json", "transcripts", "evidence", "analysis",
    "enrich", "rejected", "insufficient", "covers", "report.md", "acceptance.csv",
)


class UnsafeRunPath(RuntimeError):
    pass


def ensure_safe_run(path: Path) -> None:
    """任何关键文件的最终解析路径越出 run 根目录即拒绝。"""

    root = path.resolve()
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
