"""Phase 0 报告：把发现结果、时间窗复验与请求预算渲染成 Markdown。"""

from __future__ import annotations

import time
from typing import Any


def _num(value: Any) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)


def _coverage_label(coverage: dict) -> str:
    n = len(coverage.get("_videos") or [])
    if coverage.get("value") == "complete":
        return f"本次查询全量候选中的前 {n}"
    return f"已取候选中的前 {n}"


def _verdict_text(verdict: dict) -> str:
    mapping = {
        "window_effective": "时间窗在本轮观测中生效",
        "window_ineffective": "时间窗可能未生效或作用很弱",
        "inconclusive": "证据不足，无法判定",
    }
    return mapping.get(verdict.get("verdict"), "未判定")


def render_phase0(result: dict) -> str:
    discovery = result["discover"]
    coverage = dict(discovery["coverage"])
    videos = discovery.get("videos") or []
    coverage["_videos"] = videos
    query = discovery["query"]
    probe = result["window_probe"]
    budget = result["budget"]

    lines: list[str] = []
    lines.append("# bili-radar Phase 0 报告")
    lines.append("")
    lines.append(f"> 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S%z')} · 模式：匿名只读 · 范围：仅发现链路")
    lines.append("")

    lines.append("## 1. 结论")
    lines.append("")
    lines.append(f"- 关键词：**{query['keyword']}**；时间窗：{query['window_begin_iso']} → {query['window_end_iso']}；"
                 f"排序：`{query['order']}`；上限 {query['limit']} 条。")
    lines.append(f"- 榜单标签：**{_coverage_label(coverage)}**（coverage=`{coverage['value']}`，"
                 f"stop_reason=`{coverage['stop_reason']}`）。")
    lines.append(f"- 覆盖：取回 {coverage['pages_fetched']} 页，平台报告 { _num(coverage['num_results']) } 条结果，"
                 f"本次候选 {coverage['candidate_count']} 条。")
    if coverage.get("ordering_anomaly"):
        lines.append(f"- 排序质量：**检测到跨页逆序**（页码 {coverage['ordering_pages']}），已按已保存播放数重排。")
    else:
        lines.append("- 排序质量：未检测到跨页逆序。")
    lines.append(f"- 时间窗复验：**{_verdict_text(probe['verdict'])}**——{probe['verdict'].get('reason', '')}。")
    lines.append(f"- 请求：{budget['requests']} 次（重试 {budget['retries']} 次、命中缓存 {budget['cache_hits']} 次、"
                 f"平台拦截 {budget['blocked']} 次），耗时 {budget['wall_clock_s']} 秒。")
    lines.append("")

    lines.append("## 2. 榜单")
    lines.append("")
    lines.append("| # | 播放 | 点赞 | 时长 | 发布 | 标题 | BV |")
    lines.append("| ---: | ---: | ---: | ---: | --- | --- | --- |")
    for video in videos:
        minutes, seconds = divmod(int(video.get("duration_s") or 0), 60)
        duration = f"{minutes}:{seconds:02d}"
        lines.append(
            f"| {video.get('rank')} | {_num(video.get('play'))} | {_num(video.get('like') or 0)} | {duration} | "
            f"{video.get('pubdate_iso')} | {video.get('title')} | [{video.get('bvid')}](https://www.bilibili.com/video/{video.get('bvid')}) |"
        )
    lines.append("")

    lines.append("## 3. 覆盖度与过滤")
    lines.append("")
    lines.append("| 字段 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| coverage | `{coverage['value']}` |")
    lines.append(f"| stop_reason | `{coverage['stop_reason']}` |")
    lines.append(f"| 平台结果截断 | {'是（numResults 触及上限）' if coverage.get('platform_truncated') else '否'} |")
    lines.append(f"| 已取页数 | {coverage['pages_fetched']} |")
    lines.append(f"| 平台结果数 | {_num(coverage['num_results'])} |")
    lines.append(f"| 平台总页数 | {coverage.get('num_pages')} |")
    lines.append(f"| 候选数 | {coverage['candidate_count']} |")
    lines.append(f"| 提前停止 | {'是（凑满 N 条后停止）' if coverage.get('early_stop') else '否'} |")
    lines.append(f"| 计划翻页 / 实际取页 | {coverage.get('pages_requested')} / {coverage['pages_fetched']} |")
    rejected = coverage.get("rejected") or {}
    rejected_text = "、".join(f"{k}={v}" for k, v in sorted(rejected.items())) if rejected else "无"
    lines.append(f"| 过滤丢弃 | {rejected_text} |")
    lines.append("")
    if coverage["value"] != "complete":
        lines.append("> 榜单只代表**已取候选**中的排序；平台结果集上限（1000）或提前停止都会使全量不可得。")
        lines.append("")

    lines.append("## 4. 时间窗复验")
    lines.append("")
    lines.append("同一关键词、同一 `order=click`、同一 `page_size`，只改变时间窗，取各自第 1 页：")
    lines.append("")
    lines.append("| 窗口 | 返回条数 | 窗内条数 | 窗内比例 | 平台结果数 |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for window in probe["windows"]:
        lines.append(f"| {window['begin_iso']} → {window['end_iso']} | {window['count']} | "
                     f"{window['in_window']} | {float(window['in_window_ratio']):.0%} | {_num(window['num_results'])} |")
    lines.append("")
    verdict = probe["verdict"]
    lines.append(f"- 判定：**{_verdict_text(verdict)}**（{verdict.get('reason', '')}）。")
    if verdict.get("jaccard") is not None:
        lines.append(f"- 两个窗口的 BV 集合交集 {verdict['overlap']} 条 / 并集 {verdict['union']} 条，Jaccard={verdict['jaccard']}。")
    lines.append("")
    for index, window in enumerate(probe["windows"], start=1):
        if window.get("out_of_window"):
            lines.append(f"- 窗口 {index} 有 {len(window['out_of_window'])} 条落在窗外（最多列 5 条）：")
            for item in window["out_of_window"]:
                lines.append(f"  - {item['pubdate_iso']} · {_num(item['play'])} 播放 · {item['title']}")
    lines.append("")

    lines.append("## 5. 请求预算")
    lines.append("")
    lines.append("| 指标 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 请求次数 | {budget['requests']} / 上限 {budget['max_requests']} |")
    lines.append(f"| 限速间隔 | {budget['min_interval_s']} 秒 + 抖动 |")
    lines.append(f"| 重试 | {budget['retries']} |")
    lines.append(f"| 缓存命中 | {budget['cache_hits']} |")
    lines.append(f"| 平台拦截（412/-352） | {budget['blocked']} |")
    lines.append(f"| 其它错误 | {budget['errors']} |")
    lines.append(f"| 总耗时 | {budget['wall_clock_s']} 秒 |")
    lines.append("")

    lines.append("## 6. 方法与局限")
    lines.append("")
    lines.append("- 仅验证发现链路：不含字幕/评论/弹幕采集，也不含 LLM 分析。")
    lines.append("- 匿名访问未登录；平台可能返回截断的结果集，`complete` 只在自然末页且未触上限时出现。")
    lines.append("- 时间窗复验只用每个窗口的第 1 页；结论是**单次对照观测**，不是平台契约。")
    lines.append("- 榜单为本次运行冻结的快照，播放数会随时间变化。")
    lines.append("")
    return "\n".join(lines)
