"""Geometri crop untuk Smart Crop (9:16, 1:1, 16:9). Fungsi murni, mudah diuji."""
from __future__ import annotations

from app.core.errors import ValidationAppError

# (lebar, tinggi) kanvas output yang direkomendasikan per rasio
ASPECT_RATIOS: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "16:9": (1920, 1080),
}


def target_dimensions(aspect_ratio: str) -> tuple[int, int]:
    try:
        return ASPECT_RATIOS[aspect_ratio]
    except KeyError as exc:
        raise ValidationAppError(
            "UNSUPPORTED_ASPECT_RATIO",
            f"Rasio '{aspect_ratio}' tidak didukung. Pilihan: {', '.join(ASPECT_RATIOS)}.",
        ) from exc


def target_ratio(aspect_ratio: str) -> float:
    width, height = target_dimensions(aspect_ratio)
    return width / height


def _even(value: float) -> int:
    rounded = int(round(value))
    rounded -= rounded % 2
    return max(2, rounded)


def crop_size(src_w: int, src_h: int, aspect_ratio: str) -> tuple[int, int]:
    """Ukuran area crop terbesar dengan rasio target yang muat di dalam frame sumber."""
    if src_w < 2 or src_h < 2:
        raise ValidationAppError("INVALID_SOURCE_SIZE", "Resolusi video sumber tidak valid.")
    ratio = target_ratio(aspect_ratio)
    if src_w / src_h > ratio:
        crop_h = src_h
        crop_w = _even(src_h * ratio)
    else:
        crop_w = src_w
        crop_h = _even(src_w / ratio)
    crop_w = min(crop_w, src_w - (src_w % 2))
    crop_h = min(crop_h, src_h - (src_h % 2))
    return max(2, crop_w), max(2, crop_h)


def clamp_top_left(x: float, y: float, crop_w: int, crop_h: int, src_w: int, src_h: int) -> tuple[int, int]:
    max_x = max(0, src_w - crop_w)
    max_y = max(0, src_h - crop_h)
    return int(round(min(max_x, max(0.0, x)))), int(round(min(max_y, max(0.0, y))))


def _base(aspect_ratio: str, src_w: int, src_h: int) -> dict:
    crop_w, crop_h = crop_size(src_w, src_h, aspect_ratio)
    return {
        "aspect_ratio": aspect_ratio,
        "source_width": int(src_w),
        "source_height": int(src_h),
        "crop_width": crop_w,
        "crop_height": crop_h,
    }


def center_plan(
    aspect_ratio: str,
    src_w: int,
    src_h: int,
    *,
    fallback_reason: str | None = None,
    frames_analyzed: int = 0,
    sample_fps: float | None = None,
    detector: str | None = None,
) -> dict:
    base = _base(aspect_ratio, src_w, src_h)
    x = max(0, (src_w - base["crop_width"]) // 2)
    y = max(0, (src_h - base["crop_height"]) // 2)
    plan = {
        **base,
        "mode": "center",
        "face_focus": False,
        "faces_found": 0,
        "frames_analyzed": frames_analyzed,
        "sample_fps": sample_fps,
        "fallback_reason": fallback_reason,
        "detector": detector,
        "keyframes": [{"time": 0.0, "x": x, "y": y}],
    }
    return plan


def build_face_plan(
    aspect_ratio: str,
    src_w: int,
    src_h: int,
    smoothed: list[tuple[float, float, float]],
    *,
    sample_fps: float,
    frames_analyzed: int,
    faces_found: int,
    detector: str | None = None,
) -> dict:
    """Bangun rencana crop `face` dari fokus ternormalisasi yang sudah dihaluskan."""
    base = _base(aspect_ratio, src_w, src_h)
    crop_w, crop_h = base["crop_width"], base["crop_height"]
    keyframes = []
    for t, fx, fy in smoothed:
        x, y = clamp_top_left(fx * src_w - crop_w / 2, fy * src_h - crop_h / 2, crop_w, crop_h, src_w, src_h)
        keyframes.append({"time": round(float(t), 3), "x": x, "y": y})
    if not keyframes:
        return center_plan(
            aspect_ratio, src_w, src_h,
            fallback_reason="no_faces_detected", frames_analyzed=frames_analyzed,
            sample_fps=sample_fps, detector=detector,
        )
    return {
        **base,
        "mode": "face",
        "face_focus": True,
        "faces_found": faces_found,
        "frames_analyzed": frames_analyzed,
        "sample_fps": sample_fps,
        "fallback_reason": None,
        "detector": detector,
        "keyframes": keyframes,
    }


def crop_at(plan: dict | None, t: float) -> tuple[int, int, int, int]:
    """Posisi crop (x, y, crop_w, crop_h) pada waktu relatif `t` detik.

    Jika rencana kosong, dipakai crop tengah. Interpolasi linear antar keyframe,
    di-clamp ke batas frame sumber.
    """
    if not plan or not plan.get("keyframes"):
        return 0, 0, 0, 0
    crop_w = int(plan["crop_width"])
    crop_h = int(plan["crop_height"])
    src_w = int(plan["source_width"])
    src_h = int(plan["source_height"])
    keyframes = sorted(plan["keyframes"], key=lambda k: float(k["time"]))
    if len(keyframes) == 1 or t <= float(keyframes[0]["time"]):
        x, y = float(keyframes[0]["x"]), float(keyframes[0]["y"])
    elif t >= float(keyframes[-1]["time"]):
        x, y = float(keyframes[-1]["x"]), float(keyframes[-1]["y"])
    else:
        x, y = float(keyframes[0]["x"]), float(keyframes[0]["y"])
        for previous, current in zip(keyframes, keyframes[1:]):
            t0, t1 = float(previous["time"]), float(current["time"])
            if t0 <= t <= t1:
                ratio = 0.0 if t1 <= t0 else (t - t0) / (t1 - t0)
                x = float(previous["x"]) + (float(current["x"]) - float(previous["x"])) * ratio
                y = float(previous["y"]) + (float(current["y"]) - float(previous["y"])) * ratio
                break
    cx, cy = clamp_top_left(x, y, crop_w, crop_h, src_w, src_h)
    return cx, cy, crop_w, crop_h


def plan_brief(plan: dict | None) -> dict | None:
    """Ringkasan rencana crop untuk UI (tanpa daftar keyframe penuh)."""
    if not plan:
        return None
    return {
        "mode": plan.get("mode", "center"),
        "aspect_ratio": plan.get("aspect_ratio"),
        "source_width": plan.get("source_width"),
        "source_height": plan.get("source_height"),
        "crop_width": plan.get("crop_width"),
        "crop_height": plan.get("crop_height"),
        "frames_analyzed": plan.get("frames_analyzed", 0),
        "faces_found": plan.get("faces_found", 0),
        "keyframe_count": len(plan.get("keyframes") or []),
        "fallback_reason": plan.get("fallback_reason"),
        "detector": plan.get("detector"),
    }
