"""Test PHASE 10: riwayat job persisten + terjemahan subtitle."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest


def _wait(client, headers, url, timeout=90.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(url, headers=headers).json()
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.2)
    raise AssertionError(f"Job {url} tidak selesai")


@pytest.fixture()
def seeded(client, auth_headers, sample_video):
    from app.storage.db import session_scope
    from app.storage.models import SourceVideo

    project = client.post("/api/projects", json={"name": "Phase 10 Test"}, headers=auth_headers).json()
    with sample_video.open("rb") as handle:
        payload = client.post(
            f"/api/projects/{project['id']}/videos/upload",
            files={"file": ("sample.mp4", handle, "video/mp4")},
            headers=auth_headers,
        ).json()
    upload_job = _wait(client, auth_headers, f"/api/video-import-jobs/{payload['job_id']}")
    assert upload_job["status"] == "completed", upload_job
    video_id = payload["source_video_id"]
    with session_scope() as session:
        video = session.get(SourceVideo, video_id)
        video.duration_seconds = 5.0
        video.width = 320
        video.height = 240
    clip = client.post("/api/clips", json={
        "source_video_id": video_id, "title": "Klip Terjemahan", "start_time": 0.0, "end_time": 4.0,
    }, headers=auth_headers)
    assert clip.status_code == 201, clip.text
    clip_id = clip.json()["id"]
    saved = client.put(f"/api/clips/{clip_id}/captions", json={"items": [
        {"start_time": 0.0, "end_time": 2.0, "text": "Halo semua"},
        {"start_time": 2.0, "end_time": 4.0, "text": "Selamat datang"},
    ]}, headers=auth_headers)
    assert saved.status_code == 200, saved.text
    return {"project_id": project["id"], "video_id": video_id, "clip_id": clip_id, "upload_job_id": payload["job_id"]}


def test_job_history_persisted_with_meta_and_listed(client, auth_headers, seeded):
    from sqlalchemy import select

    from app.storage.db import session_scope
    from app.storage.models import JobHistory

    with session_scope() as session:
        row = session.get(JobHistory, seeded["upload_job_id"])
        assert row is not None and row.job_type == "video_import" and row.status == "completed"
        assert row.meta["kind"] == "upload" and row.meta["project_id"] == seeded["project_id"]

    listed = client.get("/api/jobs?type=video_import", headers=auth_headers).json()["items"]
    item = next(job for job in listed if job["id"] == seeded["upload_job_id"])
    assert item["source"] == "memory" and item["meta"]["filename"] == "sample.mp4"

    # Simulasi job lama yang hanya ada di DB (setelah restart) tetap bisa dibaca lewat API.
    with session_scope() as session:
        session.add(JobHistory(
            id="a" * 32, job_type="video_import", status="failed", progress=20.0, message="gagal",
            error={"code": "ENGINE_RESTARTED", "message": "terputus"},
            meta={"kind": "url", "project_id": seeded["project_id"], "url": "https://example.com/v.mp4", "source_type": "direct_url"},
        ))
        session.commit()
    detail = client.get(f"/api/jobs/{'a' * 32}", headers=auth_headers)
    assert detail.status_code == 200 and detail.json()["status"] == "failed" and detail.json()["meta"]["kind"] == "url"
    listed = client.get("/api/jobs?type=video_import", headers=auth_headers).json()["items"]
    assert any(job["id"] == "a" * 32 and job["source"] == "history" for job in listed)


def test_recover_interrupted_jobs_marks_failed(client, auth_headers):
    from app.core.job_history import recover_interrupted_jobs
    from app.storage.db import session_scope
    from app.storage.models import JobHistory

    with session_scope() as session:
        session.add(JobHistory(id="b" * 32, job_type="transcription", status="processing", progress=40.0, message="jalan", meta={}))
        session.commit()
    assert recover_interrupted_jobs() >= 1
    with session_scope() as session:
        row = session.get(JobHistory, "b" * 32)
        assert row.status == "failed" and row.error["code"] == "ENGINE_RESTARTED"


class _FakeTranslationManager:
    calls: list[str] = []
    available = True

    def __init__(self, settings=None):
        pass

    def config_from_values(self, provider, model=None, base_url=None, api_key=None, temperature=0.4, max_tokens=None, timeout_seconds=None):
        return SimpleNamespace(provider="ollama", model=model or "fake-model", base_url="http://127.0.0.1:1", api_key=None, temperature=temperature, max_tokens=max_tokens)

    async def health(self, **kwargs):
        return SimpleNamespace(available=type(self).available, provider="ollama", model=kwargs.get("model"), message="ok" if type(self).available else "down", latency_ms=1.0)

    async def complete(self, prompt, system=None, *, json_mode=False, **kwargs):
        type(self).calls.append(prompt)
        payload = json.loads(prompt[prompt.rindex('{"captions":'):])
        return SimpleNamespace(text=json.dumps({"translations": [f"EN: {text}" for text in payload["captions"]]}), provider="ollama", model=kwargs.get("model"))


@pytest.fixture()
def fake_translation(monkeypatch):
    _FakeTranslationManager.calls = []
    _FakeTranslationManager.available = True
    monkeypatch.setattr("app.ai.translation.AIProviderManager", _FakeTranslationManager)
    return _FakeTranslationManager


def test_translate_preview_and_apply_bilingual(client, auth_headers, seeded, fake_translation):
    clip_id = seeded["clip_id"]
    client.put("/api/settings/ai", json={"provider": "ollama", "model": "fake-model", "base_url": "http://127.0.0.1:1", "temperature": 0.2, "max_tokens": 500}, headers=auth_headers)
    preview = client.post(f"/api/clips/{clip_id}/captions/translate", json={"target_language": "en"}, headers=auth_headers)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["language"] == "en" and body["count"] == 2
    assert [item["text"] for item in body["items"]] == ["EN: Halo semua", "EN: Selamat datang"]
    clip_after_preview = client.get(f"/api/clips/{clip_id}", headers=auth_headers).json()
    assert [c["text"] for c in clip_after_preview["captions"]] == ["Halo semua", "Selamat datang"]
    assert clip_after_preview["caption_translation"]["language"] == "en"

    applied = client.post(f"/api/clips/{clip_id}/captions/translate/apply", json={"bilingual": True}, headers=auth_headers)
    assert applied.status_code == 200, applied.text
    texts = [c["text"] for c in applied.json()["captions"]]
    assert texts == ["Halo semua\nEN: Halo semua", "Selamat datang\nEN: Selamat datang"]
    assert all(c["edited"] for c in applied.json()["captions"])


def test_translate_errors(client, auth_headers, seeded, fake_translation):
    clip_id = seeded["clip_id"]
    client.put("/api/settings/ai", json={"provider": "ollama", "model": "fake-model", "base_url": "http://127.0.0.1:1", "temperature": 0.2, "max_tokens": 500}, headers=auth_headers)
    no_translation = client.post(f"/api/clips/{clip_id}/captions/translate/apply", json={"bilingual": False}, headers=auth_headers)
    assert no_translation.status_code == 409 and no_translation.json()["error"]["code"] == "TRANSLATION_NOT_FOUND"

    fake_translation.available = False
    down = client.post(f"/api/clips/{clip_id}/captions/translate", json={"target_language": "id"}, headers=auth_headers)
    assert down.status_code == 503 and down.json()["error"]["code"] == "AI_TRANSLATION_UNAVAILABLE"
