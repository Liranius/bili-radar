"""W3 后台任务：持久化、跨进程协调、阶段产物与 SSE 事件。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from ..analyze import collect, emit_jobs
from ..report_analysis import write_outputs
from ..discover import (DEFAULT_FILTERS, DiscoverOptions, RankingOptions,
                        discover, discover_ranking)
from ..fetch import FetchOptions, fetch_run
from ..http import BiliClient, BudgetExceeded
from ..limits import StopSignal
from ..reviews import RUN_ID_RE, _RunFileLock
from ..run import Run
from ..transcribe import TranscribeOptions, transcribe_run
from .agent import agent_lock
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
    def __init__(self, reason: str, message: str, result: dict | None = None,
                 phase: str = "blocked"):
        self.reason = reason
        self.result = result or {}
        self.phase = phase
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

    def reap_stale(self, exclude_worker: str = "") -> list[str]:
        cutoff = time.time() - HEARTBEAT_TIMEOUT
        with self.lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = conn.execute("""SELECT task_id FROM tasks
                                       WHERE status IN ('running','canceling')
                                       AND heartbeat_epoch<=?
                                       AND (?='' OR worker_id<>?)""",
                                    (cutoff, exclude_worker, exclude_worker)).fetchall()
                ids: list[str] = []
                for row in rows:
                    cursor = conn.execute("""UPDATE tasks SET status='interrupted',
                                            phase='interrupted', ended_at=?, worker_id=''
                                            WHERE task_id=?
                                            AND status IN ('running','canceling')
                                            AND heartbeat_epoch<=?
                                            AND (?='' OR worker_id<>?)""",
                                         (_now(), row["task_id"], cutoff,
                                          exclude_worker, exclude_worker))
                    if cursor.rowcount == 1:
                        ids.append(row["task_id"])
                conn.commit()
                return ids
            except Exception:
                conn.rollback()
                raise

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
        self.task_results: dict[str, dict] = {}
        self._stop = threading.Event()
        self._coord = _RunFileLock(store.path.with_suffix(".coord.lock"))
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bili-task")
        self._heartbeat_thread = threading.Thread(target=self._heartbeat_loop,
                                                  name="task-heartbeat", daemon=True)
        self._heartbeat_thread.start()
        for task in store.active():
            if task["status"] == "queued":
                self.executor.submit(self._run, task["task_id"])
        # 只处理“属于该任务自己”的 pending/finalizing；运行中的其他任务/进程不得被清理。
        for task in store.list(limit=1000):
            if task["status"] not in {"succeeded", "failed", "canceled", "interrupted"}:
                continue
            run_dir = self.runs_dir / task["run_id"]
            pending = run_dir / "discovery" / "recovery-pending.json"
            stopped = run_dir / "discovery" / "stopped.json"
            if pending.is_file():
                try:
                    owner = json.loads(pending.read_text(encoding="utf-8") or "{}")
                except (OSError, ValueError):
                    owner = {}
                if str(owner.get("task_id") or "") == task["task_id"]:
                    if task["status"] == "succeeded" and not stopped.is_file():
                        try:
                            pending.unlink(missing_ok=True)
                        except OSError:
                            pass
                    elif task["status"] in {"failed", "canceled", "interrupted"}:
                        try:
                            self._restore_pending(run_dir, task["task_id"])
                        except OSError:
                            pass
            finalizing = run_dir / "discovery" / "recovery-finalizing.json"
            if finalizing.is_file():
                try:
                    owner = json.loads(finalizing.read_text(encoding="utf-8") or "{}")
                except (OSError, ValueError):
                    owner = {}
                if str(owner.get("task_id") or "") == task["task_id"]:
                    if task["status"] == "succeeded" and not stopped.is_file():
                        try:
                            self.reconcile_finalizing(task["task_id"])
                        except OSError:
                            pass
                    elif task["status"] in {"failed", "canceled", "interrupted"}:
                        try:
                            self._restore_finalizing(run_dir, task["task_id"])
                        except OSError:
                            pass

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(HEARTBEAT_INTERVAL):
            try:
                self.store.heartbeat(self.worker_id)
                self._touch_recovery_locks()
                self._reap_stale()
            except Exception:
                continue

    def _touch_recovery_locks(self) -> None:
        for task_id in list(self.in_flight):
            task = self.store.get(task_id)
            if not task:
                continue
            lock = self._recovery_lock_path(Run(self.runs_dir / task["run_id"]))
            if lock.is_file():
                try:
                    lock.touch()
                except OSError:
                    pass

    def _reap_stale(self) -> None:
        for task_id in self.store.reap_stale(self.worker_id):
            self._handle_reaped_task(task_id)

    def _handle_reaped_task(self, task_id: str) -> None:
        task = self.store.get(task_id)
        if not task or task["status"] != "interrupted":
            return
        run_dir = self.runs_dir / task["run_id"]
        finalizing = run_dir / "discovery" / "recovery-finalizing.json"
        if finalizing.is_file():
            self._restore_finalizing(run_dir, task_id)
        pending = run_dir / "discovery" / "recovery-pending.json"
        if not pending.is_file():
            return
        try:
            data = json.loads(pending.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError):
            return
        if str(data.get("task_id") or "") != task_id:
            return
        if self.store.active(task["run_id"]):
            return
        newer = [item for item in self.store.list(limit=1000)
                 if item["run_id"] == task["run_id"]
                 and item["created_at"] > task["created_at"]
                 and item["status"] == "succeeded"]
        if newer:
            pending.unlink(missing_ok=True)
            return
        self._restore_pending(run_dir, task_id)

    def _consume_legacy_pending(self, run: Run, current_task_id: str) -> None:
        finalizing = run.path / "discovery" / "recovery-finalizing.json"
        if finalizing.is_file():
            try:
                fdata = json.loads(finalizing.read_text(encoding="utf-8") or "{}")
            except (OSError, ValueError):
                fdata = {}
            owner_id = str(fdata.get("task_id") or "")
            owner_task = self.store.get(owner_id) if owner_id else None
            if owner_id != current_task_id and owner_task and owner_task["status"] in {"failed", "canceled", "interrupted"}:
                self._restore_finalizing(run.path, owner_id)
        pending = run.path / "discovery" / "recovery-pending.json"
        if not pending.is_file():
            return
        try:
            data = json.loads(pending.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError):
            return
        owner = str(data.get("task_id") or "")
        if not owner or owner == current_task_id:
            return
        owner_task = self.store.get(owner)
        if owner_task and owner_task["status"] in {"failed", "canceled", "interrupted"}:
            self._restore_pending(run.path, owner)

    def _drop_terminal_pending(self, run: Run, current_task_id: str) -> None:
        pending = run.path / "discovery" / "recovery-pending.json"
        if not pending.is_file():
            return
        try:
            data = json.loads(pending.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError):
            return
        owner = str(data.get("task_id") or "")
        if owner and owner != current_task_id:
            owner_task = self.store.get(owner)
            if owner_task and owner_task["status"] in {"failed", "canceled", "interrupted"}:
                pending.unlink(missing_ok=True)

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
        value = coverage.get("value")
        stop = coverage.get("stop_reason")
        videos = payload.get("videos") or []
        if value in (None, "queued"):
            return False
        if value == "empty":
            return True
        if videos:
            return value in {"complete", "partial"}
        # 零候选只有“完整自然结束”才算合法空样本；
        # page_failed/page_incomplete/request_cap 必须允许恢复时重新发现。
        return value == "complete" and stop in (None, "natural_end")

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
        self._reap_stale()
        mode = str(mode or "")
        if mode not in {"keyword", "ranking"}:
            raise TaskError("mode 必须是 keyword 或 ranking")
        params = dict(params)
        if params.get("source") not in (None, mode):
            raise TaskError("source 与 mode 不一致")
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
        if params.get("source") and str(params["source"]) != mode:
            raise TaskError("任务 source 与运行模式不一致")
        for key in ("keyword", "rid", "days", "limit"):
            if key in params and key in inherited and str(params[key]) != str(inherited[key]):
                raise TaskError("任务查询条件与运行不一致")
        params = {**params, "mode": mode, "source": mode}
        for key in ("keyword", "rid", "days", "limit"):
            if key not in params and key in inherited:
                params[key] = inherited[key]
        return params

    def new_task(self, run_id: str, task_type: str, params: dict, key: str | None = None) -> dict:
        self._reap_stale()
        if task_type not in {"pipeline", "discover", "fetch", "transcribe",
                             "emit_jobs", "collect", "report"}:
            raise TaskError("未知任务类型")
        if not RUN_ID_RE.match(str(run_id or "")):
            raise TaskError("非法运行 ID")
        run = Run(self.runs_dir / run_id)
        if not (run.path / "manifest.json").exists():
            raise TaskError("运行不存在", "not_found", 404)
        if task_type in {"emit_jobs", "collect", "report"}:
            guards = ("stopped.json", "recovery-pending.json", "recovery-finalizing.json")
            if any((run.path / "discovery" / name).is_file() for name in guards):
                raise TaskError("运行正在停止/恢复，不能进入分析交接", "conflict", 409)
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
        self._reap_stale()
        old = self.store.get(task_id)
        if not old:
            raise TaskError("任务不存在", "not_found", 404)
        if old["type"] in {"emit_jobs", "collect", "report"}:
            run_dir = self.runs_dir / old["run_id"]
            if any((run_dir / "discovery" / name).is_file() for name in
                   ("stopped.json", "recovery-pending.json", "recovery-finalizing.json")):
                raise TaskError("运行正在停止/恢复，不能恢复分析交接任务", "conflict", 409)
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
            self.task_results.pop(task_id, None)

    def _execute(self, task_id: str) -> None:
        task = self.store.get(task_id)
        if not task or task["status"] in TERMINAL or task["status"] == "canceling":
            return
        phase = "discover" if task["type"] == "pipeline" else task["type"]
        if not self.store.start(task_id, phase, self.worker_id):
            return
        try:
            if task["type"] in {"emit_jobs", "collect", "report"}:
                run = Run(self.runs_dir / task["run_id"])
                if any((run.path / "discovery" / name).is_file() for name in
                       ("stopped.json", "recovery-pending.json", "recovery-finalizing.json")):
                    raise TaskStopped("stopped", "运行正在停止/恢复，不能进入分析交接",
                                      {}, phase="failed")
            else:
                self._consume_legacy_pending(Run(self.runs_dir / task["run_id"]), task_id)
            self._event(task_id, "started", {"status": "running", "phase": phase})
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
            run = Run(self.runs_dir / task["run_id"])
            if task["type"] in {"emit_jobs", "collect", "report"}:
                if any((run.path / "discovery" / name).is_file() for name in
                       ("stopped.json", "recovery-pending.json", "recovery-finalizing.json")):
                    raise TaskStopped("stopped", "运行正在停止/恢复，不能进入分析交接",
                                      result, phase="failed")
                if self.store.finish(task_id, "succeeded", "done", result=result,
                                     worker_id=self.worker_id):
                    self._event(task_id, "succeeded", {"status": "succeeded", "phase": "done",
                                                       "progress": 1.0, "result": result})
                else:
                    self._finish_canceled(task_id, self.task_results.get(task_id))
                return
            stop_backup = None
            pending = False
            finalizing = False
            finalizing_lock = None
            try:
                if (run.path / "discovery" / "stopped.json").is_file():
                    self._begin_recovery(run, task_id)
                    pending = True
                stop_backup = self._clear_stop_marker(run)
                if pending:
                    # 先写收尾保护标记，再删除 pending，最后提交 succeeded。
                    finalizing_lock = self._recovery_lock_path(run)
                    finalizing_lock.write_text(str(self.worker_id), encoding="utf-8")
                    self._begin_finalizing(run, task_id)
                    finalizing = True
                    self._end_recovery(run, task_id)
                finished = self.store.finish(task_id, "succeeded", "done", result=result,
                                             worker_id=self.worker_id)
            except Exception:
                self._restore_stop_marker(run, stop_backup)
                if pending and not (run.path / "discovery" / "recovery-pending.json").is_file():
                    try:
                        self._begin_recovery(run, task_id)
                    except Exception:
                        pass
                if finalizing:
                    try:
                        self._end_finalizing(run, task_id)
                    except Exception:
                        pass
                if finalizing_lock is not None:
                    self._release_recovery_lock(finalizing_lock)
                raise
            if finished:
                if finalizing:
                    try:
                        self._end_finalizing(run, task_id)
                    except Exception:
                        self._restore_stop_marker(run, stop_backup)
                        self._begin_recovery(run, task_id)
                        self.store.update(task_id, status="failed", phase="failed",
                                          error="恢复收尾标记清理失败")
                        self._event(task_id, "failed", {"status": "failed", "phase": "failed",
                                                        "error": "恢复收尾标记清理失败"})
                        if finalizing_lock is not None:
                            self._release_recovery_lock(finalizing_lock)
                        return
                self._event(task_id, "succeeded", {"status": "succeeded", "phase": "done",
                                                   "progress": 1.0, "result": result})
                if finalizing_lock is not None:
                    self._release_recovery_lock(finalizing_lock)
            else:
                self._restore_stop_marker(run, stop_backup)
                if pending and not (run.path / "discovery" / "recovery-pending.json").is_file():
                    try:
                        self._begin_recovery(run, task_id)
                    except Exception:
                        pass
                if finalizing:
                    try:
                        self._end_finalizing(run, task_id)
                    except Exception:
                        pass
                if finalizing_lock is not None:
                    self._release_recovery_lock(finalizing_lock)
                if self._cancel_requested(task_id):
                    self._finish_canceled(task_id, self.task_results.get(task_id))
        except TaskCanceled:
            self._finish_canceled(task_id, self.task_results.get(task_id))
        except TaskStopped as exc:
            if self._cancel_requested(task_id):
                self._finish_canceled(task_id, self.task_results.get(task_id))
            else:
                if self.store.finish(task_id, "failed", exc.phase, result=exc.result,
                                     error=str(exc), worker_id=self.worker_id):
                    self._event(task_id, "failed", {"status": "failed", "phase": exc.phase,
                                                    "error": str(exc), "result": exc.result})
                elif self._cancel_requested(task_id):
                    self._finish_canceled(task_id, self.task_results.get(task_id))
        except (StopSignal, BudgetExceeded) as exc:
            reason = getattr(exc, "reason", "budget_exceeded")
            if self._cancel_requested(task_id):
                self._finish_canceled(task_id, self.task_results.get(task_id))
            else:
                if self.store.finish(task_id, "failed", "blocked", error=str(exc), worker_id=self.worker_id):
                    self._event(task_id, "failed", {"status": "failed", "phase": "blocked",
                                                    "error": str(exc), "reason": reason})
                elif self._cancel_requested(task_id):
                    self._finish_canceled(task_id, self.task_results.get(task_id))
        except Exception as exc:  # noqa: BLE001
            if self._cancel_requested(task_id):
                self._finish_canceled(task_id, self.task_results.get(task_id))
            else:
                if self.store.finish(task_id, "failed", "failed", error=str(exc), worker_id=self.worker_id):
                    self._event(task_id, "failed", {"status": "failed", "phase": "failed",
                                                    "error": str(exc)})
                elif self._cancel_requested(task_id):
                    self._finish_canceled(task_id, self.task_results.get(task_id))

    def _finish_canceled(self, task_id: str, result: dict | None = None) -> None:
        if self.store.finish(task_id, "canceled", "canceled", result=result,
                             worker_id=self.worker_id):
            self._event(task_id, "canceled", {"status": "canceled", "phase": "canceled"})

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

    @staticmethod
    def _recovery_pending_path(run: Run) -> Path:
        return run.path / "discovery" / "recovery-pending.json"

    def reconcile_finalizing(self, task_id: str) -> None:
        task = self.store.get(task_id)
        if not task or task["status"] != "succeeded":
            return
        # 活跃 worker 正在执行收尾，读接口不得代其删除保护标记。
        if task_id in self.in_flight:
            return
        run = Run(self.runs_dir / task["run_id"])
        path = self._recovery_finalizing_path(run)
        if not path.is_file():
            return
        if self._recovery_lock_active(run):
            return
        try:
            self._recovery_lock_path(run).unlink(missing_ok=True)
        except OSError:
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError):
            return
        if str(data.get("task_id") or "") != task_id:
            return
        try:
            self._end_finalizing(run, task_id)
        except OSError as exc:
            try:
                (run.path / "discovery" / "recovery-errors.log").open(
                    "a", encoding="utf-8").write(
                    f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {exc}\n")
            except OSError:
                pass

    @staticmethod
    def _recovery_finalizing_path(run: Run) -> Path:
        return run.path / "discovery" / "recovery-finalizing.json"

    @staticmethod
    def _release_recovery_lock(path) -> None:
        if path is None:
            return
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def _recovery_lock_path(run: Run) -> Path:
        return run.path / "discovery" / "recovery-finalizing.lock"

    @classmethod
    def _recovery_lock_active(cls, run: Run) -> bool:
        path = cls._recovery_lock_path(run)
        try:
            if path.is_file() and time.time() - path.stat().st_mtime < HEARTBEAT_TIMEOUT:
                return True
        except OSError:
            pass
        marker = cls._recovery_finalizing_path(run)
        try:
            pid = int(json.loads(marker.read_text(encoding="utf-8") or "{}").get("pid") or 0)
        except (OSError, ValueError, TypeError):
            return False
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def _begin_finalizing(self, run: Run, task_id: str) -> None:
        pending = self._recovery_pending_path(run)
        if not pending.is_file():
            raise RuntimeError("缺少恢复 pending，无法进入收尾")
        data = json.loads(pending.read_text(encoding="utf-8") or "{}")
        if str(data.get("task_id") or "") != task_id:
            raise RuntimeError("恢复标记属于其他任务")
        data["pid"] = os.getpid()
        self._recovery_finalizing_path(run).write_text(
            json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")

    def _end_finalizing(self, run: Run, task_id: str) -> None:
        path = self._recovery_finalizing_path(run)
        # A concurrent status request can briefly hold the marker open on Windows.
        # Recheck ownership after each sharing violation before attempting deletion.
        for delay in (0.01, 0.03, 0.06, None):
            try:
                data = json.loads(path.read_text(encoding="utf-8") or "{}")
                if str(data.get("task_id") or "") != task_id:
                    raise RuntimeError("恢复收尾标记属于其他任务")
                path.unlink(missing_ok=True)
                return
            except FileNotFoundError:
                return
            except PermissionError as exc:
                if getattr(exc, "winerror", None) != 32 or delay is None:
                    raise
                time.sleep(delay)

    def _restore_finalizing(self, run_dir: Path, task_id: str) -> None:
        path = run_dir / "discovery" / "recovery-finalizing.json"
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError):
            return
        if str(data.get("task_id") or "") != task_id:
            return
        run = Run(run_dir)
        if self._recovery_lock_active(run):
            return
        stopped = run_dir / "discovery" / "stopped.json"
        stop_data = data.get("stop_data")
        if not stopped.is_file() and isinstance(stop_data, dict):
            stopped.parent.mkdir(parents=True, exist_ok=True)
            stopped.write_text(json.dumps(stop_data, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
        if not stopped.is_file():
            return
        manifest = run.read_json("manifest.json", {}) or {}
        manifest.setdefault("stages", {})["discover"] = data.get("stage_backup") or {}
        run.write_json("manifest.json", manifest)
        path.unlink(missing_ok=True)

    def _begin_recovery(self, run: Run, task_id: str) -> None:
        stopped = run.path / "discovery" / "stopped.json"
        stop_data = None
        if stopped.is_file():
            try:
                stop_data = json.loads(stopped.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                stop_data = None
        manifest = run.read_json("manifest.json", {}) or {}
        stage = (manifest.get("stages") or {}).get("discover") or {}
        self._recovery_pending_path(run).write_text(
            json.dumps({"task_id": task_id, "worker_id": self.worker_id,
                        "run_id": run.path.name,
                        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                        "stop_data": stop_data, "stage_backup": stage},
                       ensure_ascii=False) + "\n", encoding="utf-8")

    def _end_recovery(self, run: Run, task_id: str) -> None:
        path = self._recovery_pending_path(run)
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError) as exc:
            raise RuntimeError("无法确认恢复标记归属") from exc
        if str(data.get("task_id") or "") != task_id:
            raise RuntimeError("恢复标记属于其他任务")
        path.unlink(missing_ok=True)

    def _restore_pending(self, run_dir: Path, task_id: str) -> None:
        pending = run_dir / "discovery" / "recovery-pending.json"
        if not pending.is_file():
            return
        try:
            data = json.loads(pending.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError):
            return
        if str(data.get("task_id") or "") != task_id:
            return
        run = Run(run_dir)
        stopped = run_dir / "discovery" / "stopped.json"
        stop_data = data.get("stop_data")
        if not stopped.is_file() and isinstance(stop_data, dict):
            stopped.parent.mkdir(parents=True, exist_ok=True)
            stopped.write_text(json.dumps(stop_data, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
        if not stopped.is_file():
            # 无停止依据时保留 pending，CLI 继续拒绝，避免失败任务被放行。
            return
        manifest = run.read_json("manifest.json", {}) or {}
        manifest.setdefault("stages", {})["discover"] = data.get("stage_backup") or {}
        run.write_json("manifest.json", manifest)
        pending.unlink(missing_ok=True)

    @staticmethod
    def _restore_stop_marker(run: Run, backup: dict | None) -> None:
        if not backup:
            return
        path = backup.get("path")
        if path is not None and backup.get("data") is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(backup["data"], ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
        manifest = run.read_json("manifest.json", {}) or {}
        manifest.setdefault("stages", {})["discover"] = backup.get("stage") or {}
        run.write_json("manifest.json", manifest)

    @staticmethod
    def _clear_stop_marker(run: Run) -> dict | None:
        stopped = run.path / "discovery" / "stopped.json"
        if not stopped.is_file():
            return None
        try:
            data = json.loads(stopped.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        manifest = run.read_json("manifest.json", {}) or {}
        stage_backup = json.loads(json.dumps((manifest.get("stages") or {}).get("discover") or {}))
        history_dir = run.path / "discovery" / "stopped-history"
        history_dir.mkdir(parents=True, exist_ok=True)
        history_name = time.strftime("stopped-%Y%m%dT%H%M%S") + ".json"
        (history_dir / history_name).write_text(
            json.dumps(data or {}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        stage = manifest.setdefault("stages", {}).setdefault("discover", {})
        stage.pop("stopped", None)
        stage["recovered_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        histories = stage.setdefault("stop_history", [])
        histories.append({"reason": (data or {}).get("reason"), "at": (data or {}).get("at"),
                          "history_file": f"discovery/stopped-history/{history_name}"})
        run.write_json("manifest.json", manifest)
        try:
            stopped.unlink(missing_ok=True)
        except OSError:
            manifest.setdefault("stages", {})["discover"] = stage_backup
            run.write_json("manifest.json", manifest)
            raise
        return {"path": stopped, "data": data, "stage": stage_backup}

    @staticmethod
    def _write_discover_stopped(run: Run, reason: str, message: str, requests: int) -> None:
        run.write_json("discovery/stopped.json", {
            "reason": reason, "message": message,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "budget": {"requests": requests},
        })
        run.record_stage("discover", stopped=reason, requests=requests)

    def _real(self, task: dict) -> dict:
        task_id = task["task_id"]
        run = Run(self.runs_dir / task["run_id"])
        params = task["params"]
        frozen = self._frozen(run)
        client = BiliClient(self.state_dir, max_requests=int(params.get("max_requests") or 300),
                            daily_limit=int(params.get("daily_limit") or 300))
        result: dict[str, Any] = {"selected": 0, "discovery_skipped": frozen,
                                  "requests": 0, "degraded": [], "retryable": []}
        self.task_results[task_id] = result

        if task["type"] in {"emit_jobs", "collect", "report"}:
            guards = ("stopped.json", "recovery-pending.json", "recovery-finalizing.json")
            if any((run.path / "discovery" / name).is_file() for name in guards):
                client.close()
                raise RuntimeError("运行正在停止/恢复，不能进入分析交接")
            started = time.time()
            with agent_lock(run):
                if any((run.path / "discovery" / name).is_file() for name in guards):
                    client.close()
                    raise RuntimeError("运行正在停止/恢复，不能进入分析交接")
                self._phase(task_id, task["type"], 0.2)
                if task["type"] == "emit_jobs":
                    summary = emit_jobs(run, strategy="hybrid")
                    total = int(summary.get("count") or 0)
                    batch = time.strftime("%Y%m%dT%H%M%S") + "-" + str(int(time.time() * 1000))[-4:]
                    run.write_json("analysis/jobs/index.json", summary)
                    result.update(status="succeeded" if total else "partial", selected=total)
                    run.record_execution("analyze_jobs", time.time() - started,
                                         success=total > 0, accepted=total, count=total,
                                         batch=batch)
                elif task["type"] == "collect":
                    last_jobs = run.last_execution("analyze_jobs") or {}
                    batch = str(last_jobs.get("batch") or last_jobs.get("ended_at") or "")
                    if batch and last_jobs.get("ended_at"):
                        try:
                            gap = max(0.0, time.time() - time.mktime(time.strptime(
                                str(last_jobs["ended_at"]), "%Y-%m-%dT%H:%M:%S%z")))
                        except ValueError:
                            gap = 0.0
                        if gap > 0:
                            run.record_agent_wait(gap, started_at=str(last_jobs["ended_at"]),
                                                  ended_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                                  batch=batch)
                    try:
                        summary = collect(run)
                    except RuntimeError:
                        run.record_execution("analyze_collect", time.time() - started,
                                             success=False, accepted=0, count=0,
                                             batch=batch, accepted_bvids=[], failed_claims=0)
                        raise
                    total = int(summary.get("accepted") or 0)
                    rejected = len(summary.get("rejected_items") or [])
                    result.update(status="partial" if rejected else "succeeded",
                                  selected=total, rejected=rejected)
                    run.record_execution("analyze_collect", time.time() - started,
                                         success=total > 0, accepted=total, count=total,
                                         batch=batch,
                                         accepted_bvids=summary.get("accepted_bvids") or [],
                                         insufficient=int(summary.get("insufficient") or 0),
                                         failed_claims=int(summary.get("failed_claims") or 0))
                else:
                    last_collect = run.last_execution("analyze_collect") or {}
                    batch = str(last_collect.get("batch") or "")
                    formats = {"md", "csv", "jsonl"}
                    result["outputs"] = write_outputs(run, formats=formats)["outputs"]
                    run.record_execution("report", time.time() - started, success=True,
                                         batch=batch, formats=sorted(formats))
                    result["outputs"] = write_outputs(run, formats=formats)["outputs"]
                    result["status"] = "succeeded"
            result["requests"] = 0
            client.close()
            return result

        def set_requests() -> int:
            result["requests"] = int(client.stats.get("requests") or 0)
            return result["requests"]

        try:
            if task["type"] in {"pipeline", "discover"} and not frozen:
                started = time.time()
                discovery: dict[str, Any] = {}
                coverage: dict[str, Any] = {}
                try:
                    self._phase(task_id, "discover", 0.1)
                    if params.get("mode") == "ranking":
                        discovery = discover_ranking(client, RankingOptions(
                            rid=int(params.get("rid") or 0), limit=int(params.get("limit") or 10)))
                    else:
                        discovery = discover(client, DiscoverOptions(
                            keyword=str(params.get("keyword") or ""),
                            days=int(params.get("days") or 30),
                            limit=int(params.get("limit") or 10), filters=dict(DEFAULT_FILTERS)))
                except BaseException as exc:
                    set_requests()
                    run.record_execution("discover", time.time() - started, success=False,
                                         requests=result["requests"], selected=0,
                                         error=str(exc))
                    if isinstance(exc, (StopSignal, BudgetExceeded)):
                        reason = getattr(exc, "reason", "budget_exhausted")
                        self._write_discover_stopped(run, reason, str(exc), result["requests"])
                    raise
                coverage = discovery.get("coverage") or {}
                snapshot_id = (discovery.get("query") or {}).get("snapshot_id") or ""
                if params.get("mode") == "ranking":
                    snapshot_items = discovery.pop("snapshot_items", [])
                    if snapshot_id:
                        run.write_json(
                            f"discovery/ranking-{int(params.get('rid') or 0)}-{snapshot_id[:12]}.json",
                            {"source": "ranking",
                             "endpoint": "/x/web-interface/ranking/v2",
                             "rid": int(params.get("rid") or 0),
                             "snapshot_id": snapshot_id,
                             "snapshot_at": (discovery.get("query") or {}).get("snapshot_at"),
                             "returned": coverage.get("returned"),
                             "candidate_count": coverage.get("candidate_count"),
                             "filter_rules": (discovery.get("query") or {}).get("filter_rules"),
                             "note": (discovery.get("ranking") or {}).get("note") or "",
                             "ranking_hash": (discovery.get("ranking") or {}).get("ranking_hash") or "",
                             "items": snapshot_items})
                discovery["run_id"] = run.path.name
                run.write_json("videos.json", discovery)
                run.record_stage("discover", coverage=coverage.get("value"),
                                 stop_reason=coverage.get("stop_reason"),
                                 candidates=coverage.get("candidate_count"),
                                 returned=coverage.get("returned"),
                                 selected=coverage.get("selected_count"),
                                 snapshot_id=snapshot_id,
                                 filter_rules=(discovery.get("query") or {}).get("filter_rules"),
                                 business_requests=1, requests=set_requests())
                videos = discovery.get("videos") or []
                value = str(coverage.get("value") or "")
                stop = str(coverage.get("stop_reason") or "")
                result.update(selected=int(coverage.get("selected_count") or 0),
                              discovery={"coverage": coverage, "snapshot_id": snapshot_id,
                                         "stop_reason": stop})
                if not videos:
                    if value == "empty" or (value == "complete" and stop in {"", "natural_end"}):
                        result.update(status="empty", degraded=["empty_snapshot"])
                        set_requests()
                        run.record_execution("discover", time.time() - started, success=True,
                                             requests=result["requests"], selected=0)
                        self._phase(task_id, "discover", 0.35, selected=0)
                        return result
                    if stop in {"blocked", "budget_exhausted"}:
                        result.update(status="blocked", degraded=[stop])
                        set_requests()
                        run.record_execution("discover", time.time() - started, success=False,
                                             requests=result["requests"], selected=0,
                                             error=stop)
                        self._write_discover_stopped(run, stop, "请求预算耗尽或平台拦截",
                                                     result["requests"])
                        self._phase(task_id, "discover", 0.35, selected=0)
                        raise TaskStopped(stop, "请求预算耗尽或平台拦截，零候选",
                                          result, phase="blocked")
                    result.update(status="failed", degraded=[stop or "zero_candidates"])
                    set_requests()
                    run.record_execution("discover", time.time() - started, success=False,
                                         requests=result["requests"], selected=0,
                                         error=stop or "zero_candidates")
                    self._phase(task_id, "discover", 0.35, selected=0)
                    raise TaskStopped(stop or "zero_candidates",
                                      "发现失败或响应不完整，零候选",
                                      result, phase="failed")
                if stop in {"blocked", "budget_exhausted"}:
                    result.update(status="blocked", degraded=[stop])
                    set_requests()
                    run.record_execution("discover", time.time() - started, success=False,
                                         requests=result["requests"],
                                         selected=coverage.get("selected_count", 0),
                                         error=stop)
                    self._write_discover_stopped(run, stop, "请求预算耗尽或平台拦截",
                                                 result["requests"])
                    self._phase(task_id, "discover", 0.35, selected=result["selected"])
                    raise TaskStopped(stop, "请求预算耗尽或平台拦截，已保存部分发现结果",
                                      result, phase="blocked")
                if value == "partial":
                    result["degraded"].append(stop or "partial")
                set_requests()
                run.record_execution("discover", time.time() - started, success=True,
                                     requests=result["requests"],
                                     selected=coverage.get("selected_count", 0))
                self._phase(task_id, "discover", 0.35, selected=result["selected"])
            elif frozen:
                started = time.time()
                payload = run.read_json("videos.json", {}) or {}
                coverage = payload.get("coverage") or {}
                result["discovery"] = {"coverage": coverage, "skipped": True,
                                       "reused_frozen": True}
                result["selected"] = int(coverage.get("selected_count") or 0)
                result["discovery_skipped"] = True
                if str(coverage.get("value") or "") == "partial":
                    result["degraded"].append(str(coverage.get("stop_reason") or "partial"))
                set_requests()
                run.record_execution("discover", time.time() - started, success=True,
                                     requests=result["requests"],
                                     selected=result["selected"], reused_frozen=True)
                self._phase(task_id, "discover", 0.35, selected=result["selected"])

            payload = run.read_json("videos.json", {}) or {}
            videos = payload.get("videos") or []
            if not videos:
                current_coverage = payload.get("coverage") or {}
                value = str(current_coverage.get("value") or "")
                stop = str(current_coverage.get("stop_reason") or "")
                if not frozen and value == "queued":
                    result.update(status="failed", degraded=["not_discovered"])
                    set_requests()
                    raise TaskStopped("not_discovered", "运行尚未完成发现，不能执行采集或转写",
                                      result, phase="failed")
                if value == "empty" or (value == "complete" and stop in {"", "natural_end"}):
                    result["status"] = "empty"
                    result["degraded"].append("empty_snapshot")
                    set_requests()
                    return result
                result.update(status="failed", degraded=[stop or "zero_candidates"])
                set_requests()
                raise TaskStopped(stop or "zero_candidates", "运行没有可用视频", result,
                                  phase="failed")

            if task["type"] in {"pipeline", "fetch"}:
                started = time.time()
                success = False
                summary: dict[str, Any] = {}
                try:
                    self._phase(task_id, "fetch", 0.4)
                    summary = fetch_run(client, run, FetchOptions(), log=None)
                    success = int(summary.get("material_count", 0)) > 0
                except BaseException as exc:
                    set_requests()
                    run.record_execution("fetch", time.time() - started, success=False,
                                         count=0, processed=0, requests=result["requests"],
                                         error=str(exc))
                    if isinstance(exc, StopSignal):
                        run.record_stage("fetch", stopped=exc.reason)
                    raise
                else:
                    set_requests()
                    run.record_execution("fetch", time.time() - started, success=success,
                                         count=int(summary.get("material_count", 0)),
                                         processed=int(summary.get("count", 0)),
                                         requests=result["requests"])
                result["fetch"] = summary
                result["selected"] = int(summary.get("count") or result["selected"])
                for item in summary.get("results") or []:
                    if item.get("status") == "failed":
                        result["retryable"].append({"bvid": item.get("bvid"),
                                                    "stage": "fetch",
                                                    "reason": item.get("error") or "fetch_failed"})
                if int((summary.get("status") or {}).get("failed", 0)) > 0:
                    result["degraded"].append("fetch_partial")
                if not success:
                    result["degraded"].append("fetch_no_material")
                self._phase(task_id, "fetch", 0.7)

            if task["type"] in {"pipeline", "transcribe"}:
                started = time.time()
                success = False
                summary = {}
                try:
                    self._phase(task_id, "transcribe", 0.75)
                    summary = transcribe_run(client, run, TranscribeOptions(), log=None)
                    success = int(summary.get("usable", 0)) > 0
                except BaseException as exc:
                    set_requests()
                    run.record_execution("transcribe", time.time() - started, success=False,
                                         count=0, processed=0, requests=result["requests"],
                                         error=str(exc))
                    if isinstance(exc, StopSignal):
                        run.record_stage("transcribe", stopped=exc.reason)
                    raise
                else:
                    set_requests()
                    run.record_execution("transcribe", time.time() - started, success=success,
                                         count=int(summary.get("usable", 0)),
                                         processed=int(summary.get("count", 0)),
                                         requests=result["requests"])
                result["transcribe"] = summary
                for item in summary.get("results") or []:
                    if item.get("status") not in {"ok", "cached"}:
                        result["retryable"].append({"bvid": item.get("bvid"),
                                                    "stage": "transcribe",
                                                    "reason": item.get("reason") or item.get("error")})
                if result["retryable"]:
                    result["degraded"].append("retryable_items")
                if not success:
                    result["degraded"].append("transcribe_below_threshold")
                self._phase(task_id, "transcribe", 0.95)

            set_requests()
            result["status"] = "succeeded" if not result["degraded"] else "partial"
            return result
        except TaskStopped:
            raise
        except TaskCanceled:
            set_requests()
            raise
        except (StopSignal, BudgetExceeded) as exc:
            reason = getattr(exc, "reason", "budget_exceeded")
            set_requests()
            result.update(status="blocked", degraded=[reason])
            raise TaskStopped(reason, str(exc), result, phase="blocked") from exc
        except Exception as exc:  # noqa: BLE001
            set_requests()
            result.update(status="failed")
            raise TaskStopped("stage_failed", str(exc), result, phase="failed") from exc
        finally:
            client.close()
