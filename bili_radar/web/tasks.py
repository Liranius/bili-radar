"""W3 后台任务：持久化任务、单 worker、SSE 事件与运行流水线。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from ..discover import (DEFAULT_FILTERS, DiscoverOptions, RankingOptions,
                        discover, discover_ranking)
from ..fetch import FetchOptions, fetch_run
from ..http import ApiError, BiliClient, BudgetExceeded
from ..limits import StopSignal
from ..reviews import RUN_ID_RE
from ..run import Run
from ..transcribe import TranscribeOptions, transcribe_run

TERMINAL = {"succeeded", "failed", "canceled", "interrupted"}
ACTIVE = {"queued", "running"}
HEAVY = {"pipeline", "discover", "fetch", "transcribe"}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


class TaskError(Exception):
    def __init__(self, message: str, code: str = "invalid_parameter", status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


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
                    ended_at TEXT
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
            conn.execute("UPDATE tasks SET status='interrupted', ended_at=?, phase='interrupted' "
                         "WHERE status='running'", (_now(),))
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
        sql = "SELECT * FROM tasks WHERE status IN ('queued','running')"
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
            heavy = self.active()
            if heavy and any(item["type"] in HEAVY for item in heavy) and task_type in HEAVY:
                raise TaskError("已有重型任务在执行", "conflict", 409)
            if any(item["run_id"] == run_id for item in heavy):
                raise TaskError("该运行已有活跃任务", "conflict", 409)
            task_id = uuid.uuid4().hex
            now = _now()
            with self._connect() as conn:
                conn.execute("""INSERT INTO tasks(task_id,run_id,type,status,phase,progress,
                                params_json,result_json,error,idempotency_key,created_at)
                                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                             (task_id, run_id, task_type, "queued", "queued", 0.0,
                              _json(params), "{}", "", key, now))
                conn.commit()
            self.event(task_id, "queued", {"status": "queued", "phase": "queued"})
            return self._row(task_id) or {}

    def start(self, task_id: str, phase: str) -> bool:
        with self.lock, self._connect() as conn:
            cursor = conn.execute("""UPDATE tasks SET status='running', phase=?, progress=0,
                                    started_at=? WHERE task_id=? AND status='queued'""",
                                  (phase, _now(), task_id))
            conn.commit()
            return cursor.rowcount == 1

    def update(self, task_id: str, **fields: Any) -> None:
        allowed = {"status", "phase", "progress", "result", "error", "started_at", "ended_at"}
        pairs = []
        args: list[Any] = []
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
        self.update(task_id, status="canceled", phase="canceled", ended_at=_now())
        self.event(task_id, "canceled", {"status": "canceled", "phase": "canceled"})
        return self._row(task_id) or task


