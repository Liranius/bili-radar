"""discover：关键词 + 时间窗 + 播放排序。

Phase 0 关注两件事：
1. 排名是否可复现（排序键固定、并列有确定性次序）；
2. 覆盖度与停止原因是否如实记录（`complete/natural_end` 与各类 `partial`）。
"""

from __future__ import annotations

import html
import re
import time
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from .http import ApiError, BudgetExceeded

SEARCH_ENDPOINT = "/x/web-interface/search/type"
PLATFORM_RESULT_CAP = 1000
CN_TZ = timezone(timedelta(hours=8))

DEFAULT_FILTERS = {
    "duration_min": 30,
    "duration_max": 7200,
    "exclude_title_regex": ["广告", "直播回放", "直播录像", "带货"],
    "min_play": 0,
    "min_like_rate": 0.0,
}

_TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class DiscoverOptions:
    keyword: str
    days: int = 30
    limit: int = 10
    order: str = "click"
    pages: int = 3
    page_size: int = 20
    exhaustive: bool = False
    window_begin: Optional[int] = None
    window_end: Optional[int] = None
    filters: dict = field(default_factory=lambda: dict(DEFAULT_FILTERS))


def iso_time(timestamp: int) -> str:
    if not timestamp:
        return ""
    return datetime.fromtimestamp(int(timestamp), CN_TZ).strftime("%Y-%m-%d %H:%M")


def clean_text(value: Any) -> str:
    return html.unescape(_TAG_RE.sub("", str(value or ""))).strip()


