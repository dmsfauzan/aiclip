"""REST API PHASE 2: upload/import video, metadata, preview, thumbnail."""
from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.schemas import VideoUrlImport
from app.core.config import get_settings
from app.core.disk import ensure_free_space
from app.core.errors import AppError, ConflictError, ValidationAppError
from app.core.paths import sanitize_filename, validate_extension, validate_managed_path
from app.storage.db import db_dependency
from app.storage.models import SourceVideo, Transcript
from app.video_import import (
    VIDEO_EXTENSIONS,
    ImportRequest,
    _cleanup,
    _max_bytes,
    _source_dir,
    delete_video,
    ensure_project,
    process_upload,
    process_url,
    source_to_dict,
    validate_project_id,
    validate_remote_url,
)

router = APIRouter(tags=["videos"])


def _new_job(request: Request, job_type: str, meta: dict | None = None):
    return request.app.state.jobs.create(job_type, "Menunggu import video", meta=meta)


def _ensure_import_slot(request: Request) -> None:
    """Tegakkan batas MAX_CONCURRENT_IMPORTS berdasarkan job import aktif."""
    settings = get_settings()
    active = sum(
        1 for job in request.app.state.jobs.list()
        if job.job_type == "video_import" and job.status.value in {"pending", "processing"}
    )
    if active >= settings.max_concurrent_imports:
        raise ConflictError(
            "IMPORT_BUSY",
            f"Masih ada {active} import yang berjalan (maksimal {settings.max_concurrent_imports}). Tunggu salah satu selesai lalu coba lagi.",
        )


@router.post("/projects/{project_id}/videos/upload")
async def upload_video(project_id: str, request: Request, allow_duplicate: bool = False, file: UploadFile = File(...)) -> dict:
    ensure_project(project_id)
    _ensure_import_slot(request)
    settings = get_settings()
    filename = sanitize_filename(file.filename or "video.mp4", default="video.mp4")
    validate_extension(filename, VIDEO_EXTENSIONS)
    ensure_free_space(file.size or 0, path=settings.data_path, reserve_mb=settings.disk_reserve_mb)
    video_id = uuid.uuid4().hex
    job = _new_job(request, "video_import", {"kind": "upload", "project_id": project_id, "filename": filename})
    destination = _source_dir(project_id, video_id) / filename
    bytes_written = 0
    try:
        with destination.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                bytes_written += len(chunk)
                if bytes_written > _max_bytes():
                    raise ValidationAppError("VIDEO_TOO_LARGE", "Ukuran video melebihi batas konfigurasi.")
                if bytes_written % (8 * 1024 * 1024) < len(chunk):
                    ensure_free_space(0, path=settings.data_path, reserve_mb=settings.disk_reserve_mb)
                output.write(chunk)
    except Exception:
        destination.unlink(missing_ok=True)
        _cleanup(video_id, project_id)
        raise
    finally:
        await file.close()
    asyncio.create_task(process_upload(project_id, video_id, destination, filename, file.content_type, request.app.state.jobs, job.id, allow_duplicate))
    return {"job_id": job.id, "source_video_id": video_id, "status": "pending", "filename": filename}


@router.post("/projects/{project_id}/videos/from-url")
async def import_video_url(project_id: str, payload: VideoUrlImport, request: Request) -> dict:
    ensure_project(project_id)
    _ensure_import_slot(request)
    source_type = payload.source_type
    validate_remote_url(payload.url)
    video_id = uuid.uuid4().hex
    job = _new_job(request, "video_import", {
        "kind": "url", "project_id": project_id, "url": payload.url, "source_type": source_type,
        "filename": payload.filename, "allow_duplicate": payload.allow_duplicate,
    })
    import_request = ImportRequest(project_id, source_type, payload.url, payload.filename, payload.allow_duplicate)
    asyncio.create_task(process_url(project_id, video_id, import_request, request.app.state.jobs, job.id))
    return {"job_id": job.id, "source_video_id": video_id, "status": "pending", "source_type": source_type}


def _transcribed_video_ids(session: Session, video_ids: list[str]) -> set[str]:
    if not video_ids:
        return set()
    rows = session.scalars(
        select(Transcript.source_video_id).where(
            Transcript.source_video_id.in_(video_ids), Transcript.status == "completed"
        )
    ).all()
    return set(rows)


@router.get("/projects/{project_id}/videos")
def list_videos(project_id: str, session: Session = Depends(db_dependency)) -> dict:
    validate_project_id(project_id)
    rows = session.scalars(select(SourceVideo).where(SourceVideo.project_id == project_id).order_by(SourceVideo.imported_at.desc())).all()
    transcribed = _transcribed_video_ids(session, [row.id for row in rows])
    return {"items": [{**source_to_dict(row), "has_transcript": row.id in transcribed} for row in rows]}


@router.get("/videos/{video_id}")
def get_video(video_id: str, session: Session = Depends(db_dependency)) -> dict:
    row = session.get(SourceVideo, video_id)
    if not row:
        raise AppError("VIDEO_NOT_FOUND", "Video tidak ditemukan.", 404)
    return {**source_to_dict(row), "has_transcript": bool(_transcribed_video_ids(session, [row.id]))}


@router.delete("/videos/{video_id}", status_code=204)
def remove_video(video_id: str) -> Response:
    delete_video(video_id)
    return Response(status_code=204)


@router.get("/videos/{video_id}/thumbnail")
def video_thumbnail(video_id: str, session: Session = Depends(db_dependency)) -> FileResponse:
    row = session.get(SourceVideo, video_id)
    if not row or not row.thumbnail_path:
        raise AppError("THUMBNAIL_NOT_FOUND", "Thumbnail belum tersedia.", 404)
    path = validate_managed_path(row.thumbnail_path, must_exist=True)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/videos/{video_id}/file")
def video_file(video_id: str, session: Session = Depends(db_dependency)) -> FileResponse:
    row = session.get(SourceVideo, video_id)
    if not row:
        raise AppError("VIDEO_NOT_FOUND", "Video tidak ditemukan.", 404)
    path = validate_managed_path(row.stored_path, must_exist=True)
    return FileResponse(path, media_type=row.mime_type or "video/mp4", filename=row.original_filename, content_disposition_type="inline")


@router.get("/video-import-jobs/{job_id}")
def get_video_import_job(job_id: str, request: Request) -> dict:
    return request.app.state.jobs.get(job_id).to_dict()


@router.post("/video-import-jobs/{job_id}/cancel")
def cancel_video_import(job_id: str, request: Request) -> dict:
    return request.app.state.jobs.cancel(job_id).to_dict()
