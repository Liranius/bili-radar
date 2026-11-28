"""跨视频报告：只汇总通过 L2 的分析，标题统计与 A4 分开呈现。"""

from __future__ import annotations

import csv
import copy
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

from . import schema as schema_lib
from .analyze import load_schema
from .evidence import redact_text
from .run import Run

SCORE_KEYS = ("hook", "structure", "evidence", "emotion")


def _num(value: Any) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value or "")


def _display_quote(claim: dict, item: dict | None) -> str:
    quote = str(claim.get("quote") or "")
    if not item:
        return quote
    for redaction in item.get("redactions") or []:
        quote = quote.replace(redaction.get("original", ""), redaction.get("sent", ""))
    return quote


def _sanitize_export(analysis: dict, items: dict[str, dict]) -> dict:
    """导出前统一脱敏：作者移除，标题/分区/标签/why/传播假设按证据规则替换。"""

    display = copy.deepcopy(analysis)
    meta = display.get("meta") or {}
    meta.pop("author", None)
    for key in ("title", "partition"):
        if isinstance(meta.get(key), str):
            meta[key] = redact_text(meta[key])[0]
    if isinstance(meta.get("tags"), list):
        meta["tags"] = [redact_text(str(tag))[0] for tag in meta["tags"]]
    if meta:
        display["meta"] = meta
    for claim in display.get("highlights") or []:
        claim["quote"] = _display_quote(claim, items.get(str(claim.get("evidence_id"))))
        if isinstance(claim.get("why"), str):
            claim["why"] = redact_text(claim["why"])[0]
    virality = display.get("virality") or {}
    for key in ("title_formula", "audience", "share_reason"):
        if isinstance(virality.get(key), str):
            virality[key] = redact_text(virality[key])[0]
    return display


