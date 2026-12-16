"""Explicit local-only inputs. Default pytest still executes every test."""
import os
from functools import wraps
from pathlib import Path

import pytest


# Tests decode the CLI's piped output as UTF-8. Keep child Python processes on
# the same encoding as CI when the Windows host uses a legacy ANSI code page.
os.environ.setdefault("PYTHONUTF8", "1")


# These modules use the private copies of the M4 / AI runs, including their
# original audio. CI can never recreate these inputs by contacting Bilibili.
ARCHIVE_MODULES = {
    "test_web_w4", "test_w4_review", "test_w4_review_1035784",
    "test_w4_review_96310cd", "test_w4_review_56e1892", "test_w4_review_e06ccb3",
    "test_w4_review_82638aa", "test_w4_review_11b9782",
    "test_w4_browser_1035784", "test_w4_browser_96310cd", "test_w4_browser_56e1892",
    "test_w4_browser_e06ccb3", "test_w4_browser_82638aa",
}
ARCHIVE_CASES = {
    "test_real_runs_metrics_and_readonly",
    "test_real_legacy_ai_tool_archives_without_accepted_bvids",
    "test_real_ai_tool_legacy_mixed_format_cli",
    "test_m4_frozen_run_rejects_empty_discover_params",
}


def pytest_collection_modifyitems(items):
    for item in items:
        module = item.path.stem
        if (module in ARCHIVE_MODULES or item.name in ARCHIVE_CASES
                or (module == "test_web_w2" and item.name != "test_run_lock_releases_thread_after_open_failure")):
            item.add_marker(pytest.mark.archive)


@pytest.fixture(autouse=True)
def close_test_workers(request, monkeypatch):
    """Keep HTTP test servers' workers from polling stores after fixture deletion."""
    if request.path.stem not in {"test_web_w1", "test_web_w2", "test_web_w3",
                                 "test_web_w3_review", "test_web_w4"}:
        return
    from bili_radar.web.tasks import TaskManager

    original = TaskManager.__init__

    @wraps(original)
    def start(manager, *args, **kwargs):
        original(manager, *args, **kwargs)

        def close():
            manager.shutdown()
            manager.executor.shutdown(wait=True)
            manager._heartbeat_thread.join(timeout=5)
            assert not manager._heartbeat_thread.is_alive()

        request.addfinalizer(close)

    monkeypatch.setattr(TaskManager, "__init__", start)


@pytest.fixture(autouse=True)
def require_archive_materials(request):
    if request.node.get_closest_marker("archive") is None:
        return
    base = Path(__file__).resolve().parents[1] / "data" / "private-acceptance"
    if not (base / "fixtures.json").is_file():
        pytest.fail("归档测试需要 data/private-acceptance/fixtures.json，请参阅工程规范。")
