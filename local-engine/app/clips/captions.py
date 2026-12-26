"""Pembuatan, validasi, split/merge, dan serialisasi caption (waktu relatif terhadap awal klip)."""
from __future__ import annotations

import re

from app.core.errors import ValidationAppError

MAX_TEXT_LENGTH = 300
OVERLAP_TOLERANCE = 0.002
MIN_CAPTION_DURATION = 0.05


# ------------------------------------------------------------------ generate


def _split_words(words: list[str], max_words: int, max_chars: int) -> list[str]:
    chunks: list[list[str]] = []
    current: list[str] = []
    length = 0
    for word in words:
        extra = len(word) + (1 if current else 0)
        if current and (len(current) >= max_words or length + extra > max_chars):
            chunks.append(current)
            current = [word]
            length = len(word)
        else:
            current.append(word)
            length += extra
    if current:
        chunks.append(current)
    return [" ".join(chunk) for chunk in chunks]


def _words_for_range(words: list[tuple[float, float, str]] | None, clip_start: float, chunk_start: float, chunk_end: float) -> list[dict]:
    """Ambil kata transkrip (waktu absolut video) yang berada di dalam rentang caption (relatif klip)."""
    if not words:
        return []
    abs_start = clip_start + chunk_start
    abs_end = clip_start + chunk_end
    result: list[dict] = []
    for word_start, word_end, word_text in words:
        midpoint = (word_start + word_end) / 2
        if midpoint < abs_start - 0.03 or midpoint >= abs_end + 0.03:
            continue
        local_start = round(max(chunk_start, word_start - clip_start), 3)
        local_end = round(min(chunk_end, word_end - clip_start), 3)
        if local_end < local_start:
            local_end = local_start
        result.append({"start_time": local_start, "end_time": local_end, "word": word_text})
    return result


def generate_captions(
    segments: list[tuple[float, float, str]],
    clip_start: float,
    clip_end: float,
    *,
    max_words: int = 8,
    max_chars: int = 48,
    max_items: int = 500,
    words: list[tuple[float, float, str]] | None = None,
) -> list[dict]:
    """Buat caption dari segmen transkrip untuk rentang klip [clip_start, clip_end]."""
    clip_duration = clip_end - clip_start
    if clip_duration <= 0:
        return []
    items: list[dict] = []
    for seg_start, seg_end, text in sorted(segments, key=lambda s: (s[0], s[1])):
        start = max(float(seg_start), float(clip_start))
        end = min(float(seg_end), float(clip_end))
        if end <= start:
            continue
        seg_words = (text or "").split()
        if not seg_words:
            continue
        chunks = _split_words(seg_words, max_words=max(1, max_words), max_chars=max(4, max_chars))
        total_chars = sum(len(chunk) for chunk in chunks) or 1
        local_start = start - clip_start
        local_end = end - clip_start
        span = local_end - local_start
        cursor = local_start
        for index, chunk in enumerate(chunks):
            if index == len(chunks) - 1:
                chunk_end = local_end
            else:
                chunk_end = min(local_end, cursor + span * (len(chunk) / total_chars))
            chunk_start = round(cursor, 3)
            chunk_end = round(max(chunk_end, chunk_start + MIN_CAPTION_DURATION), 3)
            chunk_end = min(round(clip_duration, 3), chunk_end)
            if chunk_start >= clip_duration or chunk_end - chunk_start < MIN_CAPTION_DURATION:
                break
            item = {"start_time": chunk_start, "end_time": chunk_end, "text": chunk}
            mapped = _words_for_range(words, clip_start, chunk_start, chunk_end)
            if mapped:
                item["words"] = mapped
            items.append(item)
            cursor = chunk_end
            if len(items) >= max_items:
                return items
    return items


def adjust_captions_for_range(items: list[dict], old_start: float, new_start: float, new_duration: float) -> list[dict]:
    """Geser & potong caption (beserta kata-katanya) saat start/end klip diubah. `edited` dipertahankan."""
    delta = old_start - new_start
    adjusted: list[dict] = []
    for item in items:
        start = max(0.0, float(item["start_time"]) + delta)
        end = min(float(new_duration), float(item["end_time"]) + delta)
        if end - start < MIN_CAPTION_DURATION:
            continue
        shifted = {**item, "start_time": round(start, 3), "end_time": round(end, 3)}
        if item.get("words"):
            shifted_words = []
            for word in item["words"]:
                word_start = max(0.0, float(word["start_time"]) + delta)
                word_end = min(float(new_duration), float(word["end_time"]) + delta)
                if word_end >= word_start:
                    shifted_words.append({**word, "start_time": round(word_start, 3), "end_time": round(word_end, 3)})
            shifted["words"] = shifted_words
        adjusted.append(shifted)
    adjusted.sort(key=lambda c: (c["start_time"], c["end_time"]))
    return adjusted


