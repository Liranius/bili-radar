"""W1 只读 Web API：FastAPI + Vue 静态资源。

只读边界：
- data/runs 只通过 read.py 读取，并强制 persist_redactions=False；
- 唯一写入 state/gui.sqlite、state/web-token，不触碰运行目录；
- 所有 API（除 session/health）要求本地 token。
"""

from __future__ import annotations

import hmac
import json
import secrets
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .index import RunIndex
from .read import (budget_summary, report_is_stale, report_text, run_summary,
                   video_detail, video_rows)

ROOT = Path(__file__).resolve().parents[2]
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _read_token(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    value = secrets.token_urlsafe(24)
    path.write_text(value + "\n", encoding="utf-8")
    return value


def create_app(*, runs_dir: Path | None = None, state_dir: Path | None = None,
               static_dir: Path | None = None, token: str | None = None,
               test_mode: bool = False) -> FastAPI:
    runs_dir = Path(runs_dir) if runs_dir else ROOT / "data" / "runs"
    state_dir = Path(state_dir) if state_dir else ROOT / "state"
    static_dir = Path(static_dir) if static_dir else ROOT / "bili_radar" / "web" / "static"
    token = token or _read_token(state_dir / "web-token")
    index = RunIndex(runs_dir, state_dir / "gui.sqlite")
    index.rebuild()
    app = FastAPI(title="bili-radar", version="0.1.0")
    app.state.index = index
    app.state.token = token
    app.state.runs_dir = runs_dir
    app.state.state_dir = state_dir

    def check_host(request: Request) -> None:
        host = (request.headers.get("host") or "").split(":")[0].strip("[]").lower()
        if test_mode and host == "testserver":
            return
        if host not in LOOPBACK_HOSTS:
            raise HTTPException(status_code=403, detail="只允许本机访问")
        origin = request.headers.get("origin")
        if origin:
            from urllib.parse import urlparse
            parsed = urlparse(origin)
            if parsed.hostname and parsed.hostname.lower() not in LOOPBACK_HOSTS:
                raise HTTPException(status_code=403, detail="跨站请求被拒绝")

    @app.middleware("http")
    async def _auth(request: Request, call_next):
        try:
            check_host(request)
            path = request.url.path
            if path.startswith("/api/") and path not in ("/api/session", "/api/health"):
                supplied = (request.headers.get("x-bili-radar-token")
                            or request.cookies.get("bili_radar_token") or "")
                if not supplied or not hmac.compare_digest(supplied, token):
                    return JSONResponse({"error": {"code": "unauthorized",
                                                   "message": "缺少本地访问令牌"}}, status_code=401)
            return await call_next(request)
        except HTTPException as exc:
            return JSONResponse({"error": {"code": "forbidden", "message": exc.detail}},
                                status_code=exc.status_code)

    def resolve(run_id: str) -> Path:
        path = index.path_for(run_id)
        if path is None:
            raise HTTPException(status_code=404, detail="运行不存在")
        return path

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True, "w1": True, "readonly": True}

    @app.get("/api/session")
    def session(request: Request, response: Response, token: str = "") -> dict:
        supplied = token or request.cookies.get("bili_radar_token") or ""
        if not supplied or not hmac.compare_digest(supplied, app.state.token):
            raise HTTPException(status_code=401, detail="访问令牌无效")
        response.set_cookie("bili_radar_token", app.state.token, httponly=True,
                            samesite="strict", path="/")
        return {"ok": True, "readonly": True}

    @app.get("/api/runs")
    def list_runs(limit: int = 100, offset: int = 0) -> dict:
        runs = []
        for item in index.list(limit=limit, offset=offset):
            path = index.path_for(item["run_id"])
            if path is not None:
                try:
                    runs.append(run_summary(item["run_id"], path))
                    continue
                except Exception:
                    pass
            item.setdefault("counts", {"videos": item.get("videos", 0), "accepted": 0,
                                       "pending": 0, "a1": 0, "a2": 0, "a4": 0, "a8": 0})
            item.setdefault("metrics", {"a1": 0, "a2": 0, "a3": 0, "a4": 0, "a8": 0,
                                        "videos": item.get("videos", 0),
                                        "a8l": {"applicable": item.get("mode") == "ranking",
                                                "status": "not_integrated", "message": "数据不完整"}})
            item.setdefault("workflow", "unknown")
            item.setdefault("stages", {})
            runs.append(item)
        return {"runs": runs, "budget": budget_summary(state_dir)}

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> dict:
        path = resolve(run_id)
        return run_summary(run_id, path)

    @app.get("/api/runs/{run_id}/videos")
    def get_videos(run_id: str, filter: str = "all", q: str = "") -> dict:
        path = resolve(run_id)
        rows = video_rows(run_id, path)
        if filter == "failed":
            rows = [row for row in rows if row["degraded"] or not row["analysis"]]
        elif filter == "awaiting":
            rows = [row for row in rows if not row["analysis"]]
        elif filter == "review":
            rows = [row for row in rows if row["review_status"] != "done"]
        if q:
            needle = q.lower()
            rows = [row for row in rows if needle in row["title"].lower()
                    or needle in row["bvid"].lower()]
        return {"run_id": run_id, "videos": rows}

    @app.get("/api/runs/{run_id}/videos/{bvid}")
    def get_video(run_id: str, bvid: str) -> dict:
        path = resolve(run_id)
        detail = video_detail(run_id, path, bvid)
        if detail is None:
            raise HTTPException(status_code=404, detail="视频不存在")
        return detail

    @app.get("/api/runs/{run_id}/covers/{bvid}")
    def get_cover(run_id: str, bvid: str):
        path = resolve(run_id)
        if not all(ch.isalnum() or ch in "_-" for ch in bvid):
            raise HTTPException(status_code=400, detail="非法 BV")
        cover = path / "covers" / f"{bvid}.jpg"
        if not cover.exists():
            raise HTTPException(status_code=404, detail="封面不存在")
        return FileResponse(cover, media_type="image/jpeg")

    @app.get("/api/runs/{run_id}/report")
    def get_report(run_id: str) -> dict:
        path = resolve(run_id)
        if report_is_stale(path):
            raise HTTPException(status_code=409, detail="报告早于当前分析任务书，已拒绝展示旧报告")
        text = report_text(run_id, path)
        if text is None:
            raise HTTPException(status_code=404, detail="报告尚未生成")
        return {"run_id": run_id, "markdown": text}

    @app.get("/api/runs/{run_id}/acceptance")
    def get_acceptance(run_id: str) -> dict:
        path = resolve(run_id)
        file = path / "acceptance.csv"
        if not file.exists():
            raise HTTPException(status_code=404, detail="验收表尚未生成")
        return {"run_id": run_id, "csv": file.read_text(encoding="utf-8-sig")}

    @app.post("/api/index/rebuild")
    def rebuild() -> dict:
        return {"count": index.rebuild()}

    # 静态资源最后挂载，避免覆盖 /api
    if static_dir.exists():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="frontend")
    else:
        @app.get("/")
        def missing_frontend() -> dict:
            return {"error": {"code": "frontend_missing",
                              "message": "frontend/dist 不存在，请先执行 pnpm build"}}
    return app
