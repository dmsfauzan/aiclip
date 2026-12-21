"""Orkestrasi rendering: validasi, pembuatan job, batch, cancel, hapus, recovery."""
from __future__ import annotations

import re
import shutil
import uuid
from datetime import datetime, timedelta, timezone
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
from app.rendering.presets import PRESETS, resolve_preset
from app.rendering.queue import RenderQueue
from app.rendering.repo import (
    ACTIVE_STATUSES,
    clip_running_job,
    get_render_job_or_404,
    render_job_to_dict,
)
from app.storage.db import session_scope
from app.storage.models import Clip, Project, RenderJob, RenderOutput
from app.storage.repo import get_preference

logger = get_logger(__name__)

DEFAULT_NAMING_PATTERN = "{title}-{preset}"
NAMING_TOKENS = ("title", "preset", "project", "date")
NAMING_TOKEN_RE = re.compile(r"\{([^{}]*)\}")
QUALITY_OPTIONS = ("full", "720p")


def slugify(text: str, fallback: str = "clip", max_length: int = 60) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    value = value[:max_length].strip("-")
    return value or fallback


def validate_naming_pattern(pattern: str | None) -> str:
    """Validasi pola nama file render: token dikenal, tanpa kurung kurawal menggantung."""
    value = (pattern or "").strip()
    if not value:
        raise ValidationAppError("INVALID_NAMING_PATTERN", "Pola nama file tidak boleh kosong.")
    unknown = sorted({token for token in NAMING_TOKEN_RE.findall(value) if token not in NAMING_TOKENS})
    if unknown:
        raise ValidationAppError(
            "INVALID_NAMING_PATTERN",
            f"Token tidak dikenal: {', '.join('{' + t + '}' for t in unknown)}. Pilihan: "
            f"{', '.join('{' + t + '}' for t in NAMING_TOKENS)}.",
        )
    if "{" in NAMING_TOKEN_RE.sub("", value) or "}" in NAMING_TOKEN_RE.sub("", value):
        raise ValidationAppError("INVALID_NAMING_PATTERN", "Pola nama file memiliki kurung kurawal yang tidak berpasangan.")
    return value


def get_naming_pattern(session: Session) -> str:
    raw = get_preference(session, "render_naming_pattern", DEFAULT_NAMING_PATTERN)
    try:
        return validate_naming_pattern(str(raw))
    except ValidationAppError:
        return DEFAULT_NAMING_PATTERN


def default_output_filename(clip: Clip, preset_key: str, pattern: str | None = None, project_name: str | None = None) -> str:
    values = {
        "title": slugify(clip.title, "clip"),
        "preset": preset_key,
        "project": slugify(project_name or "project", "project"),
        "date": datetime.now().strftime("%Y%m%d"),
    }
    rendered = NAMING_TOKEN_RE.sub(lambda match: values.get(match.group(1), match.group(1)), pattern or DEFAULT_NAMING_PATTERN)
    name = sanitize_filename(rendered, default=f"{values['title']}-{preset_key}", max_length=140)
    if not name.lower().endswith(".mp4"):
        name = f"{name}.mp4"
    return name


def normalize_output_filename(
    raw: str | None, clip: Clip, preset_key: str, pattern: str | None = None, project_name: str | None = None,
) -> str:
    """Nama file dari pengguna disanitasi dan selalu berekstensi .mp4; kosong → pola preferensi."""
    fallback = default_output_filename(clip, preset_key, pattern, project_name)
    if raw is None or not str(raw).strip():
        return fallback
    name = sanitize_filename(str(raw).strip(), default=fallback, max_length=140)
    if not name.lower().endswith(".mp4"):
        stem = Path(name).stem if Path(name).suffix else name
        name = f"{stem}.mp4"
    if name.lower() == ".mp4":
        name = fallback
    return name


def validate_quality(quality: str | None) -> str:
    value = (quality or "full").strip().lower()
    if value not in QUALITY_OPTIONS:
        raise ValidationAppError("INVALID_QUALITY", f"Kualitas '{quality}' tidak dikenal. Pilihan: {', '.join(QUALITY_OPTIONS)}.")
    return value


