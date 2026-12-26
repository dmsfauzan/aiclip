"""REST API PHASE 5: Clip Editor, caption, style, smart crop."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Response, UploadFile
from sqlalchemy.orm import Session

from app.clips import service
from app.clips.schemas import (
    CAPTION_MODES,
    AICopyRequest,
    CaptionMergeRequest,
    CaptionSplitRequest,
    CaptionsReplace,
    CaptionTemplateCreate,
    CaptionTemplateUpdate,
    CaptionTranslateApplyRequest,
    CaptionTranslateRequest,
    ClipCreate,
    ClipUpdate,
)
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


# ------------------------------------------------------------------ PHASE 8: split/merge, import/export, templates


@router.post("/clips/{clip_id}/captions/{caption_id}/split")
def post_split_caption(clip_id: str, caption_id: str, payload: CaptionSplitRequest, session: Session = Depends(db_dependency)) -> dict:
    return service.split_caption(session, clip_id, caption_id, payload.split_time)


@router.post("/clips/{clip_id}/captions/merge")
def post_merge_captions(clip_id: str, payload: CaptionMergeRequest, session: Session = Depends(db_dependency)) -> dict:
    return service.merge_captions(session, clip_id, payload.caption_ids)


@router.get("/clips/{clip_id}/captions/export")
def get_export_captions(clip_id: str, format: str = "srt", session: Session = Depends(db_dependency)) -> Response:
    filename, content, media_type = service.export_captions(session, clip_id, format)
    return Response(content=content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/clips/{clip_id}/captions/import")
async def post_import_captions(
    clip_id: str, file: UploadFile = File(...), mode: str = "replace", apply: bool = False,
    session: Session = Depends(db_dependency),
) -> dict:
    raw = await file.read(2 * 1024 * 1024 + 1)
    await file.close()
    return service.import_captions(session, clip_id, raw, file.filename, mode=mode, apply=apply)


@router.get("/caption-templates")
def get_caption_templates(session: Session = Depends(db_dependency)) -> dict:
    return {"items": service.list_caption_templates(session), "modes": list(CAPTION_MODES)}


@router.post("/caption-templates", status_code=201)
def post_caption_template(payload: CaptionTemplateCreate, session: Session = Depends(db_dependency)) -> dict:
    return service.create_caption_template(session, payload)


@router.patch("/caption-templates/{template_id}")
def patch_caption_template(template_id: str, payload: CaptionTemplateUpdate, session: Session = Depends(db_dependency)) -> dict:
    return service.update_caption_template(session, template_id, payload)


@router.delete("/caption-templates/{template_id}", status_code=204)
def delete_caption_template(template_id: str, session: Session = Depends(db_dependency)) -> Response:
    service.delete_caption_template(session, template_id)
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


@router.post("/clips/{clip_id}/captions/translate")
async def post_translate_captions(clip_id: str, payload: CaptionTranslateRequest | None = None, session: Session = Depends(db_dependency)) -> dict:
    from app.ai.translation import translate_clip_captions

    body = payload or CaptionTranslateRequest()
    return await translate_clip_captions(session, clip_id, target_language=body.target_language)


@router.post("/clips/{clip_id}/captions/translate/apply")
def post_apply_translation(clip_id: str, payload: CaptionTranslateApplyRequest | None = None, session: Session = Depends(db_dependency)) -> dict:
    body = payload or CaptionTranslateApplyRequest()
    return service.apply_caption_translation(session, clip_id, bilingual=body.bilingual)


@router.post("/clips/{clip_id}/ai-copy")
async def post_ai_copy(clip_id: str, payload: AICopyRequest | None = None, session: Session = Depends(db_dependency)) -> dict:
    from app.ai.copywriting import generate_ai_copy

    body = payload or AICopyRequest()
    return await generate_ai_copy(session, clip_id, platform=body.platform, language=body.language)


@router.get("/clips/editor/options")
def clip_editor_options() -> dict:
    """Daftar font & nilai default untuk panel Style di Clip Editor."""
    from app.clips.schemas import ALLOWED_FONTS, DEFAULT_CAPTION_STYLE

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
