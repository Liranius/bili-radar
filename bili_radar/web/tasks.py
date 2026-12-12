"""W3 后台任务：持久化、跨进程协调、阶段产物与 SSE 事件。"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from ..discover import (DEFAULT_FILTERS, DiscoverOptions, RankingOptions,
                        discover, discover_ranking)
from ..fetch import FetchOptions, fetch_run
from ..http import BiliClient, BudgetExceeded
from ..limits import StopSignal
from ..reviews import RUN_ID_RE, _RunFileLock
from ..run import Run
from ..transcribe import TranscribeOptions, transcribe_run
from .read import budget_summary

TERMINAL = {"succeeded", "failed", "canceled", "interrupted"}
ACTIVE = {"queued", "running", "canceling"}
HEAVY = {"pipeline", "discover", "fetch", "transcribe"}
HEARTBEAT_TIMEOUT = 8.0
HEARTBEAT_INTERVAL = 2.0


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


class TaskError(Exception):
    def __init__(self, message: str, code: str = "invalid_parameter", status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


class TaskCanceled(Exception):
    pass


class TaskStopped(Exception):
    def __init__(self, reason: str, message: str, result: dict | None = None):
        self.reason = reason
        self.result = result or {}
        super().__init__(message)


class TaskStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS tasks(
                    task_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    phase TEXT NOT NULL,
                    progress REAL NOT NULL DEFAULT 0,
                    params_json TEXT NOT NULL DEFAULT '{}',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '',
                    idempotency_key TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    ended_at TEXT,
                    worker_id TEXT NOT NULL DEFAULT '',
                    heartbeat_epoch REAL NOT NULL DEFAULT 0,
                    cancel_requested INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_run ON tasks(run_id, created_at);
                CREATE TABLE IF NOT EXISTS task_events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    event TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_task ON task_events(task_id, id);
            """)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(tasks)")}
            for name, ddl in (
                ("worker_id", "ALTER TABLE tasks ADD COLUMN worker_id TEXT NOT NULL DEFAULT ''"),
                ("heartbeat_epoch", "ALTER TABLE tasks ADD COLUMN heartbeat_epoch REAL NOT NULL DEFAULT 0"),
                ("cancel_requested", "ALTER TABLE tasks ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0"),
            ):
                if name not in columns:
                    conn.execute(ddl)
            cutoff = time.time() - HEARTBEAT_TIMEOUT
            conn.execute("""UPDATE tasks SET status='interrupted', phase='interrupted',
                            ended_at=?, worker_id='' WHERE status IN ('running','canceling')
                            AND (heartbeat_epoch<=? OR heartbeat_epoch IS NULL)""",
                         (_now(), cutoff))
            conn.commit()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _row(self, task_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        return self._decode(row) if row else None

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict:
        item = dict(row)
        item["params"] = json.loads(item.pop("params_json") or "{}")
        item["result"] = json.loads(item.pop("result_json") or "{}")
        item["cancel_requested"] = bool(item.get("cancel_requested"))
        return item

    def get(self, task_id: str) -> dict | None:
        return self._row(task_id)

    def get_by_idempotency(self, key: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE idempotency_key=?", (key,)).fetchone()
        return self._decode(row) if row else None

    def list(self, limit: int = 50) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._decode(row) for row in rows]

    def active(self, run_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM tasks WHERE status IN ('queued','running','canceling')"
        args: list[Any] = []
        if run_id:
            sql += " AND run_id=?"
            args.append(run_id)
        with self._connect() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [self._decode(row) for row in rows]

    def create(self, run_id: str, task_type: str, params: dict, key: str) -> dict:
        with self.lock:
            existing = self.get_by_idempotency(key)
            if existing:
                return existing
            active = self.active()
            if active and any(item["type"] in HEAVY for item in active) and task_type in HEAVY:
                raise TaskError("已有重型任务在执行", "conflict", 409)
            if any(item["run_id"] == run_id for item in active):
                raise TaskError("该运行已有活跃任务", "conflict", 409)
            task_id = uuid.uuid4().hex
            with self._connect() as conn:
                conn.execute("""INSERT INTO tasks(task_id,run_id,type,status,phase,progress,
                                params_json,result_json,error,idempotency_key,created_at)
                                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                             (task_id, run_id, task_type, "queued", "queued", 0.0,
                              _json(params), "{}", "", key, _now()))
                conn.commit()
            self.event(task_id, "queued", {"status": "queued", "phase": "queued"})
            return self._row(task_id) or {}

    def start(self, task_id: str, phase: str, worker_id: str) -> bool:
        with self.lock, self._connect() as conn:
            cursor = conn.execute("""UPDATE tasks SET status='running', phase=?, progress=0,
                                    started_at=?, worker_id=?, heartbeat_epoch=?
                                    WHERE task_id=? AND status='queued'""",
                                  (phase, _now(), worker_id, time.time(), task_id))
            conn.commit()
            return cursor.rowcount == 1

    def heartbeat(self, worker_id: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE tasks SET heartbeat_epoch=? WHERE worker_id=? "
                         "AND status IN ('running','canceling')", (time.time(), worker_id))
            conn.commit()

    def finish(self, task_id: str, status: str, phase: str, *, result: dict | None = None,
               error: str = "", worker_id: str = "") -> bool:
        status_sql = "status IN ('running','canceling')" if status == "canceled" else "status='running'"
        with self.lock, self._connect() as conn:
            cursor = conn.execute(f"""UPDATE tasks SET status=?, phase=?,
                                    progress=CASE WHEN ?='succeeded' THEN 1.0 ELSE progress END,
                                    result_json=COALESCE(?, result_json), error=?, ended_at=?
                                    WHERE task_id=? AND {status_sql}
                                    AND (?='' OR worker_id=?)""",
                                  (status, phase, status,
                                   _json(result) if result is not None else None,
                                   error, _now(), task_id, worker_id, worker_id))
            conn.commit()
            return cursor.rowcount == 1

    def update(self, task_id: str, **fields: Any) -> None:
        allowed = {"status", "phase", "progress", "result", "error", "started_at", "ended_at"}
        pairs, args = [], []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "result":
                value = _json(value)
                key = "result_json"
            pairs.append(f"{key}=?")
            args.append(value)
        if not pairs:
            return
        args.append(task_id)
        with self.lock, self._connect() as conn:
            conn.execute(f"UPDATE tasks SET {', '.join(pairs)} WHERE task_id=?", args)
            conn.commit()

    def event(self, task_id: str, event: str, data: dict) -> None:
        with self._connect() as conn:
            conn.execute("INSERT INTO task_events(task_id,event,data_json,created_at) VALUES(?,?,?,?)",
                         (task_id, event, _json(data), _now()))
            conn.commit()

    def events(self, task_id: str, after: int = 0) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM task_events WHERE task_id=? AND id>? ORDER BY id",
                                (task_id, after)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["data"] = json.loads(item.pop("data_json") or "{}")
            result.append(item)
        return result

    def cancel(self, task_id: str) -> dict:
        task = self._row(task_id)
        if not task:
            raise TaskError("任务不存在", "not_found", 404)
        if task["status"] in TERMINAL:
            return task
        if task["status"] == "queued":
            with self.lock, self._connect() as conn:
                conn.execute("UPDATE tasks SET status='canceled', phase='canceled', "
                             "cancel_requested=1, ended_at=? WHERE task_id=? AND status='queued'",
                             (_now(), task_id))
                conn.commit()
            self.event(task_id, "canceled", {"status": "canceled", "phase": "canceled"})
        elif task["status"] == "running":
            with self.lock, self._connect() as conn:
                conn.execute("UPDATE tasks SET status='canceling', phase='canceling', "
                             "cancel_requested=1 WHERE task_id=? AND status='running'",
                             (task_id,))
                conn.commit()
            self.event(task_id, "canceling", {"status": "canceling", "phase": "canceling"})
        return self._row(task_id) or task


class TaskManager:
    def __init__(self, store: TaskStore, runs_dir: Path, state_dir: Path,
                 *, stub: bool = False, pipeline: Callable[[str, dict], None] | None = None):
        self.store = store
        self.runs_dir = Path(runs_dir)
        self.state_dir = Path(state_dir)
        self.stub = stub
        self.pipeline = pipeline
        self.worker_id = uuid.uuid4().hex
        self.cancelled: set[str] = set()
        self.in_flight: set[str] = set()
        self._stop = threading.Event()
        self._coord = _RunFileLock(store.path.with_suffix(".coord.lock"))
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bili-task")
        self._heartbeat_thread = threading.Thread(target=self._heartbeat_loop,
                                                  name="task-heartbeat", daemon=True)
        self._heartbeat_thread.start()
        for task in store.active():
            if task["status"] == "queued":
                self.executor.submit(self._run, task["task_id"])

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(HEARTBEAT_INTERVAL):
            try:
                self.store.heartbeat(self.worker_id)
            except Exception:
                continue

    def _event(self, task_id: str, event: str, data: dict) -> None:
        self.store.event(task_id, event, data)

    def _check_cancel(self, task_id: str) -> None:
        if task_id in self.cancelled:
            raise TaskCanceled()

    def _check_budget(self) -> None:
        budget = budget_summary(self.state_dir)
        if budget.get("stopped") or int(budget.get("remaining") or 0) <= 0:
            reason = budget.get("stop_reason") or "daily_budget"
            raise TaskError(f"预算/平台已停止：{reason}", "budget_blocked", 409)

    @staticmethod
    def _frozen(run: Run) -> bool:
        if not (run.path / "videos.json").is_file():
            return False
        payload = run.read_json("videos.json", {}) or {}
        coverage = payload.get("coverage") or {}
        if coverage.get("value") in (None, "queued"):
            return False
        return True

    @staticmethod
    def _run_query(run: Run) -> dict:
        manifest = run.read_json("manifest.json", {}) or {}
        query = dict(manifest.get("query") or {})
        if not query:
            query = dict((run.read_json("videos.json", {}) or {}).get("query") or {})
        return query

    def _coordinated(self):
        return self._coord

    def new_run(self, mode: str, params: dict, key: str | None = None) -> dict:
        mode = str(mode or "")
        if mode not in {"keyword", "ranking"}:
            raise TaskError("mode 必须是 keyword 或 ranking")
        params = dict(params)
        if mode == "keyword":
            if not str(params.get("keyword") or "").strip():
                raise TaskError("关键词不能为空")
            try:
                days = 30 if params.get("days") in (None, "") else int(params["days"])
                limit = 10 if params.get("limit") in (None, "") else int(params["limit"])
            except (TypeError, ValueError):
                raise TaskError("days/limit 必须是整数") from None
            if not 1 <= days <= 365:
                raise TaskError("days 必须在 1–365 之间")
            if not 1 <= limit <= 10:
                raise TaskError("limit 必须在 1–10 之间")
            params.update(days=days, limit=limit)
        else:
            try:
                rid = 0 if params.get("rid") in (None, "") else int(params["rid"])
                limit = 10 if params.get("limit") in (None, "") else int(params["limit"])
            except (TypeError, ValueError):
                raise TaskError("rid/limit 必须是整数") from None
            if rid < 0:
                raise TaskError("rid 不能为负数")
            if not 1 <= limit <= 10:
                raise TaskError("limit 必须在 1–10 之间")
            params.update(rid=rid, limit=limit)
        payload = {**params, "mode": mode, "source": mode}
        idem = key or hashlib.sha256(_json(payload).encode("utf-8")).hexdigest()
        with self._coordinated():
            existing = self.store.get_by_idempotency(idem)
            if existing:
                return existing
            self._check_budget()
            if self.in_flight or any(item["type"] in HEAVY for item in self.store.active()):
                raise TaskError("已有重型任务在执行", "conflict", 409)
            label = str(params.get("keyword") or ("排行榜" if mode == "ranking" else "研究"))
            run = Run.create(self.runs_dir, label, payload)
            try:
                manifest = run.read_json("manifest.json", {}) or {}
                manifest["mode"] = mode
                manifest["query"] = payload
                run.write_json("manifest.json", manifest)
                run.write_json("videos.json", {
                    "run_id": run.path.name, "query": payload,
                    "coverage": {"value": "queued", "selected_count": 0}, "videos": [],
                })
                task = self.store.create(run.path.name, "pipeline", payload, idem)
            except Exception:
                shutil.rmtree(run.path, ignore_errors=True)
                raise
            self.executor.submit(self._run, task["task_id"])
            return task

    def _task_params(self, run: Run, task_type: str, params: dict) -> dict:
        query = self._run_query(run)
        mode = str(query.get("mode") or query.get("source") or "keyword")
        inherited = {**query, "mode": mode, "source": mode}
        if not params:
            return inherited
        if params.get("mode") and str(params["mode"]) != mode:
            raise TaskError("任务参数与运行模式不一致")
        if task_type in {"pipeline", "discover"}:
            for key in ("keyword", "rid"):
                if key in params and key in inherited and str(params[key]) != str(inherited[key]):
                    raise TaskError("任务查询条件与运行不一致")
        params = {**params, "mode": mode, "source": mode}
        if mode == "ranking":
            for key in ("rid", "limit"):
                if key not in params and key in inherited:
                    params[key] = inherited[key]
        elif "keyword" not in params and "keyword" in inherited:
            params["keyword"] = inherited["keyword"]
        return params

    def new_task(self, run_id: str, task_type: str, params: dict, key: str | None = None) -> dict:
        if task_type not in {"pipeline", "discover", "fetch", "transcribe"}:
            raise TaskError("未知任务类型")
        if not RUN_ID_RE.match(str(run_id or "")):
            raise TaskError("非法运行 ID")
        run = Run(self.runs_dir / run_id)
        if not (run.path / "manifest.json").exists():
            raise TaskError("运行不存在", "not_found", 404)
        params = self._task_params(run, task_type, dict(params or {}))
        idem = key or hashlib.sha256(_json({"run_id": run_id, "type": task_type,
                                            "params": params}).encode("utf-8")).hexdigest()
        with self._coordinated():
            existing = self.store.get_by_idempotency(idem)
            if existing:
                return existing
            self._check_budget()
            if task_type in {"pipeline", "discover"} and self._frozen(run):
                raise TaskError("运行已有冻结榜单；重新发现请新建运行", "conflict", 409)
            if task_type in {"pipeline", "discover"} and not self._frozen(run):
                mode = str(params.get("mode") or "")
                if mode == "keyword" and not str(params.get("keyword") or "").strip():
                    raise TaskError("关键词不能为空")
            task = self.store.create(run_id, task_type, params, idem)
            self.executor.submit(self._run, task["task_id"])
            return task

    def resume(self, task_id: str, key: str | None = None) -> dict:
        old = self.store.get(task_id)
        if not old:
            raise TaskError("任务不存在", "not_found", 404)
        if old["status"] not in {"failed", "canceled", "interrupted"}:
            raise TaskError("只有失败/取消/中断任务可恢复", "conflict", 409)
        idem = key or hashlib.sha256(_json({"resume": task_id, "at": time.time()}).encode("utf-8")).hexdigest()
        with self._coordinated():
            existing = self.store.get_by_idempotency(idem)
            if existing:
                return existing
            self._check_budget()
            deadline = time.time() + 3
            while self.in_flight and time.time() < deadline:
                time.sleep(0.02)
            if self.in_flight:
                raise TaskError("旧任务仍在收尾，请稍后恢复", "conflict", 409)
            task = self.store.create(old["run_id"], old["type"], old["params"], idem)
            self.executor.submit(self._run, task["task_id"])
            return task

    def cancel(self, task_id: str) -> dict:
        self.cancelled.add(task_id)
        return self.store.cancel(task_id)

    def shutdown(self) -> None:
        self._stop.set()
        self.executor.shutdown(wait=False)

    def _run(self, task_id: str) -> None:
        self.in_flight.add(task_id)
        try:
            self._execute(task_id)
        finally:
            self.in_flight.discard(task_id)

    def _execute(self, task_id: str) -> None:
        task = self.store.get(task_id)
        if not task or task["status"] in TERMINAL or task["status"] == "canceling":
            return
        phase = "discover" if task["type"] == "pipeline" else task["type"]
        if not self.store.start(task_id, phase, self.worker_id):
            return
        self._event(task_id, "started", {"status": "running", "phase": phase})
        try:
            if task_id in self.cancelled:
                raise TaskCanceled()
            if self.stub:
                result = self._stub(task)
            elif self.pipeline:
                result = self.pipeline(task_id, task)
            else:
                result = self._real(task)
            if task_id in self.cancelled or self._cancel_requested(task_id):
                raise TaskCanceled()
            if self.store.finish(task_id, "succeeded", "done", result=result, worker_id=self.worker_id):
                self._event(task_id, "succeeded", {"status": "succeeded", "phase": "done",
                                                   "progress": 1.0, "result": result})
        except TaskCanceled:
            self.store.finish(task_id, "canceled", "canceled", worker_id=self.worker_id)
            self._event(task_id, "canceled", {"status": "canceled", "phase": "canceled"})
        except TaskStopped as exc:
            if self._cancel_requested(task_id):
                self.store.finish(task_id, "canceled", "canceled", worker_id=self.worker_id)
                self._event(task_id, "canceled", {"status": "canceled", "phase": "canceled"})
            else:
                self.store.finish(task_id, "failed", "blocked", result=exc.result,
                                  error=str(exc), worker_id=self.worker_id)
                self._event(task_id, "failed", {"status": "failed", "phase": "blocked",
                                                "error": str(exc), "result": exc.result})
        except (StopSignal, BudgetExceeded) as exc:
            reason = getattr(exc, "reason", "budget_exceeded")
            if self._cancel_requested(task_id):
                self.store.finish(task_id, "canceled", "canceled", worker_id=self.worker_id)
                self._event(task_id, "canceled", {"status": "canceled", "phase": "canceled"})
            else:
                self.store.finish(task_id, "failed", "blocked", error=str(exc), worker_id=self.worker_id)
                self._event(task_id, "failed", {"status": "failed", "phase": "blocked",
                                                "error": str(exc), "reason": reason})
        except Exception as exc:  # noqa: BLE001
            if self._cancel_requested(task_id):
                self.store.finish(task_id, "canceled", "canceled", worker_id=self.worker_id)
                self._event(task_id, "canceled", {"status": "canceled", "phase": "canceled"})
            else:
                self.store.finish(task_id, "failed", "failed", error=str(exc), worker_id=self.worker_id)
                self._event(task_id, "failed", {"status": "failed", "phase": "failed", "error": str(exc)})

    def _cancel_requested(self, task_id: str) -> bool:
        task = self.store.get(task_id)
        return bool(task and (task.get("cancel_requested") or task["status"] in {"canceling", "canceled"}))

    def _phase(self, task_id: str, phase: str, progress: float, **extra: Any) -> None:
        self._check_cancel(task_id)
        if self._cancel_requested(task_id):
            raise TaskCanceled()
        self.store.update(task_id, phase=phase, progress=progress)
        self._event(task_id, "progress", {"status": "running", "phase": phase,
                                          "progress": progress, **extra})

    def _stub(self, task: dict) -> dict:
        for phase, progress in (("discover", 0.2), ("fetch", 0.55), ("transcribe", 0.85)):
            self._phase(task["task_id"], phase, progress)
            time.sleep(0.3)
        return {"selected": 0, "status": "stub"}

    def _real(self, task: dict) -> dict:
        task_id = task["task_id"]
        run = Run(self.runs_dir / task["run_id"])
        params = task["params"]
        frozen = self._frozen(run)
        client = BiliClient(self.state_dir, max_requests=int(params.get("max_requests") or 300),
                            daily_limit=int(params.get("daily_limit") or 300))
        result: dict[str, Any] = {"selected": 0, "discovery_skipped": frozen,
                                  "requests": 0, "degraded": [], "retryable": []}
        try:
            if task["type"] in {"pipeline", "discover"} and not frozen:
                started = time.time()
                self._phase(task_id, "discover", 0.1)
                if params.get("mode") == "ranking":
                    discovery = discover_ranking(client, RankingOptions(
                        rid=int(params.get("rid") or 0), limit=int(params.get("limit") or 10)))
                else:
                    discovery = discover(client, DiscoverOptions(
                        keyword=str(params.get("keyword") or ""),
                        days=int(params.get("days") or 30),
                        limit=int(params.get("limit") or 10), filters=dict(DEFAULT_FILTERS)))
                coverage = discovery.get("coverage") or {}
                snapshot_id = (discovery.get("query") or {}).get("snapshot_id") or ""
                if params.get("mode") == "ranking":
                    snapshot_items = discovery.pop("snapshot_items", [])
                    if snapshot_id:
                        run.write_json(f"discovery/ranking-{int(params.get('rid') or 0)}-{snapshot_id[:12]}.json", {
                            "source": "ranking",
                            "endpoint": "/x/web-interface/ranking/v2",
                            "rid": int(params.get("rid") or 0),
                            "snapshot_id": snapshot_id,
                            "snapshot_at": (discovery.get("query") or {}).get("snapshot_at"),
                            "returned": coverage.get("returned"),
                            "candidate_count": coverage.get("candidate_count"),
                            "filter_rules": (discovery.get("query") or {}).get("filter_rules"),
                            "note": (discovery.get("ranking") or {}).get("note") or "",
                            "ranking_hash": (discovery.get("ranking") or {}).get("ranking_hash") or "",
                            "items": snapshot_items,
                        })
                discovery["run_id"] = run.path.name
                run.write_json("videos.json", discovery)
                run.record_stage("discover", coverage=coverage.get("value"),
                                 stop_reason=coverage.get("stop_reason"),
                                 candidates=coverage.get("candidate_count"),
                                 returned=coverage.get("returned"),
                                 selected=coverage.get("selected_count"),
                                 snapshot_id=snapshot_id,
                                 filter_rules=(discovery.get("query") or {}).get("filter_rules"),
                                 business_requests=1, requests=client.stats.get("requests", 0))
                run.record_execution("discover", time.time() - started,
                                     success=coverage.get("stop_reason") not in {"blocked", "budget_exhausted"},
                                     requests=client.stats.get("requests", 0),
                                     selected=coverage.get("selected_count", 0))
                result.update(selected=int(coverage.get("selected_count") or 0),
                              discovery={"coverage": coverage, "snapshot_id": snapshot_id,
                                         "stop_reason": coverage.get("stop_reason")})
                self._phase(task_id, "discover", 0.35, selected=result["selected"])
                if coverage.get("value") == "empty" and not discovery.get("videos"):
                    result.update(status="empty", degraded=["empty_ranking"])
                    return result
                if coverage.get("stop_reason") in {"blocked", "budget_exhausted"}:
                    result.update(status="blocked", degraded=[coverage["stop_reason"]])
                    raise TaskStopped(str(coverage["stop_reason"]),
                                      "请求预算耗尽或平台拦截，已保存部分发现结果", result)
            elif frozen:
                self._phase(task_id, "discover", 0.35)
                result["discovery"] = {"coverage": (run.read_json("videos.json", {}) or {}).get("coverage") or {},
                                       "skipped": True}
                result["selected"] = int((run.read_json("videos.json", {}) or {}).get("coverage", {}).get("selected_count") or 0)

            videos = run.read_json("videos.json", {}).get("videos") or []
            if task["type"] in {"pipeline", "fetch"} and videos:
                started = time.time()
                self._phase(task_id, "fetch", 0.4)
                summary = fetch_run(client, run, FetchOptions(), log=None)
                run.record_execution("fetch", time.time() - started,
                                     success=int(summary.get("material_count", 0)) > 0,
                                     count=int(summary.get("material_count", 0)),
                                     processed=int(summary.get("count", 0)))
                result["fetch"] = summary
                result["selected"] = int(summary.get("count") or result["selected"])
                self._phase(task_id, "fetch", 0.7)
            if task["type"] in {"pipeline", "transcribe"} and videos:
                started = time.time()
                self._phase(task_id, "transcribe", 0.75)
                summary = transcribe_run(client, run, TranscribeOptions(), log=None)
                run.record_execution("transcribe", time.time() - started,
                                     success=int(summary.get("usable", 0)) > 0,
                                     count=int(summary.get("usable", 0)),
                                     processed=int(summary.get("count", 0)))
                result["transcribe"] = summary
                for item in summary.get("results") or []:
                    if item.get("status") not in {"ok", "cached"}:
                        result["retryable"].append({"bvid": item.get("bvid"),
                                                    "reason": item.get("reason") or item.get("error")})
                self._phase(task_id, "transcribe", 0.95)
            result["requests"] = int(client.stats.get("requests") or 0)
            result["status"] = "succeeded"
            return result
        finally:
            client.close()