class TaskManager:
    def __init__(self, store: TaskStore, runs_dir: Path, state_dir: Path,
                 *, stub: bool = False, pipeline: Callable[[str, dict], None] | None = None):
        self.store = store
        self.runs_dir = Path(runs_dir)
        self.state_dir = Path(state_dir)
        self.stub = stub
        self.pipeline = pipeline
        self.cancelled: set[str] = set()
        self.in_flight: set[str] = set()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bili-task")
        for task in store.active():
            if task["status"] == "queued":
                self.executor.submit(self._run, task["task_id"])

    def _event(self, task_id: str, event: str, data: dict) -> None:
        self.store.event(task_id, event, data)

    def _check_cancel(self, task_id: str) -> None:
        if task_id in self.cancelled:
            raise TaskCanceled()

    def new_run(self, mode: str, params: dict, key: str | None = None) -> dict:
        mode = str(mode or "")
        if mode not in {"keyword", "ranking"}:
            raise TaskError("mode 必须是 keyword 或 ranking")
        if mode == "keyword":
            if not str(params.get("keyword") or "").strip():
                raise TaskError("关键词不能为空")
            try:
                raw_days, raw_limit = params.get("days"), params.get("limit")
                days = 30 if raw_days in (None, "") else int(raw_days)
                limit = 10 if raw_limit in (None, "") else int(raw_limit)
            except (TypeError, ValueError):
                raise TaskError("days/limit 必须是整数") from None
            if not 1 <= days <= 365:
                raise TaskError("days 必须在 1–365 之间")
            if not 1 <= limit <= 10:
                raise TaskError("limit 必须在 1–10 之间")
            params = {**params, "days": days, "limit": limit}
        else:
            try:
                raw_rid, raw_limit = params.get("rid"), params.get("limit")
                rid = 0 if raw_rid in (None, "") else int(raw_rid)
                limit = 10 if raw_limit in (None, "") else int(raw_limit)
            except (TypeError, ValueError):
                raise TaskError("rid/limit 必须是整数") from None
            if rid < 0:
                raise TaskError("rid 不能为负数")
            if not 1 <= limit <= 10:
                raise TaskError("limit 必须在 1–10 之间")
            params = {**params, "rid": rid, "limit": limit}
        payload = {**params, "mode": mode, "source": mode}
        idem = key or hashlib.sha256(_json(payload).encode("utf-8")).hexdigest()
        existing = self.store.get_by_idempotency(idem)
        if existing:
            return existing
        if self.in_flight or any(item["type"] in HEAVY for item in self.store.active()):
            raise TaskError("已有重型任务在执行", "conflict", 409)
        label = str(params.get("keyword") or ("排行榜" if mode == "ranking" else "研究"))
        run = Run.create(self.runs_dir, label, payload)
        manifest = run.read_json("manifest.json", {}) or {}
        manifest["mode"] = mode
        manifest["query"] = payload
        run.write_json("manifest.json", manifest)
        run.write_json("videos.json", {
            "run_id": run.path.name, "query": payload,
            "coverage": {"value": "queued", "selected_count": 0},
            "videos": [],
        })
        task = self.store.create(run.path.name, "pipeline", payload, idem)
        self.executor.submit(self._run, task["task_id"])
        return task

    def new_task(self, run_id: str, task_type: str, params: dict, key: str | None = None) -> dict:
        if task_type not in {"pipeline", "discover", "fetch", "transcribe"}:
            raise TaskError("未知任务类型")
        if not RUN_ID_RE.match(str(run_id or "")):
            raise TaskError("非法运行 ID")
        if self.in_flight:
            raise TaskError("已有任务在执行", "conflict", 409)
        run = Run(self.runs_dir / run_id)
        if not (run.path / "manifest.json").exists():
            raise TaskError("运行不存在", "not_found", 404)
        idem = key or hashlib.sha256(_json({"run_id": run_id, "type": task_type,
                                            "params": params}).encode("utf-8")).hexdigest()
        task = self.store.create(run_id, task_type, params, idem)
        self.executor.submit(self._run, task["task_id"])
        return task

    def resume(self, task_id: str, key: str | None = None) -> dict:
        old = self.store.get(task_id)
        if not old:
            raise TaskError("任务不存在", "not_found", 404)
        if old["status"] not in {"failed", "canceled", "interrupted"}:
            raise TaskError("只有失败/取消/中断任务可恢复", "conflict", 409)
        deadline = time.time() + 3
        while self.in_flight and time.time() < deadline:
            time.sleep(0.02)
        if self.in_flight:
            raise TaskError("旧任务仍在收尾，请稍后恢复", "conflict", 409)
        idem = key or hashlib.sha256(_json({"resume": task_id, "at": time.time()}).encode("utf-8")).hexdigest()
        task = self.store.create(old["run_id"], old["type"], old["params"], idem)
        self.executor.submit(self._run, task["task_id"])
        return task

    def cancel(self, task_id: str) -> dict:
        self.cancelled.add(task_id)
        return self.store.cancel(task_id)

    def _run(self, task_id: str) -> None:
        self.in_flight.add(task_id)
        try:
            self._execute(task_id)
        finally:
            self.in_flight.discard(task_id)

    def _execute(self, task_id: str) -> None:
        task = self.store.get(task_id)
        if not task or task["status"] == "canceled":
            return
        phase = "discover" if task["type"] == "pipeline" else task["type"]
        if not self.store.start(task_id, phase):
            return
        self._event(task_id, "started", {"status": "running", "phase": phase})
        try:
            if task_id in self.cancelled:
                raise TaskCanceled()
            if self.stub:
                self._stub(task)
            elif self.pipeline:
                self.pipeline(task_id, task)
            else:
                self._real(task)
            if task_id in self.cancelled:
                raise TaskCanceled()
            self.store.update(task_id, status="succeeded", phase="done", progress=1.0, ended_at=_now())
            self._event(task_id, "succeeded", {"status": "succeeded", "phase": "done", "progress": 1.0})
        except TaskCanceled:
            self.store.update(task_id, status="canceled", phase="canceled", ended_at=_now())
            self._event(task_id, "canceled", {"status": "canceled", "phase": "canceled"})
        except (StopSignal, BudgetExceeded) as exc:
            reason = getattr(exc, "reason", "budget_exceeded")
            self.store.update(task_id, status="failed", phase="blocked", error=str(exc), ended_at=_now())
            self._event(task_id, "failed", {"status": "failed", "phase": "blocked",
                                            "error": str(exc), "reason": reason})
        except Exception as exc:  # noqa: BLE001 - task failure is persisted
            self.store.update(task_id, status="failed", phase="failed", error=str(exc), ended_at=_now())
            self._event(task_id, "failed", {"status": "failed", "phase": "failed", "error": str(exc)})

    def _phase(self, task_id: str, phase: str, progress: float, **extra: Any) -> None:
        self._check_cancel(task_id)
        self.store.update(task_id, phase=phase, progress=progress)
        self._event(task_id, "progress", {"status": "running", "phase": phase,
                                          "progress": progress, **extra})

    def _stub(self, task: dict) -> None:
        task_id = task["task_id"]
        run = Run(self.runs_dir / task["run_id"])
        for phase, progress in (("discover", 0.2), ("fetch", 0.55), ("transcribe", 0.85)):
            self._phase(task_id, phase, progress)
            time.sleep(0.12)
        if not (run.path / "videos.json").exists():
            run.write_json("videos.json", {"videos": [], "query": task["params"],
                                          "coverage": {"value": "stub"}})
        self._phase(task_id, "done", 0.98)

    def _real(self, task: dict) -> None:
        task_id = task["task_id"]
        run = Run(self.runs_dir / task["run_id"])
        params = task["params"]
        client = BiliClient(self.state_dir, max_requests=int(params.get("max_requests") or 300),
                            daily_limit=int(params.get("daily_limit") or 300))
        try:
            if task["type"] in {"pipeline", "discover"}:
                self._phase(task_id, "discover", 0.1)
                if params.get("mode") == "ranking":
                    options = RankingOptions(rid=int(params.get("rid") or 0),
                                             limit=int(params.get("limit") or 10))
                    discovery = discover_ranking(client, options)
                else:
                    options = DiscoverOptions(keyword=str(params.get("keyword") or ""),
                                              days=int(params.get("days") or 30),
                                              limit=int(params.get("limit") or 10),
                                              filters=dict(DEFAULT_FILTERS))
                    discovery = discover(client, options)
                stop_reason = str((discovery.get("coverage") or {}).get("stop_reason") or "")
                if stop_reason in {"blocked", "budget_exhausted"}:
                    raise StopSignal(stop_reason, "请求预算耗尽或平台拦截")
                discovery["run_id"] = run.path.name
                run.write_json("videos.json", discovery)
                run.record_stage("discover", coverage=(discovery.get("coverage") or {}).get("value"),
                                 selected=(discovery.get("coverage") or {}).get("selected_count"),
                                 requests=client.stats.get("requests", 0))
                self._phase(task_id, "discover", 0.35, selected=(discovery.get("coverage") or {}).get("selected_count", 0))
            if task["type"] in {"pipeline", "fetch"}:
                self._phase(task_id, "fetch", 0.4)
                fetch_run(client, run, FetchOptions(), log=None)
                self._phase(task_id, "fetch", 0.7)
            if task["type"] in {"pipeline", "transcribe"}:
                self._phase(task_id, "transcribe", 0.75)
                transcribe_run(client, run, TranscribeOptions(), log=None)
                self._phase(task_id, "transcribe", 0.95)
        finally:
            client.close()


class TaskCanceled(Exception):
    pass
