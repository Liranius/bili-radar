"""发现链路的离线验收：入榜资格、排序、覆盖度与停止原因。"""

from __future__ import annotations

from bili_radar.discover import (DEFAULT_FILTERS, DiscoverOptions, discover,
                                 evaluate_window_probe)
from bili_radar.http import ApiError, BlockedStop

WINDOW_BEGIN = 1_700_000_000
WINDOW_END = 1_800_000_000


class FakeClient:
    """按 page 参数返回固定分页；可注入异常或异常响应。"""

    def __init__(self, pages: dict[int, list[dict]] | None = None, *, num_results: int = 13,
                 num_pages: int = 3, errors: dict[int, Exception] | None = None,
                 payloads: dict[int, dict] | None = None) -> None:
        self.pages = pages or {}
        self.num_results = num_results
        self.num_pages = num_pages
        self.errors = errors or {}
        self.payloads = payloads or {}
        self.calls: list[int] = []

    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        page = int((params or {}).get("page") or 1)
        self.calls.append(page)
        if page in self.errors:
            raise self.errors[page]
        if page in self.payloads:
            return self.payloads[page]
        return {"code": 0, "data": {
            "result": self.pages.get(page, []),
            "numResults": self.num_results,
            "numPages": self.num_pages,
        }}


def hit(bvid: str, play: int, *, duration: str = "5:00", pubdate: int = 1_750_000_000,
        title: str = "测试视频", like: int = 1000) -> dict:
    return {
        "type": "video", "bvid": bvid, "aid": 1, "author": "up", "mid": 1,
        "title": title, "pic": "//i0.hdslb.com/x.jpg", "play": play,
        "video_review": 10, "favorites": 5, "review": 2, "pubdate": pubdate,
        "duration": duration, "typename": "软件应用", "tag": "AI工具,测试",
        "description": "", "like": like, "is_union_video": 0,
    }


def options(**overrides) -> DiscoverOptions:
    base = dict(keyword="AI工具", days=30, limit=5, pages=3, page_size=5, exhaustive=True,
                window_begin=WINDOW_BEGIN, window_end=WINDOW_END,
                filters=dict(DEFAULT_FILTERS))
    base.update(overrides)
    return DiscoverOptions(**base)


def stable_pages() -> dict[int, list[dict]]:
    return {
        1: [hit(f"BV100000000{i}", play) for i, play in enumerate([100, 90, 80, 70, 60], start=1)],
        2: [hit(f"BV100000001{i}", play) for i, play in enumerate([50, 40, 35, 30, 20], start=1)],
        3: [hit("BV1000000011", 10), hit("BV1000000012", 5), hit("BV1000000013", 1)],
    }


# ---------------------------------------------------------------- 基础排序
def test_complete_when_exhaustive_reaches_natural_end():
    result = discover(FakeClient(stable_pages()), options())
    assert result["coverage"]["value"] == "complete"
    assert result["coverage"]["stop_reason"] == "natural_end"
    assert result["coverage"]["platform_truncated"] is False
    assert result["coverage"]["pages_fetched"] == 3
    assert [v["play"] for v in result["videos"]] == [100, 90, 80, 70, 60]


def test_default_stops_at_limit_and_marks_partial():
    result = discover(FakeClient(stable_pages()), options(exhaustive=False))
    assert result["coverage"]["value"] == "partial"
    assert result["coverage"]["stop_reason"] == "limit_reached"
    assert result["coverage"]["pages_fetched"] == 1
    assert len(result["videos"]) == 5


def test_ordering_anomaly_is_recorded_and_resorted():
    pages = stable_pages()
    pages[2][1] = hit("BV1000000014", 75)  # 75 > 上一页最小 60
    result = discover(FakeClient(pages), options())
    assert result["coverage"]["ordering_anomaly"] is True
    assert result["coverage"]["ordering_pages"] == [2]
    assert [v["play"] for v in result["videos"]] == [100, 90, 80, 75, 70]


def test_tie_break_prefers_newer_then_bvid():
    pages = {1: [hit("BV1000000002", 100, pubdate=1_750_000_200),
                 hit("BV1000000001", 100, pubdate=1_750_000_100),
                 hit("BV1000000003", 90, pubdate=1_750_000_300)]}
    result = discover(FakeClient(pages, num_results=3, num_pages=1), options(pages=1))
    assert [v["bvid"] for v in result["videos"]] == ["BV1000000002", "BV1000000001", "BV1000000003"]


# ---------------------------------------------------------------- 入榜资格
def test_low_like_rate_is_rejected():
    pages = {1: [hit("BV1", 1000, like=1), hit("BV2", 1000, like=10)]}
    result = discover(FakeClient(pages, num_results=2, num_pages=1), options())
    assert [v["bvid"] for v in result["videos"]] == ["BV2"]
    assert result["coverage"]["rejected"]["like_rate"] == 1


