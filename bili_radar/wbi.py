"""WBI 签名：`/x/player/wbi/playurl` 等接口需要 `w_rid`。

匿名 `nav` 返回 `code=-101`，但 `data.wbi_img` 仍然下发，因此用 `strict=False`
取原始 payload；key 在 `state/wbi.json` 缓存 6 小时。
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.parse
from pathlib import Path
from typing import Any, Optional

MIXIN_TABLE = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
)
CACHE_TTL_S = 6 * 3600
# bilibili 的 wbi.js 会过滤这几个字符
_FILTER = str.maketrans("", "", "!'()*")


def mixin_key(img_key: str, sub_key: str) -> str:
    raw = f"{img_key}{sub_key}"
    if len(raw) < 64:
        return ""
    return "".join(raw[index] for index in MIXIN_TABLE)[:32]


def _key_from_url(url: str) -> str:
    name = str(url or "").rsplit("/", 1)[-1]
    return name.split(".")[0]


def sign_params(params: dict[str, Any], key: str, *, wts: Optional[int] = None) -> dict[str, Any]:
    """返回带 `wts` 与 `w_rid` 的新参数字典。"""

    signed = {str(k): str(v) for k, v in dict(params).items() if v is not None}
    signed["wts"] = str(int(time.time()) if wts is None else int(wts))
    query = urllib.parse.urlencode(sorted(signed.items())).translate(_FILTER)
    signed["w_rid"] = hashlib.md5((query + key).encode("utf-8")).hexdigest()
    return signed


class WbiSigner:
    def __init__(self, client, *, state_dir: Optional[Path] = None) -> None:
        self.client = client
        base = state_dir or getattr(client, "state_dir", None)
        self.path: Optional[Path] = Path(base) / "wbi.json" if base else None
        self._key = ""
        self._fetched_at = 0.0

    def _read_cache(self) -> str:
        if self.path is None:
            return ""
        try:
            record = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        if time.time() - float(record.get("saved_at") or 0) > CACHE_TTL_S:
            return ""
        return str(record.get("key") or "")

    def _write_cache(self, key: str) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"saved_at": time.time(), "key": key}, ensure_ascii=False),
                                 encoding="utf-8")
        except OSError:
            pass

    def key(self, *, force: bool = False) -> str:
        if self._key and not force:
            return self._key
        cached = "" if force else self._read_cache()
        if cached:
            self._key = cached
            return cached
        payload = self.client.get_json("/x/web-interface/nav", {"web_location": 1550101},
                                       strict=False, cache_ttl=0)
        data = payload.get("data") or {}
        wbi = data.get("wbi_img") or {}
        key = mixin_key(_key_from_url(wbi.get("img_url", "")), _key_from_url(wbi.get("sub_url", "")))
        if not key:
            raise RuntimeError("nav 未返回 wbi_img，无法签名")
        self._key = key
        self._write_cache(key)
        return key

    def sign(self, params: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
        return sign_params(params, self.key(force=force))