def validate_variants(variants: list[str] | None) -> list[str] | None:
    if variants is None:
        return None
    keys = [str(v).strip().lower() for v in variants]
    if not keys or any(not key for key in keys):
        raise ValidationAppError("INVALID_VARIANTS", "Pilih minimal satu varian preset.")
    if len(set(keys)) != len(keys):
        raise ValidationAppError("INVALID_VARIANTS", "Varian preset tidak boleh duplikat.")
    unknown = [key for key in keys if key not in PRESETS]
    if unknown:
        raise ValidationAppError("INVALID_VARIANTS", f"Preset tidak dikenal: {', '.join(unknown)}.")
    return keys


def variant_filename(base: str, preset_key: str) -> str:
    stem = Path(base).stem
    suffix = Path(base).suffix or ".mp4"
    return f"{stem}-{preset_key}{suffix}"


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


def _prepare_targets(
    session: Session, clip_id: str, preset_key: str | None, filename: str | None, variants: list[str] | None,
) -> list[tuple[Clip, str, str]]:
    """Hasilkan daftar (clip, preset, filename). Variants → satu job per preset dengan batch_id sama."""
    clip = get_clip_or_404(session, clip_id)
    video = get_source_video(session, clip.source_video_id)
    if not video.width or not video.height:
        raise ValidationAppError("INVALID_SOURCE_SIZE", "Resolusi video sumber tidak diketahui; impor ulang video.")
    if not clip.duration or clip.duration <= 0:
        raise ValidationAppError("INVALID_CLIP_RANGE", "Durasi clip tidak valid.")
    variant_keys = validate_variants(variants)
    if clip_running_job(session, clip.id) is not None:
        raise ConflictError("RENDER_ALREADY_ACTIVE", f"Clip \"{clip.title}\" masih dalam antrean atau sedang dirender.")
    project = session.get(Project, clip.project_id)
    pattern = get_naming_pattern(session)
    project_name = project.name if project is not None else None
    raw_name = (filename or "").strip() or None
    if variant_keys:
        targets = []
        for key in variant_keys:
            base = normalize_output_filename(raw_name, clip, key, pattern, project_name)
            name = variant_filename(base, key) if (raw_name and len(variant_keys) > 1) else base
            targets.append((clip, key, name))
        return targets
    preset = resolve_preset(clip.aspect_ratio, preset_key)
    name = normalize_output_filename(raw_name, clip, preset.key, pattern, project_name)
    return [(clip, preset.key, name)]


def estimate_output_bytes(duration_seconds: float) -> int:
    """Estimasi konservatif ukuran file output (≈1,5 MB/dtk × 1,2 + 200 MB cadangan)."""
    return int(max(1.0, float(duration_seconds)) * 1.5 * 1024 * 1024 * 1.2) + 200 * 1024 * 1024


def ensure_render_space(durations: list[float]) -> None:
    settings = get_settings()
    total = sum(estimate_output_bytes(d) for d in durations)
    ensure_free_space(total, path=settings.output_path, reserve_mb=settings.disk_reserve_mb)


def estimate_render_seconds(session: Session, preset_key: str, duration: float) -> float:
    """Estimasi durasi render berdasarkan kecepatan historis (x realtime) atau default 0.6x."""
    speeds = [float(s) for s in session.scalars(
        select(RenderJob.render_speed).where(
            RenderJob.render_speed.is_not(None), RenderJob.status == "completed", RenderJob.preview_only == False,  # noqa: E712
            RenderJob.preset == preset_key,
        ).order_by(RenderJob.finished_at.desc()).limit(20)
    ).all() if s and s > 0]
    average_speed = (sum(speeds) / len(speeds)) if speeds else 0.6
    return round(max(1.0, float(duration)) / max(0.05, average_speed), 1)


