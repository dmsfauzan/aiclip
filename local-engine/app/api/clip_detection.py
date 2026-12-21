"""REST API PHASE 4: AI Clip Detection."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.manager import AIProviderManager
from app.api.schemas import DetectClipsRequest
from app.clip_detection.repo import clear_video_candidates, delete_candidate, list_candidates
from app.clip_detection.service import (
    CUSTOM_LIMITS,
    MAX_CANDIDATES_LIMITS,
    PRESETS,
    process_detection,
    resolve_options,
)
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, ProviderUnavailableError, ValidationAppError
from app.core.jobs import JobStatus
from app.storage.db import db_dependency
from app.storage.models import SourceVideo, Transcript
from app.storage.repo import ai_settings_to_dict, get_preference, resolve_ai_config

router = APIRouter(tags=["clip-detection"])

PRESET_LABELS = {
    "15-30": "15–30 detik · cepat & padat",
    "30-60": "30–60 detik · seimbang",
    "60-90": "60–90 detik · cerita utuh",
    "custom": "Custom · atur sendiri",
}


def _get_video_or_404(session: Session, video_id: str) -> SourceVideo:
    video = session.get(SourceVideo, video_id)
    if video is None:
        raise AppError("VIDEO_NOT_FOUND", "Video tidak ditemukan.", 404)
    return video


def _has_completed_transcript(session: Session, video_id: str) -> bool:
    return session.scalar(
        select(Transcript.id)
        .where(Transcript.source_video_id == video_id, Transcript.status == "completed")
        .limit(1)
    ) is not None


@router.get("/clip-detection/options")
async def clip_detection_options(session: Session = Depends(db_dependency)) -> dict:
    settings = get_settings()
    ai_view = ai_settings_to_dict(session)
    ai_config = resolve_ai_config(session)
    manager = AIProviderManager(settings)
    try:
        health = await manager.health(**ai_config)
        provider_health = {
            "available": health.available,
            "message": health.message,
            "latency_ms": round(health.latency_ms, 1) if health.latency_ms is not None else None,
        }
    except Exception as exc:  # provider tidak boleh menjatuhkan halaman
        provider_health = {"available": False, "message": f"Provider AI tidak tersedia: {exc}", "latency_ms": None}

    default_preset = str(get_preference(session, "target_duration", "30-60"))
    if default_preset not in PRESETS and default_preset != "custom":
        default_preset = "30-60"
    lo, hi = MAX_CANDIDATES_LIMITS
    default_max = min(hi, max(lo, settings.clip_max_candidates))
    return {
        "presets": [
            {"key": key, "label": PRESET_LABELS[key], "target_min": PRESETS.get(key, (None, None))[0], "target_max": PRESETS.get(key, (None, None))[1]}
            for key in ("15-30", "30-60", "60-90", "custom")
        ],
        "custom": {"min": CUSTOM_LIMITS[0], "max": CUSTOM_LIMITS[1]},
        "default_preset": default_preset,
        "max_candidates": {"min": lo, "max": hi, "default": default_max},
        "window_seconds": settings.clip_window_seconds,
        "window_overlap": settings.clip_window_overlap,
        "provider": {
            "provider": ai_view["provider"],
            "model": ai_view["model"],
            "base_url": ai_view["base_url"],
            "model_configured": bool((ai_view["model"] or "").strip()),
            "api_key_configured": ai_view["api_key_configured"],
            **provider_health,
        },
    }


@router.post("/videos/{video_id}/detect-clips")
async def detect_clips(video_id: str, payload: DetectClipsRequest, request: Request, session: Session = Depends(db_dependency)) -> dict:
    _get_video_or_404(session, video_id)
    if not _has_completed_transcript(session, video_id):
        raise ConflictError("TRANSCRIPT_NOT_READY", "Video ini belum memiliki transkrip. Jalankan transkripsi di halaman Transcription terlebih dahulu.")
    options = resolve_options(
        payload.target_duration_preset,
        payload.custom_min_seconds,
        payload.custom_max_seconds,
        payload.max_candidates,
    )
    ai_config = resolve_ai_config(session)
    if not (ai_config.get("model") or "").strip():
        raise ValidationAppError("AI_MODEL_NOT_CONFIGURED", "Model AI belum diatur. Buka halaman AI Settings untuk memilih model.")
    if ai_config.get("provider") == "9router" and not ai_config.get("api_key"):
        raise ProviderUnavailableError("API key 9Router belum dikonfigurasi. Isi di halaman AI Settings.", {"provider": "9router"})

    registry = request.app.state.jobs
    if any(job.job_type == "clip_detection" and job.status in {JobStatus.pending, JobStatus.processing} for job in registry.list()):
        raise ConflictError("CLIP_DETECTION_IN_PROGRESS", "Masih ada deteksi klip yang berjalan. Tunggu selesai atau batalkan terlebih dahulu.")

    job = registry.create("clip_detection", "Menunggu antrean deteksi klip")
    asyncio.create_task(process_detection(video_id, options, registry, job.id))
    return {
        "job_id": job.id,
        "video_id": video_id,
        "status": "pending",
        "preset": options.preset,
        "target_min": options.target_min,
        "target_max": options.target_max,
        "max_candidates": options.max_candidates,
        "provider": ai_config.get("provider"),
        "model": ai_config.get("model"),
    }


@router.get("/videos/{video_id}/clip-candidates")
def get_clip_candidates(video_id: str, session: Session = Depends(db_dependency)) -> dict:
    _get_video_or_404(session, video_id)
    return {"items": list_candidates(session, video_id)}


@router.delete("/clip-candidates/{candidate_id}", status_code=204)
def remove_clip_candidate(candidate_id: str, session: Session = Depends(db_dependency)) -> Response:
    if not delete_candidate(session, candidate_id):
        raise AppError("CLIP_CANDIDATE_NOT_FOUND", "Kandidat klip tidak ditemukan.", 404)
    session.commit()
    return Response(status_code=204)


@router.delete("/videos/{video_id}/clip-candidates")
def clear_candidates(video_id: str, session: Session = Depends(db_dependency)) -> dict:
    _get_video_or_404(session, video_id)
    deleted = clear_video_candidates(session, video_id)
    session.commit()
    return {"deleted": deleted}