def parse_duration(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if not text:
        return 0
    if ":" not in text:
        try:
            return int(float(text))
        except ValueError:
            return 0
    seconds = 0
    for part in text.split(":"):
        try:
            seconds = seconds * 60 + int(float(part or 0))
        except ValueError:
            return 0
    return seconds


def normalize_hit(hit: dict, *, keyword: str, page: int, position: int, now: int) -> dict:
    pic = str(hit.get("pic") or "")
    cover = "https:" + pic if pic.startswith("//") else pic
    pubdate = int(hit.get("pubdate") or 0)
    play = int(hit.get("play") or 0)
    age_days = max((now - pubdate) / 86400.0, 1.0) if pubdate else 1.0
    tags = [t.strip() for t in str(hit.get("tag") or "").split(",") if t.strip()]
    like = hit.get("like")

    return {
        "bvid": str(hit.get("bvid") or ""),
        "aid": int(hit.get("aid") or 0),
        "title": clean_text(hit.get("title")),
        "author": clean_text(hit.get("author")),
        "mid": int(hit.get("mid") or 0),
        "pubdate": pubdate,
        "pubdate_iso": iso_time(pubdate),
        "duration_s": parse_duration(hit.get("duration")),
        "play": play,
        "like": int(like) if like not in (None, "") else None,
        "favorite": int(hit.get("favorites") or 0),
        "danmaku": int(hit.get("video_review") or 0),
        "reply": int(hit.get("review") or 0),
        "tags": tags,
        "partition": clean_text(hit.get("typename")),
        "cover_url": cover,
        "description": clean_text(hit.get("description") or hit.get("desc")),
        "play_per_day": round(play / age_days, 1),
        "matched_keywords": [keyword],
        "search": [{"keyword": keyword, "page": page, "position": position}],
    }


def evaluate(video: dict, filters: dict) -> tuple[bool, str]:
    duration = int(video.get("duration_s") or 0)
    if duration and duration < int(filters.get("duration_min") or 0):
        return False, "duration_min"
    if duration and duration > int(filters.get("duration_max") or 0):
        return False, "duration_max"
    if int(video.get("play") or 0) < int(filters.get("min_play") or 0):
        return False, "min_play"
    title = video.get("title") or ""
    for pattern in filters.get("exclude_title_regex") or []:
        if re.search(pattern, title):
            return False, "title_excluded"
    min_like_rate = float(filters.get("min_like_rate") or 0)
    if min_like_rate > 0:
        play = int(video.get("play") or 0)
        like = int(video.get("like") or 0)
        if play and like / play < min_like_rate:
            return False, "like_rate"
    return True, "ok"


def search_page(
    client,
    keyword: str,
    *,
    order: str,
    page: int,
    page_size: int,
    begin: int,
    end: int,
) -> dict:
    params = {
        "search_type": "video",
        "keyword": keyword,
        "order": order,
        "page": page,
        "page_size": page_size,
        "pubtime_begin_s": begin,
        "pubtime_end_s": end,
    }
    referer = "https://search.bilibili.com/all?keyword=" + urllib.parse.quote(keyword)
    payload = client.get_json(SEARCH_ENDPOINT, params, referer=referer, cache_ttl=1800)
    data = payload.get("data") or {}
    return {
        "items": data.get("result") or [],
        "num_results": int(data.get("numResults") or 0),
        "num_pages": int(data.get("numPages") or data.get("pages") or 0),
    }


def discover(client, options: DiscoverOptions, log=None) -> dict:
    now = int(time.time())
    begin = int(options.window_begin) if options.window_begin else now - options.days * 86400
    end = int(options.window_end) if options.window_end else now

    candidates: dict[str, dict] = {}
    rejected: Counter = Counter()
    pages_fetched = 0
    num_results = 0
    num_pages: Optional[int] = None
    reached_end = False
    stop: Optional[str] = None
    ordering_pages: list[int] = []
    prev_min_play: Optional[int] = None

    for page in range(1, max(1, options.pages) + 1):
        try:
            page_data = search_page(client, options.keyword, order=options.order, page=page,
                                    page_size=options.page_size, begin=begin, end=end)
        except BudgetExceeded:
            stop = "budget_exhausted"
            break
        except ApiError as exc:
            if log:
                log.warn("discover.page_failed", f"第 {page} 页请求失败：{exc}")
            stop = "page_failed"
            break

        pages_fetched += 1
        num_results = page_data["num_results"] or num_results
        num_pages = page_data["num_pages"] or num_pages
        items = page_data["items"]
        if not items:
            reached_end = True
            break

        plays: list[int] = []
        for position, hit in enumerate(items, start=1):
            if hit.get("type") != "video" or not hit.get("bvid"):
                rejected["not_video"] += 1
                continue
            video = normalize_hit(hit, keyword=options.keyword, page=page, position=position, now=now)
            plays.append(video["play"])
            ok, reason = evaluate(video, options.filters)
            if not ok:
                rejected[reason] += 1
                continue
            existing = candidates.get(video["bvid"])
            if existing:
                existing["search"].append(video["search"][0])
                if video["play"] > existing["play"]:
                    existing.update({k: video[k] for k in ("play", "like", "favorite", "danmaku", "reply", "play_per_day")})
                continue
            candidates[video["bvid"]] = video

        if plays:
            if prev_min_play is not None and max(plays) > prev_min_play:
                ordering_pages.append(page)
            prev_min_play = min(plays)

        if len(items) < options.page_size or (num_pages and page >= num_pages):
            reached_end = True
            break
        if not options.exhaustive and len(candidates) >= options.limit:
            stop = "limit_reached"
            break

    if num_results >= PLATFORM_RESULT_CAP:
        stop_reason = "platform_truncated"
    elif stop in ("page_failed", "budget_exhausted"):
        stop_reason = stop
    elif stop == "limit_reached":
        stop_reason = "limit_reached"
    elif reached_end:
        stop_reason = "natural_end"
    else:
        stop_reason = "request_cap"

    coverage = "complete" if stop_reason == "natural_end" else "partial"
    early_stop = stop == "limit_reached"
    ranked = sorted(candidates.values(), key=lambda v: (-int(v.get("play") or 0),
                                                       -int(v.get("pubdate") or 0),
                                                       str(v.get("bvid"))))
    for index, video in enumerate(ranked, start=1):
        video["rank"] = index
    selected = ranked[: options.limit]

    if log:
        log.info("discover.done",
                 f"候选 {len(candidates)} 条，入选 {len(selected)} 条，coverage={coverage}/{stop_reason}",
                 pages=pages_fetched, num_results=num_results)

    return {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "query": {
            "keyword": options.keyword,
            "days": options.days,
            "order": options.order,
            "limit": options.limit,
            "page_size": options.page_size,
            "pages": options.pages,
            "exhaustive": options.exhaustive,
            "window_begin": begin,
            "window_end": end,
            "window_begin_iso": iso_time(begin),
            "window_end_iso": iso_time(end),
            "filters": options.filters,
        },
        "ranking": {
            "sort": ["play desc", "pubdate desc", "bvid asc"],
            "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "limit": options.limit,
        },
        "coverage": {
            "value": coverage,
            "stop_reason": stop_reason,
            "pages_fetched": pages_fetched,
            "num_results": num_results,
            "num_pages": num_pages,
            "candidate_count": len(candidates),
            "rejected": dict(rejected),
            "ordering_anomaly": bool(ordering_pages),
            "ordering_pages": ordering_pages,
            "early_stop": early_stop,
            "pages_requested": options.pages,
        },
        "videos": selected,
    }


def probe_window(client, keyword: str, *, begin: int, end: int, order: str = "click",
                 page_size: int = 20, log=None) -> dict:
    """取单个时间窗的第一页，检查返回条目的 pubdate 是否落在窗内。"""

    try:
        page_data = search_page(client, keyword, order=order, page=1, page_size=page_size,
                                begin=begin, end=end)
    except ApiError as exc:
        if log:
            log.warn("probe.failed", f"{iso_time(begin)} → {iso_time(end)} 请求失败：{exc}")
        return {"begin": begin, "end": end, "begin_iso": iso_time(begin), "end_iso": iso_time(end),
                "error": str(exc), "count": 0, "in_window": 0, "in_window_ratio": 0.0,
                "num_results": 0, "bvids": [], "top": [], "out_of_window": []}

    videos = [normalize_hit(hit, keyword=keyword, page=1, position=i, now=int(time.time()))
              for i, hit in enumerate(page_data["items"], start=1) if hit.get("bvid")]
    in_window = [v for v in videos if begin <= int(v.get("pubdate") or 0) <= end]
    out_of_window = [v for v in videos if not (begin <= int(v.get("pubdate") or 0) <= end)]
    if log:
        log.info("probe.done",
                 f"{iso_time(begin)} → {iso_time(end)}：{len(videos)} 条，窗内 {len(in_window)} 条",
                 num_results=page_data["num_results"])

    return {
        "begin": begin,
        "end": end,
        "begin_iso": iso_time(begin),
        "end_iso": iso_time(end),
        "count": len(videos),
        "in_window": len(in_window),
        "in_window_ratio": round(len(in_window) / len(videos), 3) if videos else 0.0,
        "num_results": page_data["num_results"],
        "bvids": [v["bvid"] for v in videos],
        "top": [{"bvid": v["bvid"], "title": v["title"], "play": v["play"],
                 "pubdate_iso": v["pubdate_iso"]} for v in videos[:10]],
        "out_of_window": [{"bvid": v["bvid"], "title": v["title"], "play": v["play"],
                           "pubdate_iso": v["pubdate_iso"]} for v in out_of_window[:5]],
    }


def evaluate_window_probe(first: dict, second: dict) -> dict:
    if not first.get("count") or not second.get("count"):
        return {"verdict": "inconclusive", "reason": "某一窗口无结果或请求失败",
                "jaccard": None, "min_in_window_ratio": None}

    set_a, set_b = set(first.get("bvids") or []), set(second.get("bvids") or [])
    union = set_a | set_b
    jaccard = round(len(set_a & set_b) / len(union), 3) if union else 0.0
    min_ratio = min(float(first.get("in_window_ratio") or 0), float(second.get("in_window_ratio") or 0))

    if min_ratio >= 0.95 and jaccard <= 0.2:
        verdict, reason = "window_effective", "两窗口窗内比例高且结果集几乎不重叠"
    elif jaccard >= 0.8 or min_ratio < 0.5:
        verdict, reason = "window_ineffective", "结果高度重叠或大量落在窗外，时间窗可能未生效"
    else:
        verdict, reason = "inconclusive", "证据不足，需要更多窗口或更大样本"

    return {"verdict": verdict, "reason": reason, "jaccard": jaccard,
            "min_in_window_ratio": round(min_ratio, 3),
            "overlap": len(set_a & set_b), "union": len(union)}
