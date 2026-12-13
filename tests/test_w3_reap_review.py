"""W3 审核附件。请在 bili-radar 仓库根目录用项目的 Python 环境执行。
python -m pytest -q /path/to/test_w3_reap_review_dc449d9.py

只使用独立临时目录。父进程调用实际的 TaskStore.reap_stale，
独立 Python 子进程调用 heartbeat 或 finish，两个进程共用 SQLite。
两个方向都用进程管道和事务回调协调，无固定 sleep，也不需要外部服务。
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import threading
import time

import pytest

from bili_radar.run import Run
from bili_radar.web import tasks


# 子进程在首次接到 go 后才更新数据库。写入方优先时，提交前暂停并持有写锁。
_WRITER = """
from contextlib import contextmanager
from pathlib import Path
import sys
from bili_radar.web.tasks import TaskStore

db, task_id, action, order = sys.argv[1:]
store = TaskStore(Path(db))
connect = store._connect

def trace(sql):
    sql = sql.strip().upper()
    if order == 'writer_first' and sql.startswith('COMMIT'):
        print('before_commit', flush=True)
        sys.stdin.readline()
    elif order == 'reaper_first' and sql.startswith('UPDATE TASKS'):
        print('attempting_update', flush=True)

@contextmanager
def traced_connection():
    with connect() as conn:
        conn.set_trace_callback(trace)
        yield conn

store._connect = traced_connection
print('ready', flush=True)
if sys.stdin.readline().strip() == 'go':
    if action == 'heartbeat':
        store.heartbeat('review-writer')
    else:
        store.finish(task_id, 'succeeded', 'done', worker_id='review-writer')
    print('done', flush=True)
"""

TIMEOUT = 15


@pytest.fixture
def race_root():
    # 不把测试名拼入临时目录，避免 Windows 长路径影响历史归档写入。
    with tempfile.TemporaryDirectory(prefix="w3-") as directory:
        yield Path(directory)


@pytest.mark.parametrize("action", ["heartbeat", "finish"])
@pytest.mark.parametrize("order", ["writer_first", "reaper_first"])
def test_real_reaper_interleaving(race_root, action, order, monkeypatch):
    runs = race_root / "r"
    state = race_root / "s"
    db = state / "tasks.sqlite"
    store = tasks.TaskStore(db)
    manager = tasks.TaskManager(store, runs, state)
    # 只停止本测试管理器的后台轮询，让每次回收都由测试明确触发。
    manager.shutdown()
    manager._heartbeat_thread.join(timeout=TIMEOUT)
    assert not manager._heartbeat_thread.is_alive()

    query = {"mode": "keyword", "keyword": "离线复审"}
    run = Run.create(runs, "离线复审", query)
    tid = store.create(run.path.name, "pipeline", query, "review")["task_id"]
    assert store.start(tid, "fetch", "review-writer")
    reason = {"reason": "budget_exhausted"}
    run.write_json("manifest.json", {"stages": {"discover": {"stopped": reason["reason"]}}})
    run.write_json("discovery/stopped.json", reason)
    manager._begin_recovery(run, tid)
    manager._clear_stop_marker(run)
    pending = run.path / "discovery/recovery-pending.json"
    stopped = run.path / "discovery/stopped.json"
    saved = pending.read_bytes()
    assert json.loads(saved)["task_id"] == tid and not stopped.exists()

    # 只用 SQL 回调到达点同步时序。最终结果由数据库状态和文件内容判定。
    attempted = threading.Event()
    allow_update = threading.Event()
    connect = store._connect

    def trace(sql):
        sql = " ".join(sql.upper().split())
        is_reap = sql.startswith("UPDATE TASKS") and "INTERRUPTED" in sql
        if order == "writer_first" and (sql.startswith("BEGIN IMMEDIATE") or is_reap):
            # 新版等待事务锁，旧版已选中过期快照并准备写回。
            attempted.set()
        elif order == "reaper_first" and is_reap:
            attempted.set()
            allow_update.wait(TIMEOUT)

    @contextmanager
    def traced_connection():
        with connect() as conn:
            conn.set_trace_callback(trace)
            yield conn

    cmd = [sys.executable, "-B", "-c", _WRITER, str(db), tid, action, order]
    with ThreadPoolExecutor(max_workers=2) as pool, subprocess.Popen(
        cmd, cwd=Path.cwd(), text=True, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as writer:

        def receive(expected):
            line = pool.submit(writer.stdout.readline).result(timeout=TIMEOUT).strip()
            assert line == expected, (expected, line)

        def go():
            writer.stdin.write("go\n")
            writer.stdin.flush()

        try:
            # 等子进程完成 TaskStore 初始化，避免启动回收干扰本次心跳回收。
            receive("ready")
            with connect() as conn:
                conn.execute("UPDATE tasks SET heartbeat_epoch=? WHERE task_id=?",
                             (time.time() - tasks.HEARTBEAT_TIMEOUT - 30, tid))
                conn.commit()
            row = store.get(tid)
            assert row["worker_id"] == "review-writer"
            assert row["status"] == "running"
            assert row["heartbeat_epoch"] < time.time() - tasks.HEARTBEAT_TIMEOUT
            assert store.reap_stale("review-writer") == []

            with monkeypatch.context() as patch:
                patch.setattr(store, "_connect", traced_connection)
                if order == "writer_first":
                    go()
                    receive("before_commit")
                    reap = pool.submit(store.reap_stale, manager.worker_id)
                    assert attempted.wait(TIMEOUT), "回收方未进入写锁竞争"
                    assert not reap.done()
                    go()
                else:
                    reap = pool.submit(store.reap_stale, manager.worker_id)
                    assert attempted.wait(TIMEOUT), "回收方未进入更新阶段"
                    go()
                    receive("attempting_update")
                    allow_update.set()
                ids = reap.result(timeout=TIMEOUT)
                receive("done")
                assert writer.wait(timeout=TIMEOUT) == 0, writer.stderr.read()
        finally:
            allow_update.set()
            if writer.poll() is None:
                writer.stdin.close()
                writer.wait(timeout=TIMEOUT)

    for claimed in ids:
        manager._handle_reaped_task(claimed)

    row = store.get(tid)
    actual = (ids, row["status"], pending.is_file(), stopped.is_file())
    if order == "writer_first":
        expected_status = "running" if action == "heartbeat" else "succeeded"
        assert actual == ([], expected_status, True, False)
        assert pending.read_bytes() == saved
        if action == "heartbeat":
            assert row["heartbeat_epoch"] > time.time() - tasks.HEARTBEAT_TIMEOUT
    else:
        assert actual == ([tid], "interrupted", False, True)
        assert json.loads(stopped.read_text(encoding="utf-8")) == reason
    assert store.reap_stale(manager.worker_id) == []
