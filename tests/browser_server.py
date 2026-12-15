"""One disposable FastAPI instance per Playwright case. Close stdin to stop it."""
from __future__ import annotations

from archive_refs import archive_field
import argparse
import asyncio
import json
import shutil
import socket
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bili_radar.review_import import import_m4
from bili_radar.run import Run
from bili_radar.web.app import create_app
from starlette.responses import FileResponse
from starlette.routing import Route

M4 = archive_field("m4")
AI = archive_field("ai")


def make_audio(path: Path, seconds: int) -> None:
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 1, 8000, 0, "NONE", ""))
        output.writeframes(b"\x80" * (8000 * seconds))


def make_p2(runs: Path) -> None:
    run = runs / "20261212T000000-P2-test"
    bvid = "BV1P2TEST01"
    (run / "audio").mkdir(parents=True)
    (run / "transcripts").mkdir()
    for page, seconds in [(1, 352), (2, 220)]:
        make_audio(run / "audio" / f"{bvid}-p{page}.m4a", seconds)
    files = {
        "videos.json": {
            "query": {"source": "keyword", "keyword": "P2测试"},
            "coverage": {"value": "complete", "candidate_count": 1, "selected_count": 1},
            "videos": [{"bvid": bvid, "rank": 1, "title": "P1/P2 复核保存测试",
                        "author": "test", "duration_s": 572, "play": 0, "like": 0,
                        "pubdate_iso": "2026-12-12", "url": "", "partition": ""}],
        },
        "manifest.json": {"schema_version": 1, "run_id": run.name,
                          "created_at": "2026-12-12T00:00:00+0800",
                          "stages": {"discover": {"updated_at": "2026-12-12T00:00:00+0800"}},
                          "executions": []},
        f"transcripts/{bvid}.json": {
            "bvid": bvid, "source": "asr", "status": "ok",
            "pages": [{"page": 1, "duration_s": 352}, {"page": 2, "duration_s": 220}],
            "segments": [{"page": 1, "start": 1, "end": 3, "text": "P1 秒"},
                         {"page": 2, "start": 12, "end": 15, "text": "P2 十二秒台词"}],
        },
    }
    for name, data in files.items():
        (run / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def serve(root: Path, suite: str) -> None:
    runs = root / "runs"
    runs.mkdir()
    if suite in ("archive", "reviews"):
        for name in (M4, AI):
            shutil.copytree(ROOT / "data" / "runs" / name, runs / name)
    elif suite == "p2":
        make_p2(runs)
    elif suite == "sample":
        from test_web_w1 import _make_run
        _make_run(root)
    elif suite == "audio":
        make_audio(root / "sample.wav", 25)
    static = ROOT / "frontend" / "dist"
    if not (static / "index.html").is_file():
        raise RuntimeError("Run pnpm build before browser tests")
    app = create_app(runs_dir=runs, gui_dir=root / "gui", state_dir=root / "state",
                     static_dir=static, token="browser-test", test_mode=True, task_stub=True)
    try:
        if suite == "audio":
            async def audio(request):
                return FileResponse(root / "sample.wav", media_type="audio/wav")
            app.router.routes.insert(0, Route("/api/runs/mock-run/videos/BVmock000001/audio", audio))
        if suite == "reviews":
            import_m4(Run(runs / M4), app.state.reviews)
            app.state.index.rebuild()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=5))
            def run_server():
                # The test server only handles short-lived sockets. On Windows
                # the proactor cannot always drain Chromium’s cancelled audio streams.
                loop = asyncio.SelectorEventLoop()
                try:
                    loop.run_until_complete(server.serve(sockets=[sock]))
                finally:
                    loop.run_until_complete(loop.shutdown_asyncgens())
                    loop.run_until_complete(loop.shutdown_default_executor())
                    loop.close()

            thread = threading.Thread(target=run_server, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 15
                while not server.started:
                    if not thread.is_alive() or time.monotonic() > deadline:
                        raise RuntimeError("FastAPI did not start")
                    time.sleep(.03)
                print(json.dumps({"base": f"http://127.0.0.1:{sock.getsockname()[1]}"}), flush=True)
                sys.stdin.readline()
            finally:
                server.should_exit = True
                thread.join(timeout=8)
                if thread.is_alive():
                    raise RuntimeError("FastAPI did not stop")
    finally:
        app.state.tasks.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("suite", choices=("empty", "sample", "audio", "p2", "archive", "reviews"))
    with tempfile.TemporaryDirectory(prefix="radar-browser-") as directory:
        serve(Path(directory), parser.parse_args().suite)
