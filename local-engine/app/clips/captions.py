"""Pembuatan & validasi caption dari transkrip (fungsi murni).

Waktu caption selalu RELATIF terhadap awal klip (0 .. durasi klip).
"""
from __future__ import annotations

from app.core.errors import ValidationAppError

MAX_TEXT_LENGTH = 300
OVERLAP_TOLERANCE = 0.002
MIN_CAPTION_DURATION = 0.05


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


def generate_captions(
    segments: list[tuple[float, float, str]],
    clip_start: float,
    clip_end: float,
    *,
    max_words: int = 8,
    max_chars: int = 48,
    max_items: int = 500,
) -> list[dict]:
    """Buat caption dari segmen transkrip video untuk rentang klip [clip_start, clip_end]."""
    clip_duration = clip_end - clip_start
    if clip_duration <= 0:
        return []
    items: list[dict] = []
    for seg_start, seg_end, text in sorted(segments, key=lambda s: (s[0], s[1])):
        start = max(float(seg_start), float(clip_start))
        end = min(float(seg_end), float(clip_end))
        if end <= start:
            continue
        words = (text or "").split()
        if not words:
            continue
        chunks = _split_words(words, max_words=max(1, max_words), max_chars=max(4, max_chars))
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
            items.append({"start_time": chunk_start, "end_time": chunk_end, "text": chunk})
            cursor = chunk_end
            if len(items) >= max_items:
                return items
    return items


def adjust_captions_for_range(items: list[dict], old_start: float, new_start: float, new_duration: float) -> list[dict]:
    """Geser & potong caption saat start/end klip diubah. `edited` dipertahankan."""
    delta = old_start - new_start
    adjusted: list[dict] = []
    for item in items:
        start = max(0.0, float(item["start_time"]) + delta)
        end = min(float(new_duration), float(item["end_time"]) + delta)
        if end - start < MIN_CAPTION_DURATION:
            continue
        adjusted.append({
            **item,
            "start_time": round(start, 3),
            "end_time": round(end, 3),
        })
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
            text = " ".join(str(item["text"]).split())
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
