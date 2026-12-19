"""Provider 9Router melalui OpenAI-compatible Chat Completions API."""
from __future__ import annotations

import time

import httpx

from app.ai.providers.base import AIProvider, ProviderConfig, ProviderHealth, ProviderRegistry, ProviderResponse


class NineRouterProvider(AIProvider):
    name = "9router"

    def __init__(self, config: ProviderConfig):
        super().__init__(config)
        self.base_url = config.base_url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.config.api_key}", "Content-Type": "application/json"}

    async def health(self) -> ProviderHealth:
        started = time.perf_counter()
        if not self.config.api_key:
            return ProviderHealth(False, self.name, self.config.model, "API key 9Router belum dikonfigurasi")
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                response = await client.get(f"{self.base_url}/models", headers=self._headers())
                response.raise_for_status()
                return ProviderHealth(True, self.name, self.config.model, "Koneksi 9Router berhasil", (time.perf_counter() - started) * 1000)
        except (httpx.HTTPError, ValueError) as exc:
            return ProviderHealth(False, self.name, self.config.model, f"9Router tidak tersedia: {exc}", (time.perf_counter() - started) * 1000)

    async def complete(self, prompt: str, system: str | None = None, *, json_mode: bool = False) -> ProviderResponse:
        if not self.config.api_key:
            raise RuntimeError("API key 9Router belum dikonfigurasi")
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload: dict = {"model": self.config.model, "messages": messages, "temperature": self.config.temperature}
        if self.config.max_tokens:
            payload["max_tokens"] = self.config.max_tokens
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            async with httpx.AsyncClient(timeout=self.config.timeout_seconds) as client:
                response = await client.post(f"{self.base_url}/chat/completions", headers=self._headers(), json=payload)
                response.raise_for_status()
                data = response.json()
                text = data["choices"][0]["message"]["content"]
                return ProviderResponse(str(text), self.name, self.config.model, data)
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise RuntimeError(f"Request 9Router gagal: {exc}") from exc


ProviderRegistry.register("9router", NineRouterProvider)
ProviderRegistry.register("nine_router", NineRouterProvider)
