"""Orkestrasi rendering: validasi, pembuatan job, batch, cancel, hapus, recovery."""
from __future__ import annotations

import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.clips.repo import get_clip_or_404, get_source_video
from app.core.config import get_settings
from app.core.disk import ensure_free_space
from app.core.errors import AppError, ConflictError, ValidationAppError
from app.core.jobs import JobRegistry
from app.core.logging import get_logger
from app.core.paths import sanitize_filename, validate_managed_path
from app.rendering.presets import resolve_preset
from app.rendering.queue import RenderQueue
from app.rendering.repo import (
    ACTIVE_STATUSES,
    clip_running_job,
    get_render_job_or_404,
    render_job_to_dict,
)
from app.storage.db import session_scope
from app.storage.models import Clip, Project, RenderJob, RenderOutput

logger = get_logger(__name__)


def slugify(text: str, fallback: str = "clip", max_length: int = 60) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    value = value[:max_length].strip("-")
    return value or fallback


def default_output_filename(clip: Clip, preset_key: str) -> str:
    return f"{slugify(clip.title, 'clip')}-{preset_key}.mp4"


def normalize_output_filename(raw: str | None, clip: Clip, preset_key: str) -> str:
    """Nama file dari pengguna disanitasi dan selalu berekstensi .mp4."""
    if raw is None or not str(raw).strip():
        return default_output_filename(clip, preset_key)
    name = sanitize_filename(str(raw).strip(), default=f"{slugify(clip.title, 'clip')}-{preset_key}.mp4", max_length=140)
    if not name.lower().endswith(".mp4"):
        stem = Path(name).stem if Path(name).suffix else name
        name = f"{stem}.mp4"
    if name.lower() == ".mp4":
        name = default_output_filename(clip, preset_key)
    return name


def _job_detail(session: Session, queue: RenderQueue | None, render_job_id: str) -> dict:
    session.expire_all()
    row = session.execute(
        select(RenderJob, Clip.title, Clip.project_id, Project.name)
        .join(Clip, Clip.id == RenderJob.clip_id)
        .join(Project, Project.id == Clip.project_id)
        .options(selectinload(RenderJob.outputs))
        .where(RenderJob.id == render_job_id)
    ).first()
    if row is None:
        raise AppError("RENDER_JOB_NOT_FOUND", "Job render tidak ditemukan.", 404)
    job, clip_title, project_id, project_name = row
    position = queue.position(render_job_id) if (queue is not None and job.status == "pending") else None
    return render_job_to_dict(job, clip_title=clip_title, project_id=project_id, project_name=project_name, queue_position=position)


def _prepare_item(session: Session, clip_id: str, preset_key: str | None, filename: str | None) -> tuple[Clip, str, str]:
    clip = get_clip_or_404(session, clip_id)
    video = get_source_video(session, clip.source_video_id)
    if not video.width or not video.height:
        raise ValidationAppError("INVALID_SOURCE_SIZE", "Resolusi video sumber tidak diketahui; impor ulang video.")
    if not clip.duration or clip.duration <= 0:
        raise ValidationAppError("INVALID_CLIP_RANGE", "Durasi clip tidak valid.")
    preset = resolve_preset(clip.aspect_ratio, preset_key)
    if clip_running_job(session, clip.id) is not None:
        raise ConflictError("RENDER_ALREADY_ACTIVE", f"Clip \"{clip.title}\" masih dalam antrean atau sedang dirender.")
    return clip, preset.key, normalize_output_filename(filename, clip, preset.key)


def estimate_output_bytes(duration_seconds: float) -> int:
    """Estimasi konservatif ukuran file output (≈1,5 MB/dtk × 1,2 + 200 MB cadangan)."""
    return int(max(1.0, float(duration_seconds)) * 1.5 * 1024 * 1024 * 1.2) + 200 * 1024 * 1024


def ensure_render_space(durations: list[float]) -> None:
    settings = get_settings()
    total = sum(estimate_output_bytes(d) for d in durations)
    ensure_free_space(total, path=settings.output_path, reserve_mb=settings.disk_reserve_mb)


def _insert_job(session: Session, jobs: JobRegistry, queue: RenderQueue | None, clip: Clip, preset_key: str, filename: str, batch_id: str | None) -> str:
    job_id = uuid.uuid4().hex
    jobs.create("render", "Menunggu antrean render", job_id=job_id)
    row = RenderJob(
        id=job_id, clip_id=clip.id, status="pending", progress=0.0, preset=preset_key,
        output_filename=filename, batch_id=batch_id, message="Menunggu antrean render",
    )
    session.add(row)
    session.commit()
    if queue is not None:
        queue.enqueue(job_id)
    return job_id


def create_render_job(session: Session, jobs: JobRegistry, queue: RenderQueue | None, clip_id: str, preset_key: str | None = None, filename: str | None = None) -> dict:
    clip, resolved_preset, resolved_name = _prepare_item(session, clip_id, preset_key, filename)
    ensure_render_space([clip.duration])
    job_id = _insert_job(session, jobs, queue, clip, resolved_preset, resolved_name, None)
    return _job_detail(session, queue, job_id)


