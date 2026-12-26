"""Aplikasi FastAPI Local Engine — AI Video Clipper.

Jalankan (dari folder local-engine, lewat scripts/dev.ps1):
    uvicorn app.main:app --host 127.0.0.1 --port 8787
"""
from __future__ import annotations

import asyncio
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from app.api import ai, auto_pipeline, clip_detection, clips, health, jobs, media_library, projects, reliability, rendering, timeline, transcription, videos
from app.api import settings as settings_api
from app.core.config import APP_VERSION, Settings, get_settings
from app.core.errors import AppError
from app.core.job_history import persist_job, prune_history, recover_interrupted_jobs
from app.core.jobs import EventBus, JobRegistry
from app.core.logging import get_logger, setup_logging
from app.core.security import LocalOnlyMiddleware, load_or_create_token
from app.rendering.queue import RenderQueue
from app.rendering.service import recover_stale_render_jobs
from app.storage.db import init_db
from app.video_import import cleanup_partial_imports

logger = get_logger("app")


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Request ID + access log ringkas."""

    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        request.state.request_id = request_id
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("[%s] %s %s gagal", request_id, request.method, request.url.path)
            raise
        elapsed_ms = (time.perf_counter() - started) * 1000
        response.headers["X-Request-Id"] = request_id
        if request.url.path.startswith("/api") and request.url.path != "/api/health":
            logger.info("[%s] %s %s -> %s (%.1f ms)", request_id, request.method, request.url.path, response.status_code, elapsed_ms)
        return response


def create_app(settings: Settings | None = None, *, init_database: bool = True) -> FastAPI:
    app_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        setup_logging()
        s: Settings = app.state.settings
        for directory in (
            s.data_path,
            s.output_path,
            s.logs_path,
            s.data_path / "uploads",
            s.data_path / "work",
            s.data_path / "thumbnails",
        ):
            directory.mkdir(parents=True, exist_ok=True)

        app.state.engine_token = load_or_create_token(s, rotate=s.rotate_token_on_start)
        if init_database:
            init_db()
            recover_stale_render_jobs()
            removed_partials = cleanup_partial_imports()
            if removed_partials:
                logger.info("Import cleanup: %s file parsial dihapus", removed_partials)
            interrupted = recover_interrupted_jobs()
            if interrupted:
                logger.info("Job history: %s job terputus ditandai gagal", interrupted)
            try:
                prune_history()
            except Exception:  # pragma: no cover
                logger.exception("Gagal membersihkan riwayat job lama")
        app.state.started_at = time.time()

        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        app.state.jobs = JobRegistry(bus, persist=persist_job if init_database else None)
        render_queue = RenderQueue(app.state.jobs, s)
        render_queue.start(asyncio.get_running_loop())
        app.state.render_queue = render_queue

        logger.info("Local Engine %s siap di http://%s:%s", APP_VERSION, s.engine_host, s.engine_port)
        logger.info("Origin diizinkan: %s", ", ".join(s.origin_list))
        yield
        await render_queue.stop()
        logger.info("Local Engine berhenti")

    app = FastAPI(
        title=app_settings.app_name,
        version=APP_VERSION,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = app_settings
    app.state.engine_token = load_or_create_token(app_settings)
    app.state.started_at = time.time()
    app.state.jobs = JobRegistry(EventBus())
    app.state.render_queue = None

    # Middleware: yang terakhir ditambahkan = paling luar.
    app.add_middleware(LocalOnlyMiddleware)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Engine-Token", "X-Request-Id"],
        expose_headers=["X-Request-Id"],
        max_age=600,
    )

    # ------------------------------------------------------------------ errors
    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError):
        return JSONResponse(status_code=exc.status, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def handle_validation(_request: Request, exc: RequestValidationError):
        details = [
            {"field": ".".join(str(p) for p in err.get("loc", [])[1:]), "message": err.get("msg", "")}
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "VALIDATION_ERROR", "message": "Input tidak valid.", "details": {"errors": details}}},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(_request: Request, exc: StarletteHTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": f"HTTP_{exc.status_code}", "message": str(exc.detail)}},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception):  # pragma: no cover
        request_id = getattr(request.state, "request_id", "-")
        logger.exception("[%s] Error tak terduga: %s", request_id, exc)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "INTERNAL_ERROR", "message": "Terjadi kesalahan internal di Local Engine.", "request_id": request_id}},
        )

    # ------------------------------------------------------------------ routes
    app.include_router(health.router, prefix="/api")
    app.include_router(projects.router, prefix="/api")
    app.include_router(settings_api.router, prefix="/api")
    app.include_router(jobs.router, prefix="/api")
    app.include_router(videos.router, prefix="/api")
    app.include_router(transcription.router, prefix="/api")
    app.include_router(clip_detection.router, prefix="/api")
    app.include_router(clips.router, prefix="/api")
    app.include_router(rendering.router, prefix="/api")
    app.include_router(reliability.router, prefix="/api")
    app.include_router(timeline.router, prefix="/api")
    app.include_router(ai.router, prefix="/api")
    app.include_router(auto_pipeline.router, prefix="/api")
    app.include_router(media_library.router, prefix="/api")
    return app


app = create_app()
