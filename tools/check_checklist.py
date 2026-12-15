"""核对 A/B 选题清单：按“分 P”和“起止”两列解析，并逐条回查目标 BV。

用法：
    python tools/check_checklist.py [清单路径] [--a-run DIR] [--b-run DIR]

- A、B 两组各必须解析出 9 条候选；第 4 名（无文稿）不计入。
- 任一格式错误、数量不符或核对失败都会返回非零退出码。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_picks  # noqa: E402


def parse_rows(lines: list[str], heading: str) -> list[list[str]]:
    rows: list[list[str]] = []
    active = False
    for line in lines:
        if line.startswith("## "):
            active = line.startswith(heading)
            continue
        if not active or not line.startswith("| "):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) >= 7 and re.match(r"^[AB]\d+$", cells[0]):
            rows.append(cells)
    return rows


def parse_row(cells: list[str]) -> tuple[int, float, float, str, str] | None:
    page_match = re.match(r"^P(\d+)$", cells[3])
    span_match = re.match(r"^([\d.]+)–([\d.]+)s$", cells[4])
    if not page_match or not span_match:
        return None
    return (int(page_match.group(1)), float(span_match.group(1)), float(span_match.group(2)),
            cells[5], cells[2])


def main() -> int:
    parser = argparse.ArgumentParser(description="A/B 选题清单核对")
    parser.add_argument("checklist", nargs="?", default="data/private-acceptance/AB-选题清单-2026-12-01.md")
    parser.add_argument("--a-run", default="data/private-acceptance/ab-default",
                        help="冻结的 A 组报告与分析目录，避免误用后来重新分析的运行")
    parser.add_argument("--b-run", default="data/_probe/ab_coverage")
    args = parser.parse_args()

    if not Path(args.checklist).is_file():
        parser.error("需要本机选题清单原件，请指定清单路径")
    if not (Path(args.a_run) / "videos.json").is_file():
        parser.error("缺少冻结的 A 组榜单，请通过 --a-run 指定对应批次")
    lines = Path(args.checklist).read_text(encoding="utf-8").splitlines()
    payload = json.loads((Path(args.a_run) / "videos.json").read_text(encoding="utf-8"))
    rank_by_bvid = {str(video["bvid"]): int(video["rank"]) for video in payload["videos"]}
    groups = {
        "A": (parse_rows(lines, "## A 组"), Path(args.a_run)),
        "B": (parse_rows(lines, "## B 组"), Path(args.b_run)),
    }
    failed = 0
    for label, (rows, run) in groups.items():
        if len(rows) != 9:
            print(f"× {label} 组应解析 9 条，实际 {len(rows)} 条")
            return 2
        numbers: list[int] = []
        seen_bvids: dict[str, int] = {}
        for cells in rows:
            if not re.match(rf"^{label}\d+$", cells[0]):
                print(f"× {label} 组编号前缀错误：{cells[0]}")
                return 2
            number = int(cells[0][1:])
            if number in numbers:
                print(f"× {label} 组编号重复：{cells[0]}")
                return 2
            numbers.append(number)
            bvid = cells[2]
            if bvid in seen_bvids:
                print(f"× {label} 组 BV 重复：{bvid}（{seen_bvids[bvid]} 与 {cells[0]}）")
                return 2
            seen_bvids[bvid] = number
            if rank_by_bvid.get(bvid) != number:
                print(f"× {label} 组 {cells[0]} 编号与冻结排名不一致（{bvid} 排名 {rank_by_bvid.get(bvid)}）")
                return 2
            parsed = parse_row(cells)
            if parsed is None:
                print(f"× {label} 组 {cells[0]} 无法解析分 P 或时间范围")
                return 2
            page, start, end, quote, bvid = parsed
            spec = f"{bvid}:{page}:{start}:{end}:{quote}"
            issues = verify_picks.check_pick(run, spec)
            if issues:
                failed += 1
                print(f"× {cells[0]} {bvid}")
                for issue in issues:
                    print(f"    {issue}")
            else:
                print(f"√ {cells[0]} {bvid} P{page} {start}–{end}s")
        expected = [1, 2, 3, 5, 6, 7, 8, 9, 10]
        if sorted(numbers) != expected:
            print(f"× {label} 组编号集合应为 {expected}，实际 {sorted(numbers)}（第 4 名应单列）")
            return 2

    print(f"A、B 各核对 9 条；通过 {18 - failed} 条，失败 {failed} 条")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
