"""Query & persistensi clip_candidates."""
from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.clip_detection.parser import DraftCandidate
from app.storage.models import ClipCandidate, iso_utc


def candidate_to_dict(row: ClipCandidate) -> dict:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "source_video_id": row.source_video_id,
        "transcript_id": row.transcript_id,
        "title": row.title,
        "start_time": row.start_time,
        "end_time": row.end_time,
        "duration": row.duration,
        "hook": row.hook,
        "reason": row.reason,
        "score": row.score,
        "transcript": row.transcript_text,
        "target_duration_preset": row.target_duration_preset,
        "provider": row.provider,
        "model": row.model,
        "created_at": iso_utc(row.created_at),
    }


def list_candidates(session: Session, video_id: str) -> list[dict]:
    rows = session.scalars(
        select(ClipCandidate)
        .where(ClipCandidate.source_video_id == video_id)
        .order_by(ClipCandidate.score.desc(), ClipCandidate.duration.desc(), ClipCandidate.created_at.asc())
    ).all()
    return [candidate_to_dict(r) for r in rows]


def replace_candidates(
    session: Session,
    *,
    project_id: str,
    video_id: str,
    transcript_id: str,
    candidates: list[DraftCandidate],
    preset: str,
    provider: str,
    model: str,
) -> list[dict]:
    """Ganti seluruh kandidat video dengan hasil deteksi terbaru (dalam transaksi)."""
    session.execute(delete(ClipCandidate).where(ClipCandidate.source_video_id == video_id))
    rows: list[ClipCandidate] = []
    for draft in candidates:
        row = ClipCandidate(
            project_id=project_id,
            source_video_id=video_id,
            transcript_id=transcript_id,
            title=draft.title,
            start_time=draft.start_time,
            end_time=draft.end_time,
            duration=draft.duration,
            hook=draft.hook,
            reason=draft.reason,
            score=draft.score,
            transcript_text=draft.transcript_text,
            target_duration_preset=preset,
            provider=provider,
            model=model,
        )
        session.add(row)
        rows.append(row)
    session.flush()
    return [candidate_to_dict(r) for r in rows]


def delete_candidate(session: Session, candidate_id: str) -> bool:
    row = session.get(ClipCandidate, candidate_id)
    if row is None:
        return False
    session.delete(row)
    return True


def clear_video_candidates(session: Session, video_id: str) -> int:
    result = session.execute(delete(ClipCandidate).where(ClipCandidate.source_video_id == video_id))
    return int(result.rowcount or 0)
