"""Provider Ollama lokal (HTTP API)."""
from __future__ import annotations

import time

import httpx

from app.ai.providers.base import AIProvider, ProviderConfig, ProviderHealth, ProviderRegistry, ProviderResponse


class LocalLLMProvider(AIProvider):
    name = "ollama"

    def __init__(self, config: ProviderConfig):
        super().__init__(config)
        self.base_url = config.base_url.rstrip("/")

    async def health(self) -> ProviderHealth:
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(f"{self.base_url}/api/tags")
                response.raise_for_status()
                payload = response.json()
                models = {m.get("name") for m in payload.get("models", []) if isinstance(m, dict)}
                model_message = "model tersedia" if self.config.model in models else "Ollama aktif; model belum terverifikasi"
                return ProviderHealth(True, self.name, self.config.model, model_message, (time.perf_counter() - started) * 1000)
        except (httpx.HTTPError, ValueError) as exc:
            return ProviderHealth(False, self.name, self.config.model, f"Ollama tidak tersedia: {exc}", (time.perf_counter() - started) * 1000)

    async def complete(self, prompt: str, system: str | None = None, *, json_mode: bool = False) -> ProviderResponse:
        payload: dict = {
            "model": self.config.model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": self.config.temperature},
        }
        if system:
            payload["system"] = system
        if self.config.max_tokens:
            payload["options"]["num_predict"] = self.config.max_tokens
        if json_mode:
            payload["format"] = "json"
        try:
            async with httpx.AsyncClient(timeout=self.config.timeout_seconds) as client:
                response = await client.post(f"{self.base_url}/api/generate", json=payload)
                response.raise_for_status()
                data = response.json()
                return ProviderResponse(str(data.get("response", "")), self.name, self.config.model, data)
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Ollama tidak tersedia: {exc}") from exc


ProviderRegistry.register("ollama", LocalLLMProvider)
ProviderRegistry.register("local_llm", LocalLLMProvider)
