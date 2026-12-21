"""Endpoint pengaturan AI + preferensi lokal."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.ai.config import AIHealthResponse, AISettingsUpdate
from app.ai.manager import AIProviderManager
from app.api.schemas import PreferenceUpdate
from app.core.config import get_settings
from app.storage.db import db_dependency
from app.storage.repo import (
    ai_settings_to_dict,
    all_preferences,
    resolve_ai_config,
    save_ai_settings,
    set_preference,
)

router = APIRouter(tags=["settings"])


@router.get("/settings/ai")
def get_ai_settings(session: Session = Depends(db_dependency)) -> dict:
    view = ai_settings_to_dict(session)
    view["available_providers"] = ["ollama", "9router"]
    view["defaults"] = {
        "ollama": {
            "base_url": get_settings().ollama_base_url,
            "model": get_settings().ollama_default_model,
        },
        "9router": {
            "base_url": get_settings().nine_router_base_url,
            "model": get_settings().nine_router_default_model,
        },
    }
    return view


@router.put("/settings/ai")
def put_ai_settings(payload: AISettingsUpdate, session: Session = Depends(db_dependency)) -> dict:
    save_ai_settings(session, payload)
    session.commit()
    view = ai_settings_to_dict(session)
    view["available_providers"] = ["ollama", "9router"]
    return view


@router.post("/settings/ai/test")
async def test_ai_connection(
    payload: AISettingsUpdate | None = None,
    session: Session = Depends(db_dependency),
) -> AIHealthResponse:
    """Test koneksi memakai nilai dari form jika dikirim, selain itu nilai tersimpan."""
    stored = resolve_ai_config(session)
    if payload is not None:
        api_key = payload.api_key.strip() if payload.api_key else ""
        config = {
            "provider": payload.provider,
            "model": payload.model or stored["model"],
            "base_url": payload.base_url or stored["base_url"],
            "api_key": api_key or stored["api_key"],
            "temperature": payload.temperature,
            "max_tokens": payload.max_tokens,
        }
    else:
        config = stored

    manager = AIProviderManager(get_settings())
    health = await manager.health(**config)
    return AIHealthResponse(
        available=health.available,
        provider=health.provider,
        model=health.model,
        message=health.message,
        latency_ms=round(health.latency_ms, 1) if health.latency_ms is not None else None,
    )


@router.get("/settings/preferences")
def get_preferences(session: Session = Depends(db_dependency)) -> dict:
    return {"items": all_preferences(session)}


@router.put("/settings/preferences")
def put_preference(payload: PreferenceUpdate, session: Session = Depends(db_dependency)) -> dict:
    value = payload.value
    if payload.key == "render_naming_pattern":
        from app.rendering.service import validate_naming_pattern

        value = validate_naming_pattern(str(value) if value is not None else "")
    set_preference(session, payload.key, value)
    session.commit()
    return {"items": all_preferences(session)}