def _load(run: Run) -> dict:
    payload = run.read_json("videos.json", {}) or {}
    videos = [video for video in payload.get("videos") or [] if video.get("bvid")]
    by_bvid = {str(video["bvid"]): video for video in videos}
    analyses = []
    for path in sorted((run.path / "analysis").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("bvid"):
            analyses.append(data)
    rejected = []
    if (run.path / "rejected").exists():
        for path in sorted((run.path / "rejected").glob("*.json")):
            rejected.append(path)
    jobs = sorted((run.path / "analysis" / "jobs").glob("*.final.md")) \
        if (run.path / "analysis" / "jobs").exists() else []
    evidence = {bvid: run.read_json(f"evidence/{bvid}.json", {}) or {} for bvid in by_bvid}
    return {
        "payload": payload,
        "videos": videos,
        "by_bvid": by_bvid,
        "analyses": analyses,
        "rejected": rejected,
        "jobs": jobs,
        "evidence": evidence,
    }


def build_stats(run: Run) -> dict:
    loaded = _load(run)
    videos = loaded["videos"]
    analyses = loaded["analyses"]
    by_bvid = loaded["by_bvid"]
    evidence = loaded["evidence"]
    payload = loaded["payload"]

    rows: list[dict] = []
    audit_rows: list[dict] = []
    claim_types: Counter = Counter()
    sources: Counter = Counter()
    title_formulas: Counter = Counter()
    emotions: Counter = Counter()
    appendix: list[dict] = []
    a4 = 0
    title_n = 0
    a1 = 0
    a2 = 0
    a3_valid = 0
    score_values: dict[str, list[int]] = {key: [] for key in SCORE_KEYS}
    schema = load_schema()
    analysis_by_bvid = {str(analysis["bvid"]): analysis for analysis in analyses}

    for analysis in analyses:
        bvid = str(analysis["bvid"])
        video = by_bvid.get(bvid, {})
        items = {item["id"]: item for item in evidence.get(bvid, {}).get("items") or []}
        highlights = analysis.get("highlights") or []
        title_claims = sum(1 for claim in highlights if claim.get("claim_type") == "title_claim")
        non_title = len(highlights) - title_claims
        if title_claims:
            title_n += 1
        if non_title:
            a4 += 1
        for claim in highlights:
            claim_types[str(claim.get("claim_type"))] += 1
            sources[str(claim.get("evidence_source"))] += 1
            anchor = claim.get("time_anchor") or {}
            appendix.append({
                "bvid": bvid,
                "claim_type": claim.get("claim_type"),
                "evidence_source": claim.get("evidence_source"),
                "time": f'{anchor.get("start_s", "")}s' if anchor else "",
                "quote": _display_quote(claim, items.get(str(claim.get("evidence_id")))),
                "match": claim.get("match", ""),
                "why": claim.get("why", ""),
            })
        virality = analysis.get("virality") or {}
        formula = str(virality.get("title_formula") or "").strip()
        if formula:
            title_formulas[formula] += 1
        for emotion in virality.get("emotion") or []:
            emotions[str(emotion)] += 1
        scores = analysis.get("scores") or {}
        for key in SCORE_KEYS:
            value = scores.get(key)
            if isinstance(value, int):
                score_values[key].append(value)

        play = int(video.get("play") or 0)
        like = int(video.get("like") or 0)
        safe_title, _ = redact_text(str(video.get("title") or (analysis.get("meta") or {}).get("title", "")))
        rows.append({
            "rank": video.get("rank", ""),
            "bvid": bvid,
            "title": safe_title,
            "author": video.get("author", ""),
            "pubdate": video.get("pubdate_iso", ""),
            "duration_s": int(video.get("duration_s") or 0),
            "play": play,
            "like": like,
            "like_rate": round(like / play, 6) if play else 0.0,
            "evidence_level": analysis.get("evidence_level", ""),
            "claims": len(highlights),
            "title_claims": title_claims,
            "non_title_claims": non_title,
            "transcript_source": (analysis.get("transcript") or {}).get("source", "none"),
            **{key: (analysis.get("scores") or {}).get(key) for key in SCORE_KEYS},
        })

    means = {}
    for key in SCORE_KEYS:
        values = score_values[key]
        means[key] = {"mean": round(sum(values) / len(values), 2) if values else None, "n": len(values)}

    coverage = payload.get("coverage") or {}
    attempted = len(loaded["jobs"])
    rejected_count = len(loaded["rejected"])
    accepted = len(analyses)
    insufficient = max(0, attempted - accepted - rejected_count)
    unattempted = max(0, len(videos) - attempted)

    for video in videos:
        bvid = str(video.get("bvid") or "")
        enrich = run.read_json(f"enrich/{bvid}.json", {}) or {}
        stat = enrich.get("stat") or {}
        nine = {
            "play": video.get("play") or stat.get("view"),
            "like": video.get("like") or stat.get("like"),
            "coin": stat.get("coin"),
            "favorite": video.get("favorite") or stat.get("favorite"),
            "share": stat.get("share"),
            "reply": video.get("reply") or stat.get("reply"),
            "danmaku": video.get("danmaku") or stat.get("danmaku"),
            "duration_s": video.get("duration_s"),
            "pubdate": video.get("pubdate_iso"),
        }
        complete = all(value not in (None, "") for value in nine.values())
        try:
            complete = complete and int(nine["duration_s"] or 0) > 0
        except (TypeError, ValueError):
            complete = False
        a1 += 1 if complete else 0
        comments = enrich.get("comments") or []
        danmaku_total = int((enrich.get("danmaku") or {}).get("total") or 0)
        source_status = enrich.get("sources") or {}
        missing_status = "未采集" if (not enrich or enrich.get("status") == "failed") else "unknown"
        signal_ok = bool(enrich) and (len(comments) >= 20 or danmaku_total >= 50)
        a2 += 1 if signal_ok else 0
        analysis = analysis_by_bvid.get(bvid)
        schema_valid = None
        if analysis is not None:
            schema_valid = not schema_lib.validate(analysis, schema)
            a3_valid += 1 if schema_valid else 0
        pagination = enrich.get("comment_pagination") or {}
        audit_rows.append({
            "bvid": bvid,
            "rank": video.get("rank", ""),
            "play": nine["play"], "like": nine["like"], "coin": nine["coin"],
            "favorite": nine["favorite"], "share": nine["share"], "reply": nine["reply"],
            "danmaku": nine["danmaku"], "duration_s": nine["duration_s"], "pubdate": nine["pubdate"],
            "nine_complete": complete,
            "comments": len(comments),
            "comments_status": source_status.get("comments") or missing_status,
            "comment_sub_status": pagination.get("status", "未记录"),
            "comment_sub_reason": pagination.get("reason", ""),
            "comment_sub_pages": pagination.get("pages", ""),
            "comment_sub_failed": pagination.get("failed_requests", ""),
            "danmaku_total": danmaku_total,
            "danmaku_status": source_status.get("danmaku") or missing_status,
            "transcript_source": (run.read_json(f"transcripts/{bvid}.json", {}) or {}).get("source", "未采集"),
            "analysis": analysis is not None,
            "schema_valid": schema_valid,
            "a2_signal": signal_ok,
        })

    return {
        "run_id": run.path.name,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "query": payload.get("query") or {},
        "coverage": coverage,
        "counts": {
            "videos": len(videos),
            "attempted": attempted,
            "accepted": accepted,
            "rejected": rejected_count,
            "insufficient": insufficient,
            "unattempted": unattempted,
            "a1": a1,
            "a2": a2,
            "a3_valid": a3_valid,
            "a3_total": accepted,
            "a4": a4,
            "title_claims_videos": title_n,
            "claims": sum(len(analysis.get("highlights") or []) for analysis in analyses),
        },
        "means": means,
        "claim_types": dict(claim_types),
        "sources": dict(sources),
        "title_formulas": title_formulas.most_common(5),
        "emotions": emotions.most_common(8),
        "rows": rows,
        "audit": audit_rows,
        "appendix": appendix,
    }


def _coverage_label(coverage: dict, total: int) -> str:
    prefix = "本次查询全量候选中的前" if coverage.get("value") == "complete" else "已取候选中的前"
    return f"{prefix} {total}"


def render_markdown(stats: dict) -> str:
    counts = stats["counts"]
    coverage = stats["coverage"]
    query = stats["query"]
    lines: list[str] = []
    lines.append("# bili-radar 分析报告")
    lines.append("")
    lines.append(f"> 生成时间：{stats['generated_at']} · 运行：`{stats['run_id']}` · 模式：匿名只读")
    lines.append("")

    lines.append("## 1. 速读")
    lines.append("")
    lines.append(f"- 关键词：**{query.get('keyword')}**；窗口：{query.get('window_begin_iso')} → {query.get('window_end_iso')}。")
    lines.append(f"- 榜单标签：**{_coverage_label(coverage, counts['videos'])}**"
                 f"（coverage=`{coverage.get('value')}`，stop_reason=`{coverage.get('stop_reason')}`）。")
    lines.append(f"- 样本：视频 {counts['videos']} 条；任务书 {counts['attempted']} 份；通过 {counts['accepted']} 份；"
                 f"拒绝 {counts['rejected']} 份；素材不足 {counts['insufficient']} 条；未尝试 {counts['unattempted']} 条。")
    if counts["videos"] == 0:
        a2_text = "无样本，无法判定"
    else:
        a2_needed = (counts["videos"] * 4 + 4) // 5
        a2_status = "达标" if counts["a2"] >= a2_needed else "未达标"
        a2_text = f"{counts['a2']}/{counts['videos']}（{a2_status}，目标 80% = {a2_needed}/{counts['videos']}）"
    lines.append(f"- A1 元数据完整：**{counts['a1']}/{counts['videos']}**；"
                 f"A2 增强信号：**{a2_text}**；"
                 f"A3 结构校验：**{counts['a3_valid']}/{counts['a3_total']}**；"
                 f"A4 非标题证据：**{counts['a4']}/{counts['videos']}**。")
    lines.append(f"- 标题统计：**{counts['title_claims_videos']}** 份（标题类结论不满足 A4）。")
    means_text = "、".join(
        f"{key} {item['mean'] if item['mean'] is not None else '—'}（n={item['n']}）"
        for key, item in stats["means"].items()
    )
    lines.append(f"- 评分均值：{means_text}。")
    lines.append("")

    lines.append("## 2. 榜单")
    lines.append("")
    lines.append("| # | 播放 | 点赞率 | 结论 | 标题/非标题 | 证据等级 | 标题 |")
    lines.append("| ---: | ---: | ---: | ---: | --- | --- | --- |")
    for row in stats["rows"]:
        minutes, seconds = divmod(row["duration_s"], 60)
        lines.append(
            f"| {row['rank']} | {_num(row['play'])} | {row['like_rate']:.2%} | {row['claims']} | "
            f"{row['title_claims']}/{row['non_title_claims']} | {row['evidence_level']} | {row['title']} |"
        )
    lines.append("")

    lines.append("## 3. 跨视频观察")
    lines.append("")
    if stats["claim_types"]:
        lines.append("- 结论类型分布：" + "、".join(f"{k} {v}" for k, v in stats["claim_types"].items()) + "。")
    else:
        lines.append("- 结论类型分布：无。")
    if stats["sources"]:
        lines.append("- 证据来源分布：" + "、".join(f"{k} {v}" for k, v in stats["sources"].items()) + "。")
    if stats["title_formulas"]:
        lines.append("- 标题公式（Top 5）：")
        for formula, count in stats["title_formulas"]:
            lines.append(f"  - {formula}（{count}）")
    if stats["emotions"]:
        lines.append("- 情绪标签：" + "、".join(f"{name} {count}" for name, count in stats["emotions"]) + "。")
    lines.append("- 说明：本节只描述本次样本中观察到的频次，不做因果断言。")
    lines.append("")

    lines.append("## 4. 逐条卡片")
    lines.append("")
    for row in stats["rows"]:
        lines.append(f"### {row['rank']}. {row['title']}")
        lines.append("")
        lines.append(f"- {row['bvid']} · {row['pubdate']} · {row['duration_s']} 秒 · "
                     f"{_num(row['play'])} 播放 · {_num(row['like'])} 点赞 · 证据等级 `{row['evidence_level']}`")
        lines.append(f"- 评分：hook={row['hook']}、structure={row['structure']}、"
                     f"evidence={row['evidence']}、emotion={row['emotion']}")
        lines.append("")

    lines.append("## 5. 证据附录")
    lines.append("")
    lines.append("| BV | 结论类型 | 证据来源 | 时间 | 引文 | 匹配 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for item in stats["appendix"]:
        lines.append(f"| {item['bvid']} | {item['claim_type']} | {item['evidence_source']} | "
                     f"{item['time']} | {item['quote']} | {item['match']} |")
    lines.append("")

    lines.append("## 6. 数据质量")
    lines.append("")
    lines.append(f"- coverage：`{coverage.get('value')}` / `{coverage.get('stop_reason')}`；"
                 f"平台截断：{'是' if coverage.get('platform_truncated') else '否'}；"
                 f"排序异常：{'是' if coverage.get('ordering_anomaly') else '否'}。")
    lines.append(f"- 任务书 {counts['attempted']} 份；通过 {counts['accepted']}；拒绝 {counts['rejected']}；"
                 f"素材不足 {counts['insufficient']}；未尝试 {counts['unattempted']}。")
    lines.append(f"- A1 {counts['a1']}/{counts['videos']}；A2 {counts['a2']}/{counts['videos']}；"
                 f"A3 {counts['a3_valid']}/{counts['a3_total']}；A4 {counts['a4']}/{counts['videos']}。")
    lines.append(f"- 空值评分不计入均值：每条均值的 n 已单独标注。")
    lines.append("")

    lines.append("## 7. 方法与局限")
    lines.append("")
    lines.append("- 只汇总通过结构校验与证据校验的结论；被拒结论不进入统计。")
    lines.append("- 本阶段未采集字幕：`hook`/`structure` 恒为空，相关评分为 null。")
    lines.append("- 标题统计与非标题证据分开计数：标题类结论不能满足 A4。")
    lines.append("- 榜单是本次运行冻结的快照；平台结果集可能被截断。")
    lines.append("- 传播动因（`virality`）是假设，不计入已验证统计。")
    lines.append("")
    return "\n".join(lines)


def write_outputs(run: Run, *, formats: set[str] | None = None) -> dict:
    formats = formats or {"md", "csv", "jsonl"}
    stats = build_stats(run)
    outputs = {}
    if "md" in formats:
        run.write_text("report.md", render_markdown(stats))
        outputs["md"] = str(run.path / "report.md")
    if "jsonl" in formats:
        lines = []
        for analysis in _load(run)["analyses"]:
            items = {item["id"]: item for item in (run.read_json(f"evidence/{analysis['bvid']}.json", {}) or {}).get("items") or []}
            display = _sanitize_export(analysis, items)
            lines.append(json.dumps(display, ensure_ascii=False))
        run.write_text("analysis.jsonl", "\n".join(lines) + ("\n" if lines else ""))
        outputs["jsonl"] = str(run.path / "analysis.jsonl")
    if "csv" in formats:
        path = run.path / "summary.csv"
        columns = ["rank", "bvid", "title", "pubdate", "duration_s", "play", "like",
                   "like_rate", "evidence_level", "claims", "title_claims", "non_title_claims",
                   "transcript_source", *SCORE_KEYS]
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            for row in stats["rows"]:
                writer.writerow(row)
        outputs["csv"] = str(path)

        acceptance = run.path / "acceptance.csv"
        audit_columns = ["bvid", "rank", "play", "like", "coin", "favorite", "share", "reply",
                         "danmaku", "duration_s", "pubdate", "nine_complete",
                         "comments", "comments_status", "comment_sub_status",
                         "comment_sub_reason", "comment_sub_pages", "comment_sub_failed",
                         "danmaku_total", "danmaku_status",
                         "transcript_source", "analysis", "schema_valid", "a2_signal"]
        with acceptance.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=audit_columns, extrasaction="ignore")
            writer.writeheader()
            for row in stats["audit"]:
                writer.writerow(row)
        outputs["acceptance"] = str(acceptance)
    return {"stats": stats, "outputs": outputs}
