"""fetch 阶段的离线回归：弹幕解码/统计、评论分页、落盘与幂等。"""

from __future__ import annotations

import json
import shutil
import zlib
from pathlib import Path

from bili_radar.fetch import (FetchOptions, danmaku_stats, decode_danmaku, fetch_comments,
                              fetch_comments_with_status, fetch_run, parse_danmaku)
from bili_radar.http import ApiError
from bili_radar.run import Run

ROOT = Path(__file__).resolve().parents[1]
DEFLATE_XML = (
    '<i><d p="0.5,1,25,16777215,0,0,0,0">哈哈</d>'
    '<d p="7.6,1,25,16777215,0,0,0,0">这也太真实了</d>'
    '<d p="8.2,1,25,16777215,0,0,0,0">太真实了</d>'
    '<d p="40.0,1,25,16777215,0,0,0,0">这一段讲得好</d></i>'
)


def deflate(text: str) -> bytes:
    compressor = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    return compressor.compress(text.encode("utf-8")) + compressor.flush()


class FakeClient:
    def __init__(self, *, fail_view: bool = False, sub_replies: dict | None = None) -> None:
        self.fail_view = fail_view
        self.calls = 0
        self.danmaku_raw = deflate(DEFLATE_XML)
        self.sub_replies = sub_replies or {}
        self.reply_pages = {
            0: {"top_replies": [], "replies": [
                {"rpid": 2, "content": {"message": "第二条"}, "like": 10, "ctime": 1,
                 "member": {"uname": "b"}},
                {"rpid": 1, "content": {"message": "第一条"}, "like": 50, "ctime": 1,
                 "member": {"uname": "a"}},
            ], "cursor": {"next": 2, "is_end": False}},
            2: {"top_replies": [], "replies": [
                {"rpid": 1, "content": {"message": "重复"}, "like": 99, "ctime": 1,
                 "member": {"uname": "a"}},
                {"rpid": 3, "content": {"message": "第三条"}, "like": 5, "ctime": 1,
                 "member": {"uname": "c"}},
            ], "cursor": {"next": 0, "is_end": True}},
        }

    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        self.calls += 1
        if path == "/x/web-interface/view":
            if self.fail_view:
                raise ApiError(500, "boom", http_status=500)
            bvid = str((params or {}).get("bvid"))
            return {"code": 0, "data": {
                "aid": 123, "bvid": bvid, "title": "测试视频", "duration": 300,
                "pic": "https://i0.hdslb.com/cover.jpg",
                "pages": [{"cid": 456, "page": 1, "part": "P1", "duration": 300}],
                "stat": {"view": 10000, "like": 500, "coin": 10, "favorite": 20,
                         "share": 5, "reply": 6, "danmaku": 7},
                "owner": {"mid": 1, "name": "up"},
            }}
        if path == "/x/v2/reply/main":
            next_cursor = int((params or {}).get("next") or 0)
            return {"code": 0, "data": self.reply_pages.get(next_cursor, {"replies": [], "cursor": {"next": 0, "is_end": True}})}
        if path == "/x/v2/reply/reply":
            root = int((params or {}).get("root") or 0)
            replies = self.sub_replies.get(root, [])
            return {"code": 0, "data": {"replies": replies,
                                        "page": {"count": len(replies), "size": 20}}}
        raise AssertionError(f"unexpected json path: {path}")

    def get_bytes(self, path, params=None, *, referer=None):
        self.calls += 1
        if path == "/x/v1/dm/list.so":
            return self.danmaku_raw
        if path.startswith("https://i0.hdslb.com"):
            return b"\xff\xd8\xff\xe0fake-jpeg"
        raise AssertionError(f"unexpected bytes path: {path}")


def _run_with_videos(root: Path, n: int = 2) -> Run:
    shutil.rmtree(root, ignore_errors=True)
    run = Run.create(root, "AI工具", {"days": 30})
    videos = [{"bvid": f"BV10000000{i}", "title": f"视频{i}", "cover_url": "https://i0.hdslb.com/cover.jpg",
               "tags": ["AI工具"]} for i in range(1, n + 1)]
    run.write_json("videos.json", {"videos": videos, "coverage": {"value": "partial"}})
    return run


