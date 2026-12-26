"""Orkestrasi Clip Editor: clip dari kandidat/manual, trim, caption, style, smart crop."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.clips.captions import (
    adjust_captions_for_range,
    generate_captions,
    merge_caption_items,
    parse_subtitles,
    serialize_srt,
    serialize_vtt,
    validate_captions,
)
from app.clips.captions import (
    split_caption as split_caption_item,
)
from app.clips.repo import (
    clip_detail,
    clip_summary,
    get_clip_or_404,
    get_source_video,
    get_template_or_404,
    list_clips,
    make_caption,
    merged_style,
    template_to_dict,
)
from app.clips.schemas import DEFAULT_CAPTION_STYLE, CaptionStyle, CaptionTemplateCreate, CaptionTemplateUpdate, ClipCreate, ClipUpdate
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, ValidationAppError
from app.core.logging import get_logger
from app.core.paths import sanitize_filename, validate_managed_path
from app.smart_crop.analyzer import FaceDetectorUnavailable, analyze_crop_plan
from app.storage.models import CaptionTemplate, Clip, ClipCandidate, SourceVideo, Transcript
from app.transcription.service import latest_words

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


def _caption_items(clip: Clip) -> list[dict]:
    """Snapshot caption klip (termasuk kata-kata) untuk manipulasi & rebuild."""
    return [
        {
            "start_time": c.start_time, "end_time": c.end_time, "text": c.text, "edited": bool(c.edited),
            "words": [{"start_time": w.start_time, "end_time": w.end_time, "word": w.word, "highlight_group": w.highlight_group} for w in (getattr(c, "words", []) or [])],
        }
        for c in sorted(clip.captions, key=lambda c: c.sort_order)
    ]


def _auto_captions(session: Session, video_id: str, start: float, end: float) -> list[dict]:
    settings = get_settings()
    segments = _transcript_segments(session, video_id) or []
    words = [(w["start_time"], w["end_time"], w["word"]) for w in latest_words(session, video_id)]
    return generate_captions(
        segments, start, end,
        max_words=settings.caption_max_words,
        max_chars=settings.caption_max_chars,
        max_items=settings.caption_max_items,
        words=words,
    )


def _add_captions(session: Session, clip: Clip, items: list[dict]) -> None:
    for order, item in enumerate(items):
        session.add(make_caption(
            clip.id, order, item["start_time"], item["end_time"], item["text"],
            bool(item.get("edited", False)), item.get("words"),
        ))


def _rebuild_captions(session: Session, clip: Clip, items: list[dict], *, force_edited: bool | None = None) -> None:
    clip.captions.clear()
    session.flush()
    for order, item in enumerate(sorted(items, key=lambda c: (float(c["start_time"]), float(c["end_time"])))):
        edited = bool(item.get("edited", False)) if force_edited is None else force_edited
        session.add(make_caption(clip.id, order, item["start_time"], item["end_time"], item["text"], edited, item.get("words")))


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
            adjusted = adjust_captions_for_range(_caption_items(clip), old_start, start, duration)
            _rebuild_captions(session, clip, adjusted)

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

    # ---- audio profile, headline, watermark, progress bar (PHASE 9)
    if payload.audio_profile is not None:
        audio = payload.audio_profile.model_dump()
        if audio.get("music_id"):
            from app.storage.models import MusicTrack

            if session.get(MusicTrack, audio["music_id"]) is None:
                raise ValidationAppError("MUSIC_NOT_FOUND", "Musik yang dipilih tidak ditemukan di library.")
        clip.audio_profile = audio
    if payload.headline is not None:
        headline = payload.headline.model_dump()
        if headline.get("enabled") and not headline.get("text"):
            raise ValidationAppError("HEADLINE_TEXT_REQUIRED", "Teks headline wajib diisi bila headline diaktifkan.")
        clip.headline = headline
    if payload.watermark is not None:
        watermark = payload.watermark.model_dump()
        if watermark.get("enabled"):
            if not watermark.get("asset_id"):
                raise ValidationAppError("WATERMARK_ASSET_REQUIRED", "Pilih aset logo terlebih dahulu untuk watermark.")
            from app.storage.models import BrandAsset

            if session.get(BrandAsset, watermark["asset_id"]) is None:
                raise ValidationAppError("ASSET_NOT_FOUND", "Aset watermark tidak ditemukan.")
        clip.watermark = watermark
    if payload.progress_bar is not None:
        clip.progress_bar = payload.progress_bar.model_dump()

    # ---- caption mode & template (PHASE 8)
    if provided.get("caption_mode") is not None:
        clip.caption_mode = provided["caption_mode"]
    if "caption_template_id" in provided:
        template_id = provided.get("caption_template_id")
        if template_id:
            get_template_or_404(session, template_id)
        clip.caption_template_id = template_id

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
    _rebuild_captions(session, clip, normalized, force_edited=True)
    clip.updated_at = datetime.now(timezone.utc)
    session.commit()
    return _detail(session, clip_id)


def apply_caption_translation(session: Session, clip_id: str, *, bilingual: bool = False) -> dict:
    clip = get_clip_or_404(session, clip_id)
    payload = getattr(clip, "caption_translation", None)
    if not isinstance(payload, dict) or not payload.get("items"):
        raise ConflictError("TRANSLATION_NOT_FOUND", "Belum ada terjemahan untuk clip ini. Jalankan terjemahan terlebih dahulu.")
    translations = sorted(payload["items"], key=lambda item: float(item.get("start_time", 0.0)))
    current = sorted(clip.captions, key=lambda c: c.sort_order)
    if len(translations) != len(current):
        raise ValidationAppError(
            "TRANSLATION_MISMATCH",
            "Jumlah caption berubah sejak terjemahan dibuat. Jalankan ulang terjemahan.",
        )
    items: list[dict] = []
    for caption, translated in zip(current, translations, strict=True):
        text = str(translated.get("text") or "").strip()
        if bilingual:
            text = f"{caption.text.strip()}\n{text}"
        items.append({
            "start_time": caption.start_time,
            "end_time": caption.end_time,
            "text": text,
            "edited": True,
            "words": [],
        })
    settings = get_settings()
    normalized = validate_captions(items, clip.duration, max_items=settings.caption_max_items)
    _rebuild_captions(session, clip, normalized, force_edited=True)
    clip.updated_at = datetime.now(timezone.utc)
    session.commit()
    return _detail(session, clip_id)


def resync_captions(session: Session, clip_id: str) -> dict:
    clip = get_clip_or_404(session, clip_id)
    if _transcript_segments(session, clip.source_video_id) is None:
        raise ConflictError("TRANSCRIPT_NOT_READY", "Video ini belum memiliki transkrip. Jalankan transkripsi terlebih dahulu.")
    items = _auto_captions(session, clip.source_video_id, clip.start_time, clip.end_time)
    _rebuild_captions(session, clip, items, force_edited=False)
    clip.updated_at = datetime.now(timezone.utc)
    session.commit()
    return _detail(session, clip_id)


def split_caption(session: Session, clip_id: str, caption_id: str, split_time: float) -> dict:
    clip = get_clip_or_404(session, clip_id)
    rows = sorted(clip.captions, key=lambda c: c.sort_order)
    position = next((i for i, row in enumerate(rows) if row.id == caption_id), None)
    if position is None:
        raise AppError("CAPTION_NOT_FOUND", "Caption tidak ditemukan.", 404)
    items = _caption_items(clip)
    left, right = split_caption_item(items[position], float(split_time))
    items[position:position + 1] = [left, right]
    _rebuild_captions(session, clip, items)
    clip.updated_at = datetime.now(timezone.utc)
    session.commit()
    return _detail(session, clip_id)


def merge_captions(session: Session, clip_id: str, caption_ids: list[str]) -> dict:
    clip = get_clip_or_404(session, clip_id)
    rows = sorted(clip.captions, key=lambda c: c.sort_order)
    wanted = set(caption_ids)
    positions = [i for i, row in enumerate(rows) if row.id in wanted]
    if len(positions) != 2:
        raise AppError("CAPTION_NOT_FOUND", "Caption yang akan digabung tidak ditemukan.", 404)
    first, second = sorted(positions)
    if second != first + 1:
        raise ValidationAppError("CAPTIONS_NOT_ADJACENT", "Hanya dua caption yang berurutan yang dapat digabung.")
    items = _caption_items(clip)
    items[first:second + 1] = [merge_caption_items(items[first], items[second])]
    _rebuild_captions(session, clip, items)
    clip.updated_at = datetime.now(timezone.utc)
    session.commit()
    return _detail(session, clip_id)


# ------------------------------------------------------------------ subtitle export / import


def _slug(text: str, fallback: str = "clip") -> str:
    value = "".join(ch.lower() if ch.isalnum() else "-" for ch in (text or ""))
    while "--" in value:
        value = value.replace("--", "-")
    value = value.strip("-")[:60]
    return value or fallback


def export_captions(session: Session, clip_id: str, fmt: str) -> tuple[str, str, str]:
    clip = get_clip_or_404(session, clip_id)
    items = _caption_items(clip)
    fmt = (fmt or "srt").lower()
    if fmt == "srt":
        content, ext, media = serialize_srt(items), "srt", "application/x-subrip; charset=utf-8"
    elif fmt == "vtt":
        content, ext, media = serialize_vtt(items), "vtt", "text/vtt; charset=utf-8"
    else:
        raise ValidationAppError("INVALID_SUBTITLE_FORMAT", "Format export harus 'srt' atau 'vtt'.")
    filename = sanitize_filename(f"{_slug(clip.title)}-captions.{ext}", default=f"captions.{ext}")
    return filename, content, media


def import_captions(session: Session, clip_id: str, raw: bytes, filename: str | None, mode: str = "replace", apply: bool = False) -> dict:
    clip = get_clip_or_404(session, clip_id)
    settings = get_settings()
    if not raw or len(raw) > 2 * 1024 * 1024:
        raise ValidationAppError("INVALID_SUBTITLE_FILE", "File subtitle kosong atau melebihi 2 MB.")
    extension = Path(filename or "").suffix.lower()
    if extension not in {".srt", ".vtt", ""}:
        raise ValidationAppError("INVALID_SUBTITLE_FILE", "Hanya file .srt atau .vtt yang didukung.")
    mode = (mode or "replace").lower()
    if mode not in {"replace", "append"}:
        raise ValidationAppError("INVALID_IMPORT_MODE", "Mode import harus 'replace' atau 'append'.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1", errors="replace")
    parsed = parse_subtitles(text)
    if len(parsed) > settings.caption_max_items:
        raise ValidationAppError("INVALID_SUBTITLE_FILE", f"Jumlah cue melebihi batas {settings.caption_max_items}.")
    duration = float(clip.duration)
    if any(item["end_time"] > duration + 0.05 for item in parsed):
        # Coba interpretasikan sebagai waktu absolut video (relatif terhadap clip.start_time).
        fits_absolute = clip.start_time > 0 and all(
            item["start_time"] >= clip.start_time - 0.05 and item["end_time"] <= clip.end_time + 0.05 for item in parsed
        )
        if fits_absolute:
            parsed = [
                {**item, "start_time": round(item["start_time"] - clip.start_time, 3), "end_time": round(item["end_time"] - clip.start_time, 3)}
                for item in parsed
            ]
        else:
            raise ValidationAppError("SUBTITLE_OUTSIDE_CLIP", f"Subtitle berada di luar durasi klip (0–{duration:.2f} dtk).")
    imported = sorted(({"start_time": item["start_time"], "end_time": item["end_time"], "text": item["text"], "edited": True, "words": []} for item in parsed), key=lambda c: c["start_time"])
    existing = _caption_items(clip) if mode == "append" else []
    combined = sorted(existing + imported, key=lambda c: (c["start_time"], c["end_time"]))
    validate_captions(combined, duration, max_items=settings.caption_max_items)
    if not apply:
        return {"dry_run": True, "mode": mode, "filename": filename, "count": len(imported), "total_after_apply": len(combined), "items": [{"start_time": c["start_time"], "end_time": c["end_time"], "text": c["text"]} for c in imported]}
    _rebuild_captions(session, clip, combined)
    clip.updated_at = datetime.now(timezone.utc)
    session.commit()
    return {"dry_run": False, "mode": mode, "filename": filename, "imported": len(imported), "total": len(combined), "clip": _detail(session, clip_id)}


# ------------------------------------------------------------------ caption templates


def list_caption_templates(session: Session) -> list[dict]:
    from app.clips.repo import list_templates

    return [template_to_dict(template) for template in list_templates(session)]


def create_caption_template(session: Session, payload: CaptionTemplateCreate) -> dict:
    template = CaptionTemplate(name=payload.name, mode=payload.mode, style_json=payload.style.model_dump(), is_builtin=False)
    session.add(template)
    session.commit()
    return template_to_dict(template)


def update_caption_template(session: Session, template_id: str, payload: CaptionTemplateUpdate) -> dict:
    template = get_template_or_404(session, template_id)
    provided = payload.model_dump(exclude_unset=True)
    if provided.get("name") is not None and not template.is_builtin:
        template.name = provided["name"]
    if payload.mode is not None:
        template.mode = payload.mode
    if payload.style is not None:
        template.style_json = payload.style.model_dump()
    session.commit()
    return template_to_dict(template)


def delete_caption_template(session: Session, template_id: str) -> None:
    from app.clips.repo import delete_template

    delete_template(session, template_id)
    session.commit()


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
