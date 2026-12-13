"""Helper for W3 cross-process reaper race tests."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--mode", choices=["heartbeat", "success", "reap", "legacy"], required=True)
    parser.add_argument("--marker", required=True)
    parser.add_argument("--release", required=True)
    parser.add_argument("--result", required=True)
    args = parser.parse_args()
    marker = Path(args.marker)
    release = Path(args.release)
    if args.mode in {"heartbeat", "success"}:
        conn = sqlite3.connect(args.db, isolation_level=None)
        conn.execute("BEGIN IMMEDIATE")
        if args.mode == "heartbeat":
            conn.execute("UPDATE tasks SET heartbeat_epoch=? WHERE task_id=?", (time.time(), args.task))
        else:
            conn.execute("UPDATE tasks SET status='succeeded', phase='done', ended_at=? "
                         "WHERE task_id=? AND status='running'", (time.strftime("%Y-%m-%dT%H:%M:%S%z"), args.task))
        marker.write_text("locked", encoding="utf-8")
        while not release.exists():
            time.sleep(0.01)
        conn.commit()
        conn.close()
        return 0

    if args.mode == "legacy":
        # Deliberately reproduces the old select-then-unconditional-update race.
        conn = sqlite3.connect(args.db, isolation_level=None)
        ids = [row[0] for row in conn.execute(
            "SELECT task_id FROM tasks WHERE status IN ('running','canceling') AND heartbeat_epoch<=?",
            (time.time() - 8,)).fetchall()]
        marker.write_text("selected", encoding="utf-8")
        while not release.exists():
            time.sleep(0.01)
        if ids:
            conn.execute("UPDATE tasks SET status='interrupted', phase='interrupted', ended_at=?, worker_id='' "
                         "WHERE task_id IN ({})".format(",".join("?" * len(ids))),
                         (time.strftime("%Y-%m-%dT%H:%M:%S%z"), *ids))
            conn.commit()
        conn.close()
        Path(args.result).write_text(json.dumps({"ids": ids}), encoding="utf-8")
        return 0

    from bili_radar.web.tasks import TaskStore
    store = TaskStore.__new__(TaskStore)
    store.path = Path(args.db)
    store.lock = threading.RLock()
    ids = store.reap_stale("")
    Path(args.result).write_text(json.dumps({"ids": ids}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
