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

from bili_radar.http import BiliClient
from bili_radar.limits import LimitStore
from bili_radar.log import EventLog

ENDPOINT = "/x/web-interface/ranking/v2"


def mask(value: str, prefix: str = "") -> str:
    digest = hashlib.sha1(str(value).encode("utf-8")).hexdigest()[:8]
    return f"{prefix}<masked:{digest}>"


def summarize(rid: int, client: BiliClient) -> dict:
    started = time.time()
    error = ""
    payload: dict = {}
    try:
        payload = client.get_json(ENDPOINT, {"rid": rid, "type": "all"},
                                  referer="https://www.bilibili.com/v/popular/rank/all",
                                  cache_ttl=0)
    except Exception as exc:  # noqa: BLE001 - 探针需要记录原始异常
        error = f"{type(exc).__name__}: {exc}"
    elapsed = round(time.time() - started, 2)
    data = payload.get("data") if isinstance(payload, dict) else None
    items = (data or {}).get("list") or []
    fields = Counter()
    for item in items:
        for key in item:
            fields[key] += 1
    tnames = Counter(str(item.get("tname") or "") for item in items)
    sample = []
    for index, item in enumerate(items[:3], start=1):
        stat = item.get("stat") or {}
        sample.append({
            "position": index,
            "bvid": mask(str(item.get("bvid") or ""), "BV"),
            "title": mask(str(item.get("title") or ""), "T"),
            "owner": mask(str((item.get("owner") or {}).get("name") or ""), "U"),
            "duration_s": item.get("duration"),
            "pubdate": item.get("pubdate"),
            "tname": item.get("tname"),
            "stat_keys": sorted(stat) if isinstance(stat, dict) else [],
            "stat": {key: stat.get(key) for key in ("view", "like", "coin", "favorite",
                                                    "share", "reply", "danmaku")
                     if isinstance(stat, dict) and key in stat},
            "keys": sorted(item),
        })
    return {
        "rid": rid,
        "http_ok": bool(payload) and not error,
        "code": payload.get("code") if isinstance(payload, dict) else None,
        "message": payload.get("message") if isinstance(payload, dict) else None,
        "data_keys": sorted(data) if isinstance(data, dict) else [],
        "note": (data or {}).get("note") if isinstance(data, dict) else None,
        "returned": len(items),
        "tname_counts": dict(tnames.most_common(10)),
        "tname_unique": len(tnames),
        "fields": {key: fields[key] for key in sorted(fields)},
        "sample": sample,
        "elapsed_s": elapsed,
        "error": error,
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
    try:
        probes = [summarize(rid, client) for rid in (0, 4, 999999)]
        result = {
            "endpoint": ENDPOINT,
            "probed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "stats": dict(client.stats),
            "limits": limits.snapshot(),
            "probes": probes,
        }
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        for probe in probes:
            print(probe["rid"], "returned=", probe["returned"], "tnames=",
                  probe["tname_counts"], "code=", probe["code"], "error=", probe["error"][:80])
        print("requests", client.stats, "limits", limits.snapshot())
        print("written", out)
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
