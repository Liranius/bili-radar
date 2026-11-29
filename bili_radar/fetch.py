"""fetch：详情、评论、弹幕、封面（匿名可读取部分）。

v0 不登录、不做 ASR，因此不实现字幕链路：`transcripts/<bvid>.json` 只写
`source=none` 的占位并注明原因，等 v0.1 的本地 ASR 再填充。
"""

from __future__ import annotations

import gzip
import re
import time
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from .http import ApiError
from .log import EventLog
from .run import Run

CN_TZ = timezone(timedelta(hours=8))
COMMENT_MAX_CHARS = 500
DEFAULT_WINDOW = 30
SUB_PAGE_LIMIT = 2

_DANMAKU_RE = re.compile(r'<d p="([^"]*)">([^<]*)</d>')
_IMAGE_EXT = {b"\xff\xd8\xff": "jpg", b"\x89PNG\r\n\x1a\n": "png", b"RIFF": "webp", b"BM": "bmp"}
_STOPWORDS = {
    "哈哈", "这个", "那个", "什么", "怎么", "可以", "就是", "真的", "没有",
    "不是", "一个", "我们", "你们", "他们", "自己", "现在", "但是", "所以",
    "因为", "还是", "已经", "这么", "那么", "可能", "感觉", "有点", "比较",
    "然后", "而且",
}


@dataclass
class FetchOptions:
    comments_pages: int = 2
    with_danmaku: bool = True
    with_cover: bool = True
    force: bool = False
    limit: int = 0

    def fingerprint(self) -> dict:
        return {
            "comments_pages": self.comments_pages,
            "comments_version": 3,
            "with_danmaku": self.with_danmaku,
            "with_cover": self.with_cover,
        }


def now_iso() -> str:
    return datetime.now(CN_TZ).strftime("%Y-%m-%dT%H:%M:%S%z")


