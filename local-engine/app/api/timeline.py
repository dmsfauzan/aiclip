"""PHASE 8: endpoint pendukung timeline editor (waveform audio & filmstrip frame)."""
from __future__ import annotations

import array
import base64
import json
import math
import shutil
import subprocess
import uuid
import wave
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, ValidationAppError
from app.core.logging import get_logger
from app.core.paths import validate_managed_path
from app.storage.db import db_dependency
from app.storage.models import SourceVideo

logger = get_logger(__name__)
router = APIRouter(tags=["timeline"])


def _video_or_404(session: Session, video_id: str) -> SourceVideo:
    video = session.get(SourceVideo, video_id)
    if video is None:
        raise AppError("VIDEO_NOT_FOUND", "Video tidak ditemukan.", 404)
    return video


def _compute_peaks(audio_path: Path, buckets: int) -> dict:
    with wave.open(str(audio_path), "rb") as handle:
        channels = handle.getnchannels()
        sample_width = handle.getsampwidth()
        frame_rate = handle.getframerate()
        frames = handle.getnframes()
        raw = handle.readframes(frames)
    if sample_width != 2:
        raise AppError("WAVEFORM_UNAVAILABLE", "Format audio tidak didukung untuk waveform.", 422)
    samples = array.array("h")
    samples.frombytes(raw)
    if channels > 1:
        samples = samples[::channels]
    duration = frames / float(frame_rate) if frame_rate else 0.0
    total = len(samples)
    bucket_count = max(1, min(int(buckets), max(1, total)))
    size = max(1, total // bucket_count)
    peaks: list[float] = []
    for index in range(bucket_count):
        chunk = samples[index * size:(index + 1) * size]
        if not chunk:
            break
        peak = max(abs(max(chunk)), abs(min(chunk))) / 32768.0
        peaks.append(round(min(1.0, peak), 3))
    return {"duration": round(duration, 3), "peaks": peaks, "bucket_seconds": round(duration / max(1, len(peaks)), 4)}


def _load_or_build_waveform(audio_path: Path, cache_path: Path, buckets: int) -> dict:
    stat = audio_path.stat()
    signature = f"{stat.st_size}:{int(stat.st_mtime)}:{buckets}"
    if cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("signature") == signature:
                return cached
        except (OSError, ValueError):
            pass
    data = _compute_peaks(audio_path, buckets)
    payload = {**data, "signature": signature}
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(payload), encoding="utf-8")
    except OSError:
        logger.warning("Gagal menulis cache waveform %s", cache_path)
    return payload


@router.get("/videos/{video_id}/waveform")
def get_waveform(video_id: str, session: Session = Depends(db_dependency)) -> dict:
    settings = get_settings()
    _video_or_404(session, video_id)
    audio_path = settings.data_path / "work" / video_id / "audio.wav"
    if not audio_path.is_file():
        raise AppError("AUDIO_UNAVAILABLE", "Audio video belum tersedia untuk waveform.", 404)
    cache_path = settings.data_path / "work" / video_id / "waveform.json"
    data = _load_or_build_waveform(audio_path, cache_path, settings.waveform_peaks)
    return {"duration": data["duration"], "peaks": data["peaks"], "bucket_seconds": data["bucket_seconds"], "bucket_count": len(data["peaks"])}


@router.get("/videos/{video_id}/timeline-frames")
def get_timeline_frames(video_id: str, start: float = 0.0, end: float | None = None, count: int = 12, session: Session = Depends(db_dependency)) -> dict:
    settings = get_settings()
    video = _video_or_404(session, video_id)
    duration = float(video.duration_seconds or 0.0)
    if duration <= 0:
        raise ValidationAppError("INVALID_CLIP_RANGE", "Durasi video tidak diketahui.")
    start = max(0.0, min(float(start), duration))
    end = duration if end is None else max(0.0, min(float(end), duration))
    if end - start < 0.1:
        raise ValidationAppError("INVALID_CLIP_RANGE", "Rentang filmstrip tidak valid.")
    count = max(2, min(int(count), settings.timeline_frames_max))
    ffmpeg = settings.resolve_ffmpeg("ffmpeg")
    if not ffmpeg:
        raise AppError("FFMPEG_NOT_FOUND", "FFmpeg tidak ditemukan. Jalankan scripts\\setup.ps1.", 503)
    source = validate_managed_path(video.stored_path, must_exist=True)
    workdir = settings.data_path / "work" / "timeline" / uuid.uuid4().hex
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        fps = count / (end - start)
        command = [
            ffmpeg, "-y", "-loglevel", "error", "-i", str(source),
            "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
            "-vf", f"fps={fps:.5f},scale=160:-2", "-frames:v", str(count), "-q:v", "5",
            str(workdir / "frame_%03d.jpg"),
        ]
        result = subprocess.run(command, capture_output=True, text=True, timeout=120, shell=False)
        if result.returncode != 0:
            raise AppError("FRAME_EXTRACTION_FAILED", "Gagal membuat filmstrip video.", 422, {"stderr": (result.stderr or "")[-300:]})
        files = sorted(workdir.glob("frame_*.jpg"))
        frames = []
        step = (end - start) / max(1, len(files))
        for index, frame_path in enumerate(files):
            encoded = base64.b64encode(frame_path.read_bytes()).decode("ascii")
            frames.append({"time": round(start + (index + 0.5) * step, 3), "image": f"data:image/jpeg;base64,{encoded}"})
        return {"start_time": start, "end_time": end, "frames": frames}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _safe_count(value: int, maximum: int) -> int:
    return int(max(2, min(maximum, math.floor(value))))
