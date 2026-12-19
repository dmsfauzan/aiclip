"""AI Provider Manager: satu interface untuk Ollama, 9Router, provider baru."""
from __future__ import annotations

from app.ai.providers.base import AIProvider, ProviderConfig, ProviderHealth, ProviderRegistry, ProviderResponse
from app.core.config import get_settings
from app.core.errors import ProviderUnavailableError

# Import untuk menjalankan registrasi provider
from app.ai.providers import local_llm as _local_llm  # noqa: F401
from app.ai.providers import nine_router as _nine_router  # noqa: F401


class AIProviderManager:
    def __init__(self, settings=None):
        self.settings = settings or get_settings()

    def config_from_values(
        self,
        provider: str,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        temperature: float = 0.4,
        max_tokens: int | None = None,
        timeout_seconds: float | None = None,
    ) -> ProviderConfig:
        provider = provider.lower().strip()
        timeout = timeout_seconds or self.settings.ai_request_timeout_seconds
        if provider in {"ollama", "local_llm"}:
            return ProviderConfig(
                provider="ollama",
                model=model or self.settings.ollama_default_model,
                base_url=base_url or self.settings.ollama_base_url,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_seconds=timeout,
            )
        if provider in {"9router", "nine_router"}:
            return ProviderConfig(
                provider="9router",
                model=model or self.settings.nine_router_default_model,
                base_url=base_url or self.settings.nine_router_base_url,
                api_key=api_key or self.settings.nine_router_api_key,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_seconds=timeout,
            )
        raise ValueError(f"Provider AI tidak dikenal: {provider}")

    def create(self, **kwargs) -> AIProvider:
        config = self.config_from_values(**kwargs)
        return ProviderRegistry.create(config)

    async def health(self, **kwargs) -> ProviderHealth:
        provider = self.create(**kwargs)
        try:
            return await provider.health()
        finally:
            await provider.close()

    async def complete(self, prompt: str, system: str | None = None, *, json_mode: bool = False, **kwargs) -> ProviderResponse:
        provider = self.create(**kwargs)
        try:
            health = await provider.health()
            if not health.available:
                raise ProviderUnavailableError(health.message, {"provider": health.provider, "model": health.model})
            return await provider.complete(prompt, system, json_mode=json_mode)
        finally:
            await provider.close()

    @staticmethod
    def registered_providers() -> list[str]:
        return ProviderRegistry.names()
