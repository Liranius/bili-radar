"""M1 探针：实测 B 站排行榜接口（不进入正式产物）。"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bili_radar.http import ApiError, BlockedStop, BiliClient, BudgetExceeded
from bili_radar.limits import DailyBudgetExceeded, LimitStore
from bili_radar.log import EventLog

ENDPOINT = "/x/web-interface/ranking/v2"
LEGACY_ENDPOINT = "/x/web-interface/ranking"


def mask(value: str, prefix: str = "") -> str:
    digest = hashlib.sha1(str(value).encode("utf-8")).hexdigest()[:8]
    return f"{prefix}<masked:{digest}>"


def _pubdate_summary(items: list[dict]) -> dict:
    now = int(time.time())
    values = sorted(int(item.get("pubdate") or 0) for item in items if item.get("pubdate"))
    if not values:
        return {"count": 0}
    ages = [(now - value) / 86400 for value in values]
    ages.sort()
    return {
        "count": len(ages),
        "min_days": round(ages[0], 1),
        "max_days": round(ages[-1], 1),
        "median_days": round(ages[len(ages) // 2], 1),
        "over_30d": sum(1 for age in ages if age > 30),
        "over_90d": sum(1 for age in ages if age > 90),
        "over_365d": sum(1 for age in ages if age > 365),
        "top10_pubdate": [int(item.get("pubdate") or 0) for item in items[:10]],
    }


def summarize(rid: int, client: BiliClient, endpoint: str = ENDPOINT) -> dict:
    started = time.time()
    error = ""
    payload: dict = {}
    try:
        payload = client.get_json(endpoint, {"rid": rid, "type": "all"} if endpoint == ENDPOINT
                                  else {"rid": rid, "day": 3},
                                  referer="https://www.bilibili.com/v/popular/rank/all",
                                  cache_ttl=0)
    except (BlockedStop, DailyBudgetExceeded) as exc:
        raise
    except BudgetExceeded:
        raise
    except ApiError as exc:
        error = f"{type(exc).__name__}: {exc}"
    except Exception as exc:  # noqa: BLE001 - 探针需要记录原始异常
        error = f"{type(exc).__name__}: {exc}"
    elapsed = round(time.time() - started, 2)
    if error:
        return {"rid": rid, "ok": False, "error": error, "elapsed_s": elapsed,
                "returned": 0, "code": None, "note": None}
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get("list"), list):
        return {"rid": rid, "ok": False, "error": "response_invalid: data.list 缺失或类型错误",
                "elapsed_s": elapsed, "returned": 0, "code": payload.get("code")
                if isinstance(payload, dict) else None, "note": None}
    items = data["list"]
    tnames = Counter(str(item.get("tname") or "") for item in items)
    partition_fields = Counter()
    for item in items:
        for key in ("pid_name_v2", "pid_v2", "tnamev2", "tidv2"):
            if item.get(key) is not None:
                partition_fields[key] += 1
    return {
        "rid": rid,
        "ok": True,
        "code": payload.get("code"),
        "message": payload.get("message"),
        "data_keys": sorted(data),
        "note": data.get("note"),
        "returned": len(items),
        "tname_counts": dict(tnames.most_common()),
        "tname_unique": len(tnames),
        "partition_fields": dict(partition_fields),
        "pubdate": _pubdate_summary(items),
        "top10": [{"rank": index, "bvid": mask(str(item.get("bvid") or ""), "BV"),
                   "tname": item.get("tname"), "dur": item.get("duration")}
                  for index, item in enumerate(items[:10], start=1)],
        "elapsed_s": elapsed,
        "error": "",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-dir", default="state")
    parser.add_argument("--out", default="data/_probe/m1_ranking.json")
    args = parser.parse_args()
    log = EventLog()
    limits = LimitStore(Path(args.state_dir) / "limits.json", 300)
    client = BiliClient(args.state_dir, min_interval=2.0, cache_enabled=False,
                        daily_limit=300, limits=limits, log=log)
    failed = False
    blocked = False
    probes = []
    try:
        for rid in (0, 4, 999999):
            try:
                probe = summarize(rid, client)
            except (BlockedStop, DailyBudgetExceeded) as exc:
                probes.append({"rid": rid, "ok": False, "error": str(exc),
                               "stopped": True})
                blocked = True
                break
            except BudgetExceeded as exc:
                probes.append({"rid": rid, "ok": False, "error": str(exc),
                               "budget_exceeded": True})
                blocked = True
                break
            probes.append(probe)
            # 999999 是刻意验证无效 rid 的负向探针，不计入整体失败
            failed = failed or (not probe.get("ok") and rid != 999999)

        comparison = {}
        if not blocked and len(probes) >= 2:
            try:
                legacy = summarize(4, client, endpoint=LEGACY_ENDPOINT)
                comparison = {
                    "legacy_ok": legacy.get("ok"),
                    "legacy_returned": legacy.get("returned"),
                    "legacy_top10": legacy.get("top10"),
                }
                if legacy.get("ok") and probes[1].get("ok"):
                    v2_ids = [row["bvid"] for row in probes[1]["top10"]]
                    legacy_ids = [row["bvid"] for row in legacy["top10"]]
                    comparison["top10_overlap"] = len(set(v2_ids) & set(legacy_ids))
                    comparison["top10_same_order"] = v2_ids == legacy_ids
            except (BlockedStop, DailyBudgetExceeded, BudgetExceeded) as exc:
                comparison = {"error": str(exc)}
                blocked = True

        result = {
            "endpoint": ENDPOINT,
            "legacy_endpoint": LEGACY_ENDPOINT,
            "probed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "stats": dict(client.stats),
            "limits": limits.snapshot(),
            "probes": probes,
            "legacy_comparison": comparison,
        }
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        for probe in probes:
            print(probe["rid"], "ok=", probe.get("ok"), "returned=", probe.get("returned"),
                  "tnames=", probe.get("tname_counts"), "elapsed=", probe.get("elapsed_s"),
                  "error=", probe.get("error", "")[:80])
        if comparison:
            print("legacy", comparison)
        print("requests", client.stats, "limits", limits.snapshot())
        print("written", out)
    finally:
        client.close()
    if blocked:
        return 3
    return 2 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
