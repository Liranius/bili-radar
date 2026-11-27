"""命令行入口：Phase 0 编排（含拦截/日预算中止）。"""

from __future__ import annotations

import argparse
import sys
import time

from .discover import (DEFAULT_FILTERS, DiscoverOptions, discover, evaluate_window_probe,
                       probe_window)
from .http import BiliClient, BudgetExceeded
from .limits import StopSignal
from .log import EventLog
from .report import render_phase0
from .run import Run

STOPPED_EXIT = 3


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--keyword", default="AI工具", help="关键词（默认：AI工具）")
    parser.add_argument("--days", type=int, default=30, help="时间窗天数（默认 30）")
    parser.add_argument("--limit", type=int, default=10, help="取前 N 条（默认 10）")
    parser.add_argument("--pages", type=int, default=3, help="最多翻页数（默认 3）")
    parser.add_argument("--page-size", type=int, default=20, help="每页条数（默认 20）")
    parser.add_argument("--exhaustive", action="store_true", help="翻到自然末页（仍受请求预算约束）")
    parser.add_argument("--min-interval", type=float, default=2.0, help="请求间隔秒（默认 2.0）")
    parser.add_argument("--max-requests", type=int, default=300, help="单次运行请求上限（默认 300）")
    parser.add_argument("--daily-limit", type=int, default=300, help="当日请求预算（默认 300，跨运行共享）")
    parser.add_argument("--state-dir", default="state", help="Cookie/缓存/限额目录（默认 state）")
    parser.add_argument("--runs-dir", default="data/runs", help="运行目录根（默认 data/runs）")
    parser.add_argument("--no-cache", action="store_true", help="禁用磁盘缓存")
    parser.add_argument("--verbose", action="store_true", help="输出调试日志")
    parser.add_argument("--quiet", action="store_true", help="不输出进度")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bili-radar", description="B站热门视频爆点分析工具（Phase 0）")
    sub = parser.add_subparsers(dest="command", required=True)

    phase0 = sub.add_parser("phase0", help="匿名发现 + 双时间窗复验 + 请求预算实测")
    _add_common(phase0)

    disc = sub.add_parser("discover", help="只跑发现链路，输出 videos.json")
    _add_common(disc)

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
        run.write_text("report.md", render_phase0(result))
        run.record_stage("phase0", verdict=verdict["verdict"], requests=budget["requests"],
                         wall_clock_s=budget["wall_clock_s"])

        _print_summary(run, discovery, budget)
        return 0
    except BudgetExceeded as exc:
        log.error("phase0.budget", str(exc))
        print(f"× {exc}", file=sys.stderr)
        return 2
    finally:
        client.close()


def _run_discover(args: argparse.Namespace) -> int:
    options = _options(args)
    params = {"keyword": options.keyword, "days": options.days, "limit": options.limit,
              "pages": options.pages, "page_size": options.page_size, "exhaustive": options.exhaustive}
    run = Run.create(args.runs_dir, options.keyword, params)
    log = EventLog(run.path / "events.jsonl", verbose=args.verbose, quiet=args.quiet)
    client = _make_client(args, log)
    started = time.time()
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
                         requests=client.stats["requests"])
        _print_summary(run, discovery, _budget(client, started, args))
        if discovery["coverage"]["stop_reason"] in ("blocked", "budget_exhausted"):
            return STOPPED_EXIT
        return 0
    finally:
        client.close()


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "phase0":
        return _run_phase0(args)
    if args.command == "discover":
        return _run_discover(args)
    parser.error("未知命令")
    return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
