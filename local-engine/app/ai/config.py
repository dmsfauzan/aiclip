"""Pydantic DTO untuk konfigurasi AI (API key tidak pernah dikembalikan penuh)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class AISettingsUpdate(BaseModel):
    provider: Literal["ollama", "9router"] = "ollama"
    model: str = Field(default="", max_length=128)
    base_url: str = Field(default="", max_length=500)
    api_key: str | None = Field(default=None, max_length=1000)
    temperature: float = Field(default=0.4, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=100_000)

    @field_validator("base_url")
    @classmethod
    def clean_base_url(cls, value: str) -> str:
        return value.strip().rstrip("/")


class AISettingsResponse(BaseModel):
    provider: str
    model: str
    base_url: str
    api_key_configured: bool
    api_key_hint: str | None = None
    temperature: float
    max_tokens: int | None
    available_providers: list[str]


class AIHealthResponse(BaseModel):
    available: bool
    provider: str
    model: str
    message: str
    latency_ms: float | None = None