def test_decode_and_parse_danmaku():
    text = decode_danmaku(deflate(DEFLATE_XML))
    assert "这也太真实了" in text
    items = parse_danmaku(text)
    assert [item["t"] for item in items] == [0.5, 7.6, 8.2, 40.0]
    stats = danmaku_stats(items, window=30, top=2)
    assert stats["total"] == 4
    assert stats["peaks"][0]["start_s"] == 0
    assert stats["peaks"][0]["count"] == 3


def test_fetch_comments_paginates_and_dedupes():
    client = FakeClient()
    comments = fetch_comments(client, 123, pages=2, bvid="BV1")
    assert [c["rpid"] for c in comments] == [1, 2, 3]
    assert comments[0]["like"] == 50
    assert comments[0]["author"] == "a"


def test_fetch_comments_includes_sub_replies():
    client = FakeClient(sub_replies={1: [
        {"rpid": 10 + index, "content": {"message": f"子回复{index}"},
         "like": 1, "ctime": 1, "member": {"uname": "s"}} for index in range(20)
    ]})
    comments = fetch_comments(client, 123, pages=1, bvid="BV1")
    assert len(comments) == 22
    assert any(comment["rpid"] == 10 for comment in comments)


class EndOnFirstPageClient(FakeClient):
    def __init__(self) -> None:
        super().__init__()
        self.reply_pages[0]["cursor"] = {"next": 2, "is_end": True}

    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        if path == "/x/v2/reply/main" and int((params or {}).get("next") or 0) == 2:
            raise AssertionError("is_end=true 时不应再请求第二页")
        return super().get_json(path, params, referer=referer, cache_ttl=cache_ttl)


def test_fetch_comments_stops_when_cursor_is_end():
    client = EndOnFirstPageClient()
    comments = fetch_comments(client, 123, pages=2, bvid="BV1")
    assert [c["rpid"] for c in comments] == [1, 2]


class PagedSubReplyClient(FakeClient):
    def __init__(self, count: int) -> None:
        super().__init__()
        self.count = count

    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        if path == "/x/v2/reply/reply":
            page = int((params or {}).get("pn") or 1)
            start = (page - 1) * 20
            end = min(start + 20, self.count)
            replies = [{"rpid": 1000 + index, "content": {"message": f"子回复{index}"},
                        "like": 1, "ctime": 1, "member": {"uname": "s"}}
                       for index in range(start, end)]
            return {"code": 0, "data": {"replies": replies,
                                        "page": {"count": self.count, "size": 20}}}
        return super().get_json(path, params, referer=referer, cache_ttl=cache_ttl)


def test_sub_reply_pagination_normal_end():
    batch = fetch_comments_with_status(PagedSubReplyClient(20), 123, pages=1, bvid="BV1")
    assert batch.sub_status == "normal_end"
    assert batch.sub_pages == 2
    assert len(batch.comments) == 2 + 20


def test_sub_reply_pagination_page_limit():
    batch = fetch_comments_with_status(PagedSubReplyClient(43), 123, pages=1, bvid="BV1")
    assert batch.sub_status == "page_limit"
    assert batch.sub_pages == 4
    assert len(batch.comments) == 2 + 40


class SubReplyFailureClient(FakeClient):
    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        if path == "/x/v2/reply/reply" and int((params or {}).get("pn") or 1) == 2:
            raise ApiError(500, "sub boom", http_status=500)
        if path == "/x/v2/reply/reply":
            return {"code": 0, "data": {
                "replies": [{"rpid": 2000 + index, "content": {"message": f"保留{index}"},
                             "like": 1, "ctime": 1, "member": {"uname": "s"}} for index in range(20)],
                "page": {"count": 43, "size": 20}}}
        return super().get_json(path, params, referer=referer, cache_ttl=cache_ttl)


def test_sub_reply_request_failure_keeps_comments():
    batch = fetch_comments_with_status(SubReplyFailureClient(), 123, pages=1, bvid="BV1")
    assert batch.sub_status == "request_failed"
    assert batch.sub_failures >= 1
    assert batch.sub_reason == "request_failed"
    assert len(batch.comments) > 2


class MissingPageSubClient(FakeClient):
    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        if path == "/x/v2/reply/reply":
            return {"code": 0, "data": {"replies": [
                {"rpid": 3000 + index, "content": {"message": f"保留{index}"},
                 "like": 1, "ctime": 1, "member": {"uname": "s"}} for index in range(20)
            ]}}
        return super().get_json(path, params, referer=referer, cache_ttl=cache_ttl)


