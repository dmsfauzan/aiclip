from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from app.core.jobs import JobRegistry, JobStatus


def _wait_job(client, headers, job_id, timeout=40.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/video-import-jobs/{job_id}", headers=headers).json()
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.2)
    raise AssertionError("Job tidak selesai tepat waktu")


class _FakeModel:
    def transcribe(self, path, **kwargs):
        self.kwargs = kwargs
        segments = iter(
            [
                SimpleNamespace(start=0.0, end=1.2, text=" Halo semua."),
                SimpleNamespace(start=1.2, end=2.4, text=" Ini uji transkripsi lokal."),
            ]
        )
        info = SimpleNamespace(language="id", language_probability=0.97, duration=2.5)
        return segments, info


@pytest.fixture()
def uploaded_video(client, auth_headers, sample_video):
    project = client.post("/api/projects", json={"name": "Transcription Test"}, headers=auth_headers).json()
    with sample_video.open("rb") as handle:
        response = client.post(
            f"/api/projects/{project['id']}/videos/upload",
            files={"file": ("sample.mp4", handle, "video/mp4")},
            headers=auth_headers,
        )
    payload = response.json()
    assert _wait_job(client, auth_headers, payload["job_id"])["status"] == "completed"
    return client.get(f"/api/videos/{payload['source_video_id']}", headers=auth_headers).json()


def test_transcription_options(client, auth_headers):
    response = client.get("/api/transcription/options", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is True
    assert body["default_model"] in body["models"]
    assert "small" in body["models"]
    codes = [item["code"] for item in body["languages"]]
    assert codes[0] == "auto" and "id" in codes and "en" in codes


def test_transcribe_rejects_unknown_video_and_model(client, auth_headers, uploaded_video):
    missing = client.post("/api/videos/" + "a" * 32 + "/transcribe", json={"model": "small"}, headers=auth_headers)
    assert missing.status_code == 404

    bad_model = client.post(f"/api/videos/{uploaded_video['id']}/transcribe", json={"model": "gpt-whisper"}, headers=auth_headers)
    assert bad_model.status_code == 422
    assert bad_model.json()["error"]["code"] == "INVALID_WHISPER_MODEL"

    bad_language = client.post(f"/api/videos/{uploaded_video['id']}/transcribe", json={"model": "small", "language": "xx"}, headers=auth_headers)
    assert bad_language.status_code == 422
    assert bad_language.json()["error"]["code"] == "INVALID_LANGUAGE"


def test_transcription_flow_with_fake_model(client, auth_headers, uploaded_video, monkeypatch):
    from app.transcription import service

    fake = _FakeModel()
    monkeypatch.setattr(service, "_load_model", lambda *args, **kwargs: fake)

    registry = JobRegistry()
    job = registry.create("transcription")
    transcript_id = service.run_transcription(uploaded_video["id"], "tiny", None, registry, job.id)

    finished = registry.get(job.id)
    assert finished.status is JobStatus.completed
    assert finished.result["segments"] == 2
    assert finished.result["transcript_id"] == transcript_id

    body = client.get(f"/api/videos/{uploaded_video['id']}/transcription", headers=auth_headers).json()
    transcript = body["transcript"]
    assert transcript["id"] == transcript_id
    assert transcript["model_name"] == "tiny"
    assert transcript["language"] == "id"
    assert transcript["language_probability"] == 0.97
    assert transcript["status"] == "completed"
    assert transcript["word_count"] == 6
    assert [s["text"] for s in transcript["segments"]] == ["Halo semua.", "Ini uji transkripsi lokal."]
    assert transcript["segments"][1]["start_time"] == 1.2
    assert fake.kwargs["language"] is None  # auto-detect
    assert fake.kwargs["beam_size"] == 5

    deleted = client.delete(f"/api/transcripts/{transcript_id}", headers=auth_headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/videos/{uploaded_video['id']}/transcription", headers=auth_headers).json()["transcript"] is None
    assert client.delete(f"/api/transcripts/{transcript_id}", headers=auth_headers).status_code == 404


def test_transcription_manual_language_and_cancel(client, auth_headers, uploaded_video, monkeypatch):
    from app.transcription import service
    from app.core.errors import AppError

    fake = _FakeModel()
    monkeypatch.setattr(service, "_load_model", lambda *args, **kwargs: fake)

    registry = JobRegistry()
    job = registry.create("transcription")
    registry.cancel(job.id)
    with pytest.raises(AppError) as exc:
        service.run_transcription(uploaded_video["id"], "tiny", "en", registry, job.id)
    assert exc.value.code == "TRANSCRIPTION_CANCELLED"
    assert client.get(f"/api/videos/{uploaded_video['id']}/transcription", headers=auth_headers).json()["transcript"] is None
    assert service.LANGUAGES["id"] == "Bahasa Indonesia"


def test_transcribe_requires_audio_ready(client, auth_headers, uploaded_video):
    from app.core.errors import ValidationAppError
    from app.storage.db import session_scope
    from app.storage.models import SourceVideo

    with session_scope() as session:
        row = session.get(SourceVideo, uploaded_video["id"])
        row.audio_status = "unavailable"
    response = client.post(f"/api/videos/{uploaded_video['id']}/transcribe", json={"model": "small"}, headers=auth_headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "AUDIO_UNAVAILABLE"
