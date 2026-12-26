"""Endpoint job (status, daftar, cancel, riwayat persisten) + WebSocket progress."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect

from app.core.errors import NotFoundError
from app.core.job_history import get_history, list_history
from app.core.security import is_allowed_origin, is_local_host, token_matches

router = APIRouter(tags=["jobs"])


@router.get("/jobs")
def list_jobs(request: Request, type: str | None = None, limit: int = 100) -> dict:
    registry = request.app.state.jobs
    memory = []
    for job in registry.list():
        if type and job.job_type != type:
            continue
        item = job.to_dict()
        item["source"] = "memory"
        memory.append(item)
    seen = {item["id"] for item in memory}
    history = []
    try:
        for item in list_history(job_type=type, limit=limit):
            if item["id"] in seen:
                continue
            item["source"] = "history"
            history.append(item)
    except Exception:  # pragma: no cover - DB opsional untuk daftar job
        history = []
    items = memory + history
    items.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
    return {"items": items[: max(1, min(500, limit))]}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, request: Request) -> dict:
    registry = request.app.state.jobs
    try:
        return registry.get(job_id).to_dict()
    except NotFoundError:
        item = get_history(job_id)
        if item is None:
            raise
        return item


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, request: Request) -> dict:
    return request.app.state.jobs.cancel(job_id).to_dict()


@router.websocket("/ws")
async def websocket_events(websocket: WebSocket) -> None:
    settings = websocket.app.state.settings
    if not is_local_host(websocket.headers.get("host")):
        await websocket.close(code=4403, reason="Host tidak diizinkan")
        return
    if not is_allowed_origin(websocket.headers.get("origin"), settings):
        await websocket.close(code=4403, reason="Origin tidak diizinkan")
        return
    token = websocket.query_params.get("token") or websocket.headers.get("x-engine-token")
    if not token_matches(token, websocket.app.state.engine_token):
        await websocket.close(code=4401, reason="Session token tidak valid")
        return

    await websocket.accept()
    bus = websocket.app.state.jobs.bus
    queue = bus.subscribe()
    try:
        await websocket.send_json(
            {
                "type": "connected",
                "payload": {"version": websocket.app.state.settings.app_name},
            }
        )
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=20.0)
                await websocket.send_json(event)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "ping", "payload": {}})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        bus.unsubscribe(queue)
