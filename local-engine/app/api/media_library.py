"""PHASE 9: library musik lokal & aset brand (watermark) yang diunggah pengguna."""
from __future__ import annotations

import mimetypes
import shutil
import subprocess
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, ValidationAppError
from app.core.logging import get_logger
from app.core.paths import sanitize_filename, validate_extension, validate_managed_path
from app.storage.db import db_dependency, session_scope
from app.storage.models import BrandAsset, MusicTrack, iso_utc

logger = get_logger(__name__)
router = APIRouter(tags=["media-library"])

AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_MUSIC_BYTES = 50 * 1024 * 1024
MAX_IMAGE_BYTES = 5 * 1024 * 1024


def music_to_dict(track: MusicTrack) -> dict:
    return {
        "id": track.id, "title": track.title, "original_filename": track.original_filename,
        "duration_seconds": track.duration_seconds, "file_size_bytes": track.file_size_bytes, "created_at": iso_utc(track.created_at),
    }


def asset_to_dict(asset: BrandAsset) -> dict:
    return {
        "id": asset.id, "name": asset.name, "kind": asset.kind, "original_filename": asset.original_filename,
        "mime_type": asset.mime_type, "width": asset.width, "height": asset.height,
        "file_size_bytes": asset.file_size_bytes, "created_at": iso_utc(asset.created_at),
    }


async def _save_upload(file: UploadFile, destination: Path, max_bytes: int) -> int:
    destination.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    try:
        with destination.open("wb") as handle:
            while chunk := await file.read(1024 * 1024):
                written += len(chunk)
                if written > max_bytes:
                    raise ValidationAppError("FILE_TOO_LARGE", f"Ukuran file melebihi batas {max_bytes // (1024 * 1024)} MB.")
                handle.write(chunk)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        await file.close()
    return written


def _probe_duration(path: Path) -> float | None:
    ffprobe = get_settings().resolve_ffmpeg("ffprobe")
    if not ffprobe:
        return None
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=30, shell=False,
        )
        if result.returncode != 0:
            return None
        return round(float(result.stdout.strip()), 3)
    except (subprocess.SubprocessError, ValueError, OSError):
        return None


# ------------------------------------------------------------------ music library


@router.get("/music")
def list_music(session: Session = Depends(db_dependency)) -> dict:
    rows = session.scalars(select(MusicTrack).order_by(MusicTrack.created_at.desc())).all()
    return {"items": [music_to_dict(row) for row in rows]}


@router.post("/music", status_code=201)
async def upload_music(file: UploadFile = File(...), title: str | None = None, session: Session = Depends(db_dependency)) -> dict:
    filename = sanitize_filename(file.filename or "music.mp3", default="music.mp3")
    validate_extension(filename, AUDIO_EXTENSIONS)
    settings = get_settings()
    music_id = uuid.uuid4().hex
    directory = settings.data_path / "music" / music_id
    destination = directory / filename
    try:
        size = await _save_upload(file, destination, MAX_MUSIC_BYTES)
        if size == 0:
            raise ValidationAppError("INVALID_AUDIO_FILE", "File musik kosong.")
        duration = _probe_duration(destination)
        if duration is None:
            raise ValidationAppError("INVALID_AUDIO_FILE", "File tidak dapat dibaca sebagai audio yang valid.")
        track = MusicTrack(
            id=music_id, title=((title or "").strip() or Path(filename).stem)[:160], original_filename=filename,
            stored_path=str(validate_managed_path(destination)), duration_seconds=duration, file_size_bytes=size,
        )
        session.add(track)
        session.commit()
        return music_to_dict(track)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise


@router.delete("/music/{music_id}", status_code=204)
def delete_music(music_id: str, session: Session = Depends(db_dependency)) -> Response:
    track = session.get(MusicTrack, music_id)
    if track is None:
        raise AppError("MUSIC_NOT_FOUND", "Musik tidak ditemukan.", 404)
    session.delete(track)
    session.commit()
    with session_scope() as db:
        still_used = db.scalar(select(MusicTrack.id).where(MusicTrack.id == music_id)) is not None
    if not still_used:
        shutil.rmtree(get_settings().data_path / "music" / music_id, ignore_errors=True)
    return Response(status_code=204)


@router.get("/music/{music_id}/file")
def get_music_file(music_id: str, session: Session = Depends(db_dependency)) -> FileResponse:
    track = session.get(MusicTrack, music_id)
    if track is None:
        raise AppError("MUSIC_NOT_FOUND", "Musik tidak ditemukan.", 404)
    path = validate_managed_path(track.stored_path, must_exist=True)
    media_type = mimetypes.guess_type(path.name)[0] or "audio/mpeg"
    return FileResponse(path, media_type=media_type, filename=track.original_filename, content_disposition_type="inline")


# ------------------------------------------------------------------ brand assets (watermark)


@router.get("/assets")
def list_assets(session: Session = Depends(db_dependency)) -> dict:
    rows = session.scalars(select(BrandAsset).order_by(BrandAsset.created_at.desc())).all()
    return {"items": [asset_to_dict(row) for row in rows]}


@router.post("/assets", status_code=201)
async def upload_asset(file: UploadFile = File(...), name: str | None = None, session: Session = Depends(db_dependency)) -> dict:
    filename = sanitize_filename(file.filename or "logo.png", default="logo.png")
    extension = validate_extension(filename, IMAGE_EXTENSIONS)
    settings = get_settings()
    asset_id = uuid.uuid4().hex
    directory = settings.data_path / "assets" / asset_id
    destination = directory / filename
    try:
        size = await _save_upload(file, destination, MAX_IMAGE_BYTES)
        import cv2

        image = cv2.imread(str(destination))
        if image is None or size == 0:
            raise ValidationAppError("INVALID_IMAGE_FILE", "File tidak dapat dibaca sebagai gambar yang valid.")
        height, width = image.shape[:2]
        mime = {".png": "image/png", ".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(extension, "image/png")
        asset = BrandAsset(
            id=asset_id, name=((name or "").strip() or Path(filename).stem)[:160], kind="image", original_filename=filename,
            stored_path=str(validate_managed_path(destination)), mime_type=mime, width=int(width), height=int(height), file_size_bytes=size,
        )
        session.add(asset)
        session.commit()
        return asset_to_dict(asset)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise


@router.delete("/assets/{asset_id}", status_code=204)
def delete_asset(asset_id: str, session: Session = Depends(db_dependency)) -> Response:
    asset = session.get(BrandAsset, asset_id)
    if asset is None:
        raise AppError("ASSET_NOT_FOUND", "Aset tidak ditemukan.", 404)
    session.delete(asset)
    session.commit()
    shutil.rmtree(get_settings().data_path / "assets" / asset_id, ignore_errors=True)
    return Response(status_code=204)


@router.get("/assets/{asset_id}/file")
def get_asset_file(asset_id: str, session: Session = Depends(db_dependency)) -> FileResponse:
    asset = session.get(BrandAsset, asset_id)
    if asset is None:
        raise AppError("ASSET_NOT_FOUND", "Aset tidak ditemukan.", 404)
    path = validate_managed_path(asset.stored_path, must_exist=True)
    return FileResponse(path, media_type=asset.mime_type, filename=asset.original_filename, content_disposition_type="inline")
