"""PHASE 8D: endpoint auto pipeline (transkripsi → deteksi → buat clip)."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.schemas import AutoPipelineRequest
from app.clip_detection.pipeline import process_pipeline, validate_pipeline_request
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, ValidationAppError
from app.core.jobs import JobStatus
from app.storage.db import db_dependency
from app.storage.models import SourceVideo, Transcript

router = APIRouter(tags=["auto-pipeline"])


def _active(registry, job_type: str) -> bool:
    return any(job.job_type == job_type and job.status in {JobStatus.pending, JobStatus.processing} for job in registry.list())


@router.post("/videos/{video_id}/auto-clip-pipeline")
async def start_auto_pipeline(video_id: str, payload: AutoPipelineRequest, request: Request, session: Session = Depends(db_dependency)) -> dict:
    video = session.get(SourceVideo, video_id)
    if video is None:
        raise AppError("VIDEO_NOT_FOUND", "Video tidak ditemukan.", 404)
    settings = get_settings()
    pipeline_request = validate_pipeline_request(payload, settings)
    needs_transcription = session.scalar(
        select(Transcript.id).where(Transcript.source_video_id == video_id, Transcript.status == "completed").limit(1)
    ) is None
    if needs_transcription and video.audio_status != "ready":
        raise ValidationAppError("AUDIO_UNAVAILABLE", "Video ini tidak memiliki audio yang siap ditranskripsi; auto pipeline membutuhkan transkripsi.")

    registry = request.app.state.jobs
    if _active(registry, "auto_pipeline"):
        raise ConflictError("PIPELINE_IN_PROGRESS", "Masih ada auto pipeline yang berjalan. Tunggu selesai atau batalkan terlebih dahulu.")
    if needs_transcription and _active(registry, "transcription"):
        raise ConflictError("TRANSCRIPTION_IN_PROGRESS", "Masih ada transkripsi yang berjalan. Tunggu selesai terlebih dahulu.")
    if _active(registry, "clip_detection"):
        raise ConflictError("CLIP_DETECTION_IN_PROGRESS", "Masih ada deteksi klip yang berjalan. Tunggu selesai terlebih dahulu.")

    job = registry.create("auto_pipeline", "Menunggu antrean auto pipeline")
    asyncio.create_task(process_pipeline(video_id, pipeline_request, registry, job.id))
    return {
        "job_id": job.id, "video_id": video_id, "status": "pending", "needs_transcription": needs_transcription,
        "whisper_model": pipeline_request.whisper_model, "target_duration_preset": pipeline_request.detection.preset,
        "create_top_clips": pipeline_request.create_top_clips,
    }


@router.get("/auto-pipeline/jobs/{job_id}")
def get_auto_pipeline_job(job_id: str, request: Request) -> dict:
    job = request.app.state.jobs.get(job_id)
    if job.job_type != "auto_pipeline":
        raise AppError("PIPELINE_JOB_NOT_FOUND", "Job auto pipeline tidak ditemukan.", 404)
    return job.to_dict()


@router.post("/auto-pipeline/jobs/{job_id}/cancel")
def cancel_auto_pipeline_job(job_id: str, request: Request) -> dict:
    job = request.app.state.jobs.get(job_id)
    if job.job_type != "auto_pipeline":
        raise AppError("PIPELINE_JOB_NOT_FOUND", "Job auto pipeline tidak ditemukan.", 404)
    return request.app.state.jobs.cancel(job_id).to_dict()