def create_batch(session: Session, jobs: JobRegistry, queue: RenderQueue | None, items: list[dict]) -> dict:
    settings = get_settings()
    if not items:
        raise ValidationAppError("EMPTY_BATCH", "Pilih minimal satu clip untuk dirender.")
    if len(items) > settings.render_max_batch:
        raise ValidationAppError("BATCH_TOO_LARGE", f"Maksimal {settings.render_max_batch} clip per batch render.")
    # Validasi seluruh item dulu agar batch tidak tersimpan setengah jalan.
    prepared: list[tuple[Clip, str, str]] = []
    seen_clips: set[str] = set()
    for item in items:
        clip, preset_key, filename = _prepare_item(session, str(item.get("clip_id") or ""), item.get("preset"), item.get("filename"))
        if clip.id in seen_clips:
            raise ValidationAppError("DUPLICATE_CLIP_IN_BATCH", f"Clip \"{clip.title}\" muncul lebih dari sekali dalam batch.")
        seen_clips.add(clip.id)
        prepared.append((clip, preset_key, filename))
    ensure_render_space([clip.duration for clip, _preset, _name in prepared])

    batch_id = uuid.uuid4().hex
    job_ids: list[str] = []
    for clip, preset_key, filename in prepared:
        job_ids.append(_insert_job(session, jobs, queue, clip, preset_key, filename, batch_id))
    return {"batch_id": batch_id, "jobs": [_job_detail(session, queue, job_id) for job_id in job_ids]}


def get_render_job(session: Session, queue: RenderQueue | None, render_job_id: str) -> dict:
    return _job_detail(session, queue, render_job_id)


def list_jobs(session: Session, queue: RenderQueue | None, *, status: str | None = None, clip_id: str | None = None, project_id: str | None = None) -> dict:
    from app.rendering.repo import list_render_jobs

    items = list_render_jobs(session, status=status, clip_id=clip_id, project_id=project_id)
    for item in items:
        item["queue_position"] = queue.position(item["id"]) if (queue is not None and item["status"] == "pending") else None
    return {"items": items, "queue_length": queue.waiting_count if queue is not None else 0}


def cancel_render_job(session: Session, jobs: JobRegistry, queue: RenderQueue | None, render_job_id: str) -> dict:
    row = get_render_job_or_404(session, render_job_id)
    if row.status in ACTIVE_STATUSES:
        try:
            jobs.cancel(render_job_id)
        except AppError:
            pass
        if queue is not None:
            queue.remove_waiting(render_job_id)
        row.status = "cancelled"
        row.message = "Dibatalkan oleh pengguna"
        row.finished_at = datetime.now(timezone.utc)
        session.commit()
    return _job_detail(session, queue, render_job_id)


def delete_render_job(session: Session, render_job_id: str) -> None:
    row = get_render_job_or_404(session, render_job_id)
    if row.status in ACTIVE_STATUSES:
        raise ConflictError("RENDER_JOB_ACTIVE", "Job masih berjalan. Batalkan terlebih dahulu sebelum menghapus riwayat.")
    session.delete(row)
    session.commit()


def delete_render_output(session: Session, output_id: str) -> None:
    output = session.get(RenderOutput, output_id)
    if output is None:
        raise AppError("RENDER_OUTPUT_NOT_FOUND", "Output render tidak ditemukan.", 404)
    settings = get_settings()
    output_root = settings.output_path.resolve()
    try:
        path = validate_managed_path(output.file_path, must_exist=False)
        if path.is_file() and path.resolve().is_relative_to(output_root):
            path.unlink()
    except (OSError, AppError):
        logger.warning("File output tidak dapat dihapus: %s", output.file_path)
    session.delete(output)
    session.commit()


def get_output_or_404(session: Session, output_id: str) -> RenderOutput:
    output = session.get(RenderOutput, output_id)
    if output is None:
        raise AppError("RENDER_OUTPUT_NOT_FOUND", "Output render tidak ditemukan.", 404)
    return output


def recover_stale_render_jobs() -> int:
    """Dipanggil saat startup: job yang terputus karena engine berhenti ditandai gagal."""
    settings = get_settings()
    shutil.rmtree(settings.data_path / "work" / "render", ignore_errors=True)
    recovered = 0
    with session_scope() as session:
        rows = session.scalars(select(RenderJob).where(RenderJob.status.in_(ACTIVE_STATUSES))).all()
        for row in rows:
            row.status = "failed"
            row.error_code = "ENGINE_RESTARTED"
            row.error_message = "Engine berhenti saat render berjalan. Silakan render ulang clip ini."
            row.message = "Engine berhenti saat render berjalan"
            row.finished_at = datetime.now(timezone.utc)
            recovered += 1
    if recovered:
        logger.info("Recovery render: %s job ditandai gagal (engine restart)", recovered)
    return recovered