def decode_danmaku(raw: bytes) -> str:
    """弹幕接口返回 raw deflate；少数情况是 zlib/gzip 或明文。"""

    for opener in (lambda data: zlib.decompress(data, -zlib.MAX_WBITS),
                   zlib.decompress, gzip.decompress):
        try:
            return opener(raw).decode("utf-8", errors="replace")
        except (zlib.error, OSError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def parse_danmaku(xml_text: str) -> list[dict]:
    items = []
    for params, text in _DANMAKU_RE.findall(xml_text):
        try:
            seconds = float(params.split(",")[0])
        except (ValueError, IndexError):
            continue
        text = text.strip()
        if text:
            items.append({"t": round(seconds, 1), "text": text})
    items.sort(key=lambda item: item["t"])
    return items


def top_tokens(texts: list[str], *, limit: int = 12) -> list[dict]:
    counter: dict[str, int] = {}
    for text in texts:
        clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", " ", text)
        for chunk in clean.split():
            if len(chunk) < 2:
                continue
            for size in (2, 3, 4):
                if len(chunk) < size:
                    continue
                for index in range(len(chunk) - size + 1):
                    token = chunk[index:index + size]
                    if token in _STOPWORDS or token.isdigit():
                        continue
                    counter[token] = counter.get(token, 0) + 1
    ranked = sorted(counter.items(), key=lambda kv: (-kv[1], -len(kv[0])))
    picked: list[tuple[str, int]] = []
    for token, count in ranked:
        if count < 3:
            continue
        if any(token in other and count <= other_count for other, other_count in picked):
            continue
        picked.append((token, count))
        if len(picked) >= limit:
            break
    return [{"token": token, "count": count} for token, count in picked]


def danmaku_stats(items: list[dict], *, window: int = DEFAULT_WINDOW, top: int = 5) -> dict:
    if not items:
        return {"total": 0, "peaks": [], "top_tokens": []}
    buckets: dict[int, list[dict]] = {}
    for item in items:
        bucket = int(item["t"] // window) * window
        buckets.setdefault(bucket, []).append(item)
    peaks = []
    for start, bucket_items in sorted(buckets.items(), key=lambda kv: -len(kv[1]))[:top]:
        peaks.append({
            "start_s": start,
            "end_s": start + window,
            "count": len(bucket_items),
            "samples": [{"t": item["t"], "text": item["text"][:40]} for item in bucket_items[:8]],
        })
    peaks.sort(key=lambda peak: peak["start_s"])
    return {"total": len(items), "peaks": peaks, "top_tokens": top_tokens([item["text"] for item in items])}


def guess_image_ext(raw: bytes) -> str:
    for magic, ext in _IMAGE_EXT.items():
        if raw.startswith(magic):
            return ext
    return "jpg"


def fetch_view(client, bvid: str) -> dict:
    payload = client.get_json("/x/web-interface/view", {"bvid": bvid}, cache_ttl=3600)
    data = payload.get("data")
    return data if isinstance(data, dict) else {}


@dataclass
class CommentBatch:
    comments: list[dict]
    sub_status: str = "normal_end"
    sub_reason: str = ""
    sub_pages: int = 0
    sub_failures: int = 0
    sub_anomalies: list[dict] = field(default_factory=list)


def fetch_comments(client, aid: int, *, pages: int = 2, bvid: str = "") -> list[dict]:
    return fetch_comments_with_status(client, aid, pages=pages, bvid=bvid).comments


def fetch_comments_with_status(client, aid: int, *, pages: int = 2, bvid: str = "") -> CommentBatch:
    comments: dict[int, dict] = {}
    cursor = 0
    referer = f"https://www.bilibili.com/video/{bvid}" if bvid else f"https://www.bilibili.com/video/av{aid}"

    def add(reply: dict) -> None:
        rpid = int(reply.get("rpid") or 0)
        if rpid in comments:
            return
        message = str((reply.get("content") or {}).get("message") or "").strip()
        if not message:
            return
        comments[rpid] = {
            "rpid": rpid,
            "message": message[:COMMENT_MAX_CHARS],
            "like": int(reply.get("like") or 0),
            "ctime": int(reply.get("ctime") or 0),
            "author": str((reply.get("member") or {}).get("uname") or ""),
        }

    for _ in range(max(1, pages)):
        payload = client.get_json("/x/v2/reply/main",
                                  {"type": 1, "oid": aid, "mode": 3, "next": cursor},
                                  referer=referer, cache_ttl=1800)
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ApiError("invalid_payload", "评论响应缺少 data")
        cursor_data = data.get("cursor")
        has_lists = any(isinstance(data.get(key), list) for key in ("replies", "top_replies"))
        legal_end = isinstance(cursor_data, dict) and bool(
            cursor_data.get("is_end") or not cursor_data.get("next"))
        if not has_lists and not legal_end:
            raise ApiError("invalid_payload", "评论响应缺少 replies/top_replies")
        for reply in list(data.get("top_replies") or []) + list(data.get("replies") or []):
            add(reply)
        cursor = int(((cursor_data or {}).get("next") or 0))
        if not cursor or (cursor_data or {}).get("is_end"):
            break

    # 匿名主接口只给少量顶层评论；补子回复，避免把评论量系统性低估
    roots = sorted(comments.values(), key=lambda item: -item["like"])[:5]
    sub_pages = 0
    sub_failures = 0
    page_limit_hit = False
    anomalies: list[dict] = []
    for root in roots:
        for page in range(1, SUB_PAGE_LIMIT + 1):
            try:
                payload = client.get_json("/x/v2/reply/reply",
                                          {"oid": aid, "type": 1, "root": root["rpid"],
                                           "pn": page, "ps": 20},
                                          referer=referer, cache_ttl=1800)
            except ApiError:
                sub_failures += 1
                anomalies.append({"root": root["rpid"], "page": page, "reason": "request_failed"})
                break
            sub_pages += 1
            sub_data = payload.get("data")
            if not isinstance(sub_data, dict):
                anomalies.append({"root": root["rpid"], "page": page, "reason": "missing_data"})
                break
            replies = sub_data.get("replies")
            if not isinstance(replies, list):
                anomalies.append({"root": root["rpid"], "page": page, "reason": "missing_replies"})
                break
            for reply in replies:
                add(reply)
            page_info = sub_data.get("page")
            if not isinstance(page_info, dict):
                anomalies.append({"root": root["rpid"], "page": page, "reason": "missing_page"})
                break
            count = page_info.get("count")
            if not isinstance(count, int) or count < 0:
                anomalies.append({"root": root["rpid"], "page": page, "reason": "missing_count"})
                break
            size = page_info.get("size")
            if not isinstance(size, int) or size <= 0:
                anomalies.append({"root": root["rpid"], "page": page, "reason": "missing_size"})
                break
            if count == 0 and not replies:
                break
            if count > 0 and not replies:
                anomalies.append({"root": root["rpid"], "page": page, "reason": "empty_with_count"})
                break
            expected = min(size, max(0, count - (page - 1) * size))
            if len(replies) != expected:
                anomalies.append({"root": root["rpid"], "page": page,
                                  "reason": "page_count_mismatch",
                                  "expected": expected, "actual": len(replies)})
                break
            if page * size >= count:
                break
            if page == SUB_PAGE_LIMIT:
                page_limit_hit = True

    if sub_failures:
        status = "request_failed"
    elif anomalies:
        status = "anomaly"
    elif page_limit_hit:
        status = "page_limit"
    else:
        status = "normal_end"
    reason = anomalies[0]["reason"] if anomalies else ""
    return CommentBatch(
        comments=sorted(comments.values(), key=lambda item: -item["like"]),
        sub_status=status,
        sub_reason=reason,
        sub_pages=sub_pages,
        sub_failures=sub_failures,
        sub_anomalies=anomalies,
    )


def fetch_danmaku(client, cid: int, *, bvid: str = "") -> list[dict]:
    raw = client.get_bytes("/x/v1/dm/list.so", {"oid": cid},
                           referer=f"https://www.bilibili.com/video/{bvid}" if bvid else None)
    text = decode_danmaku(raw)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ApiError("invalid_payload", f"弹幕 XML 解析失败：{exc}") from None
    if root.tag != "i":
        raise ApiError("invalid_payload", "弹幕响应根节点不是 <i>")
    items: list[dict] = []
    for node in root.findall("d"):
        params = node.get("p") or ""
        try:
            seconds = float(params.split(",")[0])
        except (ValueError, IndexError):
            continue
        body = (node.text or "").strip()
        if body:
            items.append({"t": round(seconds, 1), "text": body})
    items.sort(key=lambda item: item["t"])
    return items


def _transcript_placeholder(view: dict, *, warnings: list[str]) -> dict:
    pages = view.get("pages") or []
    return {
        "bvid": view.get("bvid"),
        "aid": int(view.get("aid") or 0),
        "source": "none",
        "detail": "v0 未登录且未配置 ASR",
        "segments": [],
        "chars": 0,
        "coverage": 0.0,
        "warnings": warnings,
        "pages": [
            {"page": page.get("page"), "cid": page.get("cid"), "source": "none",
             "segments": 0, "coverage": 0.0}
            for page in pages
        ],
        "fetched_at": now_iso(),
    }


def fetch_one(client, run: Run, video: dict, options: FetchOptions, log: EventLog) -> dict:
    bvid = str(video.get("bvid") or "")
    if not bvid:
        return {"bvid": "", "status": "failed", "error": "缺少 bvid"}

    try:
        view = fetch_view(client, bvid)
    except ApiError as exc:
        run.write_json(f"enrich/{bvid}.json", {
            "bvid": bvid, "status": "failed", "options": options.fingerprint(),
            "sources": {"view": "failed"}, "error": str(exc), "fetched_at": now_iso(),
        })
        return {"bvid": bvid, "status": "failed", "error": str(exc)}

    aid = int(view.get("aid") or video.get("aid") or 0)
    pages = view.get("pages") or []
    cid = int((pages[0] or {}).get("cid") or 0) if pages else 0

    sources: dict[str, str] = {"view": "ok"}
    errors: dict[str, str] = {}

    comments: list[dict] = []
    comment_pagination = {"status": "skipped", "pages": 0, "failed_requests": 0}
    if options.comments_pages > 0:
        try:
            batch = fetch_comments_with_status(client, aid, pages=options.comments_pages, bvid=bvid)
            comments = batch.comments
            comment_pagination = {
                "status": batch.sub_status,
                "reason": batch.sub_reason,
                "pages": batch.sub_pages,
                "failed_requests": batch.sub_failures,
                "anomalies": batch.sub_anomalies,
            }
            sources["comments"] = "ok" if comments else "empty"
        except ApiError as exc:
            sources["comments"] = "failed"
            errors["comments"] = str(exc)
            log.warn("fetch.comments_failed", f"{bvid}: 评论失败：{exc}")
    else:
        sources["comments"] = "skipped"

    danmaku = {"total": 0, "peaks": [], "top_tokens": []}
    if options.with_danmaku and cid:
        try:
            danmaku = danmaku_stats(fetch_danmaku(client, cid, bvid=bvid))
            sources["danmaku"] = "ok" if danmaku.get("total") else "empty"
        except ApiError as exc:
            sources["danmaku"] = "failed"
            errors["danmaku"] = str(exc)
            log.warn("fetch.danmaku_failed", f"{bvid}: 弹幕失败：{exc}")
    else:
        sources["danmaku"] = "skipped"

    cover_path = None
    cover_url = str(video.get("cover_url") or view.get("pic") or "")
    if options.with_cover and cover_url:
        try:
            raw = client.get_bytes(cover_url, referer=f"https://www.bilibili.com/video/{bvid}")
            cover_path = f"covers/{bvid}.{guess_image_ext(raw)}"
            run.write_bytes(cover_path, raw)
            sources["cover"] = "ok"
        except ApiError as exc:
            sources["cover"] = "failed"
            errors["cover"] = str(exc)
            log.warn("fetch.cover_failed", f"{bvid}: 封面失败：{exc}")
    else:
        sources["cover"] = "skipped"

    status = "partial" if "failed" in sources.values() else "ok"

    warnings = ["本阶段未采集字幕：匿名样本未取得站内字幕，且未配置 ASR"]
    transcript = _transcript_placeholder(view, warnings=warnings)
    run.write_json(f"transcripts/{bvid}.json", transcript)

    enrich = {
        "bvid": bvid,
        "aid": aid,
        "title": view.get("title") or video.get("title"),
        "fetched_at": now_iso(),
        "status": status,
        "stat": view.get("stat") or {},
        "owner": view.get("owner") or {},
        "pages": pages,
        "tags": video.get("tags") or [],
        "comments": comments,
        "comment_pagination": comment_pagination,
        "danmaku": danmaku,
        "cover_path": cover_path,
        "sources": sources,
        "errors": errors,
        "options": options.fingerprint(),
        "warnings": warnings,
    }
    run.write_json(f"enrich/{bvid}.json", enrich)
    return {
        "bvid": bvid,
        "status": status,
        "comments": len(comments),
        "danmaku": danmaku.get("total", 0),
        "cover": bool(cover_path),
        "sources": sources,
        "warnings": warnings,
    }


def _cache_is_valid(run: Run, bvid: str, options: FetchOptions) -> bool:
    if not (run.path / f"enrich/{bvid}.json").exists():
        return False
    if not (run.path / f"transcripts/{bvid}.json").exists():
        return False
    existing = run.read_json(f"enrich/{bvid}.json", {}) or {}
    if existing.get("status") not in ("ok", "partial"):
        return False
    return existing.get("options") == options.fingerprint()


def fetch_run(client, run: Run, options: FetchOptions, log: Optional[EventLog] = None) -> dict:
    log = log or EventLog()
    payload = run.read_json("videos.json", {}) or {}
    videos = list(payload.get("videos") or [])
    if not videos:
        raise RuntimeError("videos.json 里没有视频，先执行 discover")
    if options.limit:
        videos = videos[: options.limit]

    results: list[dict] = []
    started = time.time()
    for index, video in enumerate(videos, start=1):
        bvid = str(video.get("bvid") or "")
        if not options.force and _cache_is_valid(run, bvid, options):
            existing = run.read_json(f"enrich/{bvid}.json", {}) or {}
            results.append({"bvid": bvid, "status": "cached",
                            "comments": len(existing.get("comments") or []),
                            "danmaku": (existing.get("danmaku") or {}).get("total", 0)})
            log.info("fetch.progress", f"[{index}/{len(videos)}] {bvid} cached")
            continue
        try:
            summary = fetch_one(client, run, video, options, log)
        except ApiError as exc:
            summary = {"bvid": bvid, "status": "failed", "error": str(exc)}
        results.append(summary)
        log.info("fetch.progress",
                 f"[{index}/{len(videos)}] {bvid} {summary['status']} "
                 f"comments={summary.get('comments', 0)} danmaku={summary.get('danmaku', 0)}")

    by_status: dict[str, int] = {}
    for item in results:
        by_status[item["status"]] = by_status.get(item["status"], 0) + 1
    summary = {
        "count": len(results),
        "material_count": sum(1 for item in results if item["status"] in ("ok", "partial", "cached")),
        "status": by_status,
        "comments_total": sum(item.get("comments", 0) for item in results),
        "danmaku_total": sum(item.get("danmaku", 0) for item in results),
        "elapsed_s": round(time.time() - started, 1),
        "results": results,
    }
    run.record_stage("fetch", **{k: v for k, v in summary.items() if k != "results"})
    return summary
