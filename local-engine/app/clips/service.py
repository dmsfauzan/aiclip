"""Orkestrasi Clip Editor: clip dari kandidat/manual, trim, caption, style, smart crop."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.clips.captions import adjust_captions_for_range, generate_captions, validate_captions
from app.clips.repo import (
    clip_detail,
    clip_summary,
    get_clip_or_404,
    get_source_video,
    list_clips,
    make_caption,
    merged_style,
)
from app.clips.schemas import DEFAULT_CAPTION_STYLE, CaptionStyle, ClipCreate, ClipUpdate
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, ValidationAppError
from app.core.logging import get_logger
from app.core.paths import validate_managed_path
from app.smart_crop.analyzer import FaceDetectorUnavailable, analyze_crop_plan
from app.storage.models import Clip, ClipCandidate, SourceVideo, Transcript

logger = get_logger(__name__)


def _format_ts(seconds: float) -> str:
    total = int(max(0, seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


def _validate_range(start: float, end: float, video: SourceVideo) -> tuple[float, float, float]:
    settings = get_settings()
    if video.duration_seconds is None or video.duration_seconds <= 0:
        raise ValidationAppError("VIDEO_DURATION_UNKNOWN", "Durasi video sumber tidak diketahui; impor ulang video.")
    start = round(float(start), 3)
    end = round(float(end), 3)
    if start < 0 or end > float(video.duration_seconds) + 0.01:
        raise ValidationAppError("INVALID_CLIP_RANGE", f"Rentang klip harus berada di dalam durasi video (0–{float(video.duration_seconds):.2f} dtk).")
    duration = round(end - start, 3)
    if duration < settings.clip_min_duration_seconds:
        raise ValidationAppError("INVALID_CLIP_RANGE", f"Durasi klip minimal {settings.clip_min_duration_seconds:.0f} detik.")
    return start, end, duration


def _transcript_segments(session: Session, video_id: str) -> list[tuple[float, float, str]] | None:
    transcript = session.scalars(
        select(Transcript)
        .options(selectinload(Transcript.segments))
        .where(Transcript.source_video_id == video_id, Transcript.status == "completed")
        .order_by(Transcript.created_at.desc())
        .limit(1)
    ).first()
    if transcript is None:
        return None
    return [(seg.start_time, seg.end_time, seg.text) for seg in transcript.segments]


def _auto_captions(session: Session, video_id: str, start: float, end: float) -> list[dict]:
    settings = get_settings()
    segments = _transcript_segments(session, video_id) or []
    return generate_captions(
        segments, start, end,
        max_words=settings.caption_max_words,
        max_chars=settings.caption_max_chars,
        max_items=settings.caption_max_items,
    )


def _add_captions(session: Session, clip: Clip, items: list[dict]) -> None:
    for order, item in enumerate(items):
        session.add(make_caption(clip.id, order, item["start_time"], item["end_time"], item["text"], bool(item.get("edited", False))))


def _detail(session: Session, clip_id: str) -> dict:
    session.expire_all()
    clip = get_clip_or_404(session, clip_id)
    return clip_detail(clip, get_source_video(session, clip.source_video_id))


# ------------------------------------------------------------------ create


def create_manual(session: Session, payload: ClipCreate) -> dict:
    video = get_source_video(session, payload.source_video_id)
    start, end, duration = _validate_range(payload.start_time, payload.end_time, video)
    title = (payload.title or "").strip() or f"Klip {_format_ts(start)}–{_format_ts(end)}"
    clip = Clip(
        project_id=video.project_id,
        source_video_id=video.id,
        title=title[:200],
        start_time=start,
        end_time=end,
        duration=duration,
        aspect_ratio="9:16",
        crop_mode="center",
        fill_mode="crop",
        caption_style=dict(DEFAULT_CAPTION_STYLE),
        status="draft",
    )
    session.add(clip)
    session.flush()
    _add_captions(session, clip, _auto_captions(session, video.id, start, end))
    session.commit()
    return _detail(session, clip.id)


def create_from_candidate(session: Session, candidate_id: str) -> dict:
    candidate = session.get(ClipCandidate, candidate_id)
    if candidate is None:
        raise AppError("CANDIDATE_NOT_FOUND", "Kandidat klip tidak ditemukan.", 404)
    existing = session.scalars(
        select(Clip).options(selectinload(Clip.captions)).where(Clip.candidate_id == candidate_id).order_by(Clip.created_at.asc()).limit(1)
    ).first()
    if existing is not None:
        return clip_detail(existing, get_source_video(session, existing.source_video_id))

    video = get_source_video(session, candidate.source_video_id)
    start, end, duration = _validate_range(candidate.start_time, candidate.end_time, video)
    clip = Clip(
        project_id=candidate.project_id,
        candidate_id=candidate.id,
        source_video_id=video.id,
        title=(candidate.title or f"Klip {_format_ts(start)}–{_format_ts(end)}")[:200],
        start_time=start,
        end_time=end,
        duration=duration,
        aspect_ratio="9:16",
        crop_mode="center",
        fill_mode="crop",
        caption_style=dict(DEFAULT_CAPTION_STYLE),
        status="draft",
    )
    session.add(clip)
    session.flush()
    _add_captions(session, clip, _auto_captions(session, video.id, start, end))
    session.commit()
    return _detail(session, clip.id)


# ------------------------------------------------------------------ read / update / delete


def list_clip_summaries(session: Session, *, project_id: str | None = None, video_id: str | None = None) -> list[dict]:
    return [clip_summary(clip) for clip in list_clips(session, project_id=project_id, video_id=video_id)]


def get_detail(session: Session, clip_id: str) -> dict:
    return _detail(session, clip_id)


def update_clip(session: Session, clip_id: str, payload: ClipUpdate) -> dict:
    clip = get_clip_or_404(session, clip_id)
    video = get_source_video(session, clip.source_video_id)
    provided = payload.model_dump(exclude_unset=True)

    # ---- trim / range
    if "start_time" in provided or "end_time" in provided:
        new_start = provided.get("start_time")
        new_end = provided.get("end_time")
        new_start = clip.start_time if new_start is None else new_start
        new_end = clip.end_time if new_end is None else new_end
        start, end, duration = _validate_range(new_start, new_end, video)
        old_start, old_end = clip.start_time, clip.end_time
        clip.start_time, clip.end_time, clip.duration = start, end, duration
        if start != old_start or end != old_end:
            old_items = [
                {"start_time": c.start_time, "end_time": c.end_time, "text": c.text, "edited": c.edited}
                for c in sorted(clip.captions, key=lambda c: c.sort_order)
            ]
            adjusted = adjust_captions_for_range(old_items, old_start, start, duration)
            clip.captions.clear()
            session.flush()
            for order, item in enumerate(adjusted):
                session.add(make_caption(clip.id, order, item["start_time"], item["end_time"], item["text"], bool(item.get("edited", False))))

    # ---- judul
    if provided.get("title") is not None:
        clip.title = provided["title"].strip()[:200]

    # ---- rasio → rencana crop lama tidak berlaku lagi
    if provided.get("aspect_ratio") is not None and provided["aspect_ratio"] != clip.aspect_ratio:
        clip.aspect_ratio = provided["aspect_ratio"]
        clip.crop_data = None
        clip.crop_analyzed_at = None
        clip.crop_mode = "center"

    # ---- caption style (merge partial)
    if payload.caption_style is not None:
        partial = payload.caption_style.model_dump(exclude_unset=True)
        style = merged_style(clip)
        style.update(partial)
        clip.caption_style = CaptionStyle(**style).model_dump()

    # ---- fill mode: crop (smart/manual crop) atau blur (video utuh di atas latar blur)
    if provided.get("fill_mode") is not None:
        clip.fill_mode = provided["fill_mode"]

    # ---- crop mode
    if provided.get("crop_mode") is not None:
        mode = provided["crop_mode"]
        if mode == "face":
            if not clip.crop_data or clip.crop_data.get("mode") != "face" or clip.crop_data.get("aspect_ratio") != clip.aspect_ratio:
                raise ConflictError("CROP_NOT_ANALYZED", "Jalankan analisis Smart Crop terlebih dahulu (dan pastikan wajah terdeteksi) sebelum memakai mode face.")
            clip.crop_mode = "face"
        else:
            clip.crop_mode = "center"

    session.commit()
    return _detail(session, clip_id)


def delete_clip(session: Session, clip_id: str) -> None:
    clip = get_clip_or_404(session, clip_id)
    session.delete(clip)
    session.commit()


# ------------------------------------------------------------------ captions


def replace_captions(session: Session, clip_id: str, items: list[dict]) -> dict:
    clip = get_clip_or_404(session, clip_id)
    settings = get_settings()
    normalized = validate_captions(items, clip.duration, max_items=settings.caption_max_items)
    clip.captions.clear()
    session.flush()
    for order, item in enumerate(normalized):
        session.add(make_caption(clip.id, order, item["start_time"], item["end_time"], item["text"], True))
    clip.updated_at = datetime.now(timezone.utc)
    session.commit()
    return _detail(session, clip_id)


def resync_captions(session: Session, clip_id: str) -> dict:
    clip = get_clip_or_404(session, clip_id)
    if _transcript_segments(session, clip.source_video_id) is None:
        raise ConflictError("TRANSCRIPT_NOT_READY", "Video ini belum memiliki transkrip. Jalankan transkripsi terlebih dahulu.")
    items = _auto_captions(session, clip.source_video_id, clip.start_time, clip.end_time)
    clip.captions.clear()
    session.flush()
    for order, item in enumerate(items):
        session.add(make_caption(clip.id, order, item["start_time"], item["end_time"], item["text"], False))
    clip.updated_at = datetime.now(timezone.utc)
    session.commit()
    return _detail(session, clip_id)


# ------------------------------------------------------------------ smart crop


def analyze_crop(session: Session, clip_id: str) -> dict:
    clip = get_clip_or_404(session, clip_id)
    video = get_source_video(session, clip.source_video_id)
    source_path = validate_managed_path(video.stored_path, must_exist=True)
    if not video.width or not video.height:
        raise ValidationAppError("INVALID_SOURCE_SIZE", "Resolusi video sumber tidak diketahui; impor ulang video.")
    try:
        plan = analyze_crop_plan(clip.id, source_path, clip.start_time, clip.end_time, clip.aspect_ratio, video.width, video.height)
    except FaceDetectorUnavailable as exc:
        raise AppError("FACE_DETECTION_UNAVAILABLE", str(exc), 503) from exc
    clip.crop_data = plan
    clip.crop_analyzed_at = datetime.now(timezone.utc)
    clip.crop_mode = "face" if plan.get("mode") == "face" else "center"
    session.commit()
    return _detail(session, clip_id)
