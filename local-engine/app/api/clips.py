"""REST API PHASE 5: Clip Editor, caption, style, smart crop."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.clips import service
from app.clips.schemas import CaptionStyle, CaptionsReplace, ClipCreate, ClipUpdate
from app.core.errors import ValidationAppError
from app.storage.db import db_dependency

router = APIRouter(tags=["clips"])


@router.get("/clips")
def get_clips(project_id: str | None = None, video_id: str | None = None, session: Session = Depends(db_dependency)) -> dict:
    return {"items": service.list_clip_summaries(session, project_id=project_id, video_id=video_id)}


@router.post("/clips", status_code=201)
def post_clip(payload: ClipCreate, session: Session = Depends(db_dependency)) -> dict:
    return service.create_manual(session, payload)


@router.post("/clips/from-candidate/{candidate_id}")
def post_clip_from_candidate(candidate_id: str, session: Session = Depends(db_dependency)) -> dict:
    return service.create_from_candidate(session, candidate_id)


@router.get("/clips/{clip_id}")
def get_clip(clip_id: str, session: Session = Depends(db_dependency)) -> dict:
    return service.get_detail(session, clip_id)


@router.patch("/clips/{clip_id}")
def patch_clip(clip_id: str, payload: ClipUpdate, session: Session = Depends(db_dependency)) -> dict:
    return service.update_clip(session, clip_id, payload)


@router.delete("/clips/{clip_id}", status_code=204)
def remove_clip(clip_id: str, session: Session = Depends(db_dependency)) -> Response:
    service.delete_clip(session, clip_id)
    return Response(status_code=204)


@router.put("/clips/{clip_id}/captions")
def put_captions(clip_id: str, payload: CaptionsReplace, session: Session = Depends(db_dependency)) -> dict:
    return service.replace_captions(session, clip_id, [item.model_dump() for item in payload.items])


@router.post("/clips/{clip_id}/captions/resync")
def post_resync_captions(clip_id: str, session: Session = Depends(db_dependency)) -> dict:
    return service.resync_captions(session, clip_id)


@router.post("/clips/{clip_id}/crop/analyze")
def post_analyze_crop(clip_id: str, session: Session = Depends(db_dependency)) -> dict:
    return service.analyze_crop(session, clip_id)


@router.get("/clips/editor/options")
def clip_editor_options() -> dict:
    """Daftar font & nilai default untuk panel Style di Clip Editor."""
    from app.clips.schemas import ALLOWED_FONTS, DEFAULT_CAPTION_STYLE
    from app.smart_crop.geometry import ASPECT_RATIOS

    return {
        "fonts": ALLOWED_FONTS,
        "default_style": DEFAULT_CAPTION_STYLE,
        "aspect_ratios": [
            {"key": "9:16", "label": "TikTok / Reels / Shorts", "width": 1080, "height": 1920},
            {"key": "1:1", "label": "Square", "width": 1080, "height": 1080},
            {"key": "16:9", "label": "Landscape", "width": 1920, "height": 1080},
        ],
        "min_duration": 1.0,
    }
