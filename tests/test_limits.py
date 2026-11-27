"""日预算与停止状态的回归。"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from bili_radar.limits import DailyBudgetExceeded, LimitStore, RunStopped

ROOT = Path(__file__).resolve().parents[1]


def fresh_store(daily_limit: int = 5, today: str = "2026-11-27") -> LimitStore:
    root = ROOT / "data" / "_test_limits"
    shutil.rmtree(root, ignore_errors=True)
    return LimitStore(root / "limits.json", daily_limit, today=today)


def test_used_budget_is_shared_across_instances():
    first = fresh_store(5)
    first.consume(2)
    second = LimitStore(first.path, 5, today="2026-11-27")
    assert second.snapshot()["used"] == 2
    second.consume(2)
    third = LimitStore(first.path, 5, today="2026-11-27")
    assert third.snapshot()["used"] == 4
    assert third.snapshot()["remaining"] == 1


def test_stop_state_is_inherited_same_day():
    first = fresh_store(5)
    first.consume(1)
    first.mark_stopped("blocked")
    second = LimitStore(first.path, 5, today="2026-11-27")
    assert second.snapshot()["stopped"] is True
    assert second.snapshot()["stop_reason"] == "blocked"
    with pytest.raises(RunStopped):
        second.consume()


def test_daily_budget_exhaustion_marks_stopped():
    store = fresh_store(2)
    store.consume(2)
    with pytest.raises(DailyBudgetExceeded):
        store.consume()
    assert store.snapshot()["stopped"] is True
    assert store.snapshot()["stop_reason"] == "daily_budget"
    with pytest.raises(RunStopped):
        LimitStore(store.path, 2, today="2026-11-27").consume()


def test_new_day_resets_budget_and_stop():
    store = fresh_store(5, today="2026-11-27")
    store.consume(3)
    store.mark_stopped("blocked")
    next_day = LimitStore(store.path, 5, today="2026-11-28")
    assert next_day.snapshot()["used"] == 0
    assert next_day.snapshot()["stopped"] is False
    next_day.consume()
    assert next_day.snapshot()["used"] == 1