def test_sub_reply_missing_page_keeps_replies_and_records_anomaly():
    batch = fetch_comments_with_status(MissingPageSubClient(), 123, pages=1, bvid="BV1")
    assert batch.sub_status == "anomaly"
    assert batch.sub_reason == "missing_page"
    assert len(batch.comments) > 2


class EmptyWithCountSubClient(FakeClient):
    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        if path == "/x/v2/reply/reply":
            return {"code": 0, "data": {"replies": [],
                                        "page": {"count": 43, "size": 20}}}
        return super().get_json(path, params, referer=referer, cache_ttl=cache_ttl)


def test_sub_reply_empty_page_with_count_records_anomaly():
    batch = fetch_comments_with_status(EmptyWithCountSubClient(), 123, pages=1, bvid="BV1")
    assert batch.sub_status == "anomaly"
    assert batch.sub_reason == "empty_with_count"
    assert len(batch.comments) == 2


class EmptyZeroSubClient(FakeClient):
    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        if path == "/x/v2/reply/reply":
            return {"code": 0, "data": {"replies": [],
                                        "page": {"count": 0, "size": 20}}}
        return super().get_json(path, params, referer=referer, cache_ttl=cache_ttl)


def test_sub_reply_zero_total_empty_is_normal_end():
    batch = fetch_comments_with_status(EmptyZeroSubClient(), 123, pages=1, bvid="BV1")
    assert batch.sub_status == "normal_end"
    assert batch.sub_reason == ""
    assert len(batch.comments) == 2


class ShortLastPageSubClient(FakeClient):
    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        if path == "/x/v2/reply/reply":
            page = int((params or {}).get("pn") or 1)
            if page == 1:
                replies = [{"rpid": 4000 + index, "content": {"message": f"页1-{index}"},
                            "like": 1, "ctime": 1, "member": {"uname": "s"}} for index in range(20)]
            else:
                replies = [{"rpid": 5000, "content": {"message": "末页只有一条"},
                            "like": 1, "ctime": 1, "member": {"uname": "s"}}]
            return {"code": 0, "data": {"replies": replies,
                                        "page": {"count": 25, "size": 20}}}
        return super().get_json(path, params, referer=referer, cache_ttl=cache_ttl)


def test_sub_reply_short_last_page_records_anomaly():
    batch = fetch_comments_with_status(ShortLastPageSubClient(), 123, pages=1, bvid="BV1")
    assert batch.sub_status == "anomaly"
    assert batch.sub_reason == "page_count_mismatch"
    assert batch.sub_anomalies[0]["page"] == 2
    assert batch.sub_anomalies[0]["expected"] == 5
    assert batch.sub_anomalies[0]["actual"] == 1
    assert len(batch.comments) > 2


class ZeroMissingSizeSubClient(FakeClient):
    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        if path == "/x/v2/reply/reply":
            return {"code": 0, "data": {"replies": [],
                                        "page": {"count": 0}}}
        return super().get_json(path, params, referer=referer, cache_ttl=cache_ttl)


def test_sub_reply_zero_total_missing_size_records_anomaly():
    batch = fetch_comments_with_status(ZeroMissingSizeSubClient(), 123, pages=1, bvid="BV1")
    assert batch.sub_status == "anomaly"
    assert batch.sub_reason == "missing_size"
    assert len(batch.comments) == 2


def test_fetch_run_writes_artifacts_and_is_idempotent():
    root = ROOT / "data" / "_test_fetch"
    run = _run_with_videos(root, n=2)
    client = FakeClient()
    try:
        summary = fetch_run(client, run, FetchOptions(comments_pages=2))
        assert summary["status"] == {"ok": 2}
        assert summary["comments_total"] == 6
        assert summary["danmaku_total"] == 8

        for index in (1, 2):
            bvid = f"BV10000000{index}"
            enrich = json.loads((run.path / f"enrich/{bvid}.json").read_text(encoding="utf-8"))
            transcript = json.loads((run.path / f"transcripts/{bvid}.json").read_text(encoding="utf-8"))
            assert enrich["danmaku"]["total"] == 4
            assert enrich["comments"][0]["rpid"] == 1
            assert (run.path / enrich["cover_path"]).exists()
            assert transcript["source"] == "none"
            assert transcript["chars"] == 0

        calls = client.calls
        cached = fetch_run(client, run, FetchOptions(comments_pages=2))
        assert cached["status"] == {"cached": 2}
        assert client.calls == calls

        forced = fetch_run(client, run, FetchOptions(comments_pages=2, force=True))
        assert forced["status"] == {"ok": 2}
        assert client.calls > calls
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_fetch_run_continues_after_one_failure():
    root = ROOT / "data" / "_test_fetch_fail"
    run = _run_with_videos(root, n=2)
    client = FakeClient(fail_view=True)
    try:
        summary = fetch_run(client, run, FetchOptions(comments_pages=1))
        assert summary["status"] == {"failed": 2}
        assert summary["comments_total"] == 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


