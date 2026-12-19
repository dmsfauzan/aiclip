"""Parsing output LLM + validasi ketat + snapping ke batas segmen."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from app.clip_detection.windowing import SegmentView, TranscriptWindow


class OutputParseError(ValueError):
    """Output AI tidak dapat diubah menjadi kandidat yang valid."""


@dataclass(frozen=True)
class DraftCandidate:
    title: str
    hook: str
    reason: str
    score: float
    start_time: float
    end_time: float
    duration: float
    transcript_text: str
    segment_start_index: int
    segment_end_index: int


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)

_START_KEYS = ("segment_start_index", "start_segment_index", "start_index", "from_index", "segment_start")
_END_KEYS = ("segment_end_index", "end_segment_index", "end_index", "to_index", "segment_end")
_START_TIME_KEYS = ("start_time", "start")
_END_TIME_KEYS = ("end_time", "end")


def extract_json(text: str) -> Any:
    """Ambil nilai JSON pertama yang valid dari output LLM (toleran code fence/teks)."""
    if not isinstance(text, str) or not text.strip():
        raise OutputParseError("Output AI kosong.")
    candidates: list[str] = []
    for match in _FENCE_RE.finditer(text):
        candidates.append(match.group(1).strip())
    candidates.append(text.strip())
    decoder = json.JSONDecoder()
    for source in candidates:
        try:
            return json.loads(source)
        except (json.JSONDecodeError, ValueError):
            pass
        for pos, char in enumerate(source):
            if char not in "{[":
                continue
            try:
                value, _end = decoder.raw_decode(source[pos:])
                if isinstance(value, (dict, list)):
                    return value
            except json.JSONDecodeError:
                continue
    raise OutputParseError("Output AI bukan JSON yang valid.")


def _first_number(item: dict, keys: tuple[str, ...]) -> float | None:
    for key in keys:
        if key in item and item[key] is not None and not isinstance(item[key], bool):
            try:
                return float(item[key])
            except (TypeError, ValueError):
                continue
    return None


def _resolve_indices(raw: dict, window: TranscriptWindow) -> tuple[int, int] | None:
    start = _first_number(raw, _START_KEYS)
    end = _first_number(raw, _END_KEYS)
    by_index = window.segments
    if start is not None and end is not None:
        return int(start), int(end)
    # Fallback: model mengirim waktu (detik) alih-alih indeks.
    start_t = _first_number(raw, _START_TIME_KEYS)
    end_t = _first_number(raw, _END_TIME_KEYS)
    if start_t is None or end_t is None:
        return None
    first, last = by_index[0], by_index[-1]
    if end_t <= first.start_time or start_t >= last.end_time:
        return None
    s_idx = next((s.index for s in by_index if s.start_time <= start_t < s.end_time), first.index)
    e_idx = next((s.index for s in reversed(by_index) if s.start_time < end_t <= s.end_time), last.index)
    return s_idx, e_idx


def fit_to_target(
    segments: tuple[SegmentView, ...],
    start_index: int,
    end_index: int,
    target_min: float,
    target_max: float,
    tolerance: float,
) -> tuple[int, int] | None:
    """Sesuaikan rentang segmen agar masuk target durasi (tetap di batas segmen).

    Mengembalikan (start_index, end_index) atau None bila mustahil.
    """
    positions = {s.index: pos for pos, s in enumerate(segments)}
    if start_index not in positions or end_index not in positions:
        return None
    lo_pos, hi_pos = positions[start_index], positions[end_index]
    if lo_pos > hi_pos:
        lo_pos, hi_pos = hi_pos, lo_pos
    tolerance = min(0.5, max(0.0, tolerance))
    accept_min = target_min * (1 - tolerance)
    accept_max = target_max * (1 + tolerance)

    def duration(a: int, b: int) -> float:
        return segments[b].end_time - segments[a].start_time

    # Terlalu panjang → potong dari akhir, lalu dari awal.
    guard = len(segments) + 2
    while duration(lo_pos, hi_pos) > accept_max and hi_pos > lo_pos and guard > 0:
        if duration(lo_pos, hi_pos - 1) >= accept_min:
            hi_pos -= 1
        else:
            break
        guard -= 1
    guard = len(segments) + 2
    while duration(lo_pos, hi_pos) > accept_max and hi_pos > lo_pos and guard > 0:
        if duration(lo_pos + 1, hi_pos) >= accept_min:
            lo_pos += 1
        else:
            break
        guard -= 1

    # Terlalu pendek → perpanjang ke depan, lalu ke belakang.
    guard = len(segments) + 2
    while duration(lo_pos, hi_pos) < accept_min and guard > 0:
        if hi_pos + 1 < len(segments) and duration(lo_pos, hi_pos + 1) <= accept_max:
            hi_pos += 1
        elif lo_pos - 1 >= 0 and duration(lo_pos - 1, hi_pos) <= accept_max:
            lo_pos -= 1
        else:
            break
        guard -= 1

    final = duration(lo_pos, hi_pos)
    if accept_min <= final <= accept_max and final > 0:
        return segments[lo_pos].index, segments[hi_pos].index
    return None


def _clamp_text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())[:limit]


def _format_ts(seconds: float) -> str:
    total = int(max(0, seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


def _fallback_title(start: float, end: float) -> str:
    return f"Klip {_format_ts(start)}–{_format_ts(end)}"


def parse_candidates(
    text: str,
    window: TranscriptWindow,
    *,
    target_min: float,
    target_max: float,
    tolerance: float = 0.2,
    max_candidates: int = 3,
) -> tuple[list[DraftCandidate], int]:
    """Ubah output LLM menjadi DraftCandidate tervalidasi.

    Mengembalikan (kandidat_valid, jumlah_item_ditolak).
    Melempar OutputParseError bila struktur JSON tidak dapat diterima sama sekali.
    """
    data = extract_json(text)
    if isinstance(data, dict):
        raw_items = data.get("candidates")
        if raw_items is None:
            raw_items = []
    elif isinstance(data, list):
        raw_items = data
    else:
        raise OutputParseError("JSON tidak berisi objek kandidat.")
    if not isinstance(raw_items, list):
        raise OutputParseError("Field 'candidates' harus berupa array.")

    positions = {s.index: s for s in window.segments}
    accepted: list[DraftCandidate] = []
    rejected = 0
    for raw in raw_items:
        if not isinstance(raw, dict):
            rejected += 1
            continue
        indices = _resolve_indices(raw, window)
        if indices is None:
            rejected += 1
            continue
        start_idx, end_idx = indices
        if start_idx not in positions or end_idx not in positions:
            rejected += 1  # indeks di luar window
            continue
        if start_idx > end_idx:
            start_idx, end_idx = end_idx, start_idx
        fitted = fit_to_target(window.segments, start_idx, end_idx, target_min, target_max, tolerance)
        if fitted is None:
            rejected += 1
            continue
        start_idx, end_idx = fitted
        start_time = positions[start_idx].start_time
        end_time = positions[end_idx].end_time
        duration = round(end_time - start_time, 3)
        transcript_text = " ".join(positions[i].text.strip() for i in range(start_idx, end_idx + 1) if i in positions)
        if not transcript_text:
            rejected += 1
            continue
        try:
            score = float(raw.get("score", 0) or 0)
        except (TypeError, ValueError):
            score = 0.0
        score = round(min(100.0, max(0.0, score)), 1)
        title = _clamp_text(raw.get("title"), 140) or _fallback_title(start_time, end_time)
        accepted.append(
            DraftCandidate(
                title=title,
                hook=_clamp_text(raw.get("hook"), 300),
                reason=_clamp_text(raw.get("reason"), 500),
                score=score,
                start_time=round(start_time, 3),
                end_time=round(end_time, 3),
                duration=duration,
                transcript_text=transcript_text,
                segment_start_index=start_idx,
                segment_end_index=end_idx,
            )
        )
    accepted.sort(key=lambda c: c.score, reverse=True)
    return accepted[:max_candidates], rejected
