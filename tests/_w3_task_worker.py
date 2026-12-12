"""Hold a W3 task in a separate Python process for heartbeat tests."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bili_radar.web.tasks import TaskManager, TaskStore  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", required=True)
    parser.add_argument("--runs", required=True)
    parser.add_argument("--ready", required=True)
    parser.add_argument("--task", required=True)
    args = parser.parse_args()
    store = TaskStore(Path(args.state) / "tasks.sqlite")
    manager = TaskManager(store, Path(args.runs), Path(args.state), stub=False)
    manager.pipeline = lambda task_id, task: time.sleep(60)
    task = manager.new_run("keyword", {"keyword": "heartbeat-process"}, "heartbeat-process")
    Path(args.task).write_text(task["task_id"], encoding="utf-8")
    Path(args.ready).write_text("ready", encoding="utf-8")
    while True:
        time.sleep(1)


if __name__ == "__main__":
    raise SystemExit(main())