def validate_captions(items: list[dict], clip_duration: float, *, max_items: int = 500) -> list[dict]:
    """Validasi daftar caption: urutan, rentang, tidak overlap, teks tidak kosong."""
    if len(items) > max_items:
        raise ValidationAppError("INVALID_CAPTIONS", f"Maksimal {max_items} caption per klip.")
    normalized: list[dict] = []
    errors: list[str] = []
    previous_end = -1.0
    last_start = -1.0
    limit = round(float(clip_duration) + 0.001, 3)
    for index, item in enumerate(items):
        try:
            start = float(item["start_time"])
            end = float(item["end_time"])
            raw_text = str(item["text"])
            text = "\n".join(" ".join(line.split()) for line in raw_text.splitlines() if line.strip())
        except (KeyError, TypeError, ValueError):
            errors.append(f"Item {index}: format caption tidak valid.")
            continue
        if not text:
            errors.append(f"Item {index}: teks caption kosong.")
        elif len(text) > MAX_TEXT_LENGTH:
            errors.append(f"Item {index}: teks lebih dari {MAX_TEXT_LENGTH} karakter.")
        if start < 0 or start >= end:
            errors.append(f"Item {index}: waktu mulai harus ≥ 0 dan lebih kecil dari waktu selesai.")
        if end > limit:
            errors.append(f"Item {index}: waktu selesai melebihi durasi klip ({limit:.2f} dtk).")
        if start < last_start - OVERLAP_TOLERANCE:
            errors.append(f"Item {index}: caption harus terurut berdasarkan waktu mulai.")
        if start < previous_end - OVERLAP_TOLERANCE:
            errors.append(f"Item {index}: caption tidak boleh overlap dengan caption sebelumnya.")
        last_start = start
        previous_end = max(previous_end, end)
        normalized.append({"start_time": round(start, 3), "end_time": round(end, 3), "text": text})
    if errors:
        raise ValidationAppError("INVALID_CAPTIONS", "Data caption tidak valid.", {"errors": errors[:10]})
    return normalized


# ------------------------------------------------------------------ split & merge


def split_caption(item: dict, split_time: float) -> tuple[dict, dict]:
    """Pecah satu caption di `split_time` (relatif klip). Kata-kata dibagi sesuai waktu."""
    start, end = float(item["start_time"]), float(item["end_time"])
    if not (start + MIN_CAPTION_DURATION <= split_time <= end - MIN_CAPTION_DURATION):
        raise ValidationAppError("INVALID_SPLIT_TIME", "Waktu split harus berada di dalam caption (bukan di tepi).")
    words = list(item.get("words") or [])
    left_words = [w for w in words if (float(w["start_time"]) + float(w["end_time"])) / 2 < split_time]
    right_words = [w for w in words if w not in left_words]
    if words and left_words and right_words:
        left_text = " ".join(str(w["word"]) for w in left_words)
        right_text = " ".join(str(w["word"]) for w in right_words)
    else:
        tokens = str(item["text"]).split()
        if len(tokens) < 2:
            raise ValidationAppError("CAPTION_TOO_SHORT", "Teks caption terlalu pendek untuk dipecah.")
        ratio = (split_time - start) / max(end - start, 1e-6)
        cut = min(len(tokens) - 1, max(1, round(len(tokens) * ratio)))
        left_text = " ".join(tokens[:cut])
        right_text = " ".join(tokens[cut:])
        half = (len(left_words) + len(right_words)) // 2
        left_words, right_words = words[:half], words[half:]
    left = {"start_time": round(start, 3), "end_time": round(float(split_time), 3), "text": left_text, "words": left_words, "edited": True}
    right = {"start_time": round(float(split_time), 3), "end_time": round(end, 3), "text": right_text, "words": right_words, "edited": True}
    return left, right


