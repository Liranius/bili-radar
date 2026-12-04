"""排行榜发现（ranking/v2）的离线回归。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from bili_radar.cli import main as cli_main
from bili_radar.discover import (RankingOptions, RankingResponseError, discover_ranking)
from bili_radar.analyze import _record_reanalysis
from bili_radar.evidence import build_evidence
from bili_radar.http import ApiError, BlockedStop, BudgetExceeded
from bili_radar.limits import DailyBudgetExceeded
from bili_radar.run import Run

ROOT = Path(__file__).resolve().parents[1]


def _item(bvid: str, *, duration: int = 60, play: int = 100, tname: str = "计算机技术") -> dict:
    return {
        "bvid": bvid,
        "aid": 1,
        "cid": 2,
        "title": f"标题-{bvid}",
        "duration": duration,
        "pubdate": 1764000000,
        "tname": tname,
        "owner": {"name": "UP", "mid": 1},
        "pic": "//i0.hdslb.com/x.jpg",
        "stat": {"view": play, "like": max(1, play // 20), "coin": 1, "favorite": 2,
                 "share": 3, "reply": 4, "danmaku": 5},
    }


class FakeClient:
    def __init__(self, payload=None, error: Exception | None = None) -> None:
        self.payload = payload
        self.error = error
        self.stats = {"requests": 1, "retries": 0, "cache_hits": 0, "blocked": 0,
                      "errors": 0, "bytes": 0}
        self.limits = SimpleNamespace(snapshot=lambda: {
            "date": "2026-12-04", "used": 1, "daily_limit": 300, "remaining": 299,
            "stopped": False, "stop_reason": None, "stopped_at": None})

    def get_json(self, *args, **kwargs):
        if self.error is not None:
            raise self.error
        return self.payload

    def close(self) -> None:
        pass


def _payload(items: list[dict]) -> dict:
    return {"code": 0, "message": "OK", "data": {"list": items, "note": "测试榜单"}}


def test_ranking_order_counts_and_identity():
    items = [_item("BVA", play=100), _item("BVB", duration=10),
             _item("BVA", play=200), _item("BVC", play=500)]
    result = discover_ranking(FakeClient(_payload(items)), RankingOptions(rid=0, limit=2))
    coverage = result["coverage"]
    assert [video["bvid"] for video in result["videos"]] == ["BVA", "BVC"]
    assert [video["rank"] for video in result["videos"]] == [1, 4]
    assert coverage["returned"] == 4
    assert coverage["candidate_count"] == 2
    assert coverage["selected_count"] == 2
    assert coverage["rejected"] == {"duration_min": 1}
    assert coverage["duplicates"] == 1
    assert coverage["returned"] == (coverage["candidate_count"]
                                    + sum(coverage["rejected"].values())
                                    + coverage["duplicates"])
    assert coverage["selected_count"] == min(coverage["candidate_count"], 2)
    assert result["ranking"]["sort"] == "platform_rank"


def test_ranking_empty_is_not_failure():
    result = discover_ranking(FakeClient(_payload([])), RankingOptions(rid=0, limit=10))
    assert result["coverage"]["value"] == "empty"
    assert result["coverage"]["selected_count"] == 0
    assert result["videos"] == []


@pytest.mark.parametrize("bad", [
    {"code": 0, "data": {}},
    {"code": 0, "data": {"list": None}},
    {"code": 0, "data": {"list": "oops"}},
])
def test_ranking_invalid_structure(bad):
    with pytest.raises(RankingResponseError):
        discover_ranking(FakeClient(bad), RankingOptions(rid=0, limit=10))


def _run_cli(monkeypatch, root: Path, client: FakeClient, *args: str) -> int:
    monkeypatch.setattr("bili_radar.cli._make_client", lambda args, log: client)
    return cli_main(["discover", "--runs-dir", str(root / "runs"), "--state-dir",
                     str(root / "state"), "--min-interval", "0", *args])


def test_cli_hot_writes_snapshot_and_contract(monkeypatch):
    root = ROOT / "data" / "_test_ranking_cli"
    shutil.rmtree(root, ignore_errors=True)
    try:
        client = FakeClient(_payload([_item("BVA"), _item("BVB", duration=10)]))
        assert _run_cli(monkeypatch, root, client, "--hot", "--limit", "1") == 0
        runs = list((root / "runs").iterdir())
        assert len(runs) == 1
        payload = json.loads((runs[0] / "videos.json").read_text(encoding="utf-8"))
        assert payload["query"]["source"] == "ranking"
        assert payload["query"]["rid"] == 0
        assert payload["coverage"]["returned"] == 2
        assert payload["coverage"]["candidate_count"] == 1
        assert payload["coverage"]["selected_count"] == 1
        snapshots = list((runs[0] / "discovery").glob("ranking-*.json"))
        assert len(snapshots) == 1
        snapshot = json.loads(snapshots[0].read_text(encoding="utf-8"))
        assert snapshot["rid"] == 0
        assert snapshot["items"][0]["bvid"] == "BVA"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_hot_rejects_keyword_flags_and_bad_limit(monkeypatch):
    root = ROOT / "data" / "_test_ranking_cli_args"
    shutil.rmtree(root, ignore_errors=True)
    try:
        client = FakeClient(_payload([]))
        assert _run_cli(monkeypatch, root, client, "--hot", "--keyword", "AI") == 2
        assert _run_cli(monkeypatch, root, client, "--hot", "--days", "30") == 2
        assert _run_cli(monkeypatch, root, client, "--partition", "4") == 2
        assert _run_cli(monkeypatch, root, client, "--hot", "--limit", "11") == 2
        assert _run_cli(monkeypatch, root, client, "--hot", "--limit", "0") == 2
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_hot_blocked_and_budget_exit_codes(monkeypatch):
    root = ROOT / "data" / "_test_ranking_cli_stop"
    shutil.rmtree(root, ignore_errors=True)
    try:
        assert _run_cli(monkeypatch, root, FakeClient(error=BlockedStop()), "--hot") == 3
        run = list((root / "runs").iterdir())[0]
        assert (run / "discovery" / "stopped.json").exists()
        assert not (run / "videos.json").exists()

        shutil.rmtree(root, ignore_errors=True)
        daily = DailyBudgetExceeded("daily_budget", "预算用尽")
        assert _run_cli(monkeypatch, root, FakeClient(error=daily), "--hot") == 3

        shutil.rmtree(root, ignore_errors=True)
        assert _run_cli(monkeypatch, root, FakeClient(error=BudgetExceeded("上限")), "--hot") == 2

        shutil.rmtree(root, ignore_errors=True)
        assert _run_cli(monkeypatch, root, FakeClient(error=ApiError(-500)), "--hot") == 2
        run = list((root / "runs").iterdir())[0]
        assert (run / "discovery" / "stopped.json").exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_ranking_all_filtered_is_zero_candidates():
    result = discover_ranking(FakeClient(_payload([_item("BVB", duration=10)])),
                              RankingOptions(rid=0, limit=10))
    coverage = result["coverage"]
    assert coverage["returned"] == 1
    assert coverage["candidate_count"] == 0
    assert coverage["selected_count"] == 0
    assert coverage["rejected"] == {"duration_min": 1}
    assert coverage["value"] == "complete"


def test_cli_hot_empty_exit_zero(monkeypatch):
    root = ROOT / "data" / "_test_ranking_cli_empty"
    shutil.rmtree(root, ignore_errors=True)
    try:
        assert _run_cli(monkeypatch, root, FakeClient(_payload([])), "--hot") == 0
        run = list((root / "runs").iterdir())[0]
        payload = json.loads((run / "videos.json").read_text(encoding="utf-8"))
        assert payload["coverage"]["value"] == "empty"
        assert payload["coverage"]["selected_count"] == 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_report_ranking_header_and_denominators():
    root = ROOT / "data" / "_test_ranking_report"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root / "runs", "排行榜", {})
        run.write_json("videos.json", {
            "query": {"source": "ranking", "rid": 0, "partition_name": None,
                      "snapshot_at": "2026-12-04T19:00:00+0800"},
            "coverage": {"mode": "ranking", "value": "complete", "returned": 100,
                         "candidate_count": 94, "selected_count": 7,
                         "stop_reason": "limit_reached"},
            "videos": [],
        })
        assert cli_main(["report", "--run-dir", str(run.path), "--format", "md"]) == 0
        report = (run.path / "report.md").read_text(encoding="utf-8")
        assert "排行榜快照" in report
        assert "返回 100 条" in report and "入选 7 条" in report
        assert "关键词：**" not in report
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_keywordless_evidence_uses_title_and_danmaku_only():
    root = ROOT / "data" / "_test_ranking_evidence"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root / "runs", "排行榜", {})
        video = {"bvid": "BVA", "title": "标题内容", "description": "简介里的关键词",
                 "partition": "计算机技术"}
        run.write_json("videos.json", {"query": {"source": "ranking", "keyword": ""},
                                       "videos": [video]})
        run.write_json("enrich/BVA.json", {
            "comments": [{"message": "评论里的关键词", "like": 1}],
            "danmaku": {"peaks": [{"start_s": 0, "end_s": 30,
                                   "samples": [{"t": 1.0, "text": "弹幕样本"}]}]},
        })
        evidence = build_evidence(run, video, keyword="")
        sources = [item["source"] for item in evidence["items"]]
        assert sources[0] == "title"
        assert "danmaku" in sources
        assert "comment" not in sources and "description" not in sources
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_reanalysis_archives_old_batch():
    root = ROOT / "data" / "_test_ranking_history"
    shutil.rmtree(root, ignore_errors=True)
    try:
        run = Run.create(root / "runs", "测试", {})
        old = {"bvid": "BVA", "provenance": {"batch": "old-batch"}, "title": "旧"}
        run.write_json("analysis/BVA.json", old)
        old_bytes = (run.path / "analysis" / "BVA.json").read_bytes()
        assert _record_reanalysis(run, "BVA", old, "new-batch") == "old-batch"
        archived = run.path / "analysis" / "history" / "old-batch" / "BVA.json"
        assert archived.read_bytes() == old_bytes
        history = json.loads((run.path / "analysis" / "history.json").read_text(encoding="utf-8"))
        assert history["BVA"][0]["reanalyzed_from"] == "old-batch"
        assert history["BVA"][0]["batch"] == "new-batch"
        # 再次写入新分析后旧归档不变
        run.write_json("analysis/BVA.json", {"bvid": "BVA", "provenance": {"batch": "new-batch"}})
        assert archived.read_bytes() == old_bytes
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_stopped_run_cannot_enter_fetch(monkeypatch):
    root = ROOT / "data" / "_test_ranking_stopped"
    shutil.rmtree(root, ignore_errors=True)
    try:
        client = FakeClient(error=BlockedStop())
        assert _run_cli(monkeypatch, root, client, "--hot") == 3
        run = list((root / "runs").iterdir())[0]
        # 即使人为残留一份 videos.json，也必须被拒绝
        (run / "videos.json").write_text(json.dumps({"videos": []}), encoding="utf-8")
        monkeypatch.setattr("bili_radar.cli._make_client",
                            lambda args, log: (_ for _ in ()).throw(AssertionError("不应创建客户端")))
        assert cli_main(["fetch", "--run-dir", str(run), "--min-interval", "0"]) == 2
    finally:
        shutil.rmtree(root, ignore_errors=True)
