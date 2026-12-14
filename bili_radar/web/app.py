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
import time
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .agent import (CurationConflict, agent_lock, agent_status, curation_lock,
                     read_curation, write_curation)
from .index import RunIndex
from .read import (acceptance_status, artifact_status, budget_summary, report_status,
                   run_summary, video_detail, video_rows)
from .tasks import TaskError, TaskManager, TaskStore
from .safe import BVID_RE, UnsafeRunPath, ensure_safe_run
from ..analyze import collect, emit_jobs
from ..asr import transcript_state
from ..metrics.a8l import compute as compute_a8l
from ..reviews import ReviewConflict, ReviewError, ReviewStore, audio_path
from ..review_import import import_m4
from ..report_analysis import write_outputs
from ..run import Run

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
               test_mode: bool = False, gui_dir: Path | None = None,
               task_stub: bool = False) -> FastAPI:
    runs_dir = Path(runs_dir) if runs_dir else ROOT / "data" / "runs"
    state_dir = Path(state_dir) if state_dir else ROOT / "state"
    gui_dir = Path(gui_dir) if gui_dir else ROOT / "data" / "gui"
    static_dir = Path(static_dir) if static_dir else ROOT / "bili_radar" / "web" / "static"
    token = token or _read_token(state_dir / "web-token")
    index = RunIndex(runs_dir, state_dir / "gui.sqlite", gui_dir=gui_dir)
    index.rebuild()
    app = FastAPI(title="bili-radar", version="0.1.0")
    app.state.index = index
    app.state.token = token
    app.state.runs_dir = runs_dir
    app.state.state_dir = state_dir
    app.state.gui_dir = gui_dir
    reviews = ReviewStore(gui_dir)
    app.state.reviews = reviews
    task_store = TaskStore(state_dir / "tasks.sqlite")
    tasks = TaskManager(task_store, runs_dir, state_dir, stub=task_stub)
    app.state.task_store = task_store
    app.state.tasks = tasks

    def _public_task(task: dict | None) -> dict | None:
        if task and task.get("status") == "succeeded":
            tasks.reconcile_finalizing(task["task_id"])
            run_dir = runs_dir / str(task.get("run_id") or "")
            marker = run_dir / "discovery" / "recovery-finalizing.json"
            if marker.is_file():
                try:
                    owner = json.loads(marker.read_text(encoding="utf-8") or "{}")
                except (OSError, ValueError):
                    owner = {}
                if str(owner.get("task_id") or "") in {"", task["task_id"]}:
                    task = dict(task)
                    task["status"] = "running"
                    task["phase"] = "finalizing"
                    task["progress"] = min(float(task.get("progress") or 0), 0.99)
        return task

    @app.exception_handler(UnsafeRunPath)
    async def _unsafe_path(request: Request, exc: UnsafeRunPath):
        return JSONResponse({"error": {"code": "unsafe_path", "message": str(exc)}},
                            status_code=403)

    @app.exception_handler(TaskError)
    async def _task_error(request: Request, exc: TaskError):
        return JSONResponse({"error": {"code": exc.code, "message": str(exc)}},
                            status_code=exc.status)

    @app.exception_handler(ReviewError)
    async def _review_error(request: Request, exc: ReviewError):
        return JSONResponse({"error": {"code": "review_invalid", "message": str(exc)}},
                            status_code=400)

    @app.exception_handler(ReviewConflict)
    async def _review_conflict(request: Request, exc: ReviewConflict):
        return JSONResponse({"error": {"code": "review_conflict", "message": str(exc)}},
                            status_code=409)

    def check_host(request: Request) -> None:
        host = (request.headers.get("host") or "").split(":")[0].strip("[]").lower()
        if not (test_mode and host == "testserver") and host not in LOOPBACK_HOSTS:
            raise HTTPException(status_code=403, detail="只允许本机访问")
        origin = request.headers.get("origin")
        if origin:
            from urllib.parse import urlparse
            if origin == "null":
                raise HTTPException(status_code=403, detail="Origin: null 被拒绝")
            parsed = urlparse(origin)
            try:
                port = parsed.port or (443 if parsed.scheme == "https" else 80)
            except ValueError:
                raise HTTPException(status_code=403, detail="Origin 端口格式非法") from None
            allowed_ports = {request.url.port, 5173}
            if (parsed.scheme not in ("http", "https")
                    or not parsed.hostname
                    or parsed.hostname.lower() not in LOOPBACK_HOSTS
                    or port not in allowed_ports):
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
            response = await call_next(request)
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'",
            )
            return response
        except HTTPException as exc:
            return JSONResponse({"error": {"code": "forbidden", "message": exc.detail}},
                                status_code=exc.status_code)

    def resolve(run_id: str) -> Path:
        path = index.path_for(run_id)
        if path is None:
            raise HTTPException(status_code=404, detail="运行不存在")
        return path

    def safe_file(run_path: Path, *parts: str) -> Path:
        root = run_path.resolve()
        target = run_path.joinpath(*parts).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            raise HTTPException(status_code=403, detail="文件路径越界") from None
        if not target.is_file():
            raise HTTPException(status_code=404, detail="文件不存在")
        return target

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True, "w1": True, "w3": True, "readonly": False}

    @app.get("/api/session")
    def session(request: Request, response: Response, token: str = "") -> dict:
        supplied = token or request.cookies.get("bili_radar_token") or ""
        if not supplied or not hmac.compare_digest(supplied, app.state.token):
            raise HTTPException(status_code=401, detail="访问令牌无效")
        response.set_cookie("bili_radar_token", app.state.token, httponly=True,
                            samesite="strict", path="/")
        return {"ok": True, "readonly": False, "w3": True}

    def review_state(run_id: str, path: Path, bvid: str) -> str:
        language = reviews.latest(run_id, "language", bvid)
        quality = reviews.latest(run_id, "transcript", bvid)
        if language and (reviews._is_stale(path, language) or
                         (quality and reviews._is_stale(path, quality))):
            return "stale"
        if not language:
            return "pending"
        if language.get("classification") in ("N", "U"):
            return "done"
        if reviews.quality_effective(language, quality) and quality.get("status") in {"pass", "fail"}:
            return "done"
        return "language_done"

    def attach_a8l(run_id: str, path: Path, summary: dict) -> None:
        overlay = gui_dir / run_id / "reviews"
        if not overlay.exists():
            return
        try:
            summary.setdefault("metrics", {})["a8l"] = compute_a8l(
                Run(path), reviews, video_rows(run_id, path))
        except Exception:
            return

    @app.post("/api/runs")
    def create_run(request: Request, payload: dict = Body(...)) -> dict:
        mode = str(payload.get("mode") or "keyword")
        params = dict(payload)
        params.pop("mode", None)
        task = tasks.new_run(mode, params, request.headers.get("idempotency-key") or None)
        index.rebuild()
        return {"run_id": task["run_id"], "task": _public_task(task)}

    @app.get("/api/tasks")
    def list_tasks(limit: int = 50) -> dict:
        return {"tasks": [_public_task(item) for item in
                          task_store.list(limit=max(1, min(int(limit), 200)))]}

    @app.post("/api/tasks")
    def create_task(request: Request, payload: dict = Body(...)) -> dict:
        run_id = str(payload.get("run_id") or "")
        task_type = str(payload.get("type") or "pipeline")
        params = dict(payload.get("params") or {})
        task = tasks.new_task(run_id, task_type, params,
                              request.headers.get("idempotency-key") or None)
        return {"task": _public_task(task)}

    @app.get("/api/tasks/{task_id}")
    def get_task(task_id: str) -> dict:
        task = _public_task(task_store.get(task_id))
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        return task

    @app.post("/api/tasks/{task_id}/cancel")
    def cancel_task(task_id: str) -> dict:
        return _public_task(tasks.cancel(task_id))

    @app.post("/api/tasks/{task_id}/resume")
    def resume_task(task_id: str, request: Request) -> dict:
        return {"task": _public_task(tasks.resume(
            task_id, request.headers.get("idempotency-key") or None))}

    @app.get("/api/tasks/{task_id}/events")
    def task_events(task_id: str, request: Request):
        if not task_store.get(task_id):
            raise HTTPException(status_code=404, detail="任务不存在")
        try:
            after = int(request.headers.get("last-event-id") or request.query_params.get("after") or 0)
        except ValueError:
            after = 0

        def stream():
            nonlocal after
            idle = 0
            while True:
                events = task_store.events(task_id, after)
                for event in events:
                    after = int(event["id"])
                    yield (f"id: {after}\nevent: {event['event']}\n"
                           f"data: {json.dumps(event['data'], ensure_ascii=False)}\n\n")
                task = _public_task(task_store.get(task_id))
                if (task and task["status"] in {"succeeded", "failed", "canceled", "interrupted"}
                        and not events):
                    yield (f"event: end\ndata: "
                           f"{json.dumps({'status': task['status']}, ensure_ascii=False)}\n\n")
                    break
                idle += 1
                if idle > 600:
                    break
                time.sleep(0.25)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache",
                                          "X-Accel-Buffering": "no"})

    @app.get("/api/state/limits")
    def state_limits() -> dict:
        return {"budget": budget_summary(state_dir), "active_tasks": len(task_store.active())}

    @app.get("/api/runs")
    def list_runs(limit: int = 100, offset: int = 0) -> dict:
        runs = []
        for item in index.list(limit=limit, offset=offset):
            path = index.path_for(item["run_id"])
            if path is not None:
                try:
                    summary = run_summary(item["run_id"], path)
                    attach_a8l(item["run_id"], path, summary)
                    runs.append(summary)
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
        summary = run_summary(run_id, path)
        attach_a8l(run_id, path, summary)
        return summary

    @app.get("/api/runs/{run_id}/videos")
    def get_videos(run_id: str, filter: str = "all", q: str = "") -> dict:
        path = resolve(run_id)
        rows = video_rows(run_id, path)
        for row in rows:
            row["review_status"] = review_state(run_id, path, row["bvid"])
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
        language = reviews.latest(run_id, "language", bvid)
        quality = reviews.latest(run_id, "transcript", bvid)
        effective = reviews.quality_effective(language, quality)
        detail["review"] = {
            "language": language, "quality": quality,
            "quality_effective": effective,
            "quality_current_status": (quality.get("status") if effective else "pending"),
            "language_stale": bool(language and reviews._is_stale(path, language)),
            "quality_stale": bool(quality and reviews._is_stale(path, quality)),
            "status": "done" if language and ((effective and quality.get("status") in {"pass", "fail"})
                                               or language.get("classification") in ("N", "U")) else "pending",
        }
        pages = []
        for page in detail.get("transcript", {}).get("pages") or []:
            number = int(page.get("page") or 1)
            if (path / "audio" / f"{bvid}-p{number}.m4a").is_file():
                pages.append({"page": number,
                              "duration_s": float(page.get("duration_s") or 0),
                              "url": f"/api/runs/{run_id}/videos/{bvid}/audio?page={number}"})
        detail["audio"] = {"pages": pages}
        return detail

    @app.get("/api/runs/{run_id}/covers/{bvid}")
    def get_cover(run_id: str, bvid: str):
        path = resolve(run_id)
        if not all(ch.isalnum() or ch in "_-" for ch in bvid):
            raise HTTPException(status_code=400, detail="非法 BV")
        cover = safe_file(path, "covers", f"{bvid}.jpg")
        return FileResponse(cover, media_type="image/jpeg")

    @app.get("/api/runs/{run_id}/videos/{bvid}/transcript")
    def get_transcript(run_id: str, bvid: str, page: int = 1) -> dict:
        path = resolve(run_id)
        ensure_safe_run(path)
        if not BVID_RE.match(bvid):
            raise HTTPException(status_code=404, detail="视频不存在")
        transcript = Run(path).read_json(f"transcripts/{bvid}.json", {}) or {}
        if not transcript:
            raise HTTPException(status_code=404, detail="文稿尚未生成")
        segments = []
        for segment in transcript.get("segments") or []:
            if int(segment.get("page") or 1) != page:
                continue
            segments.append({
                "page": int(segment.get("page") or 1),
                "start": float(segment.get("start") or 0),
                "end": float(segment.get("end") or 0),
                "text": str(segment.get("text") or ""),
                "avg_logprob": segment.get("avg_logprob"),
                "no_speech_prob": segment.get("no_speech_prob"),
            })
        pages = [dict(item) for item in transcript.get("pages") or []]
        return {"run_id": run_id, "bvid": bvid, "page": page,
                "state": transcript_state(transcript), "pages": pages,
                "segments": segments, "source": transcript.get("source"),
                "reason": transcript.get("reason")}

    @app.get("/api/runs/{run_id}/videos/{bvid}/evidence")
    def get_evidence(run_id: str, bvid: str) -> dict:
        path = resolve(run_id)
        ensure_safe_run(path)
        if not BVID_RE.match(bvid):
            raise HTTPException(status_code=404, detail="视频不存在")
        evidence = Run(path).read_json(f"evidence/{bvid}.json", {}) or {}
        return {"run_id": run_id, "bvid": bvid, "items": evidence.get("items") or []}

    @app.get("/api/runs/{run_id}/videos/{bvid}/audio")
    def get_audio(run_id: str, bvid: str, page: int = 1, request: Request = None):
        path = resolve(run_id)
        ensure_safe_run(path)
        if not BVID_RE.match(bvid):
            raise HTTPException(status_code=404, detail="视频不存在")
        file = audio_path(path, bvid, max(1, page))
        if file is None:
            raise HTTPException(status_code=404, detail="音频尚未生成")
        size = file.stat().st_size
        range_header = request.headers.get("range") if request else None
        if not range_header:
            return Response(content=file.read_bytes(), media_type="audio/mp4",
                            headers={"Accept-Ranges": "bytes"})
        try:
            unit, raw = range_header.split("=", 1)
            start_s, end_s = raw.split("-", 1)
            if not start_s:
                suffix = int(end_s)
                if suffix <= 0:
                    raise ValueError
                start = max(0, size - suffix)
                end = size - 1
            else:
                start = int(start_s)
                end = min(int(end_s) if end_s else size - 1, size - 1)
        except (ValueError, AttributeError):
            raise HTTPException(status_code=416, detail="Range 格式错误") from None
        if start < 0 or start > end or start >= size:
            raise HTTPException(status_code=416, detail="Range 超出文件")
        length = end - start + 1

        with file.open("rb") as handle:
            handle.seek(start)
            payload = handle.read(length)
        return Response(content=payload, status_code=206, media_type="audio/mp4",
                        headers={"Content-Range": f"bytes {start}-{end}/{size}",
                                 "Accept-Ranges": "bytes",
                                 "Content-Length": str(len(payload))})

    @app.get("/api/runs/{run_id}/reviews")
    def list_reviews(run_id: str) -> dict:
        path = resolve(run_id)
        rows = video_rows(run_id, path)
        review_rows = reviews.summary(run_id, path, rows)
        return {"run_id": run_id, "reviews": review_rows,
                "a8l": compute_a8l(Run(path), reviews, rows)}

    @app.get("/api/runs/{run_id}/reviews/{kind}/{bvid}")
    def get_review(run_id: str, kind: str, bvid: str) -> dict:
        resolve(run_id)
        kind = "transcript" if kind == "quality" else kind
        if kind not in ("language", "transcript"):
            raise HTTPException(status_code=404, detail="复核类型不存在")
        return {"run_id": run_id, "bvid": bvid, "kind": kind,
                "revisions": reviews.revisions(run_id, kind, bvid)}

    def review_write(run_id: str, kind: str, bvid: str, payload: dict, request: Request) -> dict:
        path = resolve(run_id)
        header = request.headers.get("if-match")
        if header is None:
            raise HTTPException(status_code=428, detail="写复核必须提供 If-Match revision")
        try:
            expected = int(header.strip('"'))
        except ValueError:
            raise HTTPException(status_code=400, detail="If-Match 必须是 revision") from None
        with reviews.run_lock(run_id):
            record = reviews.append(run_id, path, kind, bvid, payload, expected_revision=expected)
            rows = video_rows(run_id, path)
            a8l = compute_a8l(Run(path), reviews, rows)
            reviews.write_metrics(run_id, a8l)
            index.rebuild()
        return {"record": record, "a8l": a8l}

    @app.put("/api/runs/{run_id}/reviews/language/{bvid}")
    def put_language(run_id: str, bvid: str, request: Request, payload: dict = Body(...)) -> dict:
        return review_write(run_id, "language", bvid, payload, request)

    @app.put("/api/runs/{run_id}/reviews/transcript/{bvid}")
    @app.put("/api/runs/{run_id}/reviews/quality/{bvid}")
    def put_transcript(run_id: str, bvid: str, request: Request, payload: dict = Body(...)) -> dict:
        return review_write(run_id, "transcript", bvid, payload, request)

    @app.post("/api/runs/{run_id}/reviews/import")
    def import_reviews(run_id: str) -> dict:
        path = resolve(run_id)
        with reviews.run_lock(run_id):
            try:
                result = import_m4(Run(path), reviews)
            except FileNotFoundError:
                raise HTTPException(status_code=404, detail="M4 归档不存在") from None
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None
            rows = video_rows(run_id, path)
            a8l = compute_a8l(Run(path), reviews, rows)
            reviews.write_metrics(run_id, a8l)
            index.rebuild()
        return {"run_id": run_id, "imported": result, "a8l": a8l}

    @app.get("/api/runs/{run_id}/metrics/a8l")
    def metrics_a8l(run_id: str) -> dict:
        path = resolve(run_id)
        return compute_a8l(Run(path), reviews, video_rows(run_id, path))

    @app.get("/api/runs/{run_id}/report")
    def get_report(run_id: str) -> dict:
        path = resolve(run_id)
        if not (path / "report.md").is_file():
            raise HTTPException(status_code=404, detail="报告尚未生成")
        valid, reason = report_status(path)
        if not valid:
            raise HTTPException(status_code=409, detail=f"报告不属于当前有效批次（{reason}）")
        report = safe_file(path, "report.md")
        rows = video_rows(run_id, path)
        return {"run_id": run_id, "markdown": report.read_text(encoding="utf-8"),
                "a8l": compute_a8l(Run(path), reviews, rows)}

    def _w4_run(run_id: str) -> tuple[Path, Run]:
        path = resolve(run_id)
        ensure_safe_run(path)
        discovery = path / "discovery"
        if any((discovery / name).is_file() for name in
               ("stopped.json", "recovery-pending.json", "recovery-finalizing.json")):
            raise HTTPException(status_code=409, detail="运行正在停止/恢复，不能进入分析交接")
        return path, Run(path)

    @app.get("/api/runs/{run_id}/agent")
    def get_agent(run_id: str) -> dict:
        _, run = _w4_run(run_id)
        return agent_status(run, gui_dir)

    @app.post("/api/runs/{run_id}/agent/emit-jobs")
    def emit_agent_jobs(run_id: str, payload: dict = Body(default={})) -> dict:
        path, run = _w4_run(run_id)
        with agent_lock(run):
            if any((path / "discovery" / name).is_file() for name in
                   ("stopped.json", "recovery-pending.json", "recovery-finalizing.json")):
                raise HTTPException(status_code=409, detail="运行正在停止/恢复，不能进入分析交接")
            started = time.time()
            try:
                summary = emit_jobs(run, limit=int(payload.get("limit") or 0),
                                    strategy=str(payload.get("strategy") or "hybrid"))
            except RuntimeError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from None
            batch = time.strftime("%Y%m%dT%H%M%S") + "-" + str(int(time.time() * 1000))[-4:]
            run.write_json("analysis/jobs/index.json", summary)
            run.record_execution("analyze_jobs", time.time() - started,
                                 success=int(summary.get("count") or 0) > 0,
                                 accepted=int(summary.get("count") or 0),
                                 count=int(summary.get("count") or 0), batch=batch)
            index.rebuild()
        return {"summary": summary, "agent": agent_status(run, gui_dir)}

    @app.post("/api/runs/{run_id}/agent/collect")
    def collect_agent(run_id: str) -> dict:
        path, run = _w4_run(run_id)
        with agent_lock(run):
            if any((path / "discovery" / name).is_file() for name in
                   ("stopped.json", "recovery-pending.json", "recovery-finalizing.json")):
                raise HTTPException(status_code=409, detail="运行正在停止/恢复，不能进入分析交接")
            started = time.time()
            last_jobs = run.last_execution("analyze_jobs") or {}
            batch = str(last_jobs.get("batch") or last_jobs.get("ended_at") or "")
            if batch and last_jobs.get("ended_at"):
                try:
                    from datetime import datetime
                    gap = max(0.0, time.time() - datetime.fromisoformat(
                        str(last_jobs["ended_at"])).timestamp())
                except ValueError:
                    gap = 0.0
                if gap > 0:
                    run.record_agent_wait(gap, started_at=str(last_jobs["ended_at"]),
                                          ended_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                          batch=batch)
            try:
                summary = collect(run)
            except RuntimeError as exc:
                run.record_execution("analyze_collect", time.time() - started,
                                     success=False, accepted=0, count=0, batch=batch,
                                     accepted_bvids=[], failed_claims=0)
                index.rebuild()
                raise HTTPException(status_code=409, detail=str(exc)) from None
            accepted = int(summary.get("accepted") or 0)
            run.record_execution("analyze_collect", time.time() - started,
                                 success=accepted > 0, accepted=accepted,
                                 count=accepted, batch=batch,
                                 accepted_bvids=summary.get("accepted_bvids") or [],
                                 failed_claims=int(summary.get("failed_claims") or 0))
            index.rebuild()
        return {"summary": summary, "agent": agent_status(run, gui_dir)}

    @app.post("/api/runs/{run_id}/report")
    def generate_report(run_id: str, payload: dict = Body(default={})) -> dict:
        path, run = _w4_run(run_id)
        formats = {str(item) for item in (payload.get("formats") or ["md"])}
        unknown = formats - {"md", "csv", "jsonl"}
        if unknown:
            raise HTTPException(status_code=400, detail=f"不支持的格式：{', '.join(sorted(unknown))}")
        with agent_lock(run):
            if any((path / "discovery" / name).is_file() for name in
                   ("stopped.json", "recovery-pending.json", "recovery-finalizing.json")):
                raise HTTPException(status_code=409, detail="运行正在停止/恢复，不能进入分析交接")
            started = time.time()
            last_collect = run.last_execution("analyze_collect") or {}
            batch = str(last_collect.get("batch") or "")
            result = write_outputs(run, formats=formats)
            run.record_execution("report", time.time() - started, success=True,
                                 batch=batch, formats=sorted(formats))
            result = write_outputs(run, formats=formats)
            index.rebuild()
        return {"outputs": result["outputs"], "counts": result["stats"]["counts"]}

    @app.get("/api/runs/{run_id}/agent/jobs/{bvid}")
    def get_agent_job(run_id: str, bvid: str) -> dict:
        path, _ = _w4_run(run_id)
        if not BVID_RE.match(bvid):
            raise HTTPException(status_code=404, detail="任务书不存在")
        job = safe_file(path, "analysis", "jobs", f"{bvid}.final.md")
        return {"bvid": bvid, "text": job.read_text(encoding="utf-8")}

    @app.get("/api/runs/{run_id}/agent/rejected/{bvid}")
    def get_agent_rejection(run_id: str, bvid: str) -> dict:
        path, _ = _w4_run(run_id)
        if not BVID_RE.match(bvid):
            raise HTTPException(status_code=404, detail="拒绝记录不存在")
        file = safe_file(path, "rejected", f"{bvid}.json")
        return {"bvid": bvid, "record": json.loads(file.read_text(encoding="utf-8"))}

    @app.get("/api/runs/{run_id}/curation")
    def get_curation(run_id: str) -> dict:
        _w4_run(run_id)
        return {"run_id": run_id, "curation": read_curation(gui_dir, run_id)}

    @app.get("/api/runs/{run_id}/curation/export")
    def export_curation(run_id: str):
        _w4_run(run_id)
        import csv
        import io
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["bvid", "status", "note", "updated_at"])
        for bvid, record in sorted(read_curation(gui_dir, run_id).items()):
            writer.writerow([bvid, record.get("status", ""), record.get("note", ""),
                             record.get("updated_at", "")])
        return Response(content=output.getvalue().encode("utf-8"),
                        media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition":
                                 "attachment; filename=curation.csv"})

    @app.put("/api/runs/{run_id}/curation/{bvid}")
    def put_curation(run_id: str, bvid: str, request: Request,
                     payload: dict = Body(...)) -> dict:
        path, _ = _w4_run(run_id)
        if not BVID_RE.match(bvid):
            raise HTTPException(status_code=404, detail="视频不存在")
        if bvid not in {str(item.get("bvid")) for item in video_rows(run_id, path)}:
            raise HTTPException(status_code=404, detail="视频不存在")
        match = request.headers.get("if-match")
        expected = None
        if match is not None:
            try:
                expected = int(match.strip('"'))
            except ValueError:
                raise HTTPException(status_code=400, detail="If-Match 必须是 revision") from None
        try:
            with curation_lock(gui_dir, run_id):
                record = write_curation(gui_dir, run_id, bvid, payload, expected)
        except CurationConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return {"run_id": run_id, "bvid": bvid, "record": record}

    def _export_valid(path: Path, name: str) -> bool:
        from ..run import Run as _Run
        run = _Run(path)
        if name in {"report.md", "acceptance.csv"}:
            return bool(artifact_status(path, name)[0])
        collect = run.last_execution("analyze_collect") or {}
        executions = (run.read_json("manifest.json", {}) or {}).get("executions") or []
        formatted = [entry for entry in executions
                     if entry.get("stage") == "report" and entry.get("formats")]
        report = formatted[-1] if formatted else {}
        collect_batch = str(collect.get("batch") or "")
        jobs_batch = str((run.last_execution("analyze_jobs") or {}).get("batch") or "")
        if not report and collect_batch and jobs_batch and collect_batch != jobs_batch:
            return False
        if report:
            report_batch = str(report.get("batch") or "")
            collect_batch = str(collect.get("batch") or "")
            jobs_batch = str((run.last_execution("analyze_jobs") or {}).get("batch") or "")
            if report_batch and collect_batch and report_batch != collect_batch:
                return False
            if report_batch and jobs_batch and report_batch != jobs_batch:
                return False
            if collect_batch and jobs_batch and collect_batch != jobs_batch:
                return False
            formats = report.get("formats") or []
            if name == "summary.csv" and "csv" not in formats:
                return False
            if name == "analysis.jsonl" and "jsonl" not in formats:
                return False
        jobs = {p.name[:-len(".final.md")]
                for p in (path / "analysis" / "jobs").glob("*.final.md")}
        accepted_list = collect.get("accepted_bvids")
        if isinstance(accepted_list, list):
            accepted = {str(bvid) for bvid in accepted_list} & jobs
        else:
            accepted = {bvid for bvid in jobs
                        if (path / "analysis" / f"{bvid}.json").is_file()}
        try:
            if name == "summary.csv":
                import csv
                with (path / "summary.csv").open(encoding="utf-8-sig", newline="") as handle:
                    bvids = [str(row.get("bvid") or "") for row in csv.DictReader(handle)]
            else:
                bvids = [str(json.loads(line).get("bvid") or "")
                         for line in (path / "analysis.jsonl").read_text(
                             encoding="utf-8").splitlines() if line.strip()]
        except (OSError, ValueError, KeyError):
            return False
        return len(bvids) == len(set(bvids)) and set(bvids) == accepted

    @app.get("/api/runs/{run_id}/exports")
    def list_exports(run_id: str) -> dict:
        path, _ = _w4_run(run_id)
        items = []
        for name in ("report.md", "summary.csv", "analysis.jsonl", "acceptance.csv"):
            file = path / name
            if not file.is_file():
                continue
            if not _export_valid(path, name):
                continue
            items.append({"name": name, "bytes": file.stat().st_size})
        return {"run_id": run_id, "exports": items}

    @app.get("/api/runs/{run_id}/exports/{name}")
    def get_export(run_id: str, name: str):
        path, _ = _w4_run(run_id)
        if name not in {"report.md", "summary.csv", "analysis.jsonl", "acceptance.csv"}:
            raise HTTPException(status_code=404, detail="导出不存在")
        if not _export_valid(path, name):
            raise HTTPException(status_code=409, detail="导出不属于当前有效批次")
        file = safe_file(path, name)
        media = ("text/markdown" if name.endswith(".md")
                 else "application/x-ndjson" if name.endswith(".jsonl")
                 else "text/csv")
        return FileResponse(file, media_type=media, filename=name)

    @app.get("/api/runs/{run_id}/acceptance")
    def get_acceptance(run_id: str) -> dict:
        path = resolve(run_id)
        if not (path / "acceptance.csv").is_file():
            raise HTTPException(status_code=404, detail="验收表尚未生成")
        valid, reason = acceptance_status(path)
        if not valid:
            raise HTTPException(status_code=409, detail=f"验收表不属于当前有效批次（{reason}）")
        file = safe_file(path, "acceptance.csv")
        rows = video_rows(run_id, path)
        return {"run_id": run_id, "csv": file.read_text(encoding="utf-8-sig"),
                "a8l": compute_a8l(Run(path), reviews, rows)}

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