def test_missing_and_out_of_window_pubdate_are_rejected():
    pages = {1: [hit("BV1", 1000, pubdate=0), hit("BV2", 1000, pubdate=1),
                 hit("BV3", 1000, pubdate=1_750_000_000)]}
    result = discover(FakeClient(pages, num_results=3, num_pages=1), options())
    assert [v["bvid"] for v in result["videos"]] == ["BV3"]
    assert result["coverage"]["rejected"]["pubdate_missing"] == 1
    assert result["coverage"]["rejected"]["pubdate_outside_window"] == 1


def test_like_rate_default_matches_design():
    assert DEFAULT_FILTERS["min_like_rate"] == 0.005


# ---------------------------------------------------------------- 覆盖度
def test_platform_cap_with_limit_stop_keeps_both_facts():
    result = discover(FakeClient(stable_pages(), num_results=1000, num_pages=50),
                      options(exhaustive=False))
    assert result["coverage"]["value"] == "partial"
    assert result["coverage"]["stop_reason"] == "limit_reached"
    assert result["coverage"]["platform_truncated"] is True


def test_platform_cap_with_natural_end_is_not_complete():
    result = discover(FakeClient(stable_pages(), num_results=1000, num_pages=3), options())
    assert result["coverage"]["value"] == "partial"
    assert result["coverage"]["stop_reason"] == "platform_truncated"
    assert result["coverage"]["platform_truncated"] is True


def test_short_page_with_more_pages_continues():
    pages = {1: [hit("BV1", 100), hit("BV2", 90), hit("BV3", 80)],
             2: [hit("BV4", 70), hit("BV5", 60), hit("BV6", 50), hit("BV7", 40), hit("BV8", 30)],
             3: [hit("BV9", 20), hit("BV10", 10)]}
    result = discover(FakeClient(pages, num_results=10, num_pages=3), options(limit=20))
    assert result["coverage"]["value"] == "complete"
    assert result["coverage"]["stop_reason"] == "natural_end"
    assert result["coverage"]["pages_fetched"] == 3


def test_empty_page_with_declared_pages_is_incomplete():
    pages = stable_pages()
    pages[2] = []
    result = discover(FakeClient(pages, num_results=100, num_pages=3), options(limit=20))
    assert result["coverage"]["value"] == "partial"
    assert result["coverage"]["stop_reason"] == "page_incomplete"


def test_missing_data_is_incomplete():
    client = FakeClient(payloads={1: {"code": 0}})
    result = discover(client, options())
    assert result["coverage"]["value"] == "partial"
    assert result["coverage"]["stop_reason"] == "page_incomplete"
    assert result["coverage"]["pages_fetched"] == 0


def test_empty_data_object_is_incomplete():
    client = FakeClient(payloads={1: {"code": 0, "data": {}}})
    result = discover(client, options())
    assert result["coverage"]["value"] == "partial"
    assert result["coverage"]["stop_reason"] == "page_incomplete"
    assert result["coverage"]["pages_fetched"] == 0


def test_page_failure_after_truncation_keeps_both():
    pages = {1: stable_pages()[1]}
    client = FakeClient(pages, num_results=1000, num_pages=50,
                        errors={2: ApiError(500, "boom", http_status=500)})
    result = discover(client, options(exhaustive=True))
    assert result["coverage"]["value"] == "partial"
    assert result["coverage"]["stop_reason"] == "page_failed"
    assert result["coverage"]["platform_truncated"] is True


def test_blocked_signal_stops_discovery():
    client = FakeClient(errors={1: BlockedStop()})
    result = discover(client, options())
    assert result["coverage"]["value"] == "partial"
    assert result["coverage"]["stop_reason"] == "blocked"
    assert result["videos"] == []


# ---------------------------------------------------------------- 过滤与时间窗
def test_duration_filters_and_counts():
    durations = ["5:56", "3:44", "2:00:00", "20", "15", "10", "25", "2:13:20", "2:05:00",
                 "2:01:40", "2:30:00", "3:20:00", "2:00:01"]
    hits = [hit(f"BV100000002{i}", 1000 - i, duration=d, title=f"视频{i}") for i, d in enumerate(durations, start=1)]
    pages = {1: hits[:5], 2: hits[5:10], 3: hits[10:]}
    result = discover(FakeClient(pages), options())
    assert result["coverage"]["value"] == "complete"
    assert result["coverage"]["candidate_count"] == 3
    assert result["coverage"]["rejected"]["duration_min"] == 4
    assert result["coverage"]["rejected"]["duration_max"] == 6
    assert len(result["videos"]) == 3


def test_window_probe_verdict_effective_for_disjoint_windows():
    first = {"count": 5, "in_window_ratio": 1.0, "bvids": ["a", "b", "c", "d", "e"]}
    second = {"count": 5, "in_window_ratio": 1.0, "bvids": ["f", "g", "h", "i", "j"]}
    verdict = evaluate_window_probe(first, second)
    assert verdict["verdict"] == "window_effective"
    assert verdict["jaccard"] == 0.0


def test_window_probe_verdict_ineffective_for_identical_sets():
    same = {"count": 5, "in_window_ratio": 1.0, "bvids": ["a", "b", "c", "d", "e"]}
    verdict = evaluate_window_probe(same, dict(same))
    assert verdict["verdict"] == "window_ineffective"
    assert verdict["jaccard"] == 1.0
