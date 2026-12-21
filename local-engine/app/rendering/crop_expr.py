"""Ekspresi crop beranimasi FFmpeg dari keyframe fokus (PHASE 6).

FFmpeg mengevaluasi x/y filter crop per frame; `t` adalah waktu relatif terhadap
awal klip (setelah -ss), sama seperti waktu keyframe di `clips.crop_data`.
"""
from __future__ import annotations

import math

MAX_KEYS_IN_EXPRESSION = 40
DEFAULT_TOLERANCE_PX = 3.0


def _point_line_distance(t: float, x: float, y: float, t0: float, x0: float, y0: float, t1: float, x1: float, y1: float) -> float:
    if t1 <= t0:
        return math.hypot(x - x0, y - y0)
    ratio = min(1.0, max(0.0, (t - t0) / (t1 - t0)))
    return max(abs(x - (x0 + (x1 - x0) * ratio)), abs(y - (y0 + (y1 - y0) * ratio)))


def _rdp(points: list[dict], start: int, end: int, tolerance: float, keep: list[bool]) -> None:
    if end <= start + 1:
        return
    a, b = points[start], points[end]
    worst_index, worst = -1, 0.0
    for i in range(start + 1, end):
        p = points[i]
        distance = _point_line_distance(
            float(p["time"]), float(p["x"]), float(p["y"]),
            float(a["time"]), float(a["x"]), float(a["y"]),
            float(b["time"]), float(b["x"]), float(b["y"]),
        )
        if distance > worst:
            worst, worst_index = distance, i
    if worst > tolerance and worst_index != -1:
        keep[worst_index] = True
        _rdp(points, start, worst_index, tolerance, keep)
        _rdp(points, worst_index, end, tolerance, keep)


def simplify_keyframes(keyframes: list[dict], tolerance: float = DEFAULT_TOLERANCE_PX) -> list[dict]:
    """Ramer–Douglas–Peucker pada (time, x, y): buang keyframe yang menyimpang < tolerance px."""
    points = sorted(keyframes, key=lambda k: float(k["time"]))
    if len(points) <= 2:
        return [dict(p) for p in points]
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    _rdp(points, 0, len(points) - 1, max(0.0, tolerance), keep)
    return [dict(p) for p, flag in zip(points, keep) if flag]


def prepare_crop_keys(keyframes: list[dict], tolerance: float = DEFAULT_TOLERANCE_PX, limit: int = MAX_KEYS_IN_EXPRESSION) -> list[dict]:
    """Simplifikasi adaptif sampai jumlah keyframe ≤ limit (fallback: sampling seragam)."""
    keys = simplify_keyframes(keyframes, tolerance)
    current_tolerance = tolerance
    while len(keys) > limit and current_tolerance < 5000:
        current_tolerance *= 2
        keys = simplify_keyframes(keyframes, current_tolerance)
    if len(keys) > limit:
        step = math.ceil(len(keys) / limit)
        keys = keys[::step] + ([keys[-1]] if (len(keys) - 1) % step != 0 else [])
    return keys


def _fmt(value: float) -> str:
    text = f"{value:.2f}"
    if text == "-0.00":
        return "0"
    return text.rstrip("0").rstrip(".") if "." in text else text


def build_axis_expression(keys: list[dict], field: str, max_value: float) -> str:
    """Ekspresi piecewise-linear FFmpeg untuk sumbu `x` atau `y`."""
    if not keys:
        return "0"
    ordered = sorted(keys, key=lambda k: float(k["time"]))
    max_value = max(0.0, float(max_value))
    if len(ordered) == 1:
        value = min(max_value, max(0.0, float(ordered[0][field])))
        return _fmt(value)

    def segment(i: int) -> str:
        t0, v0 = float(ordered[i]["time"]), min(max_value, max(0.0, float(ordered[i][field])))
        t1, v1 = float(ordered[i + 1]["time"]), min(max_value, max(0.0, float(ordered[i + 1][field])))
        span = max(t1 - t0, 1e-6)
        return f"({_fmt(v0)}+({_fmt(v1 - v0)})*(t-{_fmt(t0)})/{_fmt(span)})"

    last_value = min(max_value, max(0.0, float(ordered[-1][field])))
    expression = _fmt(last_value)
    for i in range(len(ordered) - 2, -1, -1):
        boundary = _fmt(float(ordered[i + 1]["time"]))
        expression = f"if(lt(t,{boundary}),{segment(i)},{expression})"
    return f"min(max({expression},0),{_fmt(max_value)})"
