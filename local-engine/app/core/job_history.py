"""Persistensi riwayat job (SQLite) agar status bertahan setelah refresh/restart."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from app.core.jobs import Job
from app.storage.db import session_scope
from app.storage.models import JobHistory, iso_utc

RETENTION_DAYS = 7


def _to_dict(row: JobHistory) -> dict:
    return {
        "id": row.id,
        "type": row.job_type,
        "status": row.status,
        "progress": round(float(row.progress or 0.0), 1),
        "message": row.message,
        "result": row.result,
        "error": row.error,
        "meta": row.meta or {},
        "created_at": iso_utc(row.created_at),
        "updated_at": iso_utc(row.updated_at),
    }


def persist_job(job: Job) -> None:
    from app.storage.models import utcnow

    now = utcnow()
    with session_scope() as session:
        row = session.get(JobHistory, job.id)
        if row is None:
            row = JobHistory(
                id=job.id, job_type=job.job_type, status=job.status.value, progress=job.progress,
                message=job.message, result=job.result, error=job.error, meta=job.meta or {},
                created_at=job.created_at, updated_at=now,
            )
            session.add(row)
        else:
            row.status = job.status.value
            row.progress = job.progress
            row.message = job.message
            row.result = job.result
            row.error = job.error
            row.meta = job.meta or row.meta or {}
            row.updated_at = now


def list_history(job_type: str | None = None, limit: int = 100) -> list[dict]:
    with session_scope() as session:
        statement = select(JobHistory).order_by(JobHistory.updated_at.desc()).limit(max(1, min(500, limit)))
        if job_type:
            statement = statement.where(JobHistory.job_type == job_type)
        return [_to_dict(row) for row in session.scalars(statement).all()]


def get_history(job_id: str) -> dict | None:
    with session_scope() as session:
        row = session.get(JobHistory, job_id)
        return _to_dict(row) if row is not None else None


def recover_interrupted_jobs() -> int:
    """Job yang masih aktif saat engine berhenti ditandai gagal agar bisa di-retry."""
    now = datetime.now(timezone.utc)
    recovered = 0
    with session_scope() as session:
        rows = session.scalars(select(JobHistory).where(JobHistory.status.in_(("pending", "processing")))).all()
        for row in rows:
            row.status = "failed"
            row.error = {"code": "ENGINE_RESTARTED", "message": "Engine berhenti saat job berjalan. Silakan coba lagi."}
            row.message = "Engine berhenti saat job berjalan"
            row.updated_at = now
            recovered += 1
    return recovered


def prune_history() -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
    with session_scope() as session:
        result = session.execute(
            delete(JobHistory).where(
                JobHistory.updated_at < cutoff,
                JobHistory.status.in_(("completed", "failed", "cancelled")),
            )
        )
        return int(result.rowcount or 0)
