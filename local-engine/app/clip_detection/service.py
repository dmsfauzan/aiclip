"""Orkestrasi AI Clip Detection: window → LLM → validasi → merge → simpan."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.ai.manager import AIProviderManager
from app.clip_detection.parser import DraftCandidate, OutputParseError, parse_candidates
from app.clip_detection.prompts import SYSTEM_PROMPT, build_repair_prompt, build_user_prompt
from app.clip_detection.repo import replace_candidates
from app.clip_detection.windowing import SegmentView, TranscriptWindow, build_windows
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, ProviderUnavailableError, ValidationAppError
from app.core.jobs import JobRegistry
from app.core.logging import get_logger
from app.storage.db import session_scope
from app.storage.models import SourceVideo, Transcript
from app.storage.repo import resolve_ai_config

logger = get_logger(__name__)

PRESETS: dict[str, tuple[float, float]] = {
    "15-30": (15.0, 30.0),
    "30-60": (30.0, 60.0),
    "60-90": (60.0, 90.0),
}
CUSTOM_LIMITS = (5.0, 600.0)
MAX_CANDIDATES_LIMITS = (3, 15)


@dataclass(frozen=True)
class DetectionOptions:
    preset: str
    target_min: float
    target_max: float
    max_candidates: int


def resolve_options(
    preset: str,
    custom_min: float | None = None,
    custom_max: float | None = None,
    max_candidates: int | None = None,
) -> DetectionOptions:
    key = (preset or "").strip().lower()
    if key in PRESETS:
        target_min, target_max = PRESETS[key]
    elif key == "custom":
        if custom_min is None or custom_max is None:
            raise ValidationAppError("INVALID_CUSTOM_DURATION", "Isi durasi minimum dan maksimum untuk preset Custom.")
        lo, hi = CUSTOM_LIMITS
        if not (lo <= custom_min < custom_max <= hi):
            raise ValidationAppError(
                "INVALID_CUSTOM_DURATION",
                f"Durasi custom harus memenuhi {lo:.0f} ≤ min < max ≤ {hi:.0f} detik.",
            )
        target_min, target_max = float(custom_min), float(custom_max)
    else:
        raise ValidationAppError("INVALID_DURATION_PRESET", "Preset durasi tidak dikenal. Pilihan: 15-30, 30-60, 60-90, custom.")

    settings = get_settings()
    count = int(max_candidates if max_candidates is not None else settings.clip_max_candidates)
    lo_count, hi_count = MAX_CANDIDATES_LIMITS
    if not (lo_count <= count <= hi_count):
        raise ValidationAppError("INVALID_MAX_CANDIDATES", f"Jumlah kandidat harus antara {lo_count} dan {hi_count}.")
    return DetectionOptions(preset=key, target_min=target_min, target_max=target_max, max_candidates=count)


def overlap_ratio(a: DraftCandidate, b: DraftCandidate) -> float:
    intersection = min(a.end_time, b.end_time) - max(a.start_time, b.start_time)
    if intersection <= 0:
        return 0.0
    shortest = min(a.duration, b.duration)
    return intersection / shortest if shortest > 0 else 0.0


def merge_candidates(candidates: list[DraftCandidate], max_candidates: int, threshold: float = 0.5) -> list[DraftCandidate]:
    """Dedupe kandidat lintas window: overlap > threshold → skor tertinggi menang."""
    ordered = sorted(candidates, key=lambda c: (c.score, c.duration), reverse=True)
    kept: list[DraftCandidate] = []
    for candidate in ordered:
        if any(overlap_ratio(candidate, existing) > threshold for existing in kept):
            continue
        kept.append(candidate)
        if len(kept) >= max_candidates:
            break
    return kept


def _format_ts(seconds: float) -> str:
    total = int(max(0, seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


async def _analyze_window(
    manager: AIProviderManager,
    ai_config: dict,
    window: TranscriptWindow,
    *,
    window_count: int,
    options: DetectionOptions,
    language: str | None,
    transcript_duration: float,
) -> tuple[list[DraftCandidate], int]:
    settings = get_settings()
    prompt = build_user_prompt(
        window,
        window_count=window_count,
        target_min=options.target_min,
        target_max=options.target_max,
        max_candidates=min(settings.clip_max_candidates_per_window, options.max_candidates),
        language=language,
        transcript_duration=transcript_duration,
    )
    parse_kwargs = dict(
        target_min=options.target_min,
        target_max=options.target_max,
        tolerance=settings.clip_duration_tolerance,
        max_candidates=min(settings.clip_max_candidates_per_window, options.max_candidates),
    )
    response = await manager.complete(prompt, SYSTEM_PROMPT, json_mode=True, **ai_config)
    try:
        return parse_candidates(response.text, window, **parse_kwargs)
    except OutputParseError as first_error:
        logger.warning("Output AI window %s tidak valid (%s); mencoba perbaikan 1x", window.index, first_error)
        repair_prompt = build_repair_prompt(response.text, str(first_error))
        repair_response = await manager.complete(repair_prompt, SYSTEM_PROMPT, json_mode=True, **ai_config)
        try:
            return parse_candidates(repair_response.text, window, **parse_kwargs)
        except OutputParseError as repair_error:
            raise OutputParseError(f"Output AI tetap tidak valid setelah perbaikan: {repair_error}") from repair_error


def _load_context(video_id: str) -> dict:
    """Baca video, transkrip, dan konfigurasi AI (read-only, aman di thread)."""
    with session_scope() as session:
        video = session.get(SourceVideo, video_id)
        if video is None:
            raise AppError("VIDEO_NOT_FOUND", "Video tidak ditemukan.", 404)
        transcript = session.scalars(
            select(Transcript)
            .options(selectinload(Transcript.segments))
            .where(Transcript.source_video_id == video_id, Transcript.status == "completed")
            .order_by(Transcript.created_at.desc())
            .limit(1)
        ).first()
        if transcript is None or not transcript.segments:
            raise ConflictError("TRANSCRIPT_NOT_READY", "Video ini belum memiliki transkrip. Jalankan transkripsi terlebih dahulu.")
        return {
            "project_id": video.project_id,
            "transcript_id": transcript.id,
            "language": transcript.language,
            "segments": [
                SegmentView(index=seg.segment_index, start_time=seg.start_time, end_time=seg.end_time, text=seg.text)
                for seg in transcript.segments
            ],
            "ai_config": resolve_ai_config(session),
        }


def _persist(project_id: str, video_id: str, transcript_id: str, candidates: list[DraftCandidate], options: DetectionOptions, provider: str, model: str) -> list[dict]:
    with session_scope() as session:
        return replace_candidates(
            session,
            project_id=project_id, video_id=video_id, transcript_id=transcript_id,
            candidates=candidates, preset=options.preset, provider=provider, model=model,
        )


async def run_detection(video_id: str, options: DetectionOptions, jobs: JobRegistry, job_id: str) -> list[dict]:
    settings = get_settings()
    manager = AIProviderManager(settings)
    try:
        if jobs.is_cancelled(job_id):
            raise AppError("DETECTION_CANCELLED", "Deteksi klip dibatalkan.", 499)
        jobs.mark_processing(job_id, "Memuat transkrip & menyiapkan jendela analisis...")

        # Akses database sinkron dijalankan di thread agar event loop (dan
        # pembersihan dependency request) tidak terblokir.
        context = await asyncio.to_thread(_load_context, video_id)
        project_id = context["project_id"]
        transcript_id = context["transcript_id"]
        language = context["language"]
        segments = context["segments"]
        ai_config = context["ai_config"]

        if not (ai_config.get("model") or "").strip():
            raise ValidationAppError("AI_MODEL_NOT_CONFIGURED", "Model AI belum diatur. Buka halaman AI Settings untuk memilih model.")
        if ai_config.get("provider") == "9router" and not ai_config.get("api_key"):
            raise ProviderUnavailableError("API key 9Router belum dikonfigurasi. Isi di halaman AI Settings.", {"provider": "9router"})

        health = await manager.health(**ai_config)
        if not health.available and settings.ai_fallback_enabled:
            # Fallback hanya sebelum job dimulai; provider/model yang dipakai dicatat di hasil.
            fallback_provider = (settings.ai_fallback_provider or "ollama").strip().lower()
            try:
                fb_config = manager.config_from_values(
                    provider=fallback_provider,
                    temperature=float(ai_config.get("temperature") or 0.4),
                    max_tokens=ai_config.get("max_tokens"),
                )
            except ValueError:
                fb_config = None
            if fb_config is not None:
                fb_dict = {
                    "provider": fb_config.provider, "model": fb_config.model, "base_url": fb_config.base_url,
                    "api_key": fb_config.api_key, "temperature": fb_config.temperature, "max_tokens": fb_config.max_tokens,
                }
                same_as_primary = all(fb_dict.get(k) == ai_config.get(k) for k in ("provider", "model", "base_url", "api_key"))
                if not same_as_primary:
                    fb_health = await manager.health(**fb_dict)
                    if fb_health.available:
                        logger.info("Provider utama gagal (%s); memakai fallback %s/%s", health.message, fb_dict["provider"], fb_dict["model"])
                        ai_config = fb_dict
                        health = fb_health
        if not health.available:
            raise ProviderUnavailableError(health.message, {"provider": health.provider, "model": health.model})

        windows = build_windows(segments, settings.clip_window_seconds, settings.clip_window_overlap)
        if not windows:
            raise ValidationAppError("EMPTY_TRANSCRIPT", "Transkrip tidak memiliki segmen yang dapat dianalisis.")
        transcript_duration = segments[-1].end_time

        jobs.update_progress(
            job_id, 5,
            f"Menganalisis {len(windows)} jendela transkrip dengan {ai_config['provider']} ({ai_config['model']})...",
        )
        concurrency = max(1, min(5, int(settings.ai_detection_concurrency or 1)))
        semaphore = asyncio.Semaphore(concurrency)
        stop_event = asyncio.Event()
        completed_count = 0
        failed_windows: list[dict] = []
        rejected_total = 0
        collected: list[DraftCandidate] = []
        fatal_errors: list[tuple[int, Exception]] = []
        results: list[tuple[int, list[DraftCandidate], int]] = []
        jobs.update_progress(job_id, 5, f"Menganalisis {len(windows)} jendela transkrip (paralel {concurrency})...")

        async def analyze_one(window: TranscriptWindow) -> None:
            nonlocal completed_count, rejected_total
            async with semaphore:
                if jobs.is_cancelled(job_id):
                    fatal_errors.append((window.index, AppError("DETECTION_CANCELLED", "Deteksi klip dibatalkan.", 499)))
                    stop_event.set()
                    return
                if stop_event.is_set():
                    return
                try:
                    candidates, rejected = await _analyze_window(
                        manager, ai_config, window,
                        window_count=len(windows), options=options, language=language, transcript_duration=transcript_duration,
                    )
                except OutputParseError as exc:
                    logger.warning("Window %s gagal diparse: %s", window.index, exc)
                    failed_windows.append({"window": window.index, "error": str(exc)})
                except ProviderUnavailableError as exc:
                    fatal_errors.append((window.index, exc))
                    stop_event.set()
                except AppError as exc:
                    fatal_errors.append((window.index, exc))
                    stop_event.set()
                except Exception as exc:
                    logger.exception("Provider AI gagal saat menganalisis window %s", window.index)
                    fatal_errors.append((
                        window.index,
                        AppError("AI_PROVIDER_FAILED", f"Provider AI gagal saat menganalisis transkrip: {exc}", 502),
                    ))
                    stop_event.set()
                else:
                    results.append((window.index, candidates, rejected))
                    rejected_total += rejected
                completed_count += 1
                jobs.update_progress(
                    job_id,
                    5 + (completed_count / len(windows)) * 80,
                    f"Menganalisis transkrip: {completed_count}/{len(windows)} jendela selesai"
                    f" ({_format_ts(window.start_time)}-{_format_ts(window.end_time)})...",
                )

        await asyncio.gather(*(analyze_one(window) for window in windows))

        if fatal_errors:
            fatal_errors.sort(key=lambda item: item[0])
            raise fatal_errors[0][1]
        if jobs.is_cancelled(job_id):
            raise AppError("DETECTION_CANCELLED", "Deteksi klip dibatalkan.", 499)
        for _index, candidates, _rejected in sorted(results, key=lambda item: item[0]):
            collected.extend(candidates)
        if not collected:
            if failed_windows or rejected_total:
                raise AppError(
                    "AI_OUTPUT_INVALID",
                    "Model AI tidak mengembalikan kandidat klip yang valid. Coba model lain atau periksa AI Settings.",
                    422,
                    {"failed_windows": len(failed_windows), "rejected": rejected_total},
                )
            raise AppError("NO_CLIP_CANDIDATES", "AI tidak menemukan bagian yang layak dijadikan klip pada target durasi ini. Coba target durasi lain.", 422)

        jobs.update_progress(job_id, 90, "Menggabungkan & menghapus duplikat kandidat...")
        merged = merge_candidates(collected, options.max_candidates)

        if jobs.is_cancelled(job_id):
            raise AppError("DETECTION_CANCELLED", "Deteksi klip dibatalkan.", 499)
        jobs.update_progress(job_id, 95, "Menyimpan kandidat ke database...")
        saved = await asyncio.to_thread(
            _persist, project_id, video_id, transcript_id, merged, options,
            str(ai_config.get("provider")), str(ai_config.get("model")),
        )

        warning = f" ({len(failed_windows)} jendela gagal dianalisis)" if failed_windows else ""
        jobs.complete(
            job_id,
            {
                "candidates": len(saved),
                "windows": len(windows),
                "failed_windows": len(failed_windows),
                "rejected": rejected_total,
                "candidate_ids": [c["id"] for c in saved],
                "provider": ai_config.get("provider"),
                "model": ai_config.get("model"),
            },
            f"Deteksi selesai — {len(saved)} kandidat klip{warning}",
        )
        return saved
    except AppError as exc:
        if exc.code == "DETECTION_CANCELLED":
            jobs.cancel(job_id)
        else:
            jobs.fail(job_id, exc.code, exc.message)
        raise
    except Exception as exc:
        logger.exception("Deteksi klip gagal untuk video %s", video_id)
        jobs.fail(job_id, "AI_DETECTION_FAILED", "Deteksi klip gagal. Periksa logs\\engine.log untuk detail.")
        raise AppError("AI_DETECTION_FAILED", "Deteksi klip gagal. Periksa logs\\engine.log untuk detail.", 500) from exc


async def process_detection(video_id: str, options: DetectionOptions, jobs: JobRegistry, job_id: str) -> None:
    try:
        await run_detection(video_id, options, jobs, job_id)
    except AppError as exc:
        logger.warning("Job deteksi %s berakhir: %s", job_id, exc.code)
