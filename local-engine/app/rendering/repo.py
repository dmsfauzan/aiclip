"""Query & serialisasi render_jobs / render_outputs."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import AppError
from app.storage.models import Clip, Project, RenderJob, RenderOutput, iso_utc

ACTIVE_STATUSES = ("pending", "processing")


def get_render_job_or_404(session: Session, render_job_id: str) -> RenderJob:
    job = session.scalars(
        select(RenderJob).options(selectinload(RenderJob.outputs)).where(RenderJob.id == render_job_id)
    ).first()
    if job is None:
        raise AppError("RENDER_JOB_NOT_FOUND", "Job render tidak ditemukan.", 404)
    return job


def output_to_dict(output: RenderOutput) -> dict:
    return {
        "id": output.id,
        "render_job_id": output.render_job_id,
        "file_path": output.file_path,
        "file_size_bytes": output.file_size_bytes,
        "width": output.width,
        "height": output.height,
        "duration_seconds": output.duration_seconds,
        "cover_path": getattr(output, "cover_path", None),
        "created_at": iso_utc(output.created_at),
    }


def render_job_to_dict(
    job: RenderJob,
    *,
    clip_title: str | None = None,
    project_id: str | None = None,
    project_name: str | None = None,
    queue_position: int | None = None,
) -> dict:
    output = job.outputs[-1] if job.outputs else None
    return {
        "id": job.id,
        "clip_id": job.clip_id,
        "clip_title": clip_title,
        "project_id": project_id,
        "project_name": project_name,
        "status": job.status,
        "progress": round(float(job.progress or 0.0), 1),
        "preset": job.preset,
        "output_filename": job.output_filename,
        "batch_id": job.batch_id,
        "message": job.message,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "render_speed": getattr(job, "render_speed", None),
        "estimated_seconds": getattr(job, "estimated_seconds", None),
        "estimated_output_bytes": getattr(job, "estimated_output_bytes", None),
        "preview_only": bool(getattr(job, "preview_only", False)),
        "preview_expires_at": iso_utc(getattr(job, "preview_expires_at", None)),
        "quality": getattr(job, "quality", "full") or "full",
        "created_at": iso_utc(job.created_at),
        "started_at": iso_utc(job.started_at),
        "finished_at": iso_utc(job.finished_at),
        "queue_position": queue_position,
        "output": output_to_dict(output) if output else None,
    }


def list_render_jobs(session: Session, *, status: str | None = None, clip_id: str | None = None, project_id: str | None = None, limit: int = 200) -> list[dict]:
    statement = (
        select(RenderJob, Clip.title, Clip.project_id, Project.name)
        .join(Clip, Clip.id == RenderJob.clip_id)
        .join(Project, Project.id == Clip.project_id)
        .options(selectinload(RenderJob.outputs))
        .order_by(RenderJob.created_at.desc())
        .limit(limit)
    )
    if status:
        statement = statement.where(RenderJob.status == status)
    if clip_id:
        statement = statement.where(RenderJob.clip_id == clip_id)
    if project_id:
        statement = statement.where(Clip.project_id == project_id)
    rows = session.execute(statement).all()
    return [
        render_job_to_dict(job, clip_title=clip_title, project_id=pid, project_name=project_name)
        for job, clip_title, pid, project_name in rows
    ]


def clip_running_job(session: Session, clip_id: str) -> RenderJob | None:
    return session.scalars(
        select(RenderJob).where(RenderJob.clip_id == clip_id, RenderJob.status.in_(ACTIVE_STATUSES)).limit(1)
    ).first()


def delete_render_job(session: Session, job: RenderJob) -> None:
    session.delete(job)


def delete_output_row(session: Session, output: RenderOutput) -> None:
    session.delete(output)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
