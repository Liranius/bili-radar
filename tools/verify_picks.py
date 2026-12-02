"""核对选题引文：按目标 BV 分别检查 hook/highlights、JSONL 对象与报告证据行。

用法：
    python tools/verify_picks.py <run_dir> \
        --pick BV1234567890:1:0.14:2.9:样本中的一句话

每个 --pick 的格式为 `BV:分P:起:止:原句`。任一项不通过则退出码为 1。
只认目标 BV 自己的 JSONL 记录与报告证据行，同句出现在其他视频里不算通过。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

TIME_RE = re.compile(r"^P(\d+) ([\d.]+)–([\d.]+)s$")


def _anchor_matches(anchor: dict, page: int, start: float, end: float) -> bool:
    try:
        return (int(anchor.get("page") or 1) == page
                and abs(float(anchor.get("start_s") or 0) - start) <= 0.05
                and abs(float(anchor.get("end_s") or 0) - end) <= 0.05)
    except (TypeError, ValueError):
        return False


def _jsonl_ok(path: Path, bvid: str, page: int, start: float, end: float, quote: str) -> bool:
    if not path.exists():
        return False
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if str(record.get("bvid")) != bvid:
            continue
        claims = list(record.get("highlights") or [])
        if record.get("hook"):
            claims.append(record["hook"])
        for claim in claims:
            if (claim.get("verification") == "verified" and claim.get("quote") == quote
                    and _anchor_matches(claim.get("time_anchor") or {}, page, start, end)):
                return True
    return False


def _report_ok(path: Path, bvid: str, page: int, start: float, end: float, quote: str) -> bool:
    if not path.exists():
        return False
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith(f"| {bvid} |"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 7:
            continue
        match = TIME_RE.match(cells[4])
        if not match:
            continue
        if (int(match.group(1)) == page
                and abs(float(match.group(2)) - start) <= 0.05
                and abs(float(match.group(3)) - end) <= 0.05
                and cells[5] == quote):
            return True
    return False


def check_pick(run: Path, spec: str) -> list[str]:
    bvid, page, start, end, quote = spec.split(":", 4)
    page, start, end = int(page), float(start), float(end)
    issues: list[str] = []

    transcript_path = run / "transcripts" / f"{bvid}.json"
    if not transcript_path.exists():
        return [f"{bvid}: 缺少文稿"]
    transcript = json.loads(transcript_path.read_text(encoding="utf-8"))
    covered = [item for item in transcript.get("segments") or []
               if int(item.get("page") or 1) == page
               and float(item.get("start") or 0) >= start - 0.05
               and float(item.get("end") or 0) <= end + 0.05]
    covered.sort(key=lambda item: float(item.get("start") or 0))
    if (not covered or abs(float(covered[0].get("start") or 0) - start) > 0.05
            or abs(float(covered[-1].get("end") or 0) - end) > 0.05):
        issues.append(f"{bvid}: 文稿里没有 P{page} {start}–{end}s 的片段")
    elif quote not in " ".join(str(item.get("text") or "") for item in covered):
        issues.append(f"{bvid}: 引文不在该区间原文里")

    analysis_path = run / "analysis" / f"{bvid}.json"
    if not analysis_path.exists():
        issues.append(f"{bvid}: 缺少正式分析")
    else:
        analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
        claims = list(analysis.get("highlights") or [])
        if analysis.get("hook"):
            claims.append(analysis["hook"])
        if not any(claim.get("verification") == "verified" and claim.get("quote") == quote
                   and _anchor_matches(claim.get("time_anchor") or {}, page, start, end)
                   for claim in claims):
            issues.append(f"{bvid}: hook/highlights 里没有该视频、该锚点的 verified 引文")

    if not _report_ok(run / "report.md", bvid, page, start, end, quote):
        issues.append(f"{bvid}: 报告证据行缺少该视频、该锚点的引文")
    if not _jsonl_ok(run / "analysis.jsonl", bvid, page, start, end, quote):
        issues.append(f"{bvid}: JSONL 缺少该视频、该锚点的引文")
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description="选题引文核对")
    parser.add_argument("run", help="运行目录")
    parser.add_argument("--pick", action="append", required=True,
                        help="BV:分P:起:止:原句（可重复）")
    args = parser.parse_args()
    run = Path(args.run)
    failed = 0
    for spec in args.pick:
        issues = check_pick(run, spec)
        label = spec.split(":", 1)[0]
        if issues:
            failed += 1
            print(f"× {label}")
            for issue in issues:
                print(f"    {issue}")
        else:
            print(f"√ {label} 勾选通过（目标 BV 的 hook/highlights · 报告行 · JSONL 对象）")
    print(f"合计 {len(args.pick)} 条，失败 {failed} 条")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
