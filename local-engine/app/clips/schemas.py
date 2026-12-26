"""Pydantic schema untuk Clip Editor (PHASE 5)."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

AspectRatio = Literal["9:16", "1:1", "16:9"]
CaptionPosition = Literal["top", "middle", "bottom"]
CropMode = Literal["center", "face"]
FillMode = Literal["crop", "blur"]

ALLOWED_FONTS = ["Arial", "Impact", "Segoe UI", "Verdana", "Tahoma", "Georgia", "Trebuchet MS"]
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
CaptionMode = Literal["normal", "word_highlight", "karaoke", "sentence", "speaker"]
CAPTION_MODES = ["normal", "word_highlight", "karaoke", "sentence", "speaker"]

DEFAULT_CAPTION_STYLE: dict = {
    "font_family": "Arial",
    "font_size": 56,
    "bold": True,
    "uppercase": False,
    "text_color": "#FFFFFF",
    "highlight_color": "#FFE600",
    "outline_color": "#000000",
    "outline_width": 3,
    "background_color": "#000000",
    "background_opacity": 0.0,
    "position": "bottom",
    "margin_v": 10,
}


class CaptionStyle(BaseModel):
    font_family: str = "Arial"
    font_size: int = Field(default=56, ge=24, le=120)
    bold: bool = True
    uppercase: bool = False
    text_color: str = "#FFFFFF"
    highlight_color: str = "#FFE600"
    outline_color: str = "#000000"
    outline_width: int = Field(default=3, ge=0, le=10)
    background_color: str = "#000000"
    background_opacity: float = Field(default=0.0, ge=0.0, le=1.0)
    position: CaptionPosition = "bottom"
    margin_v: int = Field(default=10, ge=3, le=30)

    @field_validator("font_family")
    @classmethod
    def check_font(cls, value: str) -> str:
        if value not in ALLOWED_FONTS:
            raise ValueError(f"Font tidak didukung. Pilihan: {', '.join(ALLOWED_FONTS)}.")
        return value

    @field_validator("text_color", "highlight_color", "outline_color", "background_color")
    @classmethod
    def check_hex(cls, value: str) -> str:
        value = value.strip()
        if not HEX_COLOR_RE.match(value):
            raise ValueError("Warna harus berformat hex #RRGGBB.")
        return value.upper()


class ClipCreate(BaseModel):
    source_video_id: str = Field(min_length=1, max_length=64)
    title: str | None = Field(default=None, max_length=200)
    start_time: float = Field(ge=0)
    end_time: float = Field(gt=0)


class ClipUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    start_time: float | None = Field(default=None, ge=0)
    end_time: float | None = Field(default=None, gt=0)
    aspect_ratio: AspectRatio | None = None
    caption_style: CaptionStyle | None = None
    crop_mode: CropMode | None = None
    fill_mode: FillMode | None = None
    caption_mode: CaptionMode | None = None
    caption_template_id: str | None = Field(default=None, max_length=32)
    audio_profile: "AudioProfile | None" = None
    headline: "HeadlineStyle | None" = None
    watermark: "WatermarkStyle | None" = None
    progress_bar: "ProgressBarStyle | None" = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Judul tidak boleh kosong.")
        return value


class CaptionItem(BaseModel):
    start_time: float = Field(ge=0)
    end_time: float = Field(gt=0)
    text: str = Field(min_length=1, max_length=300)

    @field_validator("text")
    @classmethod
    def clean_text(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("Teks caption tidak boleh kosong.")
        return cleaned


class CaptionsReplace(BaseModel):
    items: list[CaptionItem] = Field(default_factory=list, max_length=500)


class CaptionSplitRequest(BaseModel):
    split_time: float = Field(gt=0)


class CaptionMergeRequest(BaseModel):
    caption_ids: list[str] = Field(min_length=2, max_length=2)


DEFAULT_AUDIO_PROFILE: dict = {
    "normalize": False, "target_lufs": -14.0, "fade_in": 0.0, "fade_out": 0.0,
    "music_id": None, "music_volume_db": -18.0, "music_ducking": True, "music_loop": True,
}
DEFAULT_HEADLINE: dict = {
    "enabled": False, "text": "", "font_family": "Arial", "font_size": 64, "bold": True, "uppercase": False,
    "text_color": "#FFFFFF", "outline_color": "#000000", "outline_width": 4, "background_color": "#000000",
    "background_opacity": 0.0, "position": "top", "margin_v": 8,
}
DEFAULT_WATERMARK: dict = {
    "enabled": False, "asset_id": None, "position": "bottom-right", "opacity": 0.85, "width_percent": 16, "margin_percent": 4,
}
DEFAULT_PROGRESS_BAR: dict = {"enabled": False, "color": "#FFE600", "height": 10, "position": "bottom"}
WATERMARK_POSITIONS = ["top-left", "top-right", "bottom-left", "bottom-right"]
BAR_POSITIONS = ["top", "bottom"]


class AudioProfile(BaseModel):
    normalize: bool = False
    target_lufs: float = Field(default=-14.0, ge=-24.0, le=-8.0)
    fade_in: float = Field(default=0.0, ge=0.0, le=10.0)
    fade_out: float = Field(default=0.0, ge=0.0, le=10.0)
    music_id: str | None = Field(default=None, max_length=32)
    music_volume_db: float = Field(default=-18.0, ge=-40.0, le=0.0)
    music_ducking: bool = True
    music_loop: bool = True


class HeadlineStyle(BaseModel):
    enabled: bool = False
    text: str = Field(default="", max_length=160)
    font_family: str = "Arial"
    font_size: int = Field(default=64, ge=24, le=160)
    bold: bool = True
    uppercase: bool = False
    text_color: str = "#FFFFFF"
    outline_color: str = "#000000"
    outline_width: int = Field(default=4, ge=0, le=10)
    background_color: str = "#000000"
    background_opacity: float = Field(default=0.0, ge=0.0, le=1.0)
    position: CaptionPosition = "top"
    margin_v: int = Field(default=8, ge=3, le=30)

    @field_validator("text")
    @classmethod
    def clean_headline_text(cls, value: str) -> str:
        return " ".join(str(value).split())

    @field_validator("font_family")
    @classmethod
    def check_headline_font(cls, value: str) -> str:
        if value not in ALLOWED_FONTS:
            raise ValueError(f"Font tidak didukung. Pilihan: {', '.join(ALLOWED_FONTS)}.")
        return value

    @field_validator("text_color", "outline_color", "background_color")
    @classmethod
    def check_headline_hex(cls, value: str) -> str:
        value = value.strip()
        if not HEX_COLOR_RE.match(value):
            raise ValueError("Warna harus berformat hex #RRGGBB.")
        return value.upper()


class WatermarkStyle(BaseModel):
    enabled: bool = False
    asset_id: str | None = Field(default=None, max_length=32)
    position: Literal["top-left", "top-right", "bottom-left", "bottom-right"] = "bottom-right"
    opacity: float = Field(default=0.85, ge=0.05, le=1.0)
    width_percent: int = Field(default=16, ge=5, le=40)
    margin_percent: int = Field(default=4, ge=1, le=15)


class ProgressBarStyle(BaseModel):
    enabled: bool = False
    color: str = "#FFE600"
    height: int = Field(default=10, ge=4, le=40)
    position: Literal["top", "bottom"] = "bottom"

    @field_validator("color")
    @classmethod
    def check_bar_hex(cls, value: str) -> str:
        value = value.strip()
        if not HEX_COLOR_RE.match(value):
            raise ValueError("Warna harus berformat hex #RRGGBB.")
        return value.upper()


class AICopyRequest(BaseModel):
    platform: Literal["tiktok", "reels", "shorts", "general"] = "general"
    language: Literal["auto", "id", "en"] = "auto"


class CaptionTranslateRequest(BaseModel):
    target_language: str = Field(default="en", min_length=2, max_length=16)

    @field_validator("target_language")
    @classmethod
    def clean_target_language(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("Bahasa target wajib diisi.")
        return cleaned


class CaptionTranslateApplyRequest(BaseModel):
    bilingual: bool = False


class CaptionTemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    mode: CaptionMode = "normal"
    style: CaptionStyle = Field(default_factory=CaptionStyle)

    @field_validator("name")
    @classmethod
    def strip_template_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Nama template tidak boleh kosong.")
        return value


class CaptionTemplateUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    mode: CaptionMode | None = None
    style: CaptionStyle | None = None

    @field_validator("name")
    @classmethod
    def strip_template_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Nama template tidak boleh kosong.")
        return value


ClipUpdate.model_rebuild()
