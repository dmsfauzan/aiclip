"""Endpoint health & status engine (dipakai dashboard)."""
from __future__ import annotations

import asyncio
import subprocess
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.ai.manager import AIProviderManager
from app.core.config import APP_VERSION, get_settings
from app.core.logging import get_logger
from app.storage.db import db_dependency
from app.storage.models import ALL_TABLES
from app.storage.repo import ai_settings_to_dict, resolve_ai_config

logger = get_logger(__name__)
router = APIRouter(tags=["engine"])


def _tool_version(binary: str | None) -> dict:
    if not binary:
        return {"available": False, "path": None, "version": None}
    try:
        result = subprocess.run(
            [binary, "-version"],
            capture_output=True,
            text=True,
            timeout=8,
            shell=False,
        )
        first_line = (result.stdout or "").splitlines()[0] if result.stdout else ""
        return {"available": result.returncode == 0, "path": binary, "version": first_line or None}
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Gagal membaca versi %s: %s", binary, exc)
        return {"available": False, "path": binary, "version": None, "error": str(exc)}


def _db_status(session: Session, settings) -> dict:
    try:
        session.execute(text("SELECT 1"))
        tables = set(inspect(session.get_bind()).get_table_names())
        missing = [t for t in ALL_TABLES if t not in tables]
        return {
            "status": "ok" if not missing else "degraded",
            "path": str(settings.db_path),
            "tables": len(tables),
            "missing_tables": missing,
        }
    except Exception as exc:  # pragma: no cover - DB rusak
        logger.exception("Pemeriksaan database gagal")
        return {"status": "error", "message": str(exc)}


@router.get("/health")
async def health() -> dict:
    """Liveness check publik, tanpa data sensitif."""
    return {
        "status": "ok",
        "app": "ai-video-clipper-engine",
        "version": APP_VERSION,
        "time": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/status")
async def status(request: Request, session: Session = Depends(db_dependency)) -> dict:
    from app.transcription.service import is_available as whisper_is_available

    import importlib.util

    settings = get_settings()
    whisper_available = whisper_is_available()
    opencv_available = importlib.util.find_spec("cv2") is not None
    ffmpeg = await asyncio.to_thread(_tool_version, settings.resolve_ffmpeg("ffmpeg"))
    ffprobe = await asyncio.to_thread(_tool_version, settings.resolve_ffmpeg("ffprobe"))
    db = await asyncio.to_thread(_db_status, session, settings)

    ai_config = resolve_ai_config(session)
    ai_view = ai_settings_to_dict(session)
    manager = AIProviderManager(settings)
    try:
        ai_health = await manager.health(**ai_config)
        ai_status = {
            "available": ai_health.available,
            "provider": ai_health.provider,
            "model": ai_health.model,
            "message": ai_health.message,
            "latency_ms": round(ai_health.latency_ms, 1) if ai_health.latency_ms is not None else None,
        }
    except Exception as exc:  # provider tidak boleh menjatuhkan dashboard
        logger.warning("AI health check gagal: %s", exc)
        ai_status = {
            "available": False,
            "provider": ai_view["provider"],
            "model": ai_view["model"],
            "message": f"Provider AI tidak tersedia: {exc}",
            "latency_ms": None,
        }

    started_at: float = request.app.state.started_at
    return {
        "engine": {
            "status": "ok" if db.get("status") == "ok" else "degraded",
            "version": APP_VERSION,
            "host": settings.engine_host,
            "port": settings.engine_port,
            "started_at": datetime.fromtimestamp(started_at, tz=timezone.utc).isoformat(),
            "uptime_seconds": round(time.time() - started_at, 1),
            "db": db,
        },
        "tools": {"ffmpeg": ffmpeg, "ffprobe": ffprobe},
        "ai": {**ai_status, "base_url": ai_view["base_url"], "api_key_configured": ai_view["api_key_configured"]},
        "features": {
            "transcription": {
                "available": whisper_available,
                "phase": 3,
                "label": f"Faster-Whisper ({settings.whisper_model} · {settings.whisper_device}/{settings.whisper_compute_type})" if whisper_available else "Faster-Whisper belum terpasang",
            },
            "clip_detection": {"available": True, "phase": 4, "label": "AI Clip Detection siap (sliding window)"},
            "smart_crop": {"available": opencv_available, "phase": 5, "label": "Smart Crop (OpenCV YuNet/Haar) siap" if opencv_available else "OpenCV belum terpasang"},
            "rendering": {"available": True, "phase": 6, "label": "Rendering FFmpeg (H.264/AAC, subtitle burn-in, smart crop)"},
        },
    }
