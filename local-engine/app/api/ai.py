"""PHASE 8: daftar model dinamis dari provider AI (Ollama / 9Router)."""
from __future__ import annotations

from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, ValidationAppError
from app.storage.db import db_dependency
from app.storage.repo import ai_settings_to_dict, resolve_ai_config

router = APIRouter(tags=["ai"])


def _validate_base_url(value: str) -> str:
    url = (value or "").strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValidationAppError("INVALID_BASE_URL", "Base URL provider harus http:// atau https:// yang valid.")
    return url


@router.get("/ai/providers")
def get_ai_providers(session: Session = Depends(db_dependency)) -> dict:
    settings = get_settings()
    view = ai_settings_to_dict(session)
    return {
        "providers": [
            {"provider": "ollama", "label": "Local LLM (Ollama)", "default_base_url": settings.ollama_base_url, "default_model": settings.ollama_default_model},
            {"provider": "9router", "label": "9Router (OpenAI-compatible)", "default_base_url": settings.nine_router_base_url, "default_model": settings.nine_router_default_model},
        ],
        "active": {"provider": view["provider"], "model": view["model"], "base_url": view["base_url"]},
        "fallback": {"enabled": settings.ai_fallback_enabled, "provider": settings.ai_fallback_provider, "model": settings.ollama_default_model if settings.ai_fallback_provider == "ollama" else settings.nine_router_default_model},
    }


@router.get("/ai/providers/{provider}/models")
async def get_provider_models(provider: str, base_url: str | None = None, api_key: str | None = None, session: Session = Depends(db_dependency)) -> dict:
    provider = provider.lower().strip()
    settings = get_settings()
    stored = resolve_ai_config(session)
    timeout = httpx.Timeout(8.0)
    models: list[dict] = []
    if provider == "ollama":
        url = _validate_base_url(base_url or stored["base_url"] or settings.ollama_base_url)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.get(f"{url}/api/tags")
                response.raise_for_status()
                payload = response.json()
            for item in payload.get("models", []):
                name = str(item.get("name") or "").strip()
                if name:
                    models.append({"id": name, "label": name})
        except (httpx.HTTPError, ValueError) as exc:
            raise AppError("AI_MODELS_FETCH_FAILED", f"Gagal mengambil daftar model dari Ollama: {exc}", 502) from exc
    elif provider == "9router":
        url = _validate_base_url(base_url or stored["base_url"] or settings.nine_router_base_url)
        key = (api_key or "").strip() or stored.get("api_key") or settings.nine_router_api_key
        if not key:
            raise AppError("AI_API_KEY_MISSING", "API key 9Router belum diatur untuk mengambil daftar model.", 422)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.get(f"{url}/models", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
                response.raise_for_status()
                payload = response.json()
            for item in payload.get("data", []):
                model_id = str(item.get("id") or "").strip()
                if model_id:
                    models.append({"id": model_id, "label": model_id})
        except (httpx.HTTPError, ValueError) as exc:
            raise AppError("AI_MODELS_FETCH_FAILED", f"Gagal mengambil daftar model dari 9Router: {exc}", 502) from exc
    else:
        raise ValidationAppError("INVALID_AI_PROVIDER", "Provider AI tidak dikenal. Pilihan: ollama, 9router.")
    return {"provider": provider, "base_url": url, "count": len(models), "models": models}
