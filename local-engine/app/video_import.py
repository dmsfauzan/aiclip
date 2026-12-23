"""PHASE 2: video import pipeline.

Menyatukan upload lokal, direct URL HTTPS, dan platform URL via yt-dlp.
Semua input diproses streaming ke disk; tidak ada command mentah dari frontend.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import mimetypes
import os
import re
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.core.config import get_settings
from app.core.disk import ensure_free_space
from app.core.errors import AppError, ValidationAppError
from app.core.jobs import JobRegistry
from app.core.logging import get_logger
from app.core.paths import sanitize_filename, validate_managed_path
from app.storage.db import session_scope
from app.storage.models import Project, SourceVideo

logger = get_logger(__name__)

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mts", ".m2ts", ".ts"}
VIDEO_MIME_PREFIXES = ("video/",)
VIDEO_MIME_ALLOWLIST = {"application/octet-stream", "binary/octet-stream"}
PRIVATE_HOSTS = {"localhost", "localhost.localdomain", "metadata.google.internal"}


@dataclass(frozen=True)
class ImportRequest:
    project_id: str
    source_type: str
    source_url: str | None = None
    filename: str | None = None
    allow_duplicate: bool = False


def _find_duplicate_checksum(checksum: str) -> dict | None:
    """Cari video lain dengan isi identik (SHA-256) untuk mencegah impor ganda tanpa sadar."""
    from sqlalchemy import select

    with session_scope() as session:
        row = session.execute(
            select(SourceVideo, Project.name)
            .join(Project, Project.id == SourceVideo.project_id)
            .where(SourceVideo.checksum_sha256 == checksum)
            .order_by(SourceVideo.imported_at.asc())
            .limit(1)
        ).first()
        if row is None:
            return None
        video, project_name = row
        return {
            "existing_video_id": video.id,
            "existing_project_id": video.project_id,
            "existing_project_name": project_name,
            "existing_filename": video.original_filename,
        }


def _max_bytes() -> int:
    return get_settings().max_video_size_mb * 1024 * 1024


def validate_project_id(project_id: str) -> str:
    if not re.fullmatch(r"[a-fA-F0-9]{32}", project_id):
        raise ValidationAppError("INVALID_PROJECT_ID", "Project ID tidak valid.")
    return project_id


def validate_remote_url(raw_url: str) -> str:
    if not isinstance(raw_url, str) or len(raw_url) > 4096:
        raise ValidationAppError("INVALID_URL", "URL tidak valid atau terlalu panjang.")
    url = raw_url.strip()
    parsed = urlparse(url)
    settings = get_settings()
    schemes = {"https"} | ({"http"} if settings.allow_http_imports else set())
    if parsed.scheme.lower() not in schemes:
        raise ValidationAppError("URL_SCHEME_NOT_ALLOWED", "Hanya URL HTTPS yang diizinkan.")
    if not parsed.hostname or parsed.username or parsed.password:
        raise ValidationAppError("INVALID_URL", "URL harus memiliki hostname dan tidak boleh mengandung kredensial.")
    hostname = parsed.hostname.rstrip(".").lower()
    if hostname in PRIVATE_HOSTS or hostname.endswith((".local", ".internal")):
        raise ValidationAppError("PRIVATE_HOST_BLOCKED", "Hostname lokal/private tidak diizinkan.")
    _assert_public_hostname(hostname)
    # Jangan kirim fragment karena tidak relevan di server.
    return parsed._replace(fragment="").geturl()


def _assert_public_ip(value: str) -> None:
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise ValidationAppError("INVALID_HOST", "Alamat host tidak valid.") from exc
    if address.is_private or address.is_loopback or address.is_link_local or address.is_multicast or address.is_reserved or address.is_unspecified:
        raise ValidationAppError("PRIVATE_HOST_BLOCKED", "URL mengarah ke jaringan lokal/private dan ditolak.")


def _resolve_public_ips(hostname: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValidationAppError("HOST_RESOLUTION_FAILED", "Hostname tidak dapat di-resolve.") from exc
    ips = sorted({info[4][0] for info in infos})
    if not ips:
        raise ValidationAppError("HOST_RESOLUTION_FAILED", "Hostname tidak memiliki alamat IP.")
    for ip in ips:
        _assert_public_ip(ip)
    return ips


def _assert_public_hostname(hostname: str) -> None:
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        _resolve_public_ips(hostname)
    else:
        _assert_public_ip(hostname)


def _is_probably_video(content_type: str | None, filename: str | None = None) -> bool:
    value = (content_type or "").split(";", 1)[0].strip().lower()
    if value.startswith(VIDEO_MIME_PREFIXES) or value in VIDEO_MIME_ALLOWLIST:
        return True
    return bool(filename and Path(filename).suffix.lower() in VIDEO_EXTENSIONS)


def _safe_remote_filename(url: str, supplied: str | None, content_type: str | None = None) -> str:
    parsed = urlparse(url)
    raw = supplied or Path(parsed.path).name or "downloaded-video"
    name = sanitize_filename(raw, default="downloaded-video")
    if Path(name).suffix.lower() not in VIDEO_EXTENSIONS:
        guessed = mimetypes.guess_extension((content_type or "").split(";", 1)[0].strip()) or ".mp4"
        name = f"{Path(name).stem}{guessed if guessed in VIDEO_EXTENSIONS else '.mp4'}"
    return name


def _source_dir(project_id: str, video_id: str) -> Path:
    root = get_settings().data_path / "uploads" / project_id / video_id
    root.mkdir(parents=True, exist_ok=True)
    return root


def _work_dir(video_id: str) -> Path:
    root = get_settings().data_path / "work" / video_id
    root.mkdir(parents=True, exist_ok=True)
    return root


def _thumbnail_dir(video_id: str) -> Path:
    root = get_settings().data_path / "thumbnails" / video_id
    root.mkdir(parents=True, exist_ok=True)
    return root


def _probe(binary: str, source: Path) -> dict:
    result = subprocess.run(
        [binary, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(source)],
        capture_output=True, text=True, timeout=60, shell=False,
    )
    if result.returncode != 0:
        raise AppError("FFPROBE_FAILED", "File tidak dapat dibaca sebagai video.", 422, {"stderr": result.stderr[-500:]})
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise AppError("FFPROBE_INVALID_OUTPUT", "FFprobe mengembalikan metadata yang tidak valid.", 422) from exc


def _ratio(value: str | None) -> float | None:
    if not value or "/" not in value:
        return None
    try:
        a, b = value.split("/", 1)
        return float(a) / float(b) if float(b) else None
    except (ValueError, ZeroDivisionError):
        return None


def parse_probe(payload: dict, original_filename: str, stored_path: Path) -> dict:
    streams = payload.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not video:
        raise ValidationAppError("NO_VIDEO_STREAM", "File tidak memiliki stream video yang valid.")
    fmt = payload.get("format") or {}
    duration = float(fmt.get("duration") or video.get("duration") or 0)
    settings = get_settings()
    if duration <= 0:
        raise ValidationAppError("INVALID_DURATION", "Durasi video tidak dapat dibaca.")
    if duration > settings.max_video_duration_seconds:
        raise ValidationAppError("VIDEO_TOO_LONG", f"Durasi video melebihi batas {settings.max_video_duration_seconds} detik.")
    fps = _ratio(video.get("avg_frame_rate") or video.get("r_frame_rate"))
    return {
        "original_filename": original_filename,
        "stored_path": str(validate_managed_path(stored_path)),
        "file_size_bytes": stored_path.stat().st_size,
        "duration_seconds": duration,
        "width": int(video.get("width") or 0) or None,
        "height": int(video.get("height") or 0) or None,
        "fps": fps,
        "video_codec": video.get("codec_name"),
        "audio_codec": audio.get("codec_name") if audio else None,
        "has_audio": bool(audio),
        "raw_metadata": payload,
    }


def _hash_file(path: Path, job_id: str | None = None, jobs: JobRegistry | None = None) -> str:
    digest = hashlib.sha256()
    size = path.stat().st_size
    processed = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
            processed += len(chunk)
            if job_id and jobs and size:
                jobs.update_progress(job_id, 70 + processed / size * 10, "Memverifikasi checksum...")
    return digest.hexdigest()


def _run_media_postprocess(video_id: str, source: Path, duration: float, has_audio: bool, job_id: str, jobs: JobRegistry) -> tuple[str | None, str]:
    settings = get_settings()
    ffmpeg = settings.resolve_ffmpeg("ffmpeg")
    if not ffmpeg:
        raise AppError("FFMPEG_NOT_FOUND", "FFmpeg tidak ditemukan. Jalankan scripts\\setup.ps1.", 503)
    thumb = _thumbnail_dir(video_id) / "preview.jpg"
    audio = _work_dir(video_id) / "audio.wav"
    jobs.update_progress(job_id, 82, "Membuat thumbnail...")
    thumb_cmd = [ffmpeg, "-y", "-ss", str(max(0, duration * 0.1)), "-i", str(source), "-frames:v", "1", "-vf", "scale='min(640,iw)':-2", str(thumb)]
    thumb_result = subprocess.run(thumb_cmd, capture_output=True, text=True, timeout=120, shell=False)
    if thumb_result.returncode != 0:
        logger.warning("Thumbnail gagal untuk %s: %s", video_id, thumb_result.stderr[-400:])
        thumb_path = None
    else:
        thumb_path = str(validate_managed_path(thumb))
    jobs.update_progress(job_id, 90, "Mengekstrak audio...")
    audio_status = "unavailable"
    if has_audio:
        audio_cmd = [ffmpeg, "-y", "-i", str(source), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(audio)]
        audio_result = subprocess.run(audio_cmd, capture_output=True, text=True, timeout=max(120, int(duration * 2)), shell=False)
        if audio_result.returncode != 0:
            raise AppError("AUDIO_EXTRACTION_FAILED", "Ekstraksi audio gagal.", 422, {"stderr": audio_result.stderr[-500:]})
        audio_status = "ready"
    return thumb_path, audio_status


def _persist_source(project_id: str, source_type: str, source_url: str | None, metadata: dict, checksum: str, mime_type: str | None, thumb: str | None, audio_status: str, video_id: str) -> dict:
    with session_scope() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise AppError("PROJECT_NOT_FOUND", "Project tidak ditemukan.", 404)
        row = SourceVideo(id=video_id, project_id=project_id, source_type=source_type, source_url=source_url, checksum_sha256=checksum, mime_type=mime_type, thumbnail_path=thumb, audio_status=audio_status, status="ready", **metadata)
        session.add(row)
        session.flush()
        return source_to_dict(row)


def source_to_dict(row: SourceVideo) -> dict:
    return {"id": row.id, "project_id": row.project_id, "original_filename": row.original_filename, "stored_path": row.stored_path, "source_type": row.source_type, "source_url": row.source_url, "checksum_sha256": row.checksum_sha256, "mime_type": row.mime_type, "status": row.status, "error_message": row.error_message, "audio_status": row.audio_status, "file_size_bytes": row.file_size_bytes, "duration_seconds": row.duration_seconds, "width": row.width, "height": row.height, "fps": row.fps, "video_codec": row.video_codec, "audio_codec": row.audio_codec, "has_audio": row.has_audio, "thumbnail_path": row.thumbnail_path, "created_at": row.imported_at.isoformat() if row.imported_at else None}


def _cleanup(video_id: str, project_id: str) -> None:
    for path in [get_settings().data_path / "uploads" / project_id / video_id, _work_dir(video_id), _thumbnail_dir(video_id)]:
        try:
            if path.exists():
                import shutil
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            logger.warning("Gagal membersihkan %s", path)


def _fail_source(project_id: str, video_id: str, message: str) -> None:
    with session_scope() as session:
        row = session.get(SourceVideo, video_id)
        if row:
            row.status = "failed"
            row.error_message = message


def _check_cancel(job_id: str, jobs: JobRegistry) -> None:
    if jobs.is_cancelled(job_id):
        raise AppError("IMPORT_CANCELLED", "Import dibatalkan.", 499)


async def _download_direct(url: str, destination: Path, job_id: str, jobs: JobRegistry, filename: str | None) -> str | None:
    settings = get_settings()
    timeout = httpx.Timeout(connect=15, read=60, write=60, pool=15)
    limits = httpx.Limits(max_connections=1, max_keepalive_connections=0)
    current = url
    async with httpx.AsyncClient(timeout=timeout, limits=limits, follow_redirects=False, headers={"User-Agent": "AI-Video-Clipper/0.1 local importer"}) as client:
        for _ in range(settings.max_redirects + 1):
            _assert_public_hostname(urlparse(current).hostname or "")
            try:
                async with client.stream("GET", current) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            raise ValidationAppError("INVALID_REDIRECT", "Redirect tidak memiliki tujuan.")
                        current = str(httpx.URL(current).join(location))
                        validate_remote_url(current)
                        continue
                    if response.status_code >= 400:
                        raise AppError("DOWNLOAD_HTTP_ERROR", f"Server sumber mengembalikan HTTP {response.status_code}.", 422)
                    content_type = response.headers.get("content-type")
                    total = int(response.headers.get("content-length") or 0)
                    if total > _max_bytes():
                        raise ValidationAppError("VIDEO_TOO_LARGE", "Ukuran video melebihi batas konfigurasi.")
                    if not _is_probably_video(content_type, filename or current):
                        raise ValidationAppError("NOT_A_VIDEO", "URL tidak menunjuk ke file video yang didukung.")
                    ensure_free_space(total or 64 * 1024 * 1024, path=destination.parent, reserve_mb=settings.disk_reserve_mb)
                    downloaded = 0
                    started = time.monotonic()
                    with destination.open("wb") as handle:
                        async for chunk in response.aiter_bytes(1024 * 1024):
                            _check_cancel(job_id, jobs)
                            downloaded += len(chunk)
                            if downloaded > _max_bytes():
                                raise ValidationAppError("VIDEO_TOO_LARGE", "Ukuran video melebihi batas konfigurasi.")
                            if downloaded % (16 * 1024 * 1024) < len(chunk):
                                remaining = max(0, total - downloaded) if total else 32 * 1024 * 1024
                                ensure_free_space(remaining, path=destination.parent, reserve_mb=settings.disk_reserve_mb)
                            handle.write(chunk)
                            if total:
                                jobs.update_progress(job_id, 5 + downloaded / total * 65, f"Mengunduh video ({downloaded / 1048576:.1f} / {total / 1048576:.1f} MB)")
                            else:
                                jobs.update_progress(job_id, min(70, 5 + downloaded / _max_bytes() * 65), f"Mengunduh video ({downloaded / 1048576:.1f} MB)")
                            if time.monotonic() - started > settings.max_download_seconds:
                                raise AppError("DOWNLOAD_TIMEOUT", "Download melewati batas waktu.", 408)
                    return content_type
            except httpx.HTTPError as exc:
                raise AppError("DOWNLOAD_FAILED", f"Download gagal: {exc}", 422) from exc
        raise AppError("TOO_MANY_REDIRECTS", "Terlalu banyak redirect.", 422)


def cleanup_partial_imports(uploads_root: Path | None = None) -> int:
    """Hapus file parsial/sisa download yang tertinggal (mis. setelah engine berhenti paksa)."""
    root = uploads_root or (get_settings().data_path / "uploads")
    if not root.is_dir():
        return 0
    removed = 0
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        name = path.name
        is_partial = name.endswith(".part") or name.endswith(".ytdl") or "-Frag" in name
        is_empty_source = name.startswith("source.") and path.stat().st_size == 0
        if is_partial or is_empty_source:
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def _run_ytdlp(url: str, destination: Path, job_id: str, jobs: JobRegistry) -> str:
    settings = get_settings()
    if not settings.enable_ytdlp_import:
        raise AppError("PLATFORM_IMPORT_DISABLED", "Import platform URL dinonaktifkan di konfigurasi.", 403)
    ensure_free_space(min(_max_bytes(), 1024 * 1024 * 1024), path=destination, reserve_mb=settings.disk_reserve_mb)
    python = os.sys.executable
    output_template = str(destination / "source.%(ext)s")
    format_selector = (
        f"bestvideo[height<={settings.ytdlp_max_height}]+bestaudio/"
        f"best[height<={settings.ytdlp_max_height}]/bestvideo+bestaudio/best"
    )
    command = [
        python, "-m", "yt_dlp", "--no-playlist", "--restrict-filenames",
        "--continue", "--retries", "10", "--fragment-retries", "10", "--socket-timeout", "30",
        "--max-filesize", f"{settings.max_video_size_mb}M", "-f", format_selector,
        "--merge-output-format", "mp4", "-o", output_template,
    ]
    ffmpeg_path = settings.resolve_ffmpeg("ffmpeg")
    if ffmpeg_path:
        command += ["--ffmpeg-location", str(Path(ffmpeg_path).parent)]
    command.append(url)
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, shell=False)
    lines: list[str] = []
    try:
        assert process.stdout is not None
        for line in process.stdout:
            lines.append(line.strip())
            if jobs.is_cancelled(job_id):
                process.terminate()
                raise AppError("IMPORT_CANCELLED", "Import dibatalkan.", 499)
            match = re.search(r"(\d+(?:\.\d+)?)%", line)
            if match:
                jobs.update_progress(job_id, 5 + float(match.group(1)) * 0.65, "Mengunduh video platform...")
        code = process.wait(timeout=30)
    except subprocess.TimeoutExpired as exc:
        process.kill()
        raise AppError("DOWNLOAD_TIMEOUT", "Download platform melewati batas waktu.", 408) from exc
    if code != 0:
        reason = next((line for line in reversed(lines) if "ERROR" in line), lines[-1] if lines else "")
        reason = reason.replace(url, "[url]")[:300]
        message = "yt-dlp gagal mengunduh URL. Pastikan video publik dan tidak dilindungi DRM."
        if reason:
            message = f"{message} Detail: {reason}"
        raise AppError("PLATFORM_DOWNLOAD_FAILED", message, 422, {"output": "\n".join(lines[-5:])})
    files = list(destination.glob("source.*"))
    if not files:
        raise AppError("PLATFORM_OUTPUT_MISSING", "yt-dlp selesai tetapi file video tidak ditemukan.", 422)
    return files[0].name


async def process_existing_file(project_id: str, video_id: str, source: Path, filename: str, source_type: str, source_url: str | None, mime_type: str | None, jobs: JobRegistry, job_id: str, allow_duplicate: bool = False) -> dict:
    try:
        settings = get_settings()
        jobs.mark_processing(job_id, "Memvalidasi video...")
        if source.stat().st_size > _max_bytes():
            raise ValidationAppError("VIDEO_TOO_LARGE", "Ukuran video melebihi batas konfigurasi.")
        probe = await asyncio.to_thread(_probe, settings.resolve_ffmpeg("ffprobe") or "ffprobe", source)
        metadata = parse_probe(probe, filename, source)
        jobs.update_progress(job_id, 80, "Video valid, memproses metadata...")
        checksum = await asyncio.to_thread(_hash_file, source, job_id, jobs)
        if not allow_duplicate:
            duplicate = await asyncio.to_thread(_find_duplicate_checksum, checksum)
            if duplicate is not None:
                raise AppError(
                    "DUPLICATE_VIDEO",
                    f"Video dengan isi yang sama sudah ada di project \"{duplicate['existing_project_name']}\" "
                    f"({duplicate['existing_filename']}). Tetap impor untuk menambahkan salinan.",
                    409,
                    duplicate,
                )
        thumb, audio_status = await asyncio.to_thread(_run_media_postprocess, video_id, source, metadata["duration_seconds"], metadata["has_audio"], job_id, jobs)
        result = await asyncio.to_thread(_persist_source, project_id, source_type, source_url, metadata, checksum, mime_type, thumb, audio_status, video_id)
        jobs.complete(job_id, {"source_video": result}, "Import video selesai")
        return result
    except AppError as exc:
        if exc.code == "IMPORT_CANCELLED":
            jobs.cancel(job_id)
        else:
            jobs.fail(job_id, exc.code, exc.message)
        _cleanup(video_id, project_id)
        raise
    except Exception:
        logger.exception("Import video gagal")
        jobs.fail(job_id, "IMPORT_FAILED", "Import video gagal.")
        _cleanup(video_id, project_id)
        return None


async def process_upload(project_id: str, video_id: str, source: Path, filename: str, mime_type: str | None, jobs: JobRegistry, job_id: str, allow_duplicate: bool = False) -> None:
    try:
        await process_existing_file(project_id, video_id, source, filename, "upload", None, mime_type, jobs, job_id, allow_duplicate)
    except AppError:
        # Job sudah ditandai gagal/dibatalkan dan file sudah dibersihkan.
        logger.warning("Upload video %s gagal diproses", video_id)


async def process_url(project_id: str, video_id: str, request: ImportRequest, jobs: JobRegistry, job_id: str) -> None:
    destination_dir = _source_dir(project_id, video_id)
    try:
        validate_remote_url(request.source_url or "")
        jobs.mark_processing(job_id, "Memeriksa URL sumber...")
        if request.source_type == "platform":
            filename = await asyncio.to_thread(_run_ytdlp, request.source_url or "", destination_dir, job_id, jobs)
            source = destination_dir / filename
            mime = "video/mp4"
        else:
            filename = _safe_remote_filename(request.source_url or "", request.filename)
            source = destination_dir / filename
            mime = await _download_direct(request.source_url or "", source, job_id, jobs, request.filename)
        await process_existing_file(project_id, video_id, source, filename, request.source_type, request.source_url, mime, jobs, job_id, request.allow_duplicate)
    except AppError as exc:
        _cleanup(video_id, project_id)
        if exc.code == "IMPORT_CANCELLED":
            jobs.cancel(job_id)
        else:
            jobs.fail(job_id, exc.code, exc.message)
        logger.warning("Import URL %s gagal: %s", request.source_url, exc.code)
    except Exception:
        _cleanup(video_id, project_id)
        jobs.fail(job_id, "IMPORT_FAILED", "Import URL gagal.")
        logger.exception("Import URL tak terduga gagal")


def ensure_project(project_id: str) -> None:
    validate_project_id(project_id)
    with session_scope() as session:
        if not session.get(Project, project_id):
            raise AppError("PROJECT_NOT_FOUND", "Project tidak ditemukan.", 404)


def delete_video(video_id: str) -> None:
    with session_scope() as session:
        row = session.get(SourceVideo, video_id)
        if not row:
            raise AppError("VIDEO_NOT_FOUND", "Video tidak ditemukan.", 404)
        project_id = row.project_id
        session.delete(row)
    _cleanup(video_id, project_id)


def cleanup_project_media(project_id: str) -> None:
    """Hapus file video/audio/thumbnail project sebelum baris project dihapus."""
    from sqlalchemy import select

    with session_scope() as session:
        video_ids = list(session.scalars(select(SourceVideo.id).where(SourceVideo.project_id == project_id)))
    for video_id in video_ids:
        _cleanup(video_id, project_id)
    import shutil

    shutil.rmtree(get_settings().data_path / "uploads" / project_id, ignore_errors=True)
