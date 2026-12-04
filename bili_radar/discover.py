"""discover：关键词 + 时间窗 + 播放排序。

Phase 1 修复点：
* 入榜前逐条校验 `pubdate`（缺失/越窗）与点赞率（默认 0.005）；
* 覆盖度区分「自然末页」与「响应异常/提前停止」，平台截断作为独立事实保留；
* 平台拦截重试耗尽时中止整条命令（交给 CLI 处理）。
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import time
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from .http import ApiError, BudgetExceeded
from .limits import StopSignal

SEARCH_ENDPOINT = "/x/web-interface/search/type"
RANKING_ENDPOINT = "/x/web-interface/ranking/v2"
RANKING_FILTER_RULES = "ranking-v1"
PLATFORM_RESULT_CAP = 1000
CN_TZ = timezone(timedelta(hours=8))

DEFAULT_FILTERS = {
    "duration_min": 30,
    "duration_max": 7200,
    "exclude_title_regex": ["广告", "直播回放", "直播录像", "带货"],
    "min_play": 0,
    "min_like_rate": 0.005,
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
    try:
        return datetime.fromtimestamp(int(timestamp), CN_TZ).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return ""


def clean_text(value: Any) -> str:
    return html.unescape(_TAG_RE.sub("", str(value or ""))).strip()


def parse_duration(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        try:
            return int(value)
        except (OverflowError, ValueError):
            return 0
    text = str(value).strip()
    if not text:
        return 0
    if ":" not in text:
        try:
            return int(float(text))
        except (ValueError, OverflowError):
            return 0
    seconds = 0
    for part in text.split(":"):
        try:
            seconds = seconds * 60 + int(float(part or 0))
        except (ValueError, OverflowError):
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


def evaluate(video: dict, filters: dict, begin: int, end: int) -> tuple[bool, str]:
    """入榜资格：先校验时间，再校验时长/播放/标题/点赞率。"""

    pubdate = int(video.get("pubdate") or 0)
    if pubdate <= 0:
        return False, "pubdate_missing"
    if pubdate < begin or pubdate > end:
        return False, "pubdate_outside_window"

    duration = int(video.get("duration_s") or 0)
    if duration and duration < int(filters.get("duration_min") or 0):
        return False, "duration_min"
    if duration and duration > int(filters.get("duration_max") or 0):
        return False, "duration_max"

    play = int(video.get("play") or 0)
    if play < int(filters.get("min_play") or 0):
        return False, "min_play"

    title = video.get("title") or ""
    for pattern in filters.get("exclude_title_regex") or []:
        if re.search(pattern, title):
            return False, "title_excluded"

    like = video.get("like")
    if like is None:
        return False, "like_missing"
    min_like_rate = float(filters.get("min_like_rate") or 0)
    if min_like_rate > 0 and play > 0 and int(like) / play < min_like_rate:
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
    data = payload.get("data")
    if not isinstance(data, dict) or not data:
        return {"valid": False, "items": [], "num_results": 0, "num_pages": 0}
    return {
        "valid": True,
        "items": data.get("result") or [],
        "num_results": int(data.get("numResults") or 0),
        "num_pages": int(data.get("numPages") or data.get("pages") or 0),
    }


def discover(client, options: DiscoverOptions, log=None) -> dict:
    now = int(time.time())
    begin = int(options.window_begin) if options.window_begin is not None else now - options.days * 86400
    end = int(options.window_end) if options.window_end is not None else now

    candidates: dict[str, dict] = {}
    rejected: Counter = Counter()
    pages_fetched = 0
    num_results = 0
    num_pages: Optional[int] = None
    platform_truncated = False
    stop_cause: Optional[str] = None
    reached_end = False
    ordering_pages: list[int] = []
    prev_min_play: Optional[int] = None

    for page in range(1, max(1, options.pages) + 1):
        try:
            page_data = search_page(client, options.keyword, order=options.order, page=page,
                                    page_size=options.page_size, begin=begin, end=end)
        except StopSignal as exc:
            stop_cause = "blocked" if exc.reason == "blocked" else "budget_exhausted"
            break
        except BudgetExceeded:
            stop_cause = "budget_exhausted"
            break
        except ApiError as exc:
            if log:
                log.warn("discover.page_failed", f"第 {page} 页请求失败：{exc}")
            stop_cause = "page_failed"
            break

        if not page_data["valid"]:
            if log:
                log.warn("discover.page_incomplete", f"第 {page} 页响应缺少 data")
            stop_cause = "page_incomplete"
            break

        pages_fetched += 1
        num_results = page_data["num_results"] or num_results
        num_pages = page_data["num_pages"] or num_pages
        if num_results >= PLATFORM_RESULT_CAP:
            platform_truncated = True

        items = page_data["items"]
        if not items:
            if num_pages and page < num_pages:
                if log:
                    log.warn("discover.page_incomplete", f"第 {page} 页为空，但平台声明还有后续页")
                stop_cause = "page_incomplete"
            else:
                reached_end = True
            break

        plays: list[int] = []
        for position, hit in enumerate(items, start=1):
            if hit.get("type") != "video" or not hit.get("bvid"):
                rejected["not_video"] += 1
                continue
            video = normalize_hit(hit, keyword=options.keyword, page=page, position=position, now=now)
            plays.append(video["play"])
            ok, reason = evaluate(video, options.filters, begin, end)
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

        if num_pages and page >= num_pages:
            reached_end = True
            break
        if not num_pages and len(items) < options.page_size:
            reached_end = True
            break
        if not options.exhaustive and len(candidates) >= options.limit:
            stop_cause = "limit_reached"
            break

    if stop_cause in ("blocked", "budget_exhausted", "page_failed", "page_incomplete"):
        stop_reason = stop_cause
    elif stop_cause == "limit_reached":
        stop_reason = "limit_reached"
    elif reached_end:
        stop_reason = "platform_truncated" if platform_truncated else "natural_end"
    else:
        stop_reason = "request_cap"

    coverage = "complete" if stop_reason == "natural_end" and not platform_truncated else "partial"
    early_stop = stop_cause == "limit_reached"

    ranked = sorted(candidates.values(), key=lambda v: (-int(v.get("play") or 0),
                                                       -int(v.get("pubdate") or 0),
                                                       str(v.get("bvid"))))
    for index, video in enumerate(ranked, start=1):
        video["rank"] = index
    selected = ranked[: options.limit]

    if log:
        log.info("discover.done",
                 f"候选 {len(candidates)} 条，入选 {len(selected)} 条，coverage={coverage}/{stop_reason}",
                 pages=pages_fetched, num_results=num_results, platform_truncated=platform_truncated)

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
            "platform_truncated": platform_truncated,
            "pages_fetched": pages_fetched,
            "pages_requested": options.pages,
            "num_results": num_results,
            "num_pages": num_pages,
            "candidate_count": len(candidates),
            "rejected": dict(rejected),
            "ordering_anomaly": bool(ordering_pages),
            "ordering_pages": ordering_pages,
            "early_stop": early_stop,
        },
        "videos": selected,
    }


class RankingResponseError(Exception):
    """排行榜响应结构不符合契约。"""


@dataclass
class RankingOptions:
    rid: int = 0
    limit: int = 10
    filters: dict = field(default_factory=lambda: {
        "duration_min": 30,
        "exclude_title_regex": list(DEFAULT_FILTERS["exclude_title_regex"]),
    })


def _safe_int(value: Any, default: int = 0) -> tuple[int, bool]:
    if value in (None, ""):
        return default, True
    try:
        return int(float(str(value).replace(",", ""))), True
    except (TypeError, ValueError, OverflowError):
        return default, False


def normalize_ranking_item(item: dict, position: int) -> dict:
    stat = item.get("stat") if isinstance(item.get("stat"), dict) else {}
    owner = item.get("owner") if isinstance(item.get("owner"), dict) else {}
    pic = str(item.get("pic") or "")
    cover = "https:" + pic if pic.startswith("//") else pic
    pubdate, _ = _safe_int(item.get("pubdate"))
    play, _ = _safe_int(stat.get("view"))
    like, _ = _safe_int(stat.get("like"))
    coin, _ = _safe_int(stat.get("coin"))
    favorite, _ = _safe_int(stat.get("favorite"))
    share, _ = _safe_int(stat.get("share"))
    reply, _ = _safe_int(stat.get("reply"))
    danmaku, _ = _safe_int(stat.get("danmaku"))
    return {
        "bvid": str(item.get("bvid") or ""),
        "aid": _safe_int(item.get("aid"))[0],
        "cid": _safe_int(item.get("cid"))[0],
        "title": clean_text(item.get("title")),
        "author": clean_text(owner.get("name")),
        "mid": _safe_int(owner.get("mid"))[0],
        "pubdate": pubdate,
        "pubdate_iso": iso_time(pubdate),
        "duration_s": parse_duration(item.get("duration")),
        "play": play,
        "like": like,
        "coin": coin,
        "favorite": favorite,
        "share": share,
        "reply": reply,
        "danmaku": danmaku,
        "tags": [],
        "partition": clean_text(item.get("tname")),
        "cover_url": cover,
        "description": clean_text(item.get("desc")),
        "rank": position,
        "matched_keywords": [],
        "search": [{"source": "ranking", "position": position}],
    }


def evaluate_ranking(video: dict, filters: dict) -> tuple[bool, str]:
    """榜单入样：只做时长与标题排除，不做发布时间/点赞率过滤。"""

    duration = int(video.get("duration_s") or 0)
    if duration and duration < int(filters.get("duration_min") or 0):
        return False, "duration_min"
    title = video.get("title") or ""
    for pattern in filters.get("exclude_title_regex") or []:
        if re.search(pattern, title):
            return False, "title_excluded"
    return True, "ok"


def ranking_page(client, rid: int) -> dict:
    params = {"rid": rid, "type": "all"}
    referer = "https://www.bilibili.com/v/popular/rank/all" if rid == 0 else \
        "https://www.bilibili.com/v/popular/rank/all"
    payload = client.get_json(RANKING_ENDPOINT, params, referer=referer, cache_ttl=0)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get("list"), list):
        raise RankingResponseError("排行榜响应缺少 data.list 或类型不正确")
    return data


def discover_ranking(client, options: RankingOptions, log=None) -> dict:
    data = ranking_page(client, options.rid)
    items = data.get("list") or []
    returned = len(items)
    rejected: Counter = Counter()
    duplicates = 0
    candidates: list[dict] = []
    seen: set[str] = set()

    for position, item in enumerate(items, start=1):
        if not isinstance(item, dict) or not item.get("bvid"):
            rejected["not_video"] += 1
            continue
        title = clean_text(item.get("title"))
        if not title:
            rejected["title_missing"] += 1
            continue
        duration = parse_duration(item.get("duration"))
        if duration <= 0:
            rejected["duration_missing"] += 1
            continue
        pubdate = _safe_int(item.get("pubdate"))[0]
        if pubdate < 0 or pubdate > 10 ** 11:
            rejected["invalid_pubdate"] += 1
            continue
        stat = item.get("stat")
        if not isinstance(stat, dict) or "view" not in stat:
            rejected["stat_missing"] += 1
            continue
        view = stat.get("view")
        if view in (None, "") or not _safe_int(view)[1]:
            rejected["invalid_stat"] += 1
            continue
        bad_stats = [key for key in ("view", "like", "coin", "favorite", "share", "reply", "danmaku")
                     if key in stat and not _safe_int(stat[key])[1]]
        if bad_stats:
            rejected["invalid_stat"] += 1
            continue
        video = normalize_ranking_item(item, position)
        ok, reason = evaluate_ranking(video, options.filters)
        if not ok:
            rejected[reason] += 1
            continue
        if video["bvid"] in seen:
            duplicates += 1
            continue
        seen.add(video["bvid"])
        candidates.append(video)

    candidate_count = len(candidates)
    selected = candidates[: max(0, options.limit)]
    selected_count = len(selected)
    if returned == 0:
        value, stop_reason = "empty", "empty"
    elif selected_count < candidate_count:
        value, stop_reason = "complete", "limit_reached"
    else:
        value, stop_reason = "complete", "snapshot_fetched"

    snapshot_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    ranking_hash = hashlib.sha256(
        json.dumps([[item["bvid"], item["rank"]] for item in candidates],
                   ensure_ascii=False).encode("utf-8")).hexdigest()
    payload = {
        "created_at": snapshot_at,
        "query": {
            "source": "ranking",
            "keyword": "",
            "rid": options.rid,
            "partition_name": None,
            "snapshot_id": "",
            "snapshot_at": snapshot_at,
            "limit": options.limit,
            "filter_rules": RANKING_FILTER_RULES,
        },
        "ranking": {
            "sort": "platform_rank",
            "snapshot": True,
            "note": str(data.get("note") or ""),
            "ranking_hash": ranking_hash,
        },
        "coverage": {
            "mode": "ranking",
            "value": value,
            "returned": returned,
            "candidate_count": candidate_count,
            "rejected": dict(rejected),
            "duplicates": duplicates,
            "selected_count": selected_count,
            "snapshot_at": snapshot_at,
            "stop_reason": stop_reason,
            "filter_rules": RANKING_FILTER_RULES,
        },
        "videos": selected,
        "snapshot_items": [
            {"bvid": item["bvid"], "rank": item["rank"], "tname": item["partition"],
             "duration_s": item["duration_s"], "pubdate": item["pubdate"],
             "stat": {"view": item["play"], "like": item["like"],
                      "coin": item["coin"], "favorite": item["favorite"],
                      "share": item["share"], "reply": item["reply"],
                      "danmaku": item["danmaku"]}}
            for item in candidates
        ],
    }
    snapshot_id = hashlib.sha256(json.dumps(
        {"rid": options.rid, "at": snapshot_at, "returned": returned,
         "items": [[item["bvid"], item["rank"], item["play"], item["like"],
                    item["coin"], item["favorite"], item["share"], item["reply"],
                    item["danmaku"], item["duration_s"], item["pubdate"]]
                   for item in candidates]},
        ensure_ascii=False).encode("utf-8")).hexdigest()
    payload["query"]["snapshot_id"] = snapshot_id
    if log:
        log.info("discover.ranking",
                 f"返回 {returned} 条，候选 {candidate_count} 条，入选 {selected_count} 条",
                 returned=returned, candidate_count=candidate_count,
                 selected_count=selected_count, rid=options.rid)
    return payload


def probe_window(client, keyword: str, *, begin: int, end: int, order: str = "click",
                 page_size: int = 20, log=None) -> dict:
    """取单个时间窗的第一页，检查返回条目的 pubdate 是否落在窗内。"""

    try:
        page_data = search_page(client, keyword, order=order, page=1, page_size=page_size,
                                begin=begin, end=end)
    except StopSignal:
        raise
    except ApiError as exc:
        if log:
            log.warn("probe.failed", f"{iso_time(begin)} → {iso_time(end)} 请求失败：{exc}")
        return {"begin": begin, "end": end, "begin_iso": iso_time(begin), "end_iso": iso_time(end),
                "error": str(exc), "count": 0, "in_window": 0, "in_window_ratio": 0.0,
                "num_results": 0, "bvids": [], "top": [], "out_of_window": []}

    if not page_data["valid"]:
        return {"begin": begin, "end": end, "begin_iso": iso_time(begin), "end_iso": iso_time(end),
                "error": "响应缺少 data", "count": 0, "in_window": 0, "in_window_ratio": 0.0,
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