def _insert_job(
    session: Session, jobs: JobRegistry, queue: RenderQueue | None, clip: Clip, preset_key: str, filename: str,
    batch_id: str | None, *, preview_only: bool = False, quality: str = "full",
) -> str:
    settings = get_settings()
    job_id = uuid.uuid4().hex
    duration = min(float(clip.duration), float(settings.render_preview_seconds)) if preview_only else float(clip.duration)
    jobs.create("render", "Menunggu antrean preview" if preview_only else "Menunggu antrean render", job_id=job_id)
    expires = datetime.now(timezone.utc) + timedelta(hours=settings.render_preview_ttl_hours) if preview_only else None
    row = RenderJob(
        id=job_id, clip_id=clip.id, status="pending", progress=0.0, preset=preset_key,
        output_filename=filename, batch_id=batch_id,
        message="Menunggu antrean preview" if preview_only else "Menunggu antrean render",
        preview_only=preview_only, preview_expires_at=expires, quality=quality,
        estimated_seconds=estimate_render_seconds(session, preset_key, duration),
        estimated_output_bytes=estimate_output_bytes(duration),
    )
    session.add(row)
    session.commit()
    if queue is not None:
        queue.enqueue(job_id)
    return job_id


def create_render_job(
    session: Session, jobs: JobRegistry, queue: RenderQueue | None, clip_id: str,
    preset_key: str | None = None, filename: str | None = None, *,
    quality: str | None = "full", variants: list[str] | None = None,
) -> dict:
    resolved_quality = validate_quality(quality)
    targets = _prepare_targets(session, clip_id, preset_key, filename, variants)
    ensure_render_space([clip.duration for clip, _p, _n in targets])
    if len(targets) == 1:
        clip, resolved_preset, resolved_name = targets[0]
        job_id = _insert_job(session, jobs, queue, clip, resolved_preset, resolved_name, None, quality=resolved_quality)
        return _job_detail(session, queue, job_id)
    batch_id = uuid.uuid4().hex
    job_ids = [
        _insert_job(session, jobs, queue, clip, resolved_preset, resolved_name, batch_id, quality=resolved_quality)
        for clip, resolved_preset, resolved_name in targets
    ]
    details = [_job_detail(session, queue, job_id) for job_id in job_ids]
    return {"batch_id": batch_id, "id": details[0]["id"], "jobs": details}


def create_preview_job(session: Session, jobs: JobRegistry, queue: RenderQueue | None, clip_id: str, preset_key: str | None = None) -> dict:
    """Draft preview cepat: resolusi 480p, durasi min(clip, RENDER_PREVIEW_SECONDS), output di data/work/previews."""
    settings = get_settings()
    clip = get_clip_or_404(session, clip_id)
    video = get_source_video(session, clip.source_video_id)
    if not video.width or not video.height:
        raise ValidationAppError("INVALID_SOURCE_SIZE", "Resolusi video sumber tidak diketahui; impor ulang video.")
    if not clip.duration or clip.duration <= 0:
        raise ValidationAppError("INVALID_CLIP_RANGE", "Durasi clip tidak valid.")
    preset = resolve_preset(clip.aspect_ratio, preset_key)
    preview_seconds = min(float(clip.duration), float(max(1, settings.render_preview_seconds)))
    cleanup_expired_previews(session)
    filename = f"{slugify(clip.title, 'clip')}-preview.mp4"
    job_id = uuid.uuid4().hex
    jobs.create("render", "Menunggu antrean preview", job_id=job_id)
    expires = datetime.now(timezone.utc) + timedelta(hours=settings.render_preview_ttl_hours)
    row = RenderJob(
        id=job_id, clip_id=clip.id, status="pending", progress=0.0, preset=preset.key, output_filename=filename,
        message="Menunggu antrean preview", preview_only=True, preview_expires_at=expires,
        estimated_seconds=estimate_render_seconds(session, preset.key, preview_seconds),
        estimated_output_bytes=estimate_output_bytes(preview_seconds),
    )
    session.add(row)
    session.commit()
    if queue is not None:
        queue.enqueue(job_id)
    return _job_detail(session, queue, job_id)


