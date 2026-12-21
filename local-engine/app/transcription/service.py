"""PHASE 3: transkripsi lokal dengan Faster-Whisper.

Model diunduh sekali ke data/models lalu di-cache di memori. Audio yang dipakai
adalah WAV 16 kHz mono hasil ekstraksi PHASE 2 (data/work/{video_id}/audio.wav).
"""
from __future__ import annotations

import importlib.util
import threading
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.errors import AppError, ValidationAppError
from app.core.jobs import JobRegistry
from app.core.logging import get_logger
from app.core.paths import validate_managed_path
from app.storage.db import session_scope
from app.storage.models import SourceVideo, Transcript, TranscriptSegment, TranscriptWord, iso_utc

logger = get_logger(__name__)

WHISPER_MODELS = ["tiny", "base", "small", "medium", "large-v3"]
LANGUAGES: dict[str, str] = {
    "id": "Bahasa Indonesia",
    "en": "English",
    "ms": "Bahasa Melayu",
    "zh": "中文 (Mandarin)",
    "ja": "日本語",
    "ko": "한국어",
    "es": "Español",
    "fr": "Français",
    "de": "Deutsch",
    "ar": "العربية",
    "hi": "हिन्दी",
    "th": "ไทย",
    "vi": "Tiếng Việt",
    "pt": "Português",
    "ru": "Русский",
}

_model_cache: dict[tuple[str, str, str, str], Any] = {}
_cache_lock = threading.Lock()


def is_available() -> bool:
    """True jika paket faster-whisper terpasang (tanpa mengimpornya)."""
    return importlib.util.find_spec("faster_whisper") is not None


def model_loaded(model_name: str) -> bool:
    settings = get_settings()
    key = (model_name, settings.whisper_device, settings.whisper_compute_type, str(settings.whisper_models_path))
    return key in _model_cache


def loaded_model_names() -> list[str]:
    """Nama model yang saat ini dimuat di memori (cache proses)."""
    with _cache_lock:
        return sorted({key[0] for key in _model_cache})