def merge_caption_items(first: dict, second: dict) -> dict:
    """Gabungkan dua caption berurutan menjadi satu."""
    if float(second["start_time"]) < float(first["start_time"]):
        first, second = second, first
    if float(second["start_time"]) < float(first["end_time"]) - OVERLAP_TOLERANCE:
        raise ValidationAppError("CAPTION_OVERLAP", "Caption yang digabung tidak boleh overlap.")
    text = f"{first['text']} {second['text']}".strip()
    words: list[dict] = []
    first_words, second_words = list(first.get("words") or []), list(second.get("words") or [])
    joined_words = " ".join(str(w["word"]) for w in first_words + second_words).strip()
    # Kata-kata hanya dipertahankan bila teks gabungan cocok dengan kata-kata asli (belum diedit manual).
    if (first_words or second_words) and " ".join(joined_words.split()).lower() == " ".join(text.split()).lower():
        words = first_words + second_words
    return {
        "start_time": round(float(first["start_time"]), 3),
        "end_time": round(float(second["end_time"]), 3),
        "text": text,
        "words": words,
        "edited": True,
    }


# ------------------------------------------------------------------ SRT / VTT


def _format_srt_time(seconds: float) -> str:
    millis = int(round(max(0.0, float(seconds)) * 1000))
    hours, rem = divmod(millis, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _format_vtt_time(seconds: float) -> str:
    return _format_srt_time(seconds).replace(",", ".")


def serialize_srt(items: list[dict]) -> str:
    blocks = []
    for index, item in enumerate(items, start=1):
        text = str(item["text"]).strip()
        blocks.append(f"{index}\n{_format_srt_time(item['start_time'])} --> {_format_srt_time(item['end_time'])}\n{text}\n")
    return "\n".join(blocks)


def serialize_vtt(items: list[dict]) -> str:
    blocks = ["WEBVTT\n"]
    for item in items:
        blocks.append(f"{_format_vtt_time(item['start_time'])} --> {_format_vtt_time(item['end_time'])}\n{str(item['text']).strip()}\n")
    return "\n".join(blocks)


_TIME_TOKEN = re.compile(r"^(?:(\d{1,3}):)?(\d{1,2}):(\d{2})[,.](\d{1,3})$")
_TAG_RE = re.compile(r"<[^>]+>")


def _parse_time(token: str) -> float:
    match = _TIME_TOKEN.match(token.strip())
    if not match:
        raise ValidationAppError("INVALID_SUBTITLE_TIMESTAMP", f"Timestamp tidak valid: {token}")
    hours = int(match.group(1) or 0)
    minutes, seconds, millis = int(match.group(2)), int(match.group(3)), match.group(4)
    if minutes >= 60 or seconds >= 60:
        raise ValidationAppError("INVALID_SUBTITLE_TIMESTAMP", f"Timestamp tidak valid: {token}")
    millis_value = int(millis.ljust(3, "0")[:3])
    return hours * 3600 + minutes * 60 + seconds + millis_value / 1000.0


def parse_subtitles(text: str) -> list[dict]:
    """Parse isi file SRT atau VTT menjadi daftar {start_time, end_time, text} (waktu relatif)."""
    if not isinstance(text, str) or not text.strip():
        raise ValidationAppError("INVALID_SUBTITLE_FILE", "File subtitle kosong.")
    normalized = text.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    items: list[dict] = []
    for block in re.split(r"\n\s*\n", normalized):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        head = lines[0].upper()
        if head.startswith("WEBVTT") or head.startswith("NOTE") or head.startswith("STYLE") or head.startswith("REGION"):
            if len(lines) == 1 or not any("-->" in line for line in lines):
                continue
        timing_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing_index is None:
            continue
        left, _, right = lines[timing_index].partition("-->")
        right = right.strip().split(" ")[0] if right.strip() else ""
        start, end = _parse_time(left.strip()), _parse_time(right)
        if end <= start:
            raise ValidationAppError("INVALID_SUBTITLE_TIMESTAMP", "Waktu selesai harus lebih besar dari waktu mulai.")
        text_lines = [_TAG_RE.sub("", line).strip() for line in lines[timing_index + 1:]]
        cue_text = " ".join(part for part in text_lines if part).strip()
        if not cue_text:
            continue
        items.append({"start_time": round(start, 3), "end_time": round(end, 3), "text": cue_text})
    if not items:
        raise ValidationAppError("INVALID_SUBTITLE_FILE", "Tidak ada cue subtitle yang dapat dibaca (format SRT/VTT).")
    return items
