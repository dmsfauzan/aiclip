"""Antrean render in-process: satu worker, satu FFmpeg berat pada satu waktu."""
from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime, timezone

from app.core.jobs import JobRegistry
from app.core.logging import get_logger
from app.rendering.runner import run_render
from app.storage.db import session_scope
from app.storage.models import RenderJob

logger = get_logger(__name__)


class RenderQueue:
    def __init__(self, jobs: JobRegistry, settings=None) -> None:
        self.jobs = jobs
        self._queue: asyncio.Queue[str] | None = None
        self._task: asyncio.Task | None = None
        self._waiting: list[str] = []
        self._current: str | None = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        if self._task is not None and not self._task.done():
            return
        self._queue = asyncio.Queue()
        self._waiting = []
        self._task = loop.create_task(self._worker(), name="render-queue-worker")

    async def stop(self) -> None:
        task = self._task
        self._task = None
        self._queue = None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    def enqueue(self, render_job_id: str) -> None:
        if self._queue is None:
            logger.warning("RenderQueue belum berjalan; job %s tidak dapat diantrekan", render_job_id)
            return
        if render_job_id not in self._waiting:
            self._waiting.append(render_job_id)
        self._queue.put_nowait(render_job_id)

    def remove_waiting(self, render_job_id: str) -> None:
        if render_job_id in self._waiting:
            self._waiting.remove(render_job_id)

    def position(self, render_job_id: str) -> int | None:
        """Posisi 1-based di antrean tunggu untuk job berstatus pending."""
        if render_job_id in self._waiting:
            return self._waiting.index(render_job_id) + 1
        return None

    @property
    def current(self) -> str | None:
        return self._current

    @property
    def waiting_count(self) -> int:
        return len(self._waiting)

    async def _worker(self) -> None:
        assert self._queue is not None
        while True:
            render_job_id = await self._queue.get()
            try:
                self.remove_waiting(render_job_id)
                if self.jobs.is_cancelled(render_job_id):
                    self._mark_cancelled_in_db(render_job_id)
                    continue
                self._current = render_job_id
                await asyncio.to_thread(run_render, render_job_id, self.jobs)
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - pengaman worker
                logger.exception("Worker render gagal memproses job %s", render_job_id)
            finally:
                self._current = None
                self._queue.task_done()

    @staticmethod
    def _mark_cancelled_in_db(render_job_id: str) -> None:
        with session_scope() as session:
            row = session.get(RenderJob, render_job_id)
            if row is not None and row.status in {"pending", "processing"}:
                row.status = "cancelled"
                row.message = "Dibatalkan oleh pengguna"
                row.finished_at = datetime.now(timezone.utc)