class SourceFailClient(FakeClient):
    def __init__(self, *, fail_comments: bool = False, fail_danmaku: bool = False) -> None:
        super().__init__()
        self.fail_comments = fail_comments
        self.fail_danmaku = fail_danmaku

    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        if path == "/x/v2/reply/main" and self.fail_comments:
            raise ApiError(500, "comment boom", http_status=500)
        return super().get_json(path, params, referer=referer, cache_ttl=cache_ttl)

    def get_bytes(self, path, params=None, *, referer=None):
        if path == "/x/v1/dm/list.so" and self.fail_danmaku:
            raise ApiError(500, "danmaku boom", http_status=500)
        return super().get_bytes(path, params, referer=referer)


def test_danmaku_failure_keeps_comments_and_marks_partial():
    root = ROOT / "data" / "_test_fetch_dm_fail"
    run = _run_with_videos(root, n=2)
    client = SourceFailClient(fail_danmaku=True)
    try:
        summary = fetch_run(client, run, FetchOptions(comments_pages=2))
        assert summary["status"] == {"partial": 2}
        assert summary["comments_total"] == 6
        assert summary["danmaku_total"] == 0
        enrich = json.loads((run.path / "enrich/BV100000001.json").read_text(encoding="utf-8"))
        assert enrich["sources"]["danmaku"] == "failed"
        assert enrich["sources"]["comments"] == "ok"
        assert len(enrich["comments"]) == 3
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_comments_failure_does_not_abort_later_videos():
    root = ROOT / "data" / "_test_fetch_cm_fail"
    run = _run_with_videos(root, n=2)
    client = SourceFailClient(fail_comments=True)
    try:
        summary = fetch_run(client, run, FetchOptions(comments_pages=2))
        assert summary["status"] == {"partial": 2}
        assert summary["danmaku_total"] == 8
        for index in (1, 2):
            enrich = json.loads((run.path / f"enrich/BV10000000{index}.json").read_text(encoding="utf-8"))
            assert enrich["sources"]["comments"] == "failed"
            assert enrich["danmaku"]["total"] == 4
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cache_invalidated_when_transcript_missing():
    root = ROOT / "data" / "_test_fetch_cache"
    run = _run_with_videos(root, n=2)
    client = FakeClient()
    try:
        fetch_run(client, run, FetchOptions(comments_pages=2))
        calls = client.calls
        (run.path / "transcripts/BV100000001.json").unlink()
        summary = fetch_run(client, run, FetchOptions(comments_pages=2))
        assert summary["status"].get("ok") == 1
        assert summary["status"].get("cached") == 1
        assert client.calls > calls
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cache_invalidated_when_options_change():
    root = ROOT / "data" / "_test_fetch_options"
    run = _run_with_videos(root, n=2)
    client = FakeClient()
    try:
        fetch_run(client, run, FetchOptions(comments_pages=2))
        summary = fetch_run(client, run, FetchOptions(comments_pages=1))
        assert summary["status"] == {"ok": 2}
        assert all(item["status"] != "cached" for item in summary["results"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


class InvalidCommentsClient(FakeClient):
    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        if path == "/x/v2/reply/main":
            return {"code": 0, "data": None}
        return super().get_json(path, params, referer=referer, cache_ttl=cache_ttl)


class EmptyCommentsClient(FakeClient):
    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        if path == "/x/v2/reply/main":
            return {"code": 0, "data": {"replies": [], "top_replies": [], "cursor": {"next": 0}}}
        return super().get_json(path, params, referer=referer, cache_ttl=cache_ttl)


class HtmlDanmakuClient(FakeClient):
    def __init__(self) -> None:
        super().__init__()
        self.danmaku_raw = "<!DOCTYPE html><html><body>blocked</body></html>".encode("utf-8")


class IrrelevantCommentsClient(FakeClient):
    def get_json(self, path, params=None, *, referer=None, cache_ttl=0.0):
        if path == "/x/v2/reply/main":
            return {"code": 0, "data": {"foo": 1}}
        return super().get_json(path, params, referer=referer, cache_ttl=cache_ttl)


class MalformedDanmakuClient(FakeClient):
    def __init__(self) -> None:
        super().__init__()
        self.danmaku_raw = b"<i><d></i>"


class EmptyXmlDanmakuClient(FakeClient):
    def __init__(self) -> None:
        super().__init__()
        self.danmaku_raw = b"<i/>"


def test_missing_comments_data_marks_failed_not_empty():
    root = ROOT / "data" / "_test_fetch_cm_invalid"
    run = _run_with_videos(root, n=1)
    client = InvalidCommentsClient()
    try:
        summary = fetch_run(client, run, FetchOptions(comments_pages=1))
        assert summary["status"] == {"partial": 1}
        enrich = json.loads((run.path / "enrich/BV100000001.json").read_text(encoding="utf-8"))
        assert enrich["sources"]["comments"] == "failed"
        assert enrich["danmaku"]["total"] == 4
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_legal_empty_comments_is_empty_not_failed():
    root = ROOT / "data" / "_test_fetch_cm_empty"
    run = _run_with_videos(root, n=1)
    client = EmptyCommentsClient()
    try:
        summary = fetch_run(client, run, FetchOptions(comments_pages=1))
        assert summary["status"] == {"ok": 1}
        enrich = json.loads((run.path / "enrich/BV100000001.json").read_text(encoding="utf-8"))
        assert enrich["sources"]["comments"] == "empty"
        assert enrich["sources"]["danmaku"] == "ok"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_html_danmaku_marks_failed_and_keeps_comments():
    root = ROOT / "data" / "_test_fetch_dm_html"
    run = _run_with_videos(root, n=1)
    client = HtmlDanmakuClient()
    try:
        summary = fetch_run(client, run, FetchOptions(comments_pages=2))
        assert summary["status"] == {"partial": 1}
        enrich = json.loads((run.path / "enrich/BV100000001.json").read_text(encoding="utf-8"))
        assert enrich["sources"]["danmaku"] == "failed"
        assert len(enrich["comments"]) == 3
        assert enrich["danmaku"]["total"] == 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_comments_data_without_thread_fields_marks_failed():
    root = ROOT / "data" / "_test_fetch_cm_irrelevant"
    run = _run_with_videos(root, n=1)
    client = IrrelevantCommentsClient()
    try:
        summary = fetch_run(client, run, FetchOptions(comments_pages=1))
        assert summary["status"] == {"partial": 1}
        enrich = json.loads((run.path / "enrich/BV100000001.json").read_text(encoding="utf-8"))
        assert enrich["sources"]["comments"] == "failed"
        assert enrich["danmaku"]["total"] == 4
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_malformed_danmaku_xml_marks_failed():
    root = ROOT / "data" / "_test_fetch_dm_malformed"
    run = _run_with_videos(root, n=1)
    client = MalformedDanmakuClient()
    try:
        summary = fetch_run(client, run, FetchOptions(comments_pages=2))
        assert summary["status"] == {"partial": 1}
        enrich = json.loads((run.path / "enrich/BV100000001.json").read_text(encoding="utf-8"))
        assert enrich["sources"]["danmaku"] == "failed"
        assert len(enrich["comments"]) == 3
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_legal_empty_danmaku_xml_is_empty():
    root = ROOT / "data" / "_test_fetch_dm_empty"
    run = _run_with_videos(root, n=1)
    client = EmptyXmlDanmakuClient()
    try:
        summary = fetch_run(client, run, FetchOptions(comments_pages=2))
        assert summary["status"] == {"ok": 1}
        enrich = json.loads((run.path / "enrich/BV100000001.json").read_text(encoding="utf-8"))
        assert enrich["sources"]["danmaku"] == "empty"
        assert len(enrich["comments"]) == 3
    finally:
        shutil.rmtree(root, ignore_errors=True)
