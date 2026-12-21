"""REST API PHASE 6: rendering FFmpeg, antrean, riwayat, output."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.schemas import PreviewRenderRequest, RenderBatchRequest, RenderClipRequest
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.paths import validate_managed_path
from app.rendering import service
from app.rendering.presets import presets_to_list
from app.storage.db import db_dependency

router = APIRouter(tags=["rendering"])


def _queue(request: Request):
    return getattr(request.app.state, "render_queue", None)


def _jobs(request: Request):
    return request.app.state.jobs


@router.get("/render/presets")
def get_render_presets() -> dict:
    settings = get_settings()
    return {
        "presets": presets_to_list(),
        "encoding": {
            "container": "mp4", "video_codec": "libx264", "crf": settings.render_crf,
            "x264_preset": settings.render_x264_preset, "audio_codec": "aac",
            "audio_bitrate": settings.render_audio_bitrate, "pix_fmt": "yuv420p", "faststart": True,
        },
        "max_batch": settings.render_max_batch,
        "timeout_seconds": settings.render_timeout_seconds,
    }


@router.post("/clips/{clip_id}/render")
def post_render_clip(clip_id: str, payload: RenderClipRequest, request: Request, session: Session = Depends(db_dependency)) -> dict:
    return service.create_render_job(
        session, _jobs(request), _queue(request), clip_id, payload.preset, payload.filename,
        quality=payload.quality, variants=payload.variants,
    )


@router.post("/render/batch")
def post_render_batch(payload: RenderBatchRequest, request: Request, session: Session = Depends(db_dependency)) -> dict:
    return service.create_batch(session, _jobs(request), _queue(request), [item.model_dump() for item in payload.items])


@router.post("/clips/{clip_id}/preview-render")
def post_preview_render(clip_id: str, request: Request, payload: PreviewRenderRequest | None = None, session: Session = Depends(db_dependency)) -> dict:
    return service.create_preview_job(session, _jobs(request), _queue(request), clip_id, payload.preset if payload else None)


@router.get("/render/previews/{render_job_id}")
def get_preview_job(render_job_id: str, request: Request, session: Session = Depends(db_dependency)) -> dict:
    return service.get_render_job(session, _queue(request), render_job_id)


@router.delete("/render/previews/{render_job_id}", status_code=204)
def delete_preview_job(render_job_id: str, session: Session = Depends(db_dependency)) -> Response:
    service.delete_preview_job(session, render_job_id)
    return Response(status_code=204)


@router.get("/render/jobs")
def get_render_jobs(
    status: str | None = None, clip_id: str | None = None, project_id: str | None = None,
    request: Request = None, session: Session = Depends(db_dependency),
) -> dict:
    return service.list_jobs(session, _queue(request), status=status, clip_id=clip_id, project_id=project_id)


@router.get("/render/jobs/{render_job_id}")
def get_render_job(render_job_id: str, request: Request, session: Session = Depends(db_dependency)) -> dict:
    return service.get_render_job(session, _queue(request), render_job_id)


@router.post("/render/jobs/{render_job_id}/cancel")
def post_cancel_render_job(render_job_id: str, request: Request, session: Session = Depends(db_dependency)) -> dict:
    return service.cancel_render_job(session, _jobs(request), _queue(request), render_job_id)


@router.delete("/render/jobs/{render_job_id}", status_code=204)
def delete_render_job(render_job_id: str, session: Session = Depends(db_dependency)) -> Response:
    service.delete_render_job(session, render_job_id)
    return Response(status_code=204)


@router.delete("/render/outputs/{output_id}", status_code=204)
def delete_render_output(output_id: str, session: Session = Depends(db_dependency)) -> Response:
    service.delete_render_output(session, output_id)
    return Response(status_code=204)


@router.get("/render/outputs/{output_id}/file")
def get_render_output_file(output_id: str, session: Session = Depends(db_dependency)) -> FileResponse:
    output = service.get_output_or_404(session, output_id)
    path = validate_managed_path(output.file_path, must_exist=True)
    return FileResponse(path, media_type="video/mp4", filename=Path(path).name, content_disposition_type="inline")


@router.get("/render/outputs/{output_id}/download")
def download_render_output(output_id: str, session: Session = Depends(db_dependency)) -> FileResponse:
    output = service.get_output_or_404(session, output_id)
    path = validate_managed_path(output.file_path, must_exist=True)
    return FileResponse(path, media_type="video/mp4", filename=Path(path).name, content_disposition_type="attachment")


@router.get("/render/outputs/{output_id}/cover")
def get_render_output_cover(output_id: str, session: Session = Depends(db_dependency)) -> FileResponse:
    output = service.get_output_or_404(session, output_id)
    if not output.cover_path:
        raise AppError("RENDER_COVER_NOT_FOUND", "Cover untuk output ini tidak tersedia.", 404)
    path = validate_managed_path(output.cover_path, must_exist=True)
    return FileResponse(path, media_type="image/jpeg", filename=Path(path).name, content_disposition_type="inline")
