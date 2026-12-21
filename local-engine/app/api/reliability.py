"""PHASE 7: reliability endpoints — storage, Whisper models, backups/restore, token rotation, logs."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select, text

from app.core.config import get_settings
from app.core.disk import directory_size, ensure_free_space, storage_summary
from app.core.errors import AppError, ConflictError, ValidationAppError
from app.core.logging import get_logger
from app.core.security import rotate_token, secure_secret_file
from app.storage.db import dispose_db, init_db, session_scope
from app.storage.models import Clip, Project, RenderOutput, SourceVideo
from app.transcription.service import WHISPER_MODELS as TRANSCRIPTION_MODELS
from app.transcription.service import is_available as whisper_available
from app.transcription.service import loaded_model_names

logger = get_logger(__name__)
router = APIRouter(tags=["reliability"])

WHISPER_MODELS = TRANSCRIPTION_MODELS
MODEL_SIZE_MB = {"tiny": 80, "base": 150, "small": 500, "medium": 1600, "large-v3": 3200}
_ACTIVE_JOB_STATUSES = {"pending", "processing"}
_BACKUP_RE = r"^aiclip-backup-[0-9]{8}-[0-9]{6}(-[0-9]+)?\.zip$"


class CleanupRequest(BaseModel):
    dry_run: bool = False


# ------------------------------------------------------------------ storage


@router.get("/storage/summary")
def get_storage_summary() -> dict:
    return storage_summary()


def _remove_paths(paths: list[Path], *, dry_run: bool) -> list[dict]:
    removed = []
    for path in paths:
        try:
            if not path.exists():
                continue
            size = directory_size(path) if path.is_dir() else path.stat().st_size
            removed.append({"path": str(path), "bytes": size})
            if not dry_run:
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)
        except OSError:
            continue
    return removed


@router.post("/storage/cleanup")
def cleanup_storage(payload: CleanupRequest | None = None) -> dict:
    """Hapus file sementara yatim: work/render, work/crops, work & thumbnail & upload tanpa video di DB."""
    settings = get_settings()
    dry_run = bool(payload.dry_run) if payload else False
    with session_scope() as session:
        video_ids = {row for row in session.scalars(select(SourceVideo.id)).all()}
        projects = {row for row in session.scalars(select(Project.id)).all()}

    targets: list[Path] = []
    # 1) Selalu transient: hasil kerja render & frame smart crop
    for transient in (settings.data_path / "work" / "render", settings.data_path / "work" / "crops"):
        if transient.exists():
            targets.extend(item for item in transient.iterdir())
    # 2) Work/thumbnail milik video yang sudah tidak ada di database
    for root in (settings.data_path / "work", settings.data_path / "thumbnails"):
        if root.exists():
            targets.extend(item for item in root.iterdir() if item.name not in {"render", "crops"} and item.name not in video_ids)
    # 3) Upload milik project/video yatim
    uploads = settings.data_path / "uploads"
    if uploads.exists():
        for project_dir in uploads.iterdir():
            if not project_dir.is_dir():
                continue
            if project_dir.name not in projects:
                targets.append(project_dir)
                continue
            targets.extend(video_dir for video_dir in project_dir.iterdir() if video_dir.is_dir() and video_dir.name not in video_ids)
    removed = _remove_paths(targets, dry_run=dry_run)
    return {"dry_run": dry_run, "removed": len(removed), "freed_bytes": sum(item["bytes"] for item in removed), "items": removed[:100]}


# ------------------------------------------------------------------ Whisper models


def _model_dir(model: str) -> Path:
    if model not in WHISPER_MODELS:
        raise ValidationAppError("INVALID_WHISPER_MODEL", f"Model Whisper tidak dikenal. Pilihan: {', '.join(WHISPER_MODELS)}.")
    return get_settings().whisper_models_path / f"models--Systran--faster-whisper-{model}"


@router.get("/models/whisper")
def list_whisper_models() -> dict:
    loaded = set(loaded_model_names())
    items = []
    for model in WHISPER_MODELS:
        path = _model_dir(model)
        items.append({
            "model": model,
            "downloaded": path.is_dir() and any(path.iterdir()),
            "bytes": directory_size(path) if path.exists() else 0,
            "estimated_mb": MODEL_SIZE_MB[model],
            "loaded": model in loaded,
            "active": model == get_settings().whisper_model,
        })
    return {"items": items, "available": whisper_available()}


def _download_model_sync(model: str) -> str:
    from faster_whisper.utils import download_model

    return download_model(model, cache_dir=str(get_settings().whisper_models_path))


async def _process_model_download(model: str, jobs, job_id: str) -> None:
    settings = get_settings()
    try:
        if not whisper_available():
            raise AppError("WHISPER_NOT_INSTALLED", "Faster-Whisper belum terpasang. Jalankan scripts\\setup.ps1.", 503)
        target = _model_dir(model)
        estimate = MODEL_SIZE_MB[model] * 1024 * 1024
        ensure_free_space(estimate, path=settings.data_path, reserve_mb=settings.disk_reserve_mb)
        jobs.mark_processing(job_id, f"Mengunduh model Whisper '{model}'...")
        task = asyncio.get_running_loop().run_in_executor(None, _download_model_sync, model)
        while not task.done():
            size = directory_size(target) if target.exists() else 0
            jobs.update_progress(job_id, min(95.0, size / max(estimate, 1) * 100), f"Mengunduh model '{model}'... {size / 1048576:.0f} / ±{MODEL_SIZE_MB[model]} MB")
            await asyncio.sleep(1.0)
        await task
        jobs.complete(job_id, {"model": model, "bytes": directory_size(target)}, f"Model '{model}' siap digunakan")
    except AppError as exc:
        jobs.fail(job_id, exc.code, exc.message)
    except Exception:
        logger.exception("Unduhan model Whisper %s gagal", model)
        jobs.fail(job_id, "MODEL_DOWNLOAD_FAILED", "Gagal mengunduh model Whisper. Periksa koneksi internet dan logs\\engine.log.")


@router.post("/models/whisper/{model}/download")
async def download_whisper_model(model: str, request: Request) -> dict:
    _model_dir(model)  # validasi nama model
    registry = request.app.state.jobs
    if any(job.job_type == "model_download" and job.status.value in _ACTIVE_JOB_STATUSES for job in registry.list()):
        raise ConflictError("MODEL_DOWNLOAD_IN_PROGRESS", "Masih ada unduhan model yang berjalan.")
    job = registry.create("model_download", f"Menunggu unduhan model '{model}'")
    asyncio.create_task(_process_model_download(model, registry, job.id))
    return {"job_id": job.id, "model": model, "status": "pending"}


@router.delete("/models/whisper/{model}", status_code=204)
def delete_whisper_model(model: str) -> Response:
    path = _model_dir(model)
    if model in loaded_model_names():
        raise ConflictError("MODEL_IN_USE", f"Model '{model}' sedang dimuat di memori. Restart engine sebelum menghapusnya.")
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    return Response(status_code=204)


# ------------------------------------------------------------------ backups & restore


def _next_backup_path(directory: Path, prefix: str = "aiclip-backup") -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = directory / f"{prefix}-{stamp}.zip"
    counter = 2
    while candidate.exists():
        candidate = directory / f"{prefix}-{stamp}-{counter}.zip"
        counter += 1
    return candidate


def _sqlite_snapshot(target: Path) -> None:
    settings = get_settings()
    target.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(str(settings.db_path))
    destination = sqlite3.connect(str(target))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()


def _create_backup_file(prefix: str = "aiclip-backup") -> dict:
    settings = get_settings()
    settings.backups_path.mkdir(parents=True, exist_ok=True)
    archive = _next_backup_path(settings.backups_path, prefix)
    temp_db = archive.with_suffix(".tmpdb")
    try:
        _sqlite_snapshot(temp_db)
        with session_scope() as session:
            counts = {
                "projects": int(session.scalar(select(func.count()).select_from(Project)) or 0),
                "clips": int(session.scalar(select(func.count()).select_from(Clip)) or 0),
                "render_outputs": int(session.scalar(select(func.count()).select_from(RenderOutput)) or 0),
            }
            revision = None
            try:
                revision = session.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()
            except Exception:
                revision = None
        manifest = {"app_version": "0.1.0-phase7", "created_at": datetime.now(timezone.utc).isoformat(), "schema_revision": revision, "counts": counts}
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(temp_db, "aiclip.db")
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    finally:
        temp_db.unlink(missing_ok=True)
    secure_secret_file(archive)
    # Retensi: simpan backup_keep terbaru (backup reguler saja).
    if prefix == "aiclip-backup":
        archives = sorted(settings.backups_path.glob("aiclip-backup-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in archives[max(1, settings.backup_keep):]:
            old.unlink(missing_ok=True)
    return {"name": archive.name, "bytes": archive.stat().st_size, "modified_at": datetime.fromtimestamp(archive.stat().st_mtime, tz=timezone.utc).isoformat(), "manifest": manifest}


@router.post("/storage/backup", status_code=201)
def create_backup() -> dict:
    return _create_backup_file()


@router.get("/storage/backups")
def list_backups() -> dict:
    settings = get_settings()
    items = []
    if settings.backups_path.exists():
        for path in sorted(settings.backups_path.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True):
            manifest = None
            try:
                with zipfile.ZipFile(path) as zf:
                    if "manifest.json" in zf.namelist():
                        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            except (zipfile.BadZipFile, ValueError, OSError):
                manifest = None
            items.append({"name": path.name, "bytes": path.stat().st_size, "modified_at": datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(), "manifest": manifest})
    return {"items": items}


def _backup_path_or_404(name: str) -> Path:
    if Path(name).name != name or not name.lower().endswith(".zip"):
        raise ValidationAppError("INVALID_BACKUP_NAME", "Nama backup tidak valid.")
    path = get_settings().backups_path / name
    if not path.is_file():
        raise AppError("BACKUP_NOT_FOUND", "Backup tidak ditemukan.", 404)
    return path


@router.delete("/storage/backups/{name}", status_code=204)
def delete_backup(name: str) -> Response:
    _backup_path_or_404(name).unlink()
    return Response(status_code=204)


@router.post("/storage/backups/{name}/restore")
def restore_backup(name: str, request: Request) -> dict:
    """Pulihkan database dari backup zip. Media (uploads/output) tidak disentuh."""
    path = _backup_path_or_404(name)
    settings = get_settings()
    queue = getattr(request.app.state, "render_queue", None)
    active_jobs = [job for job in request.app.state.jobs.list() if job.status.value in _ACTIVE_JOB_STATUSES]
    if active_jobs or (queue is not None and (queue.current or queue.waiting_count)):
        raise ConflictError("RESTORE_BLOCKED", "Tidak dapat memulihkan backup saat ada job yang berjalan atau mengantre.")
    if loaded_model_names():
        raise ConflictError("RESTORE_BLOCKED", "Model Whisper sedang dimuat di memori. Restart engine sebelum memulihkan backup.")

    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            if "aiclip.db" not in names:
                raise ValidationAppError("INVALID_BACKUP", "Arsip backup tidak berisi aiclip.db.")
            for member in names:
                parts = Path(member).parts
                if member.startswith(("/", "\\")) or ".." in parts or ":" in member:
                    raise ValidationAppError("INVALID_BACKUP", "Arsip backup berisi path yang tidak aman.")
            data = zf.read("aiclip.db")
            manifest = None
            if "manifest.json" in names:
                try:
                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                except ValueError:
                    manifest = None
    except zipfile.BadZipFile as exc:
        raise ValidationAppError("INVALID_BACKUP", "File backup rusak atau bukan zip yang valid.") from exc

    temp_db = settings.data_path / f".restore-{uuid.uuid4().hex}.db"
    temp_db.write_bytes(data)
    try:
        connection = sqlite3.connect(str(temp_db))
        try:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            connection.close()
        if "projects" not in tables:
            raise ValidationAppError("INVALID_BACKUP", "Database di dalam backup tidak dikenali (tabel projects tidak ada).")
        try:
            _create_backup_file(prefix="pre-restore")
        except Exception as exc:  # backup pengaman gagal tidak boleh merusak restore yang valid
            logger.warning("Backup pre-restore gagal dibuat: %s", exc)
        dispose_db()
        for suffix in ("-wal", "-shm"):
            Path(str(settings.db_path) + suffix).unlink(missing_ok=True)
        os.replace(temp_db, settings.db_path)
    finally:
        temp_db.unlink(missing_ok=True)
    init_db()
    logger.info("Database dipulihkan dari backup %s", name)
    return {"restored": name, "manifest": manifest, "tables": len(tables)}


# ------------------------------------------------------------------ security & logs


@router.post("/security/rotate-token")
def rotate_engine_token(request: Request) -> dict:
    token = rotate_token(request.app.state.settings)
    request.app.state.engine_token = token
    return {"token": token, "rotated_at": datetime.now(timezone.utc).isoformat()}


def redact_log_line(line: str) -> str:
    import re

    value = re.sub(r"(token=)[^&\s\"']+", r"\1[REDACTED]", line)
    value = re.sub(r"(?i)(x-engine-token[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]+", r"\1[REDACTED]", value)
    value = re.sub(r"sk-[A-Za-z0-9_\-]{6,}", "sk-[REDACTED]", value)
    value = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+", r"\1[REDACTED]", value)
    return value


@router.get("/logs/tail")
def logs_tail(lines: int = 200) -> dict:
    count = min(1000, max(50, int(lines)))
    path = get_settings().logs_path / "engine.log"
    content = path.read_text(encoding="utf-8", errors="replace").splitlines()[-count:] if path.exists() else []
    redacted = [redact_log_line(line) for line in content]
    return {"lines": redacted, "count": len(redacted)}
