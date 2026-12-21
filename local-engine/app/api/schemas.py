"""Schema request/response API."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Nama project tidak boleh kosong.")
        return value


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    status: str | None = Field(default=None, max_length=32)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Nama project tidak boleh kosong.")
        return value


class VideoUrlImport(BaseModel):
    url: str = Field(min_length=8, max_length=4096)
    filename: str | None = Field(default=None, max_length=255)
    source_type: Literal["direct_url", "platform"] = "direct_url"
    allow_duplicate: bool = False

    @field_validator("url")
    @classmethod
    def strip_url(cls, value: str) -> str:
        return value.strip()


class TranscribeRequest(BaseModel):
    model: str | None = Field(default=None, max_length=32)
    language: str | None = Field(default=None, max_length=16)


class DetectClipsRequest(BaseModel):
    target_duration_preset: str = Field(default="30-60", max_length=16)
    custom_min_seconds: float | None = Field(default=None, ge=1, le=600)
    custom_max_seconds: float | None = Field(default=None, ge=1, le=600)
    max_candidates: int | None = Field(default=None, ge=1, le=50)


class RenderClipRequest(BaseModel):
    preset: str | None = Field(default=None, max_length=32)
    filename: str | None = Field(default=None, max_length=200)
    quality: str | None = Field(default="full", max_length=16)
    variants: list[str] | None = Field(default=None, max_length=8)


class RenderBatchItem(BaseModel):
    clip_id: str = Field(min_length=1, max_length=64)
    preset: str | None = Field(default=None, max_length=32)
    filename: str | None = Field(default=None, max_length=200)
    quality: str | None = Field(default="full", max_length=16)
    variants: list[str] | None = Field(default=None, max_length=8)


class RenderBatchRequest(BaseModel):
    items: list[RenderBatchItem] = Field(min_length=1, max_length=50)


class PreviewRenderRequest(BaseModel):
    preset: str | None = Field(default=None, max_length=32)


class AutoPipelineRequest(BaseModel):
    whisper_model: str | None = Field(default=None, max_length=32)
    language: str | None = Field(default=None, max_length=16)
    target_duration_preset: str = Field(default="30-60", max_length=16)
    custom_min_seconds: float | None = Field(default=None, ge=1, le=600)
    custom_max_seconds: float | None = Field(default=None, ge=1, le=600)
    max_candidates: int | None = Field(default=None, ge=1, le=50)
    create_top_clips: int | None = Field(default=None, ge=0, le=15)


class PreferenceUpdate(BaseModel):
    
    key: str = Field(min_length=1, max_length=128)
    value: Any = None

    @field_validator("key")
    @classmethod
    def safe_key(cls, value: str) -> str:
        key = value.strip()
        if not key.replace("_", "").replace("-", "").replace(".", "").isalnum():
            raise ValueError("Key preferensi hanya boleh berisi huruf, angka, titik, garis bawah, dan strip.")
        return key
