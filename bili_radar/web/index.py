"""运行目录索引：只把现有 data/runs 扫描成 SQLite 索引，不移动/改写运行产物。"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from .safe import UnsafeRunPath, ensure_safe_run

RUN_ID_RE = re.compile(r"^[^/\\\x00]+$")


class RunIndex:
    def __init__(self, runs_dir: Path, db_path: Path, gui_dir: Path | None = None) -> None:
        self.runs_dir = Path(runs_dir)
        self.db_path = Path(db_path)
        self.gui_dir = Path(gui_dir) if gui_dir else None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    path TEXT NOT NULL UNIQUE,
                    mode TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    summary_json TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS review_index (
                    run_id TEXT NOT NULL,
                    bvid TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(run_id, bvid, kind)
                )
            """)
            conn.commit()

    def rebuild(self) -> int:
        rows = []
        if self.runs_dir.exists():
            for path in sorted(self.runs_dir.iterdir(), key=lambda p: p.name):
                if not path.is_dir() or not RUN_ID_RE.match(path.name):
                    continue
                if not (path / "videos.json").exists():
                    continue
                try:
                    path.resolve().relative_to(self.runs_dir.resolve())
                except ValueError:
                    continue
                try:
                    ensure_safe_run(path)
                except UnsafeRunPath:
                    continue
                summary = self._scan_summary(path)
                if summary is None:
                    continue
                rows.append((path.name, str(path.resolve()), summary["mode"],
                             summary["updated_at"], json.dumps(summary, ensure_ascii=False)))
        review_rows = self._scan_reviews()
        with closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM runs")
            conn.executemany(
                "INSERT INTO runs(run_id,path,mode,updated_at,summary_json) VALUES(?,?,?,?,?)", rows)
            conn.execute("DELETE FROM review_index")
            conn.executemany(
                "INSERT INTO review_index(run_id,bvid,kind,revision,status,updated_at) "
                "VALUES(?,?,?,?,?,?)", review_rows)
            conn.commit()
        return len(rows)

    def _scan_reviews(self) -> list[tuple]:
        rows = []
        if self.gui_dir is None or not self.gui_dir.exists():
            return rows
        for run_dir in sorted(self.gui_dir.iterdir(), key=lambda item: item.name):
            if not run_dir.is_dir() or not RUN_ID_RE.match(run_dir.name):
                continue
            for kind in ("language", "transcript"):
                directory = run_dir / "reviews" / kind
                if not directory.exists():
                    continue
                for path in sorted(directory.glob("*.json")):
                    try:
                        data = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    revisions = data.get("revisions") if isinstance(data, dict) else None
                    if not isinstance(revisions, list) or not revisions:
                        continue
                    latest = revisions[-1]
                    if kind == "language":
                        status = str(latest.get("classification") or "")
                    else:
                        status = str(latest.get("status") or "")
                    rows.append((run_dir.name, path.stem, kind, int(latest.get("revision") or 0),
                                 status, str(latest.get("reviewed_at") or "")))
        return rows

    def _scan_summary(self, path: Path) -> dict | None:
        try:
            payload = json.loads((path / "videos.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        query = payload.get("query") or {}
        coverage = payload.get("coverage") or {}
        videos = [v for v in payload.get("videos") or [] if isinstance(v, dict) and v.get("bvid")]
        mode = "ranking" if query.get("source") == "ranking" else "keyword"
        manifest_path = path / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
        stages = {}
        for name in ("discover", "fetch", "transcribe", "analyze_jobs", "analyze_collect", "report"):
            if (manifest.get("stages") or {}).get(name):
                stages[name] = manifest["stages"][name]
        updated = manifest.get("updated_at") or manifest.get("created_at") or ""
        if not updated:
            updated = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(path.stat().st_mtime))
        return {
            "run_id": path.name,
            "mode": mode,
            "query": query,
            "coverage": coverage,
            "created_at": manifest.get("created_at") or "",
            "updated_at": updated,
            "stages": stages,
            "videos": len(videos),
            "candidate_count": coverage.get("candidate_count"),
            "selected_count": coverage.get("selected_count"),
            "snapshot_at": coverage.get("snapshot_at") or query.get("snapshot_at") or "",
            "has_report": (path / "report.md").exists(),
        }

    def list(self, *, limit: int = 100, offset: int = 0) -> list[dict]:
        with closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT summary_json FROM runs ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                (max(0, min(500, int(limit))), max(0, int(offset))),
            ).fetchall()
        result = []
        for row in rows:
            try:
                result.append(json.loads(row["summary_json"]))
            except ValueError:
                continue
        return result

    def path_for(self, run_id: str) -> Path | None:
        if not RUN_ID_RE.match(str(run_id or "")):
            return None
        with closing(self._connect()) as conn, conn:
            row = conn.execute("SELECT path FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        path = Path(row["path"]).resolve()
        root = self.runs_dir.resolve()
        try:
            path.relative_to(root)
        except ValueError:
            return None
        if not path.is_dir():
            return None
        return path

    def get(self, run_id: str) -> dict | None:
        with closing(self._connect()) as conn, conn:
            row = conn.execute("SELECT summary_json FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["summary_json"])
        except ValueError:
            return None
