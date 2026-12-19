from __future__ import annotations

from app.core.jobs import JobRegistry, JobStatus
from app.storage.crypto import decrypt_secret, encrypt_secret, redact_secret


def test_job_lifecycle():
    registry = JobRegistry()
    job = registry.create("transcription")
    assert job.status is JobStatus.pending

    registry.mark_processing(job.id)
    registry.update_progress(job.id, 42.5, "Mentranskripsi")
    updated = registry.get(job.id)
    assert updated.status is JobStatus.processing
    assert updated.progress == 42.5

    registry.complete(job.id, {"segments": 12})
    finished = registry.get(job.id)
    assert finished.status is JobStatus.completed
    assert finished.progress == 100.0
    assert finished.result == {"segments": 12}


def test_job_failure_and_cancel():
    registry = JobRegistry()
    failed = registry.create("render")
    registry.fail(failed.id, "FFMPEG_FAILED", "FFmpeg gagal")
    assert registry.get(failed.id).status is JobStatus.failed

    cancelled = registry.create("render")
    registry.cancel(cancelled.id)
    assert registry.is_cancelled(cancelled.id) is True
    assert registry.get(cancelled.id).status is JobStatus.cancelled


def test_encrypt_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    secret = "sk-local-secret-9876"
    encrypted = encrypt_secret(secret)
    assert secret not in encrypted
    assert decrypt_secret(encrypted) == secret
    configured, hint = redact_secret(secret)
    assert configured is True
    assert hint.endswith("9876")
    assert "sk-local-secret" not in hint
    get_settings.cache_clear()
