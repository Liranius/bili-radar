"""Run a real local Web service for W3 cross-process heartbeat tests."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402

from bili_radar.web.app import create_app  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--state", required=True)
    parser.add_argument("--runs", required=True)
    parser.add_argument("--gui", required=True)
    parser.add_argument("--mode", choices=["hold", "fast"], required=True)
    args = parser.parse_args()
    app = create_app(runs_dir=Path(args.runs), state_dir=Path(args.state),
                     gui_dir=Path(args.gui), token="w3-test", test_mode=True,
                     task_stub=args.mode == "fast")
    if args.mode == "hold":
        app.state.tasks.stub = False
        app.state.tasks.pipeline = lambda task_id, task: time.sleep(60)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="error")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
