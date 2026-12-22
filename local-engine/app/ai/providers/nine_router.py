"""Provider 9Router melalui OpenAI-compatible Chat Completions API."""
from __future__ import annotations

import json
import time

import httpx

from app.ai.providers.base import AIProvider, ProviderConfig, ProviderHealth, ProviderRegistry, ProviderResponse


def _extract_content(data: dict) -> str:
    choices = data.get("choices") or []
    if not choices:
        error = data.get("error")
        if isinstance(error, dict):
            raise ValueError(str(error.get("message") or error)[:200])
        raise ValueError("respons tidak memiliki choices")
    item = choices[0]
    message = item.get("message") or {}
    delta = item.get("delta") or {}
    content = message.get("content") if message else delta.get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    if content is None:
        fields = ", ".join(sorted(k for k in message.keys() if k != "role")) or "tidak ada"
        raise ValueError(f"respons tidak memiliki content (field tersedia: {fields})")
    return str(content)


def _parse_body(raw_text: str, status: int, content_type: str) -> dict:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError(f"respons kosong (HTTP {status}, content-type {content_type or 'unknown'})")
    if text.startswith("data:") or "\ndata:" in text:
        chunks: list[str] = []
        for line in text.splitlines():
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if not chunk or chunk == "[DONE]":
                continue
            try:
                obj = json.loads(chunk)
            except ValueError:
                continue
            try:
                chunks.append(_extract_content(obj))
            except ValueError:
                continue
        if chunks:
            return {"choices": [{"message": {"content": "".join(chunks)}}]}
        raise ValueError(f"stream SSE tidak berisi konten (HTTP {status})")
    try:
        data = json.loads(text)
    except ValueError as exc:
        snippet = " ".join(text.split())[:180]
        raise ValueError(f"respons bukan JSON (HTTP {status}, content-type {content_type or 'unknown'}): {snippet}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"respons JSON bukan objek (HTTP {status})")
    return data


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

    async def _post(self, client: httpx.AsyncClient, payload: dict) -> tuple[dict, str]:
        response = await client.post(f"{self.base_url}/chat/completions", headers=self._headers(), json=payload)
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            snippet = " ".join((exc.response.text or "").split())[:180]
            detail = f": {snippet}" if snippet else ""
            raise RuntimeError(f"Request 9Router gagal: HTTP {exc.response.status_code}{detail}") from exc
        raw_text = getattr(response, "text", "") or ""
        content_type = (getattr(response, "headers", None) or {}).get("content-type", "") if hasattr(response, "headers") else ""
        data = _parse_body(raw_text, getattr(response, "status_code", 200), str(content_type))
        return data, raw_text

    async def complete(self, prompt: str, system: str | None = None, *, json_mode: bool = False) -> ProviderResponse:
        if not self.config.api_key:
            raise RuntimeError("API key 9Router belum dikonfigurasi")
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload: dict = {"model": self.config.model, "messages": messages, "temperature": self.config.temperature, "stream": False}
        if self.config.max_tokens:
            payload["max_tokens"] = self.config.max_tokens
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            async with httpx.AsyncClient(timeout=self.config.timeout_seconds) as client:
                if json_mode and "response_format" in payload:
                    retry_payload = {k: v for k, v in payload.items() if k != "response_format"}
                    try:
                        data, _raw = await self._post(client, payload)
                        text = _extract_content(data).strip()
                    except ValueError:
                        text = ""
                    if not text:
                        # Model reasoning (mis. di balik 9Router) sering menghabiskan token pada reasoning_content
                        # saat response_format aktif sehingga content kosong. Coba ulang tanpa response_format.
                        data, _raw = await self._post(client, retry_payload)
                        text = _extract_content(data).strip()
                        if not text:
                            raise ValueError("respons 9Router memiliki content kosong meskipun tanpa response_format")
                else:
                    data, _raw = await self._post(client, payload)
                    text = _extract_content(data).strip()
                return ProviderResponse(text, self.name, self.config.model, data)
        except RuntimeError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            raise RuntimeError(f"Request 9Router gagal: {exc}") from exc


ProviderRegistry.register("9router", NineRouterProvider)
ProviderRegistry.register("nine_router", NineRouterProvider)
