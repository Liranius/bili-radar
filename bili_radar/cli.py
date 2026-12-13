"""命令行入口：Phase 0 编排（含拦截/日预算中止）。"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from .analyze import collect, emit_jobs
from .asr import AsrOptions, AsrUnavailable, MAX_PAGES
from .discover import (DEFAULT_FILTERS, DiscoverOptions, RankingOptions, RankingResponseError,
                       discover, discover_ranking, evaluate_window_probe, probe_window)
from .fetch import FetchOptions, fetch_run
from .http import ApiError, BiliClient, BudgetExceeded
from .limits import StopSignal
from .log import EventLog
from .report import render_phase0
from .report_analysis import write_outputs
from .run import Run
from .transcribe import TranscribeOptions, prepare_run, transcribe_run

STOPPED_EXIT = 3


def _seconds_since(iso: str) -> float:
    try:
        then = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%S%z")
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, (datetime.now().astimezone() - then).total_seconds())


def _add_client_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--min-interval", type=float, default=2.0, help="请求间隔秒（默认 2.0）")
    parser.add_argument("--max-requests", type=int, default=300, help="单次运行请求上限（默认 300）")
    parser.add_argument("--daily-limit", type=int, default=300, help="当日请求预算（默认 300，跨运行共享）")
    parser.add_argument("--state-dir", default="state", help="Cookie/缓存/限额目录（默认 state）")
    parser.add_argument("--no-cache", action="store_true", help="禁用磁盘缓存")
    parser.add_argument("--verbose", action="store_true", help="输出调试日志")
    parser.add_argument("--quiet", action="store_true", help="不输出进度")


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--keyword", default="AI工具", help="关键词（默认：AI工具）")
    parser.add_argument("--days", type=int, default=30, help="时间窗天数（默认 30）")
    parser.add_argument("--limit", type=int, default=10, help="取前 N 条（默认 10）")
    parser.add_argument("--pages", type=int, default=3, help="最多翻页数（默认 3）")
    parser.add_argument("--page-size", type=int, default=20, help="每页条数（默认 20）")
    parser.add_argument("--exhaustive", action="store_true", help="翻到自然末页（仍受请求预算约束）")
    parser.add_argument("--runs-dir", default="data/runs", help="运行目录根（默认 data/runs）")
    _add_client_args(parser)


def _add_discover_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--keyword", default=None, help="关键词（省略时：AI工具）")
    parser.add_argument("--days", type=int, default=None, help="时间窗天数（关键词模式默认 30）")
    parser.add_argument("--limit", type=int, default=10, help="取前 N 条（默认 10）")
    parser.add_argument("--pages", type=int, default=None, help="最多翻页数（关键词模式默认 3）")
    parser.add_argument("--page-size", type=int, default=None, help="每页条数（关键词模式默认 20）")
    parser.add_argument("--exhaustive", action="store_true", default=None,
                        help="翻到自然末页（关键词模式）")
    parser.add_argument("--hot", action="store_true", help="排行榜快照模式（默认全站 rid=0）")
    parser.add_argument("--partition", type=int, default=None,
                        help="分区 rid（仅 --hot 可用，默认 0）")
    parser.add_argument("--runs-dir", default="data/runs", help="运行目录根（默认 data/runs）")
    _add_client_args(parser)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bili-radar", description="B站热门视频爆点分析工具")
    sub = parser.add_subparsers(dest="command", required=True)

    phase0 = sub.add_parser("phase0", help="匿名发现 + 双时间窗复验 + 请求预算实测")
    _add_common(phase0)

    disc = sub.add_parser("discover", help="只跑发现链路，输出 videos.json")
    _add_discover_args(disc)

    fetch = sub.add_parser("fetch", help="采集详情、评论、弹幕与封面")
    fetch.add_argument("--run-dir", default="latest", help="运行目录或 latest（默认 latest）")
    fetch.add_argument("--runs-dir", default="data/runs", help="运行目录根（默认 data/runs）")
    fetch.add_argument("--comments-pages", type=int, default=2, help="评论翻页数（默认 2）")
    fetch.add_argument("--no-danmaku", action="store_true", help="不采弹幕")
    fetch.add_argument("--no-cover", action="store_true", help="不下载封面")
    fetch.add_argument("--force", action="store_true", help="已有产物也重新采集")
    fetch.add_argument("--limit", type=int, default=0, help="只处理前 N 条（0=全部）")
    _add_client_args(fetch)

    analyze = sub.add_parser("analyze", help="生成任务书或收集模型输出")
    analyze.add_argument("--run-dir", default="latest", help="运行目录或 latest（默认 latest）")
    analyze.add_argument("--runs-dir", default="data/runs", help="运行目录根（默认 data/runs）")
    mode = analyze.add_mutually_exclusive_group()
    mode.add_argument("--emit-jobs", action="store_true", help="生成任务书（默认）")
    mode.add_argument("--collect", action="store_true", help="校验 analysis/out 下的 JSON")
    analyze.add_argument("--limit", type=int, default=0, help="只处理前 N 条（0=全部）")
    analyze.add_argument("--strategy", choices=["default", "coverage", "hybrid"],
                         default="hybrid",
                         help="文稿取段（默认 hybrid）：default=关键词/开场/均匀，"
                              "coverage=开头/中段/结尾，hybrid=开头/中段/结尾 + 相邻一句上下文")
    analyze.add_argument("--verbose", action="store_true", help="输出调试日志")
    analyze.add_argument("--quiet", action="store_true", help="不输出进度")

    transcribe = sub.add_parser("transcribe", help="本地 ASR：继承冻结榜单，补音频与分 P 文稿")
    transcribe.add_argument("--source-run", default="", help="源运行目录（冻结榜单）")
    transcribe.add_argument("--run-dir", default="", help="已有运行目录：续跑（不新建、不继承）")
    transcribe.add_argument("--runs-dir", default="data/runs", help="运行目录根（默认 data/runs）")
    transcribe.add_argument("--limit", type=int, default=0, help="只处理前 N 条（0=全部）")
    transcribe.add_argument("--max-pages", type=int, default=1,
                            help=f"每条最多处理几个分 P（默认 1，上限 {MAX_PAGES}）")
    transcribe.add_argument("--max-minutes", type=int, default=60, help="单条时长上限（分钟，默认 60）")
    transcribe.add_argument("--model", default="medium", help="faster-whisper 模型（默认 medium）")
    transcribe.add_argument("--device", default="auto", help="auto/cuda/cpu（默认 auto）")
    transcribe.add_argument("--min-chars", type=int, default=200, help="A8 达标字数（默认 200）")
    transcribe.add_argument("--min-coverage", type=float, default=0.5, help="A8 达标覆盖率（默认 0.5）")
    transcribe.add_argument("--asr-python", default="", help="ASR 解释器（默认 data/asr-venv）")
    transcribe.add_argument("--force", action="store_true", help="已有文稿也重新转写")
    transcribe.add_argument("--drop-audio", action="store_true", help="转写后删除音频文件")
    _add_client_args(transcribe)

    reviews = sub.add_parser("reviews", help="人工复核 overlay 操作")
    reviews_sub = reviews.add_subparsers(dest="review_command")
    review_import = reviews_sub.add_parser("import", help="导入 M4 归档到 data/gui overlay")
    review_import.add_argument("--run-dir", default="latest", help="运行目录或 latest")
    review_import.add_argument("--runs-dir", default="data/runs", help="运行目录根")
    review_import.add_argument("--gui-dir", default="data/gui", help="复核 overlay 根")
    review_import.add_argument("--quiet", action="store_true", help="不输出进度")

    metrics = sub.add_parser("metrics", help="输出 A8/A8-L 指标（JSON）")
    metrics.add_argument("--run-dir", default="latest", help="运行目录或 latest（默认 latest）")
    metrics.add_argument("--runs-dir", default="data/runs", help="运行目录根（默认 data/runs）")
    metrics.add_argument("--gui-dir", default="data/gui", help="复核 overlay 根（默认 data/gui）")
    metrics.add_argument("--quiet", action="store_true", help="不输出进度")

    report = sub.add_parser("report", help="聚合已通过校验的分析，输出 Markdown/CSV/JSONL")
    report.add_argument("--run-dir", default="latest", help="运行目录或 latest（默认 latest）")
    report.add_argument("--runs-dir", default="data/runs", help="运行目录根（默认 data/runs）")
    report.add_argument("--format", default="md,csv,jsonl", help="输出格式，逗号分隔（默认 md,csv,jsonl）")
    report.add_argument("--quiet", action="store_true", help="不输出进度")

    web = sub.add_parser("web", help="启动本地 Web GUI（W1–W3）")
    web.add_argument("--host", default="127.0.0.1", help="监听地址（仅本机）")
    web.add_argument("--port", type=int, default=8765, help="端口（默认 8765）")
    web.add_argument("--runs-dir", default="data/runs", help="运行目录根")
    web.add_argument("--state-dir", default="state", help="限额/索引目录")
    web.add_argument("--gui-dir", default="data/gui", help="复核 overlay 目录（默认 data/gui）")
    web.add_argument("--static-dir", default=None, help="前端 dist 目录")
    web.add_argument("--token", default=None, help="测试用固定令牌")
    web.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    web.add_argument("--quiet", action="store_true", help="不输出启动提示")
    web.add_argument("--task-stub", action="store_true", help=argparse.SUPPRESS)

    return parser


def _options(args: argparse.Namespace) -> DiscoverOptions:
    return DiscoverOptions(
        keyword=args.keyword,
        days=args.days,
        limit=args.limit,
        order="click",
        pages=args.pages,
        page_size=args.page_size,
        exhaustive=args.exhaustive,
        filters=dict(DEFAULT_FILTERS),
    )


def _make_client(args: argparse.Namespace, log: EventLog) -> BiliClient:
    return BiliClient(
        args.state_dir,
        min_interval=args.min_interval,
        cache_enabled=not args.no_cache,
        max_requests=args.max_requests,
        daily_limit=args.daily_limit,
        log=log,
    )


def _budget(client: BiliClient, started: float, args: argparse.Namespace) -> dict:
    return {
        "requests": client.stats["requests"],
        "retries": client.stats["retries"],
        "cache_hits": client.stats["cache_hits"],
        "blocked": client.stats["blocked"],
        "errors": client.stats["errors"],
        "bytes": client.stats["bytes"],
        "wall_clock_s": round(time.time() - started, 1),
        "max_requests": args.max_requests,
        "daily_limit": args.daily_limit,
        "min_interval_s": args.min_interval,
        "daily": client.limits.snapshot(),
    }


def _print_summary(run: Run, discovery: dict, budget: dict | None = None) -> None:
    coverage = discovery["coverage"]
    print("")
    print(f"运行目录：{run.path}")
    print(f"coverage：{coverage['value']} / stop_reason：{coverage['stop_reason']}"
          f"（平台截断：{'是' if coverage.get('platform_truncated') else '否'}）")
    print(f"候选 {coverage['candidate_count']} 条，入选 {len(discovery['videos'])} 条")
    if budget:
        daily = budget.get("daily") or {}
        print(f"请求 {budget['requests']} 次，拦截 {budget['blocked']} 次，耗时 {budget['wall_clock_s']} 秒；"
              f"当日已用 {daily.get('used')}/{daily.get('daily_limit')}")
    print(f"产物：{run.path}")


def _write_stopped(run: Run, discovery: dict | None, budget: dict, reason: str, message: str) -> None:
    result = {
        "discover": discovery,
        "window_probe": None,
        "budget": budget,
        "stopped": {
            "reason": reason,
            "message": message,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        },
    }
    run.write_json("phase0.json", result)
    run.write_json("discovery/stopped.json", {
        "reason": reason,
        "message": message,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "budget": budget,
    })
    run.record_stage("phase0", stopped=reason, requests=budget.get("requests"),
                     wall_clock_s=budget.get("wall_clock_s"))
    print(f"× 运行已停止：{reason}（{message}）", file=sys.stderr)
    print(f"部分产物已保存：{run.path}", file=sys.stderr)


def _run_phase0(args: argparse.Namespace) -> int:
    started = time.time()
    options = _options(args)
    params = {"keyword": options.keyword, "days": options.days, "limit": options.limit,
              "pages": options.pages, "page_size": options.page_size, "exhaustive": options.exhaustive}
    run = Run.create(args.runs_dir, options.keyword, params)
    log = EventLog(run.path / "events.jsonl", verbose=args.verbose, quiet=args.quiet)
    client = _make_client(args, log)

    try:
        try:
            discovery = discover(client, options, log=log)
        except StopSignal as exc:
            _write_stopped(run, None, _budget(client, started, args), exc.reason, str(exc))
            return STOPPED_EXIT

        discovery["run_id"] = run.path.name
        run.write_json("videos.json", discovery)
        run.record_stage("discover", coverage=discovery["coverage"]["value"],
                         stop_reason=discovery["coverage"]["stop_reason"],
                         candidates=discovery["coverage"]["candidate_count"],
                         returned=discovery["coverage"].get("returned"),
                         selected=discovery["coverage"].get("selected_count"),
                         requests=client.stats["requests"])

        reason = discovery["coverage"]["stop_reason"]
        if reason in ("blocked", "budget_exhausted"):
            _write_stopped(run, discovery, _budget(client, started, args), reason,
                           "发现阶段被拦截或预算耗尽，跳过时间窗探测")
            return STOPPED_EXIT

        now = int(time.time())
        half = max(1, options.days // 2)
        first_begin = now - options.days * 86400
        first_end = now - half * 86400 - 1
        second_begin = first_end + 1
        second_end = now

        try:
            windows = [
                probe_window(client, options.keyword, begin=first_begin, end=first_end,
                             order=options.order, page_size=options.page_size, log=log),
                probe_window(client, options.keyword, begin=second_begin, end=second_end,
                             order=options.order, page_size=options.page_size, log=log),
            ]
        except StopSignal as exc:
            _write_stopped(run, discovery, _budget(client, started, args), exc.reason, str(exc))
            return STOPPED_EXIT

        verdict = evaluate_window_probe(windows[0], windows[1])
        budget = _budget(client, started, args)
        result = {"discover": discovery, "window_probe": {"windows": windows, "verdict": verdict},
                  "budget": budget}
        run.write_json("phase0.json", result)
        run.write_text("phase0-report.md", render_phase0(result))
        run.record_stage("phase0", verdict=verdict["verdict"], requests=budget["requests"],
                         wall_clock_s=budget["wall_clock_s"])

        _print_summary(run, discovery, budget)
        return 0
    except BudgetExceeded as exc:
        log.error("phase0.budget", str(exc))
        print(f"× {exc}", file=sys.stderr)
        return 2
    finally:
        run.record_execution("phase0", time.time() - started)
        client.close()


def _write_ranking_stopped(run: Run, reason: str, message: str, budget: dict) -> None:
    run.write_json("discovery/stopped.json", {
        "reason": reason,
        "message": message,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "budget": budget,
    })
    run.record_stage("discover", stopped=reason, requests=budget.get("requests"))
    print(f"× 运行已停止：{reason}（{message}）", file=sys.stderr)
    print(f"运行目录：{run.path}", file=sys.stderr)


def _run_discover(args: argparse.Namespace) -> int:
    if args.hot:
        explicit = [name for name, value in (
            ("--keyword", args.keyword), ("--days", args.days), ("--pages", args.pages),
            ("--page-size", args.page_size), ("--exhaustive", args.exhaustive)) if value is not None]
        if explicit:
            print(f"× --hot 不能与 {', '.join(explicit)} 同时使用", file=sys.stderr)
            return 2
        if not 1 <= args.limit <= 10:
            print("× --hot 的 --limit 必须在 1–10 之间", file=sys.stderr)
            return 2
        rid = 0 if args.partition is None else args.partition
        if rid < 0:
            print("× --partition 不能为负数", file=sys.stderr)
            return 2
        label = "排行榜" if rid == 0 else f"排行榜-分区{rid}"
        options = RankingOptions(rid=rid, limit=args.limit)
        params = {"source": "ranking", "rid": rid, "limit": args.limit}
        run = Run.create(args.runs_dir, label, params)
        log = EventLog(run.path / "events.jsonl", verbose=args.verbose, quiet=args.quiet)
        client = _make_client(args, log)
        started = time.time()
        success = False
        try:
            try:
                discovery = discover_ranking(client, options, log=log)
            except StopSignal as exc:
                _write_ranking_stopped(run, exc.reason, str(exc), _budget(client, started, args))
                return STOPPED_EXIT
            except BudgetExceeded as exc:
                _write_ranking_stopped(run, "budget_exceeded", str(exc),
                                       _budget(client, started, args))
                return 2
            except (RankingResponseError, ApiError) as exc:
                _write_ranking_stopped(run, "ranking_failed", str(exc),
                                       _budget(client, started, args))
                return 2
            snapshot_items = discovery.pop("snapshot_items", [])
            snapshot_id = discovery["query"]["snapshot_id"]
            run.write_json(f"discovery/ranking-{rid}-{snapshot_id[:12]}.json", {
                "source": "ranking",
                "endpoint": "/x/web-interface/ranking/v2",
                "rid": rid,
                "snapshot_id": snapshot_id,
                "snapshot_at": discovery["query"]["snapshot_at"],
                "returned": discovery["coverage"]["returned"],
                "candidate_count": discovery["coverage"]["candidate_count"],
                "filter_rules": discovery["query"]["filter_rules"],
                "note": discovery["ranking"].get("note") or "",
                "ranking_hash": discovery["ranking"].get("ranking_hash") or "",
                "items": snapshot_items,
            })
            discovery["run_id"] = run.path.name
            run.write_json("videos.json", discovery)
            success = True
            coverage = discovery["coverage"]
            run.record_stage("discover", coverage=coverage["value"],
                             stop_reason=coverage["stop_reason"],
                             candidates=coverage["candidate_count"],
                             returned=coverage["returned"],
                             selected=coverage["selected_count"],
                             snapshot_id=snapshot_id,
                             filter_rules=discovery["query"]["filter_rules"],
                             business_requests=1,
                             requests=client.stats["requests"])
            print("")
            print(f"运行目录：{run.path}")
            print(f"榜单 rid={rid}：返回 {coverage['returned']} 条，候选 "
                  f"{coverage['candidate_count']} 条，入选 {coverage['selected_count']} 条")
            budget = _budget(client, started, args)
            print(f"榜单业务请求 1 次；实际总请求 {budget['requests']} 次"
                  f"（含初始化/重试），拦截 {budget['blocked']} 次，"
                  f"耗时 {budget['wall_clock_s']} 秒")
            return 0
        finally:
            run.record_execution("discover", time.time() - started, success=success)
            client.close()

    if args.partition is not None:
        print("× --partition 只能与 --hot 一起使用", file=sys.stderr)
        return 2
    keyword = args.keyword or "AI工具"
    days = 30 if args.days is None else args.days
    pages = 3 if args.pages is None else args.pages
    page_size = 20 if args.page_size is None else args.page_size
    options = DiscoverOptions(keyword=keyword, days=days, limit=args.limit, pages=pages,
                              page_size=page_size, exhaustive=bool(args.exhaustive))
    params = {"keyword": options.keyword, "days": options.days, "limit": options.limit,
              "pages": options.pages, "page_size": options.page_size,
              "exhaustive": options.exhaustive}
    run = Run.create(args.runs_dir, options.keyword, params)
    log = EventLog(run.path / "events.jsonl", verbose=args.verbose, quiet=args.quiet)
    client = _make_client(args, log)
    started = time.time()
    success = False
    try:
        try:
            discovery = discover(client, options, log=log)
        except StopSignal as exc:
            _write_stopped(run, None, _budget(client, started, args), exc.reason, str(exc))
            return STOPPED_EXIT
        except BudgetExceeded as exc:
            _write_stopped(run, None, _budget(client, started, args),
                           "budget_exceeded", str(exc))
            return 2
        discovery["run_id"] = run.path.name
        run.write_json("videos.json", discovery)
        success = True
        run.record_stage("discover", coverage=discovery["coverage"]["value"],
                         stop_reason=discovery["coverage"]["stop_reason"],
                         candidates=discovery["coverage"]["candidate_count"],
                         returned=discovery["coverage"].get("returned"),
                         selected=discovery["coverage"].get("selected_count"),
                         requests=client.stats["requests"])
        _print_summary(run, discovery, _budget(client, started, args))
        if discovery["coverage"]["stop_reason"] in ("blocked", "budget_exhausted"):
            return STOPPED_EXIT
        return 0
    finally:
        run.record_execution("discover", time.time() - started, success=success)
        client.close()


def _ensure_valid_run(run: Run, *, require_videos: bool = True) -> bool:
    if ((run.path / "discovery" / "recovery-pending.json").exists()
            or (run.path / "discovery" / "recovery-finalizing.json").exists()):
        print("× 该运行正在确认恢复结果，请稍后重试", file=sys.stderr)
        return False
    if (run.path / "discovery" / "stopped.json").exists():
        print("× 该运行已停止，不能进入下游；请重新执行 discover", file=sys.stderr)
        return False
    if require_videos and not (run.path / "videos.json").exists():
        print("× 缺少 videos.json，该运行没有有效榜单", file=sys.stderr)
        return False
    return True


def _run_fetch(args: argparse.Namespace) -> int:
    run = Run.resolve(args.run_dir, args.runs_dir)
    if not _ensure_valid_run(run):
        return 2
    log = EventLog(run.path / "events.jsonl", verbose=args.verbose, quiet=args.quiet)
    client = _make_client(args, log)
    started = time.time()
    success = False
    options = FetchOptions(
        comments_pages=args.comments_pages,
        with_danmaku=not args.no_danmaku,
        with_cover=not args.no_cover,
        force=args.force,
        limit=args.limit,
    )
    try:
        summary = fetch_run(client, run, options, log)
        material = int(summary.get("material_count", summary["count"]))
        success = material > 0
        print("")
        print(f"运行目录：{run.path}")
        print(f"处理 {summary['count']} 条：{summary['status']}")
        print(f"评论 {summary['comments_total']} 条，弹幕 {summary['danmaku_total']} 条，"
              f"耗时 {summary['elapsed_s']} 秒")
        print(f"请求 {client.stats['requests']} 次，拦截 {client.stats['blocked']} 次；"
              f"当日已用 {client.limits.snapshot()['used']}/{client.limits.snapshot()['daily_limit']}")
        return 0
    except StopSignal as exc:
        run.record_stage("fetch", stopped=exc.reason)
        print(f"× 运行已停止：{exc.reason}（{exc}）", file=sys.stderr)
        print(f"部分产物已保存：{run.path}", file=sys.stderr)
        return STOPPED_EXIT
    except BudgetExceeded as exc:
        log.error("fetch.budget", str(exc))
        print(f"× {exc}", file=sys.stderr)
        return 2
    finally:
        processed = int(summary.get("count") or 0) if 'summary' in locals() else 0
        material = int(summary.get("material_count", processed)) if 'summary' in locals() else 0
        run.record_execution("fetch", time.time() - started, success=material > 0,
                             count=material, processed=processed)
        client.close()


def _run_analyze(args: argparse.Namespace) -> int:
    run = Run.resolve(args.run_dir, args.runs_dir)
    if not _ensure_valid_run(run, require_videos=False):
        return 2
    log = EventLog(run.path / "events.jsonl", verbose=args.verbose, quiet=args.quiet)
    started = time.time()
    stage = "analyze_collect" if args.collect else "analyze_jobs"
    success = False
    accepted = 0
    batch = ""
    try:
        if args.collect:
            last = run.last_execution("analyze_jobs")
            if last and last.get("ended_at"):
                batch = str(last.get("batch") or last["ended_at"])
                gap = _seconds_since(str(last["ended_at"]))
                if gap > 0:
                    run.record_agent_wait(gap, started_at=str(last["ended_at"]),
                                          ended_at=datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"),
                                          batch=batch)
            summary = collect(run, log=log)
            accepted = int(summary.get("accepted") or 0)
            success = accepted > 0
            print("")
            print(f"运行目录：{run.path}")
            print(f"通过 {summary['accepted']} 条，整份拒绝 {summary['rejected']} 条，"
                  f"素材不足 {summary.get('insufficient', 0)} 条，单条引文失败 {summary.get('failed_claims', 0)} 条")
            if summary["accepted_bvids"]:
                print(f"通过：{', '.join(summary['accepted_bvids'])}")
            for item in summary["rejected_items"]:
                print(f"× {item['bvid']}")
                for issue in item["issues"][:5]:
                    print(f"    {issue['path']}: {issue['message']}")
            return 0
        summary = emit_jobs(run, limit=args.limit, log=log, strategy=args.strategy)
        accepted = int(summary.get("count") or 0)
        success = accepted > 0
        print("")
        print(f"运行目录：{run.path}")
        print(f"任务书 {summary['count']} 份：{run.path / 'analysis/jobs'}")
        if summary.get("skipped_q13"):
            print(f"× Q13 拦截 {len(summary['skipped_q13'])} 条（未写出任务书）：")
            for item in summary["skipped_q13"]:
                print(f"    {item['bvid']}：{item['reason']}")
        print(f"下一步：让 Agent 读取 .final.md，把结果写到 {run.path / 'analysis/out/<bvid>.json'}，"
              f"然后执行 bili-radar analyze --collect")
        return 0
    except RuntimeError as exc:
        print(f"× {exc}", file=sys.stderr)
        return 2
    finally:
        run.record_execution(stage, time.time() - started,
                             success=success, accepted=accepted, count=accepted, batch=batch)


def _run_transcribe(args: argparse.Namespace) -> int:
    if not args.run_dir and not args.source_run:
        print("× 需要 --source-run（新建继承运行）或 --run-dir（续跑）", file=sys.stderr)
        return 2
    try:
        source = None if args.run_dir else Run.resolve(args.source_run, args.runs_dir)
    except FileNotFoundError as exc:
        print(f"× {exc}", file=sys.stderr)
        return 2
    if source is not None and not _ensure_valid_run(source):
        return 2
    options = TranscribeOptions(
        limit=args.limit,
        force=args.force,
        keep_audio=not args.drop_audio,
        asr=AsrOptions(
            model=args.model,
            device=args.device,
            max_minutes=args.max_minutes,
            pages=max(1, min(MAX_PAGES, args.max_pages)),
            min_chars=args.min_chars,
            min_coverage=args.min_coverage,
            asr_python=args.asr_python,
        ),
    )
    try:
        run = Run.resolve(args.run_dir, args.runs_dir) if args.run_dir else prepare_run(
            source, args.runs_dir, options)
    except (RuntimeError, FileNotFoundError) as exc:
        print(f"× {exc}", file=sys.stderr)
        return 2
    if not _ensure_valid_run(run):
        return 2
    log = EventLog(run.path / "events.jsonl", verbose=args.verbose, quiet=args.quiet)
    client = _make_client(args, log)
    started = time.time()
    success = False
    summary: dict = {}
    try:
        summary = transcribe_run(client, run, options, log)
        success = int(summary.get("usable") or 0) > 0
        print("")
        print(f"运行目录：{run.path}")
        if source is not None:
            print(f"继承自：{source.path.name}")
        print(f"处理 {summary['count']} 条：{summary['status']}；文稿达标 {summary['usable']} 条，"
              f"合计 {summary['chars_total']} 字，耗时 {summary['elapsed_s']} 秒")
        failures = [item for item in summary["results"] if item["status"] not in ("ok", "cached")]
        for item in failures[:10]:
            print(f"× {item['bvid']}：{item.get('reason') or item.get('error') or '未达标'}"
                  f"（{item.get('chars', 0)} 字）")
        print(f"请求 {client.stats['requests']} 次，拦截 {client.stats['blocked']} 次；"
              f"当日已用 {client.limits.snapshot()['used']}/{client.limits.snapshot()['daily_limit']}")
        return 0
    except AsrUnavailable as exc:
        print(f"× ASR 环境不可用：{exc}", file=sys.stderr)
        return 2
    except StopSignal as exc:
        run.record_stage("transcribe", stopped=exc.reason, elapsed_s=round(time.time() - started, 1))
        print(f"× 运行已停止：{exc.reason}（{exc}）", file=sys.stderr)
        print(f"部分产物已保存：{run.path}", file=sys.stderr)
        return STOPPED_EXIT
    except BudgetExceeded as exc:
        log.error("transcribe.budget", str(exc))
        run.record_stage("transcribe", stopped="budget_exhausted",
                         elapsed_s=round(time.time() - started, 1))
        print(f"× {exc}", file=sys.stderr)
        return 2
    finally:
        run.record_execution("transcribe", time.time() - started, success=success,
                             count=int(summary.get("usable") or 0),
                             processed=int(summary.get("count") or 0))
        client.close()


def _run_web(args: argparse.Namespace) -> int:
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("只允许监听 127.0.0.1/localhost/::1；如需远程访问请另行评估安全边界", file=sys.stderr)
        return 2
    try:
        import uvicorn
        from .web.app import create_app
    except ImportError as exc:  # pragma: no cover - 依赖缺失路径
        print(f"未安装 Web 依赖：{exc}。请执行 pip install -e '.[web]'", file=sys.stderr)
        return 2
    static_dir = Path(args.static_dir) if args.static_dir else Path(__file__).resolve().parents[0] / "web" / "static"
    if not static_dir.exists():
        print(f"前端构建不存在：{static_dir}\n请先执行：cd frontend && npm install && npm run build", file=sys.stderr)
        return 2
    app = create_app(runs_dir=Path(args.runs_dir), state_dir=Path(args.state_dir),
                     static_dir=static_dir, token=args.token, gui_dir=Path(args.gui_dir),
                     task_stub=bool(getattr(args, "task_stub", False)))
    token = app.state.token
    url = f"http://{args.host}:{args.port}/?token={token}"
    if not args.quiet:
        print(f"bili-radar Web GUI: {url}")
        print("W1–W3：浏览历史运行、复核，或新建/执行研究任务")
    if not args.no_browser:
        import threading
        import webbrowser
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def _run_reviews(args: argparse.Namespace) -> int:
    from .metrics.a8l import compute
    from .review_import import import_m4
    from .reviews import ReviewStore
    from .web.read import video_rows

    run = Run.resolve(args.run_dir, args.runs_dir)
    store = ReviewStore(Path(args.gui_dir))
    with store.run_lock(run.path.name):
        imported = import_m4(run, store)
        metrics = compute(run, store, video_rows(run.path.name, run.path))
        store.write_metrics(run.path.name, metrics)
    print(json.dumps({"run_id": run.path.name, "imported": imported, "a8l": metrics},
                     ensure_ascii=False, indent=2))
    return 0


def _run_metrics(args: argparse.Namespace) -> int:
    from .metrics.a8l import compute
    from .reviews import ReviewStore
    from .web.read import video_rows

    run = Run.resolve(args.run_dir, args.runs_dir)
    store = ReviewStore(Path(args.gui_dir))
    result = compute(run, store, video_rows(run.path.name, run.path))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _run_report(args: argparse.Namespace) -> int:
    run = Run.resolve(args.run_dir, args.runs_dir)
    if not _ensure_valid_run(run, require_videos=False):
        return 2
    formats = {item.strip() for item in str(args.format).split(",") if item.strip()}
    unknown = formats - {"md", "csv", "jsonl"}
    if unknown:
        print(f"× 不支持的格式：{', '.join(sorted(unknown))}", file=sys.stderr)
        return 2
    started = time.time()
    result = write_outputs(run, formats=formats)
    run.record_execution("report", time.time() - started, success=True)
    # 第二次渲染把本次 report 执行计入 A6
    result = write_outputs(run, formats=formats)
    stats = result["stats"]
    counts = stats["counts"]
    print("")
    print(f"运行目录：{run.path}")
    a4_text = ("无样本，无法判定" if counts["videos"] == 0
               else f"{counts['a4']}/{counts['videos']}")
    print(f"分析 {counts['accepted']} 份；A4 {a4_text}；"
          f"标题统计 {counts['title_claims_videos']}；待处理 {counts['pending']}；"
          f"素材不足 {counts['insufficient']}")
    for kind, path in result["outputs"].items():
        print(f"  {kind}: {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "web":
        return _run_web(args)
    if args.command == "phase0":
        return _run_phase0(args)
    if args.command == "discover":
        return _run_discover(args)
    if args.command == "fetch":
        return _run_fetch(args)
    if args.command == "analyze":
        return _run_analyze(args)
    if args.command == "transcribe":
        return _run_transcribe(args)
    if args.command == "reviews":
        if getattr(args, "review_command", None) != "import":
            parser.error("reviews 仅支持 import")
        return _run_reviews(args)
    if args.command == "metrics":
        return _run_metrics(args)
    if args.command == "report":
        return _run_report(args)
    parser.error("未知命令")
    return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
