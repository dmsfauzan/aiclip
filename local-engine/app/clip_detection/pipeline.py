"""Auto pipeline (PHASE 8): transkripsi (bila perlu) → deteksi klip → buat clip dari kandidat teratas."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from sqlalchemy import select

from app.clip_detection.service import DetectionOptions, run_detection
from app.clips.service import create_from_candidate
from app.core.config import get_settings
from app.core.errors import AppError, ValidationAppError
from app.core.jobs import JobRegistry
from app.core.logging import get_logger
from app.storage.db import session_scope
from app.storage.models import Transcript
from app.transcription.service import LANGUAGES, WHISPER_MODELS, run_transcription

logger = get_logger(__name__)


@dataclass(frozen=True)
class PipelineRequest:
    whisper_model: str
    language: str | None
    detection: DetectionOptions
    create_top_clips: int


def _has_completed_transcript(video_id: str) -> bool:
    with session_scope() as session:
        return session.scalar(
            select(Transcript.id).where(Transcript.source_video_id == video_id, Transcript.status == "completed").limit(1)
        ) is not None


def _create_clip_threadsafe(candidate_id: str) -> dict:
    with session_scope() as session:
        return create_from_candidate(session, candidate_id)


def _cancel_child(jobs: JobRegistry, child_id: str | None) -> None:
    if not child_id:
        return
    try:
        jobs.cancel(child_id)
    except AppError:
        pass


async def run_pipeline(video_id: str, request: PipelineRequest, jobs: JobRegistry, job_id: str) -> dict:
    try:
        settings = get_settings()
        if jobs.is_cancelled(job_id):
            raise AppError("PIPELINE_CANCELLED", "Auto pipeline dibatalkan.", 499)
        jobs.mark_processing(job_id, "Auto pipeline: memeriksa transkrip...")
        needs_transcription = not await asyncio.to_thread(_has_completed_transcript, video_id)

        transcription_job_id: str | None = None
        transcript_id: str | None = None
        transcribed = False
        if needs_transcription:
            if jobs.is_cancelled(job_id):
                raise AppError("PIPELINE_CANCELLED", "Auto pipeline dibatalkan.", 499)
            child = jobs.create("transcription", "Auto pipeline: transkripsi")
            transcription_job_id = child.id
            jobs.update_progress(job_id, 5, f"Auto pipeline: transkripsi ({request.whisper_model}) — sub-job {child.id[:8]}...")
            try:
                transcript_id = await asyncio.to_thread(
                    run_transcription, video_id, request.whisper_model, request.language, jobs, child.id
                )
                transcribed = True
            except AppError as exc:
                if jobs.is_cancelled(job_id) or exc.code == "TRANSCRIPTION_CANCELLED":
                    raise AppError("PIPELINE_CANCELLED", "Auto pipeline dibatalkan.", 499) from exc
                raise AppError("PIPELINE_TRANSCRIPTION_FAILED", f"Tahap transkripsi gagal: {exc.message}", 422) from exc
        else:
            with session_scope() as session:
                transcript_id = session.scalar(
                    select(Transcript.id).where(Transcript.source_video_id == video_id, Transcript.status == "completed")
                    .order_by(Transcript.created_at.desc()).limit(1)
                )
            jobs.update_progress(job_id, 40, "Auto pipeline: transkrip sudah tersedia, melewati transkripsi.")

        if jobs.is_cancelled(job_id):
            raise AppError("PIPELINE_CANCELLED", "Auto pipeline dibatalkan.", 499)

        detection_child = jobs.create("clip_detection", "Auto pipeline: deteksi klip")
        jobs.update_progress(job_id, 45, f"Auto pipeline: mendeteksi klip dengan AI — sub-job {detection_child.id[:8]}...")
        try:
            saved = await run_detection(video_id, request.detection, jobs, detection_child.id)
        except AppError as exc:
            if jobs.is_cancelled(job_id) or exc.code == "DETECTION_CANCELLED":
                raise AppError("PIPELINE_CANCELLED", "Auto pipeline dibatalkan.", 499) from exc
            raise AppError("PIPELINE_DETECTION_FAILED", f"Tahap deteksi klip gagal: {exc.message}", exc.status) from exc

        if jobs.is_cancelled(job_id):
            raise AppError("PIPELINE_CANCELLED", "Auto pipeline dibatalkan.", 499)

        jobs.update_progress(job_id, 92, "Auto pipeline: membuat clip dari kandidat teratas...")
        wanted = max(0, min(int(request.create_top_clips), len(saved)))
        clip_ids: list[str] = []
        for candidate in saved[:wanted]:
            if jobs.is_cancelled(job_id):
                raise AppError("PIPELINE_CANCELLED", "Auto pipeline dibatalkan.", 499)
            try:
                clip = await asyncio.to_thread(_create_clip_threadsafe, candidate["id"])
                clip_ids.append(clip["id"])
            except AppError as exc:
                logger.warning("Auto pipeline: gagal membuat clip dari kandidat %s: %s", candidate["id"], exc.message)

        result = {
            "video_id": video_id,
            "transcribed": transcribed,
            "transcription_job_id": transcription_job_id,
            "detection_job_id": detection_child.id,
            "transcript_id": transcript_id,
            "candidates": len(saved),
            "candidate_ids": [c["id"] for c in saved],
            "clip_ids": clip_ids,
            "provider": saved[0].get("provider") if saved else None,
            "model": saved[0].get("model") if saved else None,
            "settings_whisper_model": settings.whisper_model,
        }
        jobs.complete(job_id, result, f"Auto pipeline selesai — {len(saved)} kandidat, {len(clip_ids)} clip dibuat")
        return result
    except AppError as exc:
        if exc.code == "PIPELINE_CANCELLED":
            jobs.cancel(job_id)
        else:
            jobs.fail(job_id, exc.code, exc.message)
        raise
    except Exception as exc:  # pragma: no cover - pengaman terakhir
        logger.exception("Auto pipeline gagal untuk video %s", video_id)
        jobs.fail(job_id, "PIPELINE_FAILED", "Auto pipeline gagal karena kesalahan internal. Periksa logs\\engine.log.")
        raise AppError("PIPELINE_FAILED", "Auto pipeline gagal.", 500) from exc


async def process_pipeline(video_id: str, request: PipelineRequest, jobs: JobRegistry, job_id: str) -> None:
    try:
        await run_pipeline(video_id, request, jobs, job_id)
    except AppError as exc:
        logger.warning("Auto pipeline job %s berakhir: %s", job_id, exc.code)


def validate_pipeline_request(payload, settings) -> PipelineRequest:
    from app.clip_detection.service import resolve_options

    options = resolve_options(
        payload.target_duration_preset, payload.custom_min_seconds, payload.custom_max_seconds, payload.max_candidates
    )
    model = (payload.whisper_model or settings.whisper_model or "small").strip()
    if model not in WHISPER_MODELS:
        raise ValidationAppError("INVALID_WHISPER_MODEL", f"Model Whisper tidak dikenal. Pilihan: {', '.join(WHISPER_MODELS)}")
    language = (payload.language or "auto").strip().lower()
    if language != "auto" and language not in LANGUAGES:
        raise ValidationAppError("INVALID_LANGUAGE", "Kode bahasa tidak didukung.")
    create_top = int(payload.create_top_clips if payload.create_top_clips is not None else 3)
    if create_top < 0 or create_top > options.max_candidates:
        raise ValidationAppError("INVALID_CREATE_TOP_CLIPS", "create_top_clips harus antara 0 dan max_candidates.")
    return PipelineRequest(whisper_model=model, language=None if language == "auto" else language, detection=options, create_top_clips=create_top)
