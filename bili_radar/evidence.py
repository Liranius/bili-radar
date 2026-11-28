"""证据注册表：把素材切成可发送的短片段，并保留本地原文与脱敏映射。

`evidence/<bvid>.json` 是 L2 校验的唯一依据：E-ID → 来源、已发送片段、
本地原文、原文区间、脱敏映射。发送给模型的内容只来自 `sent_text`。
"""

from __future__ import annotations

import re
from typing import Any, Optional

from .run import Run

SENTENCE_RE = re.compile(r"[。！？；\n]+")
MENTION_RE = re.compile(r"@[\w\u4e00-\u9fa5\-]{1,24}")
URL_RE = re.compile(r"https?://[^\s，。！？；]+")
MAX_EXCERPT = 120
MAX_ITEMS = 8
MAX_RUN_ITEMS = 40
MAX_RUN_CHARS = 4000


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def split_sentences(text: str) -> list[tuple[int, int, str]]:
    sentences: list[tuple[int, int, str]] = []
    start = 0
    for match in SENTENCE_RE.finditer(text):
        end = match.end()
        chunk = text[start:end]
        stripped = chunk.strip()
        if stripped:
            sentences.append((start, end, stripped))
        start = end
    tail = text[start:]
    if tail.strip():
        sentences.append((start, len(text), tail.strip()))
    return sentences


def redact_text(text: str) -> tuple[str, list[dict]]:
    """把 @昵称 与 URL 替换为匿名标记，并记录可逆映射。"""

    mentions: dict[str, str] = {}
    links: dict[str, str] = {}
    link_total = len(URL_RE.findall(text))
    redactions: list[dict] = []

    def replace_mention(match: re.Match) -> str:
        original = match.group(0)
        if original not in mentions:
            mentions[original] = f"@用户{len(mentions) + 1}"
            redactions.append({"original": original, "sent": mentions[original]})
        return mentions[original]

    def replace_link(match: re.Match) -> str:
        original = match.group(0)
        if original not in links:
            if link_total == 1:
                sent = "[链接]"
            else:
                links[original] = f"[链接{len(links) + 2}]" if links else "[链接]"
                sent = links[original]
            links[original] = sent
            redactions.append({"original": original, "sent": sent})
        return links[original]

    sent = MENTION_RE.sub(replace_mention, text)
    sent = URL_RE.sub(replace_link, sent)
    return sent, redactions


def redact_mentions(text: str) -> tuple[str, list[dict]]:
    """兼容旧名：实际同时处理昵称与 URL。"""

    return redact_text(text)


def _keyword_hits(text: str, keyword: str) -> list[tuple[int, int, str]]:
    needle = normalize_text(keyword)
    if not needle:
        return []
    hits = []
    for start, end, sentence in split_sentences(text):
        if needle in normalize_text(sentence):
            hits.append((start, end, text[start:end]))
    return hits


def _covered(text: str, spans: list[tuple[int, int]]) -> set[int]:
    covered: set[int] = set()
    for start, end in spans:
        for index in range(start, end):
            if index < len(text) and not text[index].isspace():
                covered.add(index)
    return covered


def select_excerpts(text: str, keyword: str, *, max_len: int = MAX_EXCERPT) -> tuple[list[tuple[int, int]], bool]:
    """选出命中句；若片段并集能还原全文，则收敛为单个窗口或跳过。"""

    hits = _keyword_hits(text, keyword)
    if not hits:
        return [], False

    full = {i for i, ch in enumerate(text) if not ch.isspace()}
    spans = [(start, end) for start, end, _ in hits]
    if _covered(text, spans) >= full:
        position = hits[0][0]
        start = max(0, position - 20)
        end = min(len(text), start + 40)
        if _covered(text, [(start, end)]) >= full:
            return [], True
        spans = [(start, end)]

    selected: list[tuple[int, int]] = []
    for start, end in spans:
        if end - start > max_len:
            middle = (start + end) // 2
            start = max(start, middle - max_len // 2)
            end = min(len(text), start + max_len)
        selected.append((start, end))
    return selected, False


def _add_item(items: list[dict], source: str, text: str, span: tuple[int, int], **extra: Any) -> None:
    sent_text, redactions = redact_text(text)
    items.append({
        "source": source,
        "sent_text": sent_text,
        "original_text": text,
        "original_span": [int(span[0]), int(span[1])],
        "redactions": redactions,
        **extra,
    })


def build_evidence(run: Run, video: dict, *, keyword: Optional[str] = None,
                   max_items: int = MAX_ITEMS, max_chars: int = MAX_RUN_CHARS) -> dict:
    bvid = str(video.get("bvid") or "")
    payload = run.read_json("videos.json", {}) or {}
    keyword = keyword if keyword is not None else str((payload.get("query") or {}).get("keyword") or "")
    enrich = run.read_json(f"enrich/{bvid}.json", {}) or {}

    items: list[dict] = []
    skipped = 0
    total_chars = 0

    def add(source: str, text: str, span: tuple[int, int], **extra: Any) -> None:
        nonlocal total_chars
        if len(items) >= max_items:
            return
        sent_text, _ = redact_text(text)
        if total_chars + len(sent_text) > max_chars:
            return
        _add_item(items, source, text, span, **extra)
        total_chars += len(sent_text)

    title = str(video.get("title") or "")
    if title:
        add("title", title, (0, len(title)))

    description = str(video.get("description") or "")
    if description and keyword:
        excerpt_spans, was_skipped = select_excerpts(description, keyword)
        skipped += 1 if was_skipped else 0
        for start, end in excerpt_spans:
            add("description", description[start:end], (start, end))

    comments = sorted(enrich.get("comments") or [], key=lambda c: -int(c.get("like") or 0))
    for comment in comments[:3]:
        message = str(comment.get("message") or "")
        excerpt_spans, was_skipped = select_excerpts(message, keyword)
        skipped += 1 if was_skipped else 0
        for start, end in excerpt_spans:
            add("comment", message[start:end], (start, end), rpid=comment.get("rpid"))

    peaks = (enrich.get("danmaku") or {}).get("peaks") or []
    for peak in peaks[:2]:
        for sample in peak.get("samples") or []:
            if isinstance(sample, dict):
                text, time_s = str(sample.get("text") or ""), float(sample.get("t") or 0)
            else:
                text, time_s = str(sample), float(peak.get("start_s") or 0)
            if text:
                add("danmaku", text, (0, len(text)), time_s=round(time_s, 1), page=1)

    for index, item in enumerate(items):
        item["id"] = f"E{index}"

    sources: dict[str, int] = {}
    for item in items:
        sources[item["source"]] = sources.get(item["source"], 0) + 1

    return {
        "bvid": bvid,
        "keyword": keyword,
        "items": items,
        "stats": {
            "items": len(items),
            "sources": sources,
            "skipped_reconstructable": skipped,
            "chars": sum(len(item["sent_text"]) for item in items),
        },
    }


def save_evidence(run: Run, evidence: dict) -> None:
    run.write_json(f"evidence/{evidence['bvid']}.json", evidence)
