"""Kontrak AI Provider Manager.

Provider hanya mengembalikan teks; format clip candidate akan divalidasi di
layer clip_detection pada phase berikutnya.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ProviderConfig:
    provider: str
    model: str
    base_url: str
    api_key: str | None = None
    temperature: float = 0.4
    max_tokens: int | None = None
    timeout_seconds: float = 120.0


@dataclass(frozen=True)
class ProviderResponse:
    text: str
    provider: str
    model: str
    raw: dict[str, Any] | None = None


@dataclass(frozen=True)
class ProviderHealth:
    available: bool
    provider: str
    model: str
    message: str
    latency_ms: float | None = None


class AIProvider(ABC):
    name: str

    def __init__(self, config: ProviderConfig):
        self.config = config

    @abstractmethod
    async def health(self) -> ProviderHealth:
        raise NotImplementedError

    @abstractmethod
    async def complete(self, prompt: str, system: str | None = None, *, json_mode: bool = False) -> ProviderResponse:
        raise NotImplementedError

    async def close(self) -> None:
        return None


class ProviderRegistry:
    """Factory sederhana agar provider baru tidak mengubah API layer."""

    _providers: dict[str, type[AIProvider]] = {}

    @classmethod
    def register(cls, name: str, provider_class: type[AIProvider]) -> None:
        cls._providers[name.lower()] = provider_class

    @classmethod
    def create(cls, config: ProviderConfig) -> AIProvider:
        try:
            provider_class = cls._providers[config.provider.lower()]
        except KeyError as exc:
            raise ValueError(f"Provider AI tidak dikenal: {config.provider}") from exc
        return provider_class(config)

    @classmethod
    def names(cls) -> list[str]:
        return sorted(cls._providers)
