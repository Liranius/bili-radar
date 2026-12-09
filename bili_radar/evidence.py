"""证据注册表：把素材切成可发送的短片段，并保留本地原文与脱敏映射。

`evidence/<bvid>.json` 是 L2 校验的唯一依据：E-ID → 来源、已发送片段、
本地原文、原文区间、脱敏映射。发送给模型的内容只来自 `sent_text`。
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from .asr import has_transcript, valid_segments
from .run import Run

SENTENCE_RE = re.compile(r"[。！？；\n]+")
TRANSCRIPT_MAX_ITEMS = 6
HOOK_WINDOW_S = 60.0
MENTION_RE = re.compile(r"@[\w\u4e00-\u9fa5\-]{1,24}")
URL_RE = re.compile(r"https?://[^\s，。！？；]+")
_KNOWN_NAMES: set[str] = set()
_SHORT_NAMES: set[str] = set()
_NAME_TOKENS: dict[str, str] = {}
_SHORT_TOKENS: dict[str, str] = {}


def _assign_tokens() -> None:
    # 同长度昵称必须按名称本身排序，不能依赖 set 的哈希顺序
    ordered = sorted(_KNOWN_NAMES, key=lambda name: (-len(name), name))
    _NAME_TOKENS.clear()
    _NAME_TOKENS.update({name: f"[UP{index}]" for index, name in enumerate(ordered, start=1)})
    _SHORT_TOKENS.clear()
    _SHORT_TOKENS.update({name: f"[UP短{index}]"
                          for index, name in enumerate(sorted(_SHORT_NAMES), start=1)})


def register_known_names(names: list[str] | tuple[str, ...] | set[str]) -> None:
    """登记本文运行已明确知道的 UP 昵称，供正文脱敏使用。

    同长度昵称按名称稳定排序；单字昵称只在明确身份语境下脱敏。
    """

    for name in names:
        text = str(name or "").strip()
        if len(text) >= 2:
            _KNOWN_NAMES.add(text)
        elif len(text) == 1:
            _SHORT_NAMES.add(text)
    _assign_tokens()


def apply_known_mapping(mapping: dict) -> None:
    """复用已持久化的编号，避免报告/导出重新编号。"""

    reset_known_names()
    for name, token in (mapping.get("names") or {}).items():
        if token.startswith("[UP短"):
            _SHORT_NAMES.add(name)
            _SHORT_TOKENS[name] = token
        else:
            _KNOWN_NAMES.add(name)
            _NAME_TOKENS[name] = token
    for name, token in (mapping.get("short_names") or {}).items():
        _SHORT_NAMES.add(name)
        _SHORT_TOKENS[name] = token
    if not _NAME_TOKENS:
        ordered = sorted(_KNOWN_NAMES, key=lambda name: (-len(name), name))
        _NAME_TOKENS.update({name: f"[UP{index}]"
                             for index, name in enumerate(ordered, start=1)})
    if not _SHORT_TOKENS:
        _SHORT_TOKENS.update({name: f"[UP短{index}]"
                              for index, name in enumerate(sorted(_SHORT_NAMES), start=1)})


def _next_token(tokens: dict[str, str], prefix: str) -> str:
    used = set()
    for token in tokens.values():
        if token.startswith(prefix) and token.endswith("]"):
            suffix = token[len(prefix):-1]
            if suffix.isdigit():
                used.add(int(suffix))
    index = 1
    while index in used:
        index += 1
    return f"{prefix}{index}]"


def _merge_authors(run: Run) -> None:
    """把冻结榜单里的作者补进映射，已有编号保持不变。"""

    payload = run.read_json("videos.json", {}) or {}
    authors = {str(video.get("author") or "").strip()
               for video in payload.get("videos") or []}
    for name in sorted(authors):
        if not name:
            continue
        if len(name) == 1:
            if name not in _SHORT_TOKENS:
                _SHORT_NAMES.add(name)
                _SHORT_TOKENS[name] = _next_token(_SHORT_TOKENS, "[UP短")
        elif name not in _NAME_TOKENS:
            _KNOWN_NAMES.add(name)
            _NAME_TOKENS[name] = _next_token(_NAME_TOKENS, "[UP")


def known_mapping() -> dict:
    return {"names": dict(sorted(_NAME_TOKENS.items())),
            "short_names": dict(sorted(_SHORT_TOKENS.items()))}


def restore_known_names(run: Run, *, persist: bool = True) -> None:
    """恢复本次运行已保存的脱敏编号；旧运行从证据映射回推。

    persist=False 用于 GUI/报告只读浏览：缺映射时仅内存恢复，不回写运行目录。
    """

    mapping = run.read_json("evidence/redaction_map.json", {}) or {}
    if mapping:
        apply_known_mapping(mapping)
        _merge_authors(run)
        if persist:
            run.write_json("evidence/redaction_map.json", known_mapping())
        return
    recovered: dict[str, str] = {}
    for path in sorted((run.path / "evidence").glob("*.json")):
        try:
            evidence = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for item in evidence.get("items") or []:
            for redaction in item.get("redactions") or []:
                original = str(redaction.get("original") or "")
                sent = str(redaction.get("sent") or "")
                if original and sent.startswith("[UP"):
                    recovered[original] = sent
    if recovered:
        apply_known_mapping({"names": {name: token for name, token in recovered.items()
                                       if not token.startswith("[UP短")},
                             "short_names": {name: token for name, token in recovered.items()
                                             if token.startswith("[UP短")}})
        _merge_authors(run)
        if persist:
            run.write_json("evidence/redaction_map.json", known_mapping())
        return
    reset_known_names()
    _merge_authors(run)
    if persist:
        run.write_json("evidence/redaction_map.json", known_mapping())


def reset_known_names() -> None:
    _KNOWN_NAMES.clear()
    _SHORT_NAMES.clear()
    _NAME_TOKENS.clear()
    _SHORT_TOKENS.clear()


def short_name_warnings() -> list[str]:
    return [f"单字昵称仅在明确身份语境（@/UP主/作者）脱敏，裸字保留：{name}"
            for name in sorted(_SHORT_NAMES)]


def known_name_leaks(text: str) -> list[str]:
    """返回仍以明确身份形式出现的已知昵称，供 Q13 终检拒绝。"""

    leaks: list[str] = []
    for name in sorted(_KNOWN_NAMES, key=lambda item: (-len(item), item)):
        if name in text:
            leaks.append(name)
    for name in sorted(_SHORT_NAMES):
        pattern = re.compile(rf"(?i)(?:@|(?:up主|up|作者|by)\s*[：:]\s*){re.escape(name)}")
        if pattern.search(text):
            leaks.append(name)
    return leaks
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
    if (_KNOWN_NAMES or _SHORT_NAMES) and not (_NAME_TOKENS or _SHORT_TOKENS):
        _assign_tokens()
    # 已明确知道的 UP 昵称即使不带 @，出现在标题/正文里也要脱敏
    for name in sorted(_KNOWN_NAMES, key=lambda item: (-len(item), item)):
        if name and name in sent:
            token = _NAME_TOKENS.get(name) or f"[UP{sorted(_KNOWN_NAMES).index(name) + 1}]"
            sent = sent.replace(name, token)
            redactions.append({"original": name, "sent": token})

    # 单字昵称不做全文替换，但在明确身份语境（UP主/作者/UP/By）下必须脱敏
    for name in sorted(_SHORT_NAMES):
        if not name:
            continue
        pattern = re.compile(rf"(?i)((?:up主|up|作者|by)\s*[：:]\s*){re.escape(name)}")
        if not pattern.search(sent):
            continue
        token = _SHORT_TOKENS.get(name) or f"[UP短{sorted(_SHORT_NAMES).index(name) + 1}]"

        def replace_identity(match: re.Match, token: str = token, name: str = name) -> str:
            redactions.append({"original": name, "sent": token,
                               "match": match.group(0), "prefix": match.group(1)})
            return match.group(1) + token

        sent = pattern.sub(replace_identity, sent)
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


CORE_WINDOW = 40


def core_window(text: str, keyword: str, *, size: int = CORE_WINDOW) -> str:
    """围绕首个关键词命中截一个 ≤size 字的窗口；没有命中就取开头。"""

    text = str(text or "").strip()
    if not text:
        return ""
    position = text.find(str(keyword or "")) if keyword else -1
    if position < 0:
        return text[:size]
    lead = max(0, (size - len(str(keyword))) // 2)
    start = max(0, min(len(text) - size, position - lead))
    return text[start:start + size]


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


def _timeline(transcript: dict, segments: list[dict]) -> tuple[dict[int, float], float]:
    """按所有已声明分 P 的时长累加全局偏移；无分 P 时长时回退到文稿末段。"""

    declared = {int(page.get("page") or 1): float(page.get("duration_s") or 0)
                for page in transcript.get("pages") or []}
    pages = sorted(set(declared) | {int(segment.get("page") or 1) for segment in segments})
    offsets: dict[int, float] = {}
    cursor = 0.0
    for page in pages:
        offsets[page] = cursor
        duration = declared.get(page) or 0.0
        if duration <= 0:
            duration = max(
                (float(segment.get("end") or 0) for segment in segments
                 if int(segment.get("page") or 1) == page), default=0.0)
        cursor += duration
    return offsets, cursor or 1.0


def _merge_segments(first: dict, second: dict) -> dict:
    return {"page": int(first.get("page") or 1),
            "start": float(first.get("start") or 0),
            "end": float(second.get("end") or 0),
            "text": f"{first.get('text') or ''} {second.get('text') or ''}".strip()}


def _select_hybrid(transcript: dict, segments: list[dict], keyword: str,
                   limit: int) -> list[dict]:
    """开头 + 中段 + 结尾各取一个锚点，并向相邻片段扩展一句上下文。"""

    ordered = sorted(segments, key=lambda item: (int(item.get("page") or 1),
                                                 float(item.get("start") or 0)))
    offsets, duration = _timeline(transcript, ordered)

    def global_mid(segment: dict) -> float:
        page = int(segment.get("page") or 1)
        return offsets.get(page, 0.0) + (float(segment.get("start") or 0)
                                         + float(segment.get("end") or 0)) / 2

    needle = normalize_text(keyword)
    targets = [0.0, 0.9, 0.5, 0.25, 0.75, 0.35, 0.65, 0.15, 0.85]
    used: set[int] = set()
    picked: list[dict] = []
    for fraction in targets:
        if len(picked) >= limit:
            break
        candidates = [index for index in range(len(ordered)) if index not in used]
        if not candidates:
            break
        if fraction == 0.5 and needle:
            hits = [index for index in candidates
                    if needle in normalize_text(ordered[index].get("text") or "")]
            if hits:
                candidates = hits
        target = duration * fraction
        index = min(candidates, key=lambda item: (
            abs(global_mid(ordered[item]) - target),
            -float(ordered[item].get("start") or 0)))
        group = [index]
        used.add(index)
        follow = index + 1
        if (follow < len(ordered) and follow not in used
                and int(ordered[follow].get("page") or 1) == int(ordered[index].get("page") or 1)):
            merged = _merge_segments(ordered[index], ordered[follow])
            if len(merged["text"]) <= MAX_EXCERPT:
                group.append(follow)
                used.add(follow)
        merged = ordered[group[0]]
        for extra in group[1:]:
            merged = _merge_segments(merged, ordered[extra])
        picked.append(merged)
    picked.sort(key=lambda item: (int(item.get("page") or 1), float(item.get("start") or 0)))
    return picked


def select_transcript_segments(transcript: dict, keyword: str, limit: int,
                               *, strategy: str = "default") -> list[dict]:
    """挑要发送的文稿片段。

    default：关键词命中 → 开场钩子窗口 → 均匀补齐。
    coverage：按视频时间轴取开头 / 中段 / 结尾，其余预算再均匀补齐。
    只用片段，不发送完整文稿；上限由调用方（每视频 ≤8 条、整次 ≤40 条）控制。
    """

    segments = [segment for segment in transcript.get("segments") or []
                if str(segment.get("text") or "").strip()]
    if not segments or limit <= 0:
        return []
    chosen: list[dict] = []
    seen: set[tuple] = set()

    def take(segment: dict) -> None:
        key = (int(segment.get("page") or 1), round(float(segment.get("start") or 0), 1))
        if key in seen or len(chosen) >= limit:
            return
        seen.add(key)
        chosen.append(segment)

    if strategy == "hybrid":
        return _select_hybrid(transcript, segments, keyword, limit)

    if strategy == "coverage":
        # 多 P：先按各分 P 的最大结束时间累加成全局时间轴，再映射回分 P 与局部时间
        declared = {int(page.get("page") or 1): float(page.get("duration_s") or 0)
                    for page in transcript.get("pages") or []}
        # 偏移要覆盖所有已声明分 P：整段无文稿的 P 也要占时间，但不会被选中
        pages = sorted(set(declared) | {int(segment.get("page") or 1) for segment in segments})
        page_duration: dict[int, float] = {}
        for page in pages:
            duration = declared.get(page) or 0.0
            if duration <= 0:
                # 没有分 P 时长时回退到该 P 文稿末段
                duration = max(
                    (float(segment.get("end") or 0) for segment in segments
                     if int(segment.get("page") or 1) == page), default=0.0)
            page_duration[page] = duration
        offset: dict[int, float] = {}
        cursor = 0.0
        for page in pages:
            offset[page] = cursor
            cursor += page_duration[page]
        duration = cursor or 1.0

        def global_mid(segment: dict) -> float:
            page = int(segment.get("page") or 1)
            return offset[page] + (float(segment.get("start") or 0)
                                   + float(segment.get("end") or 0)) / 2

        for fraction in (0.05, 0.5, 0.9):
            target = duration * fraction
            nearest = min(segments, key=lambda item: (
                abs(global_mid(item) - target),
                -float(item.get("start") or 0)))
            take(nearest)
        step = max(1, len(segments) // max(1, limit))
        for segment in segments[::step]:
            take(segment)
        chosen.sort(key=lambda item: (int(item.get("page") or 1), float(item.get("start") or 0)))
        return chosen

    needle = normalize_text(keyword)
    if needle:
        for segment in segments:
            if needle in normalize_text(segment["text"]):
                take(segment)
    for segment in segments:
        if float(segment.get("start") or 0) <= HOOK_WINDOW_S:
            take(segment)
    step = max(1, len(segments) // max(1, limit))
    for segment in segments[::step]:
        take(segment)
    chosen.sort(key=lambda item: (int(item.get("page") or 1), float(item.get("start") or 0)))
    return chosen


def transcript_text(transcript: dict) -> tuple[str, list[dict]]:
    segments = valid_segments(transcript)
    return "".join(segment["text"] for segment in segments), segments


def missing_transcript_chars(text: str, transcript: dict) -> set[str]:
    """任务书里缺了原稿的哪些非空白字符。

    只要缺一个字符，就能证明全文不可能逐字拼回（充分条件）；返回空集表示
    “无法证明不能还原”，按可还原处理。
    """

    full, _ = transcript_text(transcript)
    required = {char for char in full if not char.isspace()}
    visible = {char for char in (text or "") if not char.isspace()}
    return required - visible


def reconstructs_transcript(text: str, transcript: dict) -> bool:
    """保守判定：只有原稿的每个非空白字符都在任务书里出现过，才认为可能还原。"""

    full, _ = transcript_text(transcript)
    if not {char for char in full if not char.isspace()}:
        return False
    return not missing_transcript_chars(text, transcript)


def enforce_reconstruction_limit(items: list[dict], transcript: dict, keyword: str) -> int:
    """所有来源的片段合并后若无法排除还原，撤掉文稿摘录、只留一个 ≤40 字窗口。

    返回 1 表示整条跳过（短片连窗口都不再发送），0 表示未触发或已缩减。
    """

    full, segments = transcript_text(transcript)
    if not segments or not full:
        return 0
    joined = "\n".join(str(item.get("sent_text") or "") for item in items)
    if not reconstructs_transcript(joined, transcript):
        return 0
    if not any(item.get("source") == "transcript" for item in items):
        return 0
    items[:] = [item for item in items if item.get("source") != "transcript"]
    if len(full) <= CORE_WINDOW:
        return 1
    segment = segments[0]
    window = core_window(segment["text"], keyword)
    _add_item(items, "transcript", window, (0, len(window)),
              page=segment["page"], start_s=segment["start"], end_s=segment["end"])
    return 0


def reduce_for_sent_text(items: list[dict], transcript: dict, keyword: str, *,
                         allow_window: bool = True) -> bool:
    """最终任务书仍无法排除还原时，撤掉全部文稿摘录（可选保留一个窗口）。

    标题/标签补齐的情况由调用方在缩减元数据后再次调用。返回是否发生了变更。
    """

    full, segments = transcript_text(transcript)
    if not segments or not full:
        return False
    if not any(item.get("source") == "transcript" for item in items):
        return False
    items[:] = [item for item in items if item.get("source") != "transcript"]
    if allow_window and len(full) > CORE_WINDOW:
        segment = segments[0]
        window = core_window(segment["text"], keyword)
        _add_item(items, "transcript", window, (0, len(window)),
                  page=segment["page"], start_s=segment["start"], end_s=segment["end"])
    return True


def build_evidence(run: Run, video: dict, *, keyword: Optional[str] = None,
                   max_items: int = MAX_ITEMS, max_chars: int = MAX_RUN_CHARS,
                   strategy: str = "default") -> dict:
    bvid = str(video.get("bvid") or "")
    payload = run.read_json("videos.json", {}) or {}
    keyword = keyword if keyword is not None else str((payload.get("query") or {}).get("keyword") or "")
    restore_known_names(run)
    if not (_KNOWN_NAMES or _SHORT_NAMES):
        register_known_names([str(item.get("author") or "")
                              for item in payload.get("videos") or []])
    run.write_json("evidence/redaction_map.json", known_mapping())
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

    transcript = run.read_json(f"transcripts/{bvid}.json", {}) or {}
    if has_transcript(transcript):
        limit = min(TRANSCRIPT_MAX_ITEMS, max(0, max_items - len(items)))
        for segment in select_transcript_segments(transcript, keyword, limit, strategy=strategy):
            text = str(segment.get("text") or "").strip()
            if not text:
                continue
            if len(text) > MAX_EXCERPT:
                text = text[:MAX_EXCERPT]
            add("transcript", text, (0, len(text)),
                page=int(segment.get("page") or 1),
                start_s=round(float(segment.get("start") or 0), 2),
                end_s=round(float(segment.get("end") or 0), 2))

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

    # 跨来源合并后再查一次：文稿摘录 + 弹幕/评论逐字引用可能一起还原全文
    skipped += enforce_reconstruction_limit(items, transcript, keyword)

    for index, item in enumerate(items):
        item["id"] = f"E{index}"

    sources: dict[str, int] = {}
    for item in items:
        sources[item["source"]] = sources.get(item["source"], 0) + 1
    leaks = sorted({name for item in items
                    for name in known_name_leaks(str(item.get("sent_text") or ""))})
    if leaks:
        raise RuntimeError(f"Q13 脱敏终检失败：任务书仍包含已知昵称 {leaks}")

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
        "warnings": short_name_warnings(),
    }


def renumber_items(items: list[dict]) -> None:
    for index, item in enumerate(items):
        item["id"] = f"E{index}"


def refresh_stats(evidence: dict) -> None:
    items = evidence.get("items") or []
    sources: dict[str, int] = {}
    for item in items:
        sources[item["source"]] = sources.get(item["source"], 0) + 1
    stats = evidence.setdefault("stats", {})
    stats.update({
        "items": len(items),
        "sources": sources,
        "chars": sum(len(str(item.get("sent_text") or "")) for item in items),
    })


def save_evidence(run: Run, evidence: dict) -> None:
    run.write_json(f"evidence/{evidence['bvid']}.json", evidence)

