"""Preset output rendering (PHASE 6)."""
from __future__ import annotations

from dataclasses import dataclass

from app.core.errors import ValidationAppError


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    width: int
    height: int
    aspect_ratio: str


PRESETS: dict[str, Preset] = {
    "tiktok": Preset("tiktok", "TikTok / Reels / Shorts", 1080, 1920, "9:16"),
    "square": Preset("square", "Square", 1080, 1080, "1:1"),
    "landscape": Preset("landscape", "Landscape", 1920, 1080, "16:9"),
}

ASPECT_TO_PRESET: dict[str, str] = {"9:16": "tiktok", "1:1": "square", "16:9": "landscape"}


def default_preset_for_aspect(aspect_ratio: str) -> str:
    try:
        return ASPECT_TO_PRESET[aspect_ratio]
    except KeyError as exc:
        raise ValidationAppError("UNSUPPORTED_ASPECT_RATIO", f"Rasio '{aspect_ratio}' tidak didukung.") from exc


def resolve_preset(clip_aspect_ratio: str, requested: str | None = None) -> Preset:
    """Pilih preset; preset yang rasionya tidak cocok dengan clip ditolak."""
    key = (requested or "").strip().lower() or default_preset_for_aspect(clip_aspect_ratio)
    preset = PRESETS.get(key)
    if preset is None:
        raise ValidationAppError("INVALID_PRESET", f"Preset '{requested}' tidak dikenal. Pilihan: {', '.join(PRESETS)}.")
    if preset.aspect_ratio != clip_aspect_ratio:
        raise ValidationAppError(
            "PRESET_ASPECT_MISMATCH",
            f"Preset {preset.key} ({preset.width}×{preset.height}, rasio {preset.aspect_ratio}) tidak cocok dengan rasio clip {clip_aspect_ratio}. "
            "Ganti rasio clip di Clip Editor terlebih dahulu.",
        )
    return preset


def presets_to_list() -> list[dict]:
    return [
        {"key": p.key, "label": p.label, "width": p.width, "height": p.height, "aspect_ratio": p.aspect_ratio}
        for p in PRESETS.values()
    ]
