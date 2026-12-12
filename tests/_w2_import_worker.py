"""Test helper: pause/fail an M4 import in a separate process."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bili_radar.review_import import import_m4  # noqa: E402
from bili_radar.reviews import ReviewStore  # noqa: E402
from bili_radar.run import Run  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--gui-dir", required=True)
    parser.add_argument("--ready", required=True)
    parser.add_argument("--release", required=True)
    parser.add_argument("--error", required=True)
    args = parser.parse_args()
    store = ReviewStore(Path(args.gui_dir))
    run = Run(Path(args.run_dir))
    original = store.append
    calls = {"n": 0}

    def flaky(*call_args, **kwargs):
        calls["n"] += 1
        result = original(*call_args, **kwargs)
        if calls["n"] == 1:
            Path(args.ready).write_text(str(os.getpid()), encoding="utf-8")
            deadline = time.time() + 30
            while not Path(args.release).exists() and time.time() < deadline:
                time.sleep(0.02)
        if calls["n"] == 2:
            raise OSError("cross-process simulated failure")
        return result

    store.append = flaky
    try:
        import_m4(run, store)
    except Exception as error:  # noqa: BLE001 - helper records failure for parent
        Path(args.error).write_text(f"{type(error).__name__}: {error}", encoding="utf-8")
        return 1
    Path(args.error).write_text("NO_ERROR", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