def _format_ts(seconds: float) -> str:
    total = int(max(0, seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


def _load_model(model_name: str, job_id: str, jobs: JobRegistry):
    settings = get_settings()
    key = (model_name, settings.whisper_device, settings.whisper_compute_type, str(settings.whisper_models_path))
    with _cache_lock:
        cached = _model_cache.get(key)
    if cached is not None:
        return cached
    settings.whisper_models_path.mkdir(parents=True, exist_ok=True)
    jobs.update_progress(job_id, 8, f"Memuat model Whisper '{model_name}' (unduhan pertama bisa beberapa menit)...")
    from faster_whisper import WhisperModel  # import lambat disengaja

    model = WhisperModel(
        model_name,
        device=settings.whisper_device,
        compute_type=settings.whisper_compute_type,
        download_root=str(settings.whisper_models_path),
    )
    with _cache_lock:
        _model_cache[key] = model
    return model


def _delete_transcript_row(transcript_id: str) -> None:
    with session_scope() as session:
        row = session.get(Transcript, transcript_id)
        if row is not None:
            session.delete(row)


def run_transcription(video_id: str, model_name: str, language: str | None, jobs: JobRegistry, job_id: str) -> str:
    """Fungsi sinkron (dijalankan di thread worker). Mengembalikan transcript_id."""
    settings = get_settings()
    if not is_available():
        raise AppError("WHISPER_NOT_INSTALLED", "Faster-Whisper belum terpasang. Jalankan scripts\\setup.ps1.", 503)
    if model_name not in WHISPER_MODELS:
        raise ValidationAppError("INVALID_WHISPER_MODEL", f"Model Whisper tidak dikenal. Pilihan: {', '.join(WHISPER_MODELS)}")
    if language and language != "auto" and language not in LANGUAGES:
        raise ValidationAppError("INVALID_LANGUAGE", "Kode bahasa tidak didukung.")

    with session_scope() as session:
        video = session.get(SourceVideo, video_id)
        if video is None:
            raise AppError("VIDEO_NOT_FOUND", "Video tidak ditemukan.", 404)
        if video.audio_status != "ready":
            raise ValidationAppError("AUDIO_UNAVAILABLE", "Video ini tidak memiliki audio yang siap ditranskripsi.")
        audio_path = validate_managed_path(settings.data_path / "work" / video_id / "audio.wav", must_exist=True)
        duration = float(video.duration_seconds or 0)
        transcript = Transcript(source_video_id=video_id, model_name=model_name, status="processing", language=language)
        session.add(transcript)
        session.flush()
        transcript_id = transcript.id

    try:
        if jobs.is_cancelled(job_id):
            raise AppError("TRANSCRIPTION_CANCELLED", "Transkripsi dibatalkan.", 499)
        jobs.mark_processing(job_id, "Menyiapkan model transkripsi...")
        model = _load_model(model_name, job_id, jobs)
        if jobs.is_cancelled(job_id):
            raise AppError("TRANSCRIPTION_CANCELLED", "Transkripsi dibatalkan.", 499)

        jobs.update_progress(job_id, 15, "Mendeteksi bahasa & memulai transkripsi...")
        segment_iter, info = model.transcribe(
            str(audio_path),
            language=language if language and language != "auto" else None,
            beam_size=settings.whisper_beam_size,
            vad_filter=settings.whisper_vad_filter,
            word_timestamps=True,
        )
        detected_language = getattr(info, "language", None) or language
        probability = float(getattr(info, "language_probability", 0.0) or 0.0)
        audio_duration = float(getattr(info, "duration", 0.0) or duration or 0.0)

        rows: list[TranscriptSegment] = []
        word_count = 0
        for segment in segment_iter:
            if jobs.is_cancelled(job_id):
                raise AppError("TRANSCRIPTION_CANCELLED", "Transkripsi dibatalkan.", 499)
            text = (segment.text or "").strip()
            if text:
                row = TranscriptSegment(
                    transcript_id=transcript_id,
                    segment_index=len(rows),
                    start_time=round(float(segment.start), 3),
                    end_time=round(float(segment.end), 3),
                    text=text,
                )
                word_index = 0
                for raw_word in getattr(segment, "words", None) or []:
                    word_text = (getattr(raw_word, "word", "") or "").strip()
                    if not word_text:
                        continue
                    word_start = float(getattr(raw_word, "start", row.start_time) or row.start_time)
                    word_end = float(getattr(raw_word, "end", row.end_time) or row.end_time)
                    if word_end < word_start:
                        word_end = word_start
                    word_probs = getattr(raw_word, "probability", None)
                    row.words.append(TranscriptWord(
                        word_index=word_index, word=word_text[:128],
                        start_time=round(word_start, 3), end_time=round(word_end, 3),
                        probability=round(float(word_probs), 4) if word_probs is not None else None,
                    ))
                    word_index += 1
                    word_count += 1
                rows.append(row)
            end = float(getattr(segment, "end", 0.0) or 0.0)
            ratio = min(1.0, end / audio_duration) if audio_duration else 0.0
            jobs.update_progress(job_id, min(97.0, 15.0 + ratio * 82.0), f"Transkripsi {_format_ts(end)} / {_format_ts(audio_duration)}")

        if not rows:
            raise ValidationAppError("NO_SPEECH_DETECTED", "Tidak ada ucapan yang terdeteksi pada audio ini.")

        jobs.update_progress(job_id, 98, "Menyimpan transkrip ke database...")
        with session_scope() as session:
            stored = session.get(Transcript, transcript_id)
            if stored is None:
                raise AppError("TRANSCRIPT_NOT_FOUND", "Transkrip tidak ditemukan.", 404)
            stored.language = detected_language
            stored.language_probability = round(probability, 3)
            stored.status = "completed"
            stored.completed_at = datetime.now(timezone.utc)
            session.add_all(rows)

        jobs.complete(
            job_id,
            {"transcript_id": transcript_id, "video_id": video_id, "segments": len(rows), "words": word_count, "language": detected_language, "duration": audio_duration},
            f"Transkripsi selesai — {len(rows)} segmen, {word_count} kata",
        )
        return transcript_id
    except AppError as exc:
        _delete_transcript_row(transcript_id)
        if exc.code == "TRANSCRIPTION_CANCELLED":
            jobs.cancel(job_id)
        else:
            jobs.fail(job_id, exc.code, exc.message)
        raise
    except Exception as exc:  # error library Whisper / model unduh gagal
        _delete_transcript_row(transcript_id)
        logger.exception("Transkripsi video %s gagal", video_id)
        jobs.fail(job_id, "TRANSCRIPTION_FAILED", "Transkripsi gagal. Periksa logs\\engine.log untuk detail.")
        raise AppError("TRANSCRIPTION_FAILED", "Transkripsi gagal. Periksa logs\\engine.log untuk detail.", 422) from exc


async def process_transcription(video_id: str, model_name: str, language: str | None, jobs: JobRegistry, job_id: str) -> None:
    import asyncio

    try:
        await asyncio.to_thread(run_transcription, video_id, model_name, language, jobs, job_id)
    except AppError as exc:
        logger.warning("Job transkripsi %s berakhir: %s", job_id, exc.code)


# ------------------------------------------------------------------ query helpers


def segment_to_dict(segment: TranscriptSegment) -> dict:
    return {
        "id": segment.id,
        "index": segment.segment_index,
        "start_time": segment.start_time,
        "end_time": segment.end_time,
        "text": segment.text,
        "words": [
            {"id": word.id, "index": word.word_index, "start_time": word.start_time, "end_time": word.end_time, "word": word.word, "probability": word.probability}
            for word in (getattr(segment, "words", []) or [])
        ],
    }


def transcript_to_dict(transcript: Transcript, include_segments: bool = True) -> dict:
    data: dict[str, Any] = {
        "id": transcript.id,
        "source_video_id": transcript.source_video_id,
        "model_name": transcript.model_name,
        "language": transcript.language,
        "language_probability": transcript.language_probability,
        "status": transcript.status,
        "created_at": iso_utc(transcript.created_at),
        "completed_at": iso_utc(transcript.completed_at),
        "segment_count": len(transcript.segments) if include_segments else None,
    }
    if include_segments:
        data["segments"] = [segment_to_dict(s) for s in transcript.segments]
        data["duration"] = transcript.segments[-1].end_time if transcript.segments else 0.0
        data["word_count"] = sum(len(s.text.split()) for s in transcript.segments)
        data["word_timestamp_count"] = sum(len(getattr(s, "words", []) or []) for s in transcript.segments)
    return data


def get_latest_transcript_row(session, video_id: str) -> Transcript | None:
    return session.scalars(
        select(Transcript)
        .options(selectinload(Transcript.segments).selectinload(TranscriptSegment.words))
        .where(Transcript.source_video_id == video_id, Transcript.status == "completed")
        .order_by(Transcript.created_at.desc())
        .limit(1)
    ).first()


def get_latest_transcript(session, video_id: str) -> dict | None:
    transcript = get_latest_transcript_row(session, video_id)
    if transcript is None:
        return None
    return transcript_to_dict(transcript)


def latest_words(session, video_id: str) -> list[dict]:
    """Kata bertimestamp dari transkrip selesai terbaru (kosong bila transkrip lama tanpa word timestamps)."""
    transcript = get_latest_transcript_row(session, video_id)
    if transcript is None:
        return []
    result = []
    for segment in transcript.segments:
        for word in getattr(segment, "words", []) or []:
            result.append({
                "word": word.word, "start_time": word.start_time, "end_time": word.end_time,
                "probability": word.probability, "segment_index": segment.segment_index,
            })
    return result


def delete_transcript(session, transcript_id: str) -> None:
    transcript = session.get(Transcript, transcript_id)
    if transcript is None:
        raise AppError("TRANSCRIPT_NOT_FOUND", "Transkrip tidak ditemukan.", 404)
    session.delete(transcript)
