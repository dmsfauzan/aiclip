"""REST API PHASE 3: transkripsi Faster-Whisper + transcript viewer."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.schemas import TranscribeRequest
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, ValidationAppError
from app.core.jobs import JobStatus
from app.storage.db import db_dependency
from app.storage.models import SourceVideo
from app.transcription.service import (
    LANGUAGES,
    WHISPER_MODELS,
    delete_transcript,
    get_latest_transcript,
    is_available,
    model_loaded,
    process_transcription,
)

router = APIRouter(tags=["transcription"])


@router.get("/transcription/options")
def transcription_options() -> dict:
    settings = get_settings()
    return {
        "available": is_available(),
        "models": WHISPER_MODELS,
        "default_model": settings.whisper_model if settings.whisper_model in WHISPER_MODELS else "small",
        "device": settings.whisper_device,
        "compute_type": settings.whisper_compute_type,
        "loaded_models": [m for m in WHISPER_MODELS if model_loaded(m)],
        "languages": [{"code": "auto", "name": "Deteksi otomatis"}, *[{"code": k, "name": v} for k, v in LANGUAGES.items()]],
    }


@router.post("/videos/{video_id}/transcribe")
async def start_transcription(video_id: str, payload: TranscribeRequest, request: Request, session: Session = Depends(db_dependency)) -> dict:
    if not is_available():
        raise AppError("WHISPER_NOT_INSTALLED", "Faster-Whisper belum terpasang. Jalankan scripts\\setup.ps1.", 503)
    video = session.get(SourceVideo, video_id)
    if video is None:
        raise AppError("VIDEO_NOT_FOUND", "Video tidak ditemukan.", 404)
    if video.audio_status != "ready":
        raise ValidationAppError("AUDIO_UNAVAILABLE", "Video ini tidak memiliki audio yang siap ditranskripsi.")
    model = (payload.model or "").strip() or get_settings().whisper_model
    if model not in WHISPER_MODELS:
        raise ValidationAppError("INVALID_WHISPER_MODEL", f"Model Whisper tidak dikenal. Pilihan: {', '.join(WHISPER_MODELS)}")
    language = (payload.language or "auto").strip().lower()
    if language != "auto" and language not in LANGUAGES:
        raise ValidationAppError("INVALID_LANGUAGE", "Kode bahasa tidak didukung.")

    registry = request.app.state.jobs
    if any(job.job_type == "transcription" and job.status in {JobStatus.pending, JobStatus.processing} for job in registry.list()):
        raise ConflictError("TRANSCRIPTION_IN_PROGRESS", "Masih ada transkripsi yang berjalan. Tunggu selesai atau batalkan terlebih dahulu.")

    job = registry.create("transcription", "Menunggu antrean transkripsi")
    asyncio.create_task(process_transcription(video_id, model, None if language == "auto" else language, registry, job.id))
    return {"job_id": job.id, "video_id": video_id, "model": model, "language": language, "status": "pending"}


@router.get("/videos/{video_id}/transcription")
def get_video_transcription(video_id: str, session: Session = Depends(db_dependency)) -> dict:
    if session.get(SourceVideo, video_id) is None:
        raise AppError("VIDEO_NOT_FOUND", "Video tidak ditemukan.", 404)
    return {"transcript": get_latest_transcript(session, video_id)}


@router.delete("/transcripts/{transcript_id}", status_code=204)
def remove_transcript(transcript_id: str, session: Session = Depends(db_dependency)) -> Response:
    delete_transcript(session, transcript_id)
    session.commit()
    return Response(status_code=204)
