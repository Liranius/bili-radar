"""人工复核 overlay：数据/gui/<run_id>/reviews。

正式运行目录只读；复核、校订、A8-L 派生结果全部写入 overlay。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

from .asr import now_iso
from .web.safe import BVID_RE, UnsafeRunPath, ensure_safe_run

REVIEW_KINDS = {"language": "language", "transcript": "transcript"}
CLASSIFICATIONS = {"L", "N", "M", "U"}
QUALITY_STATUS = {"pass", "fail", "pending"}
RUN_ID_RE = re.compile(r"^[^/\\\x00]+$")
_LOCK = threading.RLock()
_RUN_LOCKS: dict[str, "_RunFileLock"] = {}
_RUN_LOCKS_GUARD = threading.Lock()


class _RunFileLock:
    def __init__(self, path: Path):
        self.path = path
        self.thread_lock = threading.RLock()
        self.depth = 0
        self.handle = None

    def _open_locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            else:
                while True:
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        time.sleep(0.02)
            self.handle = handle
        except BaseException:
            try:
                handle.close()
            finally:
                self.handle = None
            raise

    def try_acquire(self) -> bool:
        self.thread_lock.acquire()
        acquired = False
        try:
            if self.depth:
                self.depth += 1
                acquired = True
                return True
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = self.path.open("a+b")
            try:
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                if fcntl is not None:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                handle.close()
                return False
            self.handle = handle
            self.depth = 1
            acquired = True
            return True
        finally:
            if not acquired:
                self.thread_lock.release()

    def release(self) -> None:
        self.__exit__(None, None, None)

    def __enter__(self):
        self.thread_lock.acquire()
        try:
            if self.depth == 0:
                self._open_locked()
            self.depth += 1
        except BaseException:
            self.thread_lock.release()
            raise
        return self

    def __exit__(self, *exc):
        try:
            self.depth -= 1
            if self.depth == 0 and self.handle is not None:
                try:
                    if fcntl is not None:
                        fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
                    else:
                        self.handle.seek(0)
                        msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
                finally:
                    self.handle.close()
                    self.handle = None
        finally:
            self.thread_lock.release()
        return False


class ReviewError(ValueError):
    pass


class ReviewConflict(RuntimeError):
    pass


def parse_page(value, default: int = 1) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ReviewError("分 P 必须为正整数")
    if isinstance(value, int):
        page = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise ReviewError("分 P 必须为正整数")
        page = int(value)
    elif isinstance(value, str) and re.fullmatch(r"\d+", value.strip()):
        page = int(value.strip())
    else:
        raise ReviewError("分 P 必须为正整数")
    if page < 1:
        raise ReviewError("分 P 必须为正整数")
    return page


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def audio_path(run_path: Path, bvid: str, page: int = 1) -> Path | None:
    candidate = run_path / "audio" / f"{bvid}-p{page}.m4a"
    if not candidate.is_file():
        return None
    try:
        candidate.resolve().relative_to(run_path.resolve())
    except ValueError:
        raise UnsafeRunPath("音频路径越界") from None
    return candidate


def transcript_fingerprint(run_path: Path, bvid: str) -> str:
    path = run_path / "transcripts" / f"{bvid}.json"
    if not path.is_file():
        return ""
    try:
        path.resolve().relative_to(run_path.resolve())
    except ValueError:
        raise UnsafeRunPath("文稿路径越界") from None
    return sha256_file(path)


class ReviewStore:
    def __init__(self, gui_dir: Path) -> None:
        self.gui_dir = Path(gui_dir)
        self._hash_cache: dict[Path, tuple[int, int, str]] = {}

    def _run_dir(self, run_id: str) -> Path:
        if not RUN_ID_RE.match(str(run_id or "")) or run_id in (".", ".."):
            raise ReviewError("非法运行 ID")
        root = self.gui_dir.resolve()
        target = (self.gui_dir / run_id).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            raise ReviewError("非法运行 ID") from None
        return target

    def _path(self, run_id: str, kind: str, bvid: str) -> Path:
        if kind not in REVIEW_KINDS:
            raise ReviewError("未知复核类型")
        if not BVID_RE.match(str(bvid or "")):
            raise ReviewError("非法 BV")
        run_dir = self._run_dir(run_id)
        path = run_dir / "reviews" / kind / f"{bvid}.json"
        try:
            path.parent.resolve().relative_to(run_dir)
            if path.exists():
                path.resolve().relative_to(run_dir)
        except ValueError:
            raise ReviewError("复核路径越界") from None
        return path

    def run_lock(self, run_id: str):
        path = self._run_dir(run_id) / "reviews" / ".write.lock"
        key = str(path.resolve())
        with _RUN_LOCKS_GUARD:
            lock = _RUN_LOCKS.get(key)
            if lock is None:
                lock = _RunFileLock(path)
                _RUN_LOCKS[key] = lock
            return lock

    def review_path(self, run_id: str, kind: str, bvid: str) -> Path:
        return self._path(run_id, kind, bvid)

    def events_path(self, run_id: str) -> Path:
        return self._run_dir(run_id) / "reviews" / "events.jsonl"

    def _load(self, run_id: str, kind: str, bvid: str) -> dict:
        path = self._path(run_id, kind, bvid)
        if not path.exists():
            return {"run_id": run_id, "bvid": bvid, "kind": kind, "revisions": []}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"run_id": run_id, "bvid": bvid, "kind": kind, "revisions": []}
        if isinstance(data, list):
            data = {"run_id": run_id, "bvid": bvid, "kind": kind, "revisions": data}
        data.setdefault("revisions", [])
        return data

    def latest(self, run_id: str, kind: str, bvid: str) -> dict | None:
        revisions = self._load(run_id, kind, bvid)["revisions"]
        return revisions[-1] if revisions else None

    def revisions(self, run_id: str, kind: str, bvid: str) -> list[dict]:
        return list(self._load(run_id, kind, bvid)["revisions"])

    def _fingerprints(self, run_path: Path, bvid: str, page: int) -> dict:
        result = {"transcript_sha256": transcript_fingerprint(run_path, bvid)}
        audio = audio_path(run_path, bvid, page)
        if audio is not None:
            stat = audio.stat()
            cached = self._hash_cache.get(audio)
            if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
                result["audio_sha256"] = cached[2]
            else:
                digest = sha256_file(audio)
                self._hash_cache[audio] = (stat.st_mtime_ns, stat.st_size, digest)
                result["audio_sha256"] = digest
        return result

    def _is_stale(self, run_path: Path, record: dict) -> bool:
        fingerprints = record.get("fingerprints") or {}
        current = self._fingerprints(run_path, record["bvid"], int(record.get("page") or 1))
        for key in ("audio_sha256", "transcript_sha256"):
            expected = str(fingerprints.get(key) or "")
            if expected and current.get(key) != expected:
                return True
        return False

    def append(self, run_id: str, run_path: Path, kind: str, bvid: str,
               payload: dict, *, expected_revision: int | None = None,
               fingerprints: dict | None = None) -> dict:
        ensure_safe_run(run_path)
        with self.run_lock(run_id):
            document = self._load(run_id, kind, bvid)
            revisions = document["revisions"]
            latest_revision = int(revisions[-1].get("revision") or 0) if revisions else 0
            if expected_revision is not None and expected_revision != latest_revision:
                raise ReviewConflict(f"复核已更新（当前 revision={latest_revision}）")
            raw_page = payload.get("page")
            if kind == "transcript":
                language = self.latest(run_id, "language", bvid)
                if not language or language.get("classification") not in {"L", "M"}:
                    raise ReviewError("质量复核必须先保存有效 L/M 语言分类")
                supplied_language_revision = payload.get("language_revision")
                if supplied_language_revision is None:
                    raise ReviewError("质量复核缺少 language_revision")
                if parse_page(supplied_language_revision) != parse_page(language.get("revision")):
                    raise ReviewConflict("语言分类已更新，请刷新并重新复核")
                language_page = parse_page(language.get("page"))
                if raw_page is not None and parse_page(raw_page) != language_page:
                    raise ReviewError("质量复核分 P 与语言分类不一致")
                page = language_page
            else:
                page = parse_page(raw_page)
            record = dict(payload)
            record.update({"run_id": run_id, "bvid": bvid, "kind": kind,
                           "page": page, "reviewer": str(payload.get("reviewer") or "local-user"),
                           "reviewed_at": now_iso(), "revision": latest_revision + 1})
            if kind == "transcript":
                language = self.latest(run_id, "language", bvid)
                record["classification"] = language["classification"]
                record["language_revision"] = int(language.get("revision") or 0)
            current_fingerprints = self._fingerprints(run_path, bvid, page)
            record["fingerprints"] = ({**current_fingerprints, **(fingerprints or {})}
                                      if fingerprints is not None else current_fingerprints)
            self._validate(kind, record, run_path, bvid)
            revisions.append(record)
            document.update({"run_id": run_id, "bvid": bvid, "kind": kind,
                             "revisions": revisions})
            path = self._path(run_id, kind, bvid)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
            os.replace(tmp, path)
            self._event(run_id, {"type": "review_saved", "kind": kind, "bvid": bvid,
                                 "revision": record["revision"]})
            return record

    def _page_info(self, run_path: Path, bvid: str, page: int) -> tuple[dict, dict[int, float], float]:
        transcript = json.loads((run_path / "transcripts" / f"{bvid}.json").read_text(encoding="utf-8")) \
            if (run_path / "transcripts" / f"{bvid}.json").is_file() else {}
        pages = {}
        for item in transcript.get("pages") or []:
            try:
                pages[int(item.get("page") or 1)] = float(item.get("duration_s") or 0)
            except (TypeError, ValueError):
                continue
        videos = json.loads((run_path / "videos.json").read_text(encoding="utf-8")) \
            if (run_path / "videos.json").is_file() else {}
        video = next((v for v in videos.get("videos") or []
                      if str(v.get("bvid")) == bvid), {})
        duration = pages.get(page) or float(video.get("duration_s") or 0)
        if page < 1:
            raise ReviewError("分 P 必须为正整数")
        if pages and page not in pages:
            raise ReviewError("分 P 不存在")
        if not pages and page != 1:
            raise ReviewError("分 P 不存在")
        return transcript, pages, duration

    def _child_page(self, item: dict, top_page: int, pages: dict[int, float]) -> int:
        raw = item.get("page")
        if raw is None:
            return top_page
        page = parse_page(raw)
        if pages and page not in pages:
            raise ReviewError("子记录分 P 不存在")
        if page != top_page:
            raise ReviewError("子记录分 P 与顶层分 P 不一致")
        return page

    def validate_payload(self, kind: str, payload: dict, run_path: Path, bvid: str) -> None:
        record = dict(payload)
        record.setdefault("page", 1)
        record.setdefault("bvid", bvid)
        self._validate(kind, record, run_path, bvid)

    def _segments_for(self, transcript: dict, page: int, start: float, end: float) -> str:
        texts = []
        for segment in transcript.get("segments") or []:
            if int(segment.get("page") or 1) != page:
                continue
            try:
                s, e = float(segment.get("start") or 0), float(segment.get("end") or 0)
            except (TypeError, ValueError):
                continue
            if e > start and s < end:
                texts.append(str(segment.get("text") or ""))
        return "".join(texts)

    @staticmethod
    def _norm(text: str) -> str:
        return re.sub(r"\s+", "", str(text or "")).lower()

    def _validate(self, kind: str, record: dict, run_path: Path, bvid: str) -> None:
        transcript, pages, duration = self._page_info(run_path, bvid, int(record.get("page") or 1))
        if duration <= 0 and pages:
            raise ReviewError("分 P 时长缺失")
        if kind == "language":
            if record.get("classification") not in CLASSIFICATIONS:
                raise ReviewError("分类必须是 L/N/M/U")
            if record.get("classification") == "M" and not record.get("language_span"):
                raise ReviewError("M 类必须记录语言区间")
            windows = record.get("windows")
            if not isinstance(windows, list) or not windows:
                raise ReviewError("缺少抽听窗口")
            for window in windows:
                if not isinstance(window, dict):
                    raise ReviewError("抽听窗口格式错误")
                try:
                    start, end = float(window["start_s"]), float(window["end_s"])
                except (KeyError, TypeError, ValueError):
                    raise ReviewError("抽听窗口时间格式错误") from None
                if start < 0 or end <= start or (duration and end > duration + 0.01):
                    raise ReviewError("抽听窗口超出分 P 时长")
            span = record.get("language_span")
            if span is not None:
                if not isinstance(span, list) or len(span) != 2:
                    raise ReviewError("语言区间格式错误")
                try:
                    start, end = float(span[0]), float(span[1])
                except (TypeError, ValueError):
                    raise ReviewError("语言区间格式错误") from None
                if start < 0 or end <= start or (duration and end > duration + 0.01):
                    raise ReviewError("语言区间超出分 P 时长")
        elif kind == "transcript":
            if not transcript or not transcript.get("segments"):
                raise ReviewError("质量复核缺少文稿")
            if record.get("status") not in QUALITY_STATUS:
                raise ReviewError("质量结论必须是 pass/fail/pending")
            if record.get("classification") not in {"L", "M"}:
                raise ReviewError("质量复核仅适用于 L/M")
            corrections = record.get("corrections") or []
            if not isinstance(corrections, list):
                raise ReviewError("校订记录格式错误")
            for item in corrections:
                if not isinstance(item, dict) or not item.get("corrected"):
                    raise ReviewError("校订记录缺少 corrected")
                child_page = self._child_page(item, int(record.get("page") or 1), pages)
                child_duration = pages.get(child_page) or duration
                try:
                    start, end = float(item.get("start_s")), float(item.get("end_s"))
                except (TypeError, ValueError):
                    raise ReviewError("校订时间格式错误") from None
                if start < 0 or end <= start or (child_duration and end > child_duration + 0.01):
                    raise ReviewError("校订时间超出分 P 时长")
                source_text = self._norm(item.get("asr") or "")
                actual = self._norm(self._segments_for(transcript, child_page, start, end))
                if not source_text or source_text not in actual:
                    raise ReviewError("校订原句无法对应文稿")
            clips = record.get("clips") or []
            if not isinstance(clips, list):
                raise ReviewError("抽听片段格式错误")
            for clip in clips:
                if not isinstance(clip, dict) or clip.get("result") not in {"material", "match", "missing"}:
                    raise ReviewError("抽听片段判定非法")
                child_page = self._child_page(clip, int(record.get("page") or 1), pages)
                child_duration = pages.get(child_page) or duration
                try:
                    start, end = float(clip.get("start_s")), float(clip.get("end_s"))
                except (TypeError, ValueError):
                    raise ReviewError("抽听片段时间格式错误") from None
                if start < 0 or end <= start or (child_duration and end > child_duration + 0.01):
                    raise ReviewError("抽听片段超出分 P 时长")
        else:
            raise ReviewError("未知复核类型")

    def _event(self, run_id: str, payload: dict) -> None:
        run_dir = self._run_dir(run_id)
        path = run_dir / "reviews" / "events.jsonl"
        try:
            path.parent.resolve().relative_to(run_dir)
        except ValueError:
            raise ReviewError("复核路径越界") from None
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {"ts": now_iso(), **payload}
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def write_metrics(self, run_id: str, payload: dict) -> None:
        with self.run_lock(run_id):
            run_dir = self._run_dir(run_id)
            path = run_dir / "a8l.json"
            try:
                path.parent.resolve().relative_to(run_dir)
            except ValueError:
                raise ReviewError("复核路径越界") from None
            run_dir.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, path)

    def quality_effective(self, language: dict | None, quality: dict | None) -> bool:
        if not language or not quality:
            return False
        classification = str(language.get("classification") or "")
        if classification not in {"L", "M"}:
            return False
        if str(quality.get("classification") or "") != classification:
            return False
        if int(quality.get("page") or 1) != int(language.get("page") or 1):
            return False
        return int(quality.get("language_revision") or 0) == int(language.get("revision") or 0)

    def summary(self, run_id: str, run_path: Path, videos: list[dict]) -> list[dict]:
        rows = []
        for video in videos:
            bvid = str(video.get("bvid") or "")
            language = self.latest(run_id, "language", bvid)
            quality = self.latest(run_id, "transcript", bvid)
            effective = self.quality_effective(language, quality)
            rows.append({
                "bvid": bvid, "rank": video.get("rank"), "title": video.get("title") or "",
                "language": language, "quality": quality,
                "quality_effective": effective,
                "quality_current_status": (quality.get("status") if effective else "pending"),
                "language_stale": bool(language and self._is_stale(run_path, language)),
                "quality_stale": bool(quality and self._is_stale(run_path, quality)),
            })
        return rows