def cleanup_expired_previews(session: Session | None = None) -> int:
    """Hapus job preview yang melewati TTL beserta file preview-nya."""
    settings = get_settings()
    now = datetime.now(timezone.utc)

    def _run(db: Session) -> int:
        rows = db.scalars(
            select(RenderJob).options(selectinload(RenderJob.outputs)).where(
                RenderJob.preview_only == True,  # noqa: E712
                RenderJob.preview_expires_at.is_not(None),
                RenderJob.preview_expires_at < now,
            )
        ).all()
        removed = 0
        for row in rows:
            for output in row.outputs:
                try:
                    path = validate_managed_path(output.file_path, must_exist=False)
                    if path.is_file():
                        path.unlink()
                except (OSError, AppError):
                    pass
            preview_dir = settings.data_path / "work" / "previews" / row.id
            shutil.rmtree(preview_dir, ignore_errors=True)
            db.delete(row)
            removed += 1
        if removed:
            db.commit()
        return removed

    if session is not None:
        return _run(session)
    with session_scope() as db:
        return _run(db)


def delete_preview_job(session: Session, render_job_id: str) -> None:
    row = get_render_job_or_404(session, render_job_id)
    if not row.preview_only:
        raise ValidationAppError("NOT_A_PREVIEW", "Job ini bukan preview render.")
    if row.status in ACTIVE_STATUSES:
        raise ConflictError("RENDER_JOB_ACTIVE", "Preview masih berjalan. Batalkan terlebih dahulu.")
    settings = get_settings()
    for output in row.outputs:
        try:
            path = validate_managed_path(output.file_path, must_exist=False)
            if path.is_file():
                path.unlink()
        except (OSError, AppError):
            pass
    shutil.rmtree(settings.data_path / "work" / "previews" / row.id, ignore_errors=True)
    session.delete(row)
    session.commit()


def create_batch(session: Session, jobs: JobRegistry, queue: RenderQueue | None, items: list[dict]) -> dict:
    settings = get_settings()
    if not items:
        raise ValidationAppError("EMPTY_BATCH", "Pilih minimal satu clip untuk dirender.")
    if len(items) > settings.render_max_batch:
        raise ValidationAppError("BATCH_TOO_LARGE", f"Maksimal {settings.render_max_batch} clip per batch render.")
    # Validasi seluruh item dulu agar batch tidak tersimpan setengah jalan.
    prepared: list[tuple[Clip, str, str, str]] = []
    seen_clips: set[str] = set()
    for item in items:
        quality = validate_quality(item.get("quality"))
        targets = _prepare_targets(
            session, str(item.get("clip_id") or ""), item.get("preset"), item.get("filename"), item.get("variants"),
        )
        if targets[0][0].id in seen_clips:
            raise ValidationAppError("DUPLICATE_CLIP_IN_BATCH", f"Clip \"{targets[0][0].title}\" muncul lebih dari sekali dalam batch.")
        seen_clips.add(targets[0][0].id)
        for clip, preset_key, filename in targets:
            prepared.append((clip, preset_key, filename, quality))
    ensure_render_space([clip.duration for clip, _preset, _name, _q in prepared])

    batch_id = uuid.uuid4().hex
    job_ids: list[str] = []
    for clip, preset_key, filename, quality in prepared:
        job_ids.append(_insert_job(session, jobs, queue, clip, preset_key, filename, batch_id, quality=quality))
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
    if output.cover_path:
        try:
            cover = validate_managed_path(output.cover_path, must_exist=False)
            if cover.is_file() and cover.resolve().is_relative_to(output_root):
                cover.unlink()
        except (OSError, AppError):
            logger.warning("File cover tidak dapat dihapus: %s", output.cover_path)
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
    try:
        cleanup_expired_previews()
    except Exception:  # pragma: no cover - cleanup tidak boleh menggagalkan startup
        logger.exception("Gagal membersihkan preview kedaluwarsa")
    return recovered
