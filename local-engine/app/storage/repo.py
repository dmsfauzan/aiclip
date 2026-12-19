"""Operasi database tingkat dasar yang dipakai API layer."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.config import AISettingsUpdate
from app.core.config import get_settings
from app.core.errors import NotFoundError
from app.storage.crypto import decrypt_secret, encrypt_secret, redact_secret
from app.storage.models import (
    AISetting,
    Clip,
    ClipCandidate,
    LocalPreference,
    Project,
    RenderJob,
    SourceVideo,
    iso_utc,
)

# --------------------------------------------------------------------- projects


def project_to_dict(project: Project, video_count: int = 0, clip_count: int = 0) -> dict:
    return {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "status": project.status,
        "video_count": video_count,
        "clip_count": clip_count,
        "created_at": iso_utc(project.created_at),
        "updated_at": iso_utc(project.updated_at),
    }


def list_projects(session: Session) -> list[dict]:
    video_counts = (
        select(SourceVideo.project_id, func.count(SourceVideo.id).label("total"))
        .group_by(SourceVideo.project_id)
        .subquery()
    )
    clip_counts = (
        select(Clip.project_id, func.count(Clip.id).label("total")).group_by(Clip.project_id).subquery()
    )
    rows = session.execute(
        select(
            Project,
            func.coalesce(video_counts.c.total, 0),
            func.coalesce(clip_counts.c.total, 0),
        )
        .outerjoin(video_counts, video_counts.c.project_id == Project.id)
        .outerjoin(clip_counts, clip_counts.c.project_id == Project.id)
        .order_by(Project.updated_at.desc(), Project.created_at.desc())
    ).all()
    return [project_to_dict(p, int(v), int(c)) for p, v, c in rows]


def get_project_or_404(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise NotFoundError("PROJECT_NOT_FOUND", "Project tidak ditemukan.")
    return project


def get_project_detail(session: Session, project_id: str) -> dict:
    project = get_project_or_404(session, project_id)
    video_count = session.scalar(
        select(func.count(SourceVideo.id)).where(SourceVideo.project_id == project_id)
    ) or 0
    clip_count = session.scalar(select(func.count(Clip.id)).where(Clip.project_id == project_id)) or 0
    return project_to_dict(project, int(video_count), int(clip_count))


def create_project(session: Session, name: str, description: str = "") -> Project:
    project = Project(name=name.strip(), description=description.strip())
    session.add(project)
    session.flush()
    return project


def delete_project(session: Session, project_id: str) -> None:
    project = get_project_or_404(session, project_id)
    session.delete(project)


# --------------------------------------------------------------------- dashboard


def dashboard_stats(session: Session) -> dict:
    def count(model) -> int:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)

    recent = list_projects(session)[:5]
    return {
        "total_projects": count(Project),
        "total_source_videos": count(SourceVideo),
        "total_clips": count(Clip),
        "total_clip_candidates": count(ClipCandidate),
        "total_render_jobs": count(RenderJob),
        "recent_projects": recent,
    }


# --------------------------------------------------------------------- AI settings


def _default_ai_row() -> AISetting:
    settings = get_settings()
    return AISetting(
        id=1,
        provider="ollama",
        model=settings.ollama_default_model,
        base_url=settings.ollama_base_url,
        api_key_encrypted=None,
        temperature=0.4,
        max_tokens=1024,
    )


def get_ai_row(session: Session) -> AISetting:
    """Ambil baris ai_settings; membuat baris default bila belum ada (jalur tulis)."""
    row = session.get(AISetting, 1)
    if row is None:
        row = _default_ai_row()
        session.add(row)
        session.flush()
    return row


def _effective_ai(session: Session) -> dict:
    """Baca konfigurasi AI efektif TANPA menulis ke database.

    Penting: endpoint GET dan job latar belakang hanya membaca; jika baris
    ai_settings belum ada, nilai default dari environment dipakai langsung
    sehingga tidak menimbulkan transaksi tulis yang bisa mengunci SQLite.
    """
    row = session.get(AISetting, 1)
    if row is not None:
        return {
            "provider": row.provider,
            "model": row.model,
            "base_url": row.base_url,
            "api_key_encrypted": row.api_key_encrypted,
            "temperature": row.temperature,
            "max_tokens": row.max_tokens,
        }
    defaults = _default_ai_row()
    return {
        "provider": defaults.provider,
        "model": defaults.model,
        "base_url": defaults.base_url,
        "api_key_encrypted": None,
        "temperature": defaults.temperature,
        "max_tokens": defaults.max_tokens,
    }


def resolve_ai_config(session: Session) -> dict:
    """Konfigurasi efektif (termasuk API key plaintext) untuk request keluar."""
    row = _effective_ai(session)
    settings = get_settings()
    api_key = decrypt_secret(row["api_key_encrypted"])
    if not api_key and row["provider"] == "9router" and settings.nine_router_api_key:
        api_key = settings.nine_router_api_key
    return {"api_key": api_key, **{k: row[k] for k in ("provider", "model", "base_url", "temperature", "max_tokens")}}


def ai_settings_to_dict(session: Session) -> dict:
    row = _effective_ai(session)
    settings = get_settings()
    key = decrypt_secret(row["api_key_encrypted"])
    if not key and row["provider"] == "9router":
        key = settings.nine_router_api_key or None
    configured, hint = redact_secret(key)
    return {
        "provider": row["provider"],
        "model": row["model"],
        "base_url": row["base_url"],
        "api_key_configured": configured,
        "api_key_hint": hint,
        "temperature": row["temperature"],
        "max_tokens": row["max_tokens"],
        "api_key_from_env": bool(not row["api_key_encrypted"] and row["provider"] == "9router" and settings.nine_router_api_key),
    }


def save_ai_settings(session: Session, update: AISettingsUpdate) -> AISetting:
    row = get_ai_row(session)
    row.provider = update.provider
    row.model = update.model.strip()
    row.base_url = update.base_url.strip().rstrip("/")
    row.temperature = update.temperature
    row.max_tokens = update.max_tokens
    if update.api_key is not None:
        key = update.api_key.strip()
        row.api_key_encrypted = encrypt_secret(key) if key else None
    session.flush()
    return row


# --------------------------------------------------------------------- preferences


def get_preference(session: Session, key: str, default=None):
    row = session.get(LocalPreference, key)
    return row.value_json if row is not None else default


def set_preference(session: Session, key: str, value) -> None:
    row = session.get(LocalPreference, key)
    if row is None:
        row = LocalPreference(key=key, value_json=value)
        session.add(row)
    else:
        row.value_json = value
    session.flush()


def all_preferences(session: Session) -> dict:
    rows = session.scalars(select(LocalPreference)).all()
    return {r.key: r.value_json for r in rows}
