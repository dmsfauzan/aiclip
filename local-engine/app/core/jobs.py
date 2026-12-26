"""Job registry in-memory + event bus untuk progress real-time.

Setiap proses panjang (transkripsi, analisis AI, rendering) mendapatkan Job ID
dengan status: pending -> processing -> completed | failed | cancelled.

PHASE 1: registry belum dipakai proses berat, tetapi sudah dipakai untuk
mengirim event sistem (mis. status provider) dan siap dipakai PHASE 2+.
"""
from __future__ import annotations

import asyncio
import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from app.core.errors import AppError, NotFoundError
from app.core.logging import get_logger

logger = get_logger(__name__)

MAX_JOBS_IN_MEMORY = 200


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class JobStatus(str, Enum):
    pending = "pending"
    processing = "processing"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


TERMINAL_STATUSES = {JobStatus.completed, JobStatus.failed, JobStatus.cancelled}


@dataclass
class Job:
    id: str
    job_type: str
    status: JobStatus = JobStatus.pending
    progress: float = 0.0
    message: str = "Menunggu antrean"
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)
    cancel_requested: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.job_type,
            "status": self.status.value,
            "progress": round(self.progress, 1),
            "message": self.message,
            "result": self.result,
            "error": self.error,
            "meta": self.meta,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


class EventBus:
    """Fan-out event ke semua subscriber WebSocket.

    publish() aman dipanggil dari thread worker (mis. thread FFmpeg/Whisper).
    """

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        with self._lock:
            self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers.discard(queue)

    def _put(self, queue: asyncio.Queue, event: dict[str, Any]) -> None:
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            # Subscriber lambat: buang event tertua
            try:
                queue.get_nowait()
                queue.put_nowait(event)
            except asyncio.QueueEmpty:  # pragma: no cover
                pass

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        event = {"type": event_type, "payload": payload, "ts": utcnow().isoformat()}
        with self._lock:
            subscribers = list(self._subscribers)
        loop = self._loop
        for queue in subscribers:
            if loop is not None and loop.is_running():
                loop.call_soon_threadsafe(self._put, queue, event)
            else:
                self._put(queue, event)


class JobRegistry:
    def __init__(self, bus: EventBus | None = None, persist=None) -> None:
        self._jobs: "OrderedDict[str, Job]" = OrderedDict()
        self._lock = threading.RLock()
        self.bus = bus or EventBus()
        self._persist_callback = persist

    def _persist(self, job: Job) -> None:
        if self._persist_callback is None:
            return
        try:
            self._persist_callback(job)
        except Exception:  # pragma: no cover - persistensi tidak boleh mematikan job
            logger.exception("Gagal menyimpan riwayat job %s", job.id)

    # ------------------------------------------------------------------ create
    def create(self, job_type: str, message: str = "Menunggu antrean", job_id: str | None = None, meta: dict | None = None) -> Job:
        job = Job(id=job_id or uuid.uuid4().hex, job_type=job_type, message=message, meta=meta or {})
        with self._lock:
            self._jobs[job.id] = job
            while len(self._jobs) > MAX_JOBS_IN_MEMORY:
                self._evict_oldest()
        self._persist(job)
        self._publish("job.created", job)
        return job

    def _evict_oldest(self) -> None:
        for job_id, job in list(self._jobs.items()):
            if job.status in TERMINAL_STATUSES:
                self._jobs.pop(job_id, None)
                return
        self._jobs.popitem(last=False)

    # -------------------------------------------------------------------- read
    def get(self, job_id: str) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise NotFoundError("JOB_NOT_FOUND", "Job tidak ditemukan atau sudah kedaluwarsa.")
        return job

    def list(self) -> list[Job]:
        with self._lock:
            return list(reversed(self._jobs.values()))

    # ------------------------------------------------------------------ update
    def mark_processing(self, job_id: str, message: str = "Sedang diproses") -> Job:
        job = self.get(job_id)
        with self._lock:
            if job.status in TERMINAL_STATUSES:
                raise AppError("JOB_ALREADY_FINISHED", "Job sudah selesai dan tidak dapat diubah.", 409)
            job.status = JobStatus.processing
            job.message = message
            job.progress = max(job.progress, 0.0)
            job.updated_at = utcnow()
        self._persist(job)
        self._publish("job.updated", job)
        return job

    def update_progress(self, job_id: str, progress: float, message: str | None = None) -> Job:
        job = self.get(job_id)
        with self._lock:
            if job.status in TERMINAL_STATUSES:
                return job
            job.status = JobStatus.processing
            job.progress = min(100.0, max(0.0, progress))
            if message:
                job.message = message
            job.updated_at = utcnow()
        self._persist(job)
        self._publish("job.updated", job)
        return job

    def complete(self, job_id: str, result: dict[str, Any] | None = None, message: str = "Selesai") -> Job:
        job = self.get(job_id)
        with self._lock:
            if job.status in TERMINAL_STATUSES:
                return job
            job.status = JobStatus.completed
            job.progress = 100.0
            job.message = message
            job.result = result
            job.updated_at = utcnow()
        self._persist(job)
        self._publish("job.updated", job)
        return job

    def fail(self, job_id: str, code: str, message: str) -> Job:
        job = self.get(job_id)
        with self._lock:
            if job.status in TERMINAL_STATUSES:
                return job
            job.status = JobStatus.failed
            job.message = message
            job.error = {"code": code, "message": message}
            job.updated_at = utcnow()
        self._persist(job)
        self._publish("job.updated", job)
        return job

    def cancel(self, job_id: str) -> Job:
        job = self.get(job_id)
        with self._lock:
            if job.status in TERMINAL_STATUSES:
                return job
            job.cancel_requested = True
            job.status = JobStatus.cancelled
            job.message = "Dibatalkan oleh pengguna"
            job.updated_at = utcnow()
        self._persist(job)
        self._publish("job.updated", job)
        return job

    def is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            return bool(job and (job.cancel_requested or job.status == JobStatus.cancelled))

    def _publish(self, event_type: str, job: Job) -> None:
        try:
            self.bus.publish(event_type, job.to_dict())
        except Exception:  # pragma: no cover - event bus tidak boleh mematikan job
            logger.exception("Gagal mempublikasikan event %s", event_type)
