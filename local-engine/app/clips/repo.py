"""Query & serialisasi Clip Editor (clips + clip_captions)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.clips.schemas import (
    DEFAULT_AUDIO_PROFILE,
    DEFAULT_CAPTION_STYLE,
    DEFAULT_HEADLINE,
    DEFAULT_PROGRESS_BAR,
    DEFAULT_WATERMARK,
)
from app.core.errors import AppError, ConflictError
from app.storage.models import CaptionTemplate, Clip, ClipCaption, ClipCaptionWord, SourceVideo, iso_utc


def caption_to_dict(caption: ClipCaption) -> dict:
    return {
        "id": caption.id,
        "start_time": caption.start_time,
        "end_time": caption.end_time,
        "text": caption.text,
        "edited": bool(caption.edited),
        "words": [
            {"start_time": w.start_time, "end_time": w.end_time, "word": w.word, "highlight_group": w.highlight_group}
            for w in (getattr(caption, "words", []) or [])
        ],
    }


def template_to_dict(template: CaptionTemplate) -> dict:
    style = dict(DEFAULT_CAPTION_STYLE)
    if isinstance(template.style_json, dict):
        style.update({k: v for k, v in template.style_json.items() if k in DEFAULT_CAPTION_STYLE})
    return {
        "id": template.id,
        "name": template.name,
        "mode": template.mode,
        "style": style,
        "is_builtin": bool(template.is_builtin),
        "created_at": iso_utc(template.created_at),
        "updated_at": iso_utc(template.updated_at),
    }


def list_templates(session: Session) -> list[CaptionTemplate]:
    return list(session.scalars(select(CaptionTemplate).order_by(CaptionTemplate.is_builtin.desc(), CaptionTemplate.created_at.asc())).all())


def get_template_or_404(session: Session, template_id: str) -> CaptionTemplate:
    template = session.get(CaptionTemplate, template_id)
    if template is None:
        raise AppError("CAPTION_TEMPLATE_NOT_FOUND", "Template caption tidak ditemukan.", 404)
    return template


def delete_template(session: Session, template_id: str) -> None:
    template = get_template_or_404(session, template_id)
    if template.is_builtin:
        raise ConflictError("TEMPLATE_BUILTIN", "Template bawaan tidak dapat dihapus.")
    session.delete(template)


def merged_style(clip: Clip) -> dict:
    style = dict(DEFAULT_CAPTION_STYLE)
    if isinstance(clip.caption_style, dict):
        style.update({k: v for k, v in clip.caption_style.items() if k in DEFAULT_CAPTION_STYLE})
    return style


def clip_summary(clip: Clip) -> dict:
    return {
        "id": clip.id,
        "project_id": clip.project_id,
        "candidate_id": clip.candidate_id,
        "source_video_id": clip.source_video_id,
        "title": clip.title,
        "start_time": clip.start_time,
        "end_time": clip.end_time,
        "duration": clip.duration,
        "aspect_ratio": clip.aspect_ratio,
        "crop_mode": clip.crop_mode,
        "fill_mode": getattr(clip, "fill_mode", "crop"),
        "caption_mode": getattr(clip, "caption_mode", "normal") or "normal",
        "caption_template_id": getattr(clip, "caption_template_id", None),
        "status": clip.status,
        "caption_count": len(clip.captions) if "captions" in clip.__dict__ else 0,
        "has_crop_plan": bool(clip.crop_data),
        "created_at": iso_utc(clip.created_at),
        "updated_at": iso_utc(clip.updated_at),
    }


def clip_detail(clip: Clip, video: SourceVideo) -> dict:
    return {
        **clip_summary(clip),
        "caption_style": merged_style(clip),
        "captions": [caption_to_dict(c) for c in clip.captions],
        "crop_data": clip.crop_data,
        "crop_analyzed_at": iso_utc(clip.crop_analyzed_at),
        "audio_profile": {**DEFAULT_AUDIO_PROFILE, **(clip.audio_profile or {})},
        "headline": {**DEFAULT_HEADLINE, **(clip.headline or {})},
        "watermark": {**DEFAULT_WATERMARK, **(clip.watermark or {})},
        "progress_bar": {**DEFAULT_PROGRESS_BAR, **(clip.progress_bar or {})},
        "ai_copy": clip.ai_copy,
        "caption_translation": getattr(clip, "caption_translation", None),
        "video": {
            "id": video.id,
            "original_filename": video.original_filename,
            "duration_seconds": video.duration_seconds,
            "width": video.width,
            "height": video.height,
            "fps": video.fps,
            "has_audio": video.has_audio,
            "thumbnail_path": video.thumbnail_path,
        },
    }


def get_source_video(session: Session, video_id: str) -> SourceVideo:
    video = session.get(SourceVideo, video_id)
    if video is None:
        raise AppError("VIDEO_NOT_FOUND", "Video tidak ditemukan.", 404)
    return video


def get_clip_or_404(session: Session, clip_id: str) -> Clip:
    clip = session.scalars(
        select(Clip).options(selectinload(Clip.captions).selectinload(ClipCaption.words)).where(Clip.id == clip_id)
    ).first()
    if clip is None:
        raise AppError("CLIP_NOT_FOUND", "Clip tidak ditemukan.", 404)
    return clip


def list_clips(session: Session, *, project_id: str | None = None, video_id: str | None = None) -> list[Clip]:
    statement = select(Clip).options(selectinload(Clip.captions)).order_by(Clip.updated_at.desc(), Clip.created_at.desc())
    if project_id:
        statement = statement.where(Clip.project_id == project_id)
    if video_id:
        statement = statement.where(Clip.source_video_id == video_id)
    return list(session.scalars(statement).all())


def make_caption(clip_id: str, order: int, start_time: float, end_time: float, text: str, edited: bool = False, words: list[dict] | None = None) -> ClipCaption:
    caption = ClipCaption(clip_id=clip_id, sort_order=order, start_time=round(float(start_time), 3), end_time=round(float(end_time), 3), text=text, edited=edited)
    for index, word in enumerate(words or []):
        caption.words.append(ClipCaptionWord(
            word_index=index, start_time=round(float(word["start_time"]), 3), end_time=round(float(word["end_time"]), 3),
            word=str(word["word"])[:128], highlight_group=int(word.get("highlight_group", 0) or 0),
        ))
    return caption
