"""Sliding window transkrip untuk analisis kontekstual (PHASE 4)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SegmentView:
    index: int
    start_time: float
    end_time: float
    text: str


@dataclass(frozen=True)
class TranscriptWindow:
    index: int
    segments: tuple[SegmentView, ...]

    @property
    def start_time(self) -> float:
        return self.segments[0].start_time

    @property
    def end_time(self) -> float:
        return self.segments[-1].end_time

    @property
    def first_index(self) -> int:
        return self.segments[0].index

    @property
    def last_index(self) -> int:
        return self.segments[-1].index


def build_windows(
    segments: list[SegmentView],
    window_seconds: float = 90.0,
    overlap_ratio: float = 0.25,
) -> list[TranscriptWindow]:
    """Kelompokkan segmen menjadi window ±`window_seconds` dengan overlap.

    - Batas window selalu jatuh di batas segmen (tidak memotong kalimat).
    - Segmen yang lebih panjang dari window menjadi window sendiri.
    - Window berikutnya mulai dari segmen yang berada di area overlap ekor
      window sebelumnya sehingga konteks percakapan tetap tersambung.
    """
    ordered = sorted(segments, key=lambda s: (s.start_time, s.end_time, s.index))
    n = len(ordered)
    if n == 0:
        return []
    window_seconds = max(10.0, float(window_seconds))
    overlap_ratio = min(0.5, max(0.0, float(overlap_ratio)))
    overlap = window_seconds * overlap_ratio

    windows: list[TranscriptWindow] = []
    i = 0
    while i < n:
        window_start = ordered[i].start_time
        j = i
        while j < n:
            end = ordered[j].end_time
            if j > i and end - window_start > window_seconds:
                break
            j += 1
        chunk = tuple(ordered[i:j])
        windows.append(TranscriptWindow(index=len(windows), segments=chunk))
        if j >= n:
            break
        window_end = ordered[j - 1].end_time
        # Mulai window berikutnya pada segmen pertama yang masih berada di area overlap.
        next_i = j - 1  # minimal maju satu segmen dari ujung (jaminan progres)
        if overlap > 0:
            for k in range(i + 1, j):
                if ordered[k].end_time > window_end - overlap:
                    next_i = k
                    break
        i = max(i + 1, next_i)
    return windows
