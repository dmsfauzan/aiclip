from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import time
import zipfile
from pathlib import Path

import pytest

from app.core.disk import ensure_free_space
from app.core.errors import ValidationAppError
from app.rendering.builder import RenderSpec, build_command
from app.rendering.presets import PRESETS

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FFMPEG = PROJECT_ROOT / ".tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
FFPROBE = PROJECT_ROOT / ".tools" / "ffmpeg" / "bin" / "ffprobe.exe"


def _wait(client, headers, url, timeout=90.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(url, headers=headers).json()
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.2)
    raise AssertionError(f"Job {url} tidak selesai")


def _upload(client, headers, project_id, path: Path, query: str = ""):
    with path.open("rb") as handle:
        payload = client.post(f"/api/projects/{project_id}/videos/upload{query}", files={"file": (path.name, handle, "video/mp4")}, headers=headers).json()
    if "job_id" not in payload:
        return payload
    job = _wait(client, headers, f"/api/video-import-jobs/{payload['job_id']}")
    return {"payload": payload, "job": job}


# ------------------------------------------------------------------ unit: disk, builder blur, log redaction


def test_ensure_free_space_uses_reserve(monkeypatch):
    import app.core.disk as disk

    monkeypatch.setattr(disk, "free_bytes", lambda path=None: 600 * 1024 * 1024)
    ensure_free_space(50 * 1024 * 1024, reserve_mb=500)  # 50 + 500 <= 600 OK
    with pytest.raises(ValidationAppError) as exc:
        ensure_free_space(150 * 1024 * 1024, reserve_mb=500)
    assert exc.value.code == "INSUFFICIENT_DISK_SPACE"


def test_builder_blur_fill_filter_graph(tmp_path):
    spec = RenderSpec(
        source_path=tmp_path / "src.mp4", workdir=tmp_path, output_temp=tmp_path / "render.mp4", ass_filename="captions.ass",
        start_time=0.0, duration=5.0, preset=PRESETS["tiktok"], crop_w=608, crop_h=1080, crop_x_expr="100", crop_y_expr="0",
        has_audio=True, fill_mode="blur",
    )
    args = build_command("ffmpeg.exe", spec)
    graph = args[args.index("-filter_complex") + 1]
    assert "split[bg][fg]" in graph
    assert "force_original_aspect_ratio=increase" in graph and "force_original_aspect_ratio=decrease" in graph
    assert "boxblur=20:2" in graph and "overlay=(W-w)/2:(H-h)/2" in graph
    assert f"scale={PRESETS['tiktok'].width}:{PRESETS['tiktok'].height}" in graph
    assert "crop=608:1080" not in graph
    assert "subtitles=captions.ass[v]" in graph
    # Mode crop tetap memakai filter crop seperti sebelumnya
    crop_spec = RenderSpec(**{**spec.__dict__, "fill_mode": "crop"})
    crop_graph = build_command("ffmpeg.exe", crop_spec)[args.index("-filter_complex") + 1]
    assert "crop=608:1080:x='100':y='0'" in crop_graph and "boxblur" not in crop_graph


def test_log_redaction():
    from app.api.reliability import redact_log_line

    line = 'GET /api/videos/abc/file?token=SECRET-TOKEN-123&x=1 | X-Engine-Token: abcdef | key sk-supersecret123 | Authorization: Bearer zzzz'
    redacted = redact_log_line(line)
    assert "SECRET-TOKEN-123" not in redacted and "token=[REDACTED]" in redacted
    assert "abcdef" not in redacted and "sk-supersecret123" not in redacted and "zzzz" not in redacted
    assert "sk-[REDACTED]" in redacted and "Bearer [REDACTED]" in redacted


# ------------------------------------------------------------------ Alembic


def test_alembic_fresh_db_creates_all_tables(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setenv("LOGS_DIR", str(tmp_path / "logs"))
    from app.core.config import get_settings
    from app.storage import db as db_module

    get_settings.cache_clear()
    db_module.dispose_db()
    db_module.init_db()
    settings = get_settings()
    connection = sqlite3.connect(settings.db_path)
    try:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        versions = [row[0] for row in connection.execute("SELECT version_num FROM alembic_version")]
        clip_columns = {row[1] for row in connection.execute("PRAGMA table_info(clips)")}
    finally:
        connection.close()
    assert {"projects", "source_videos", "transcripts", "transcript_segments", "clip_candidates", "clips", "clip_captions", "render_jobs", "render_outputs", "ai_settings", "local_preferences", "alembic_version"} <= tables
    assert versions == ["0005_job_history_translation"]
    assert "fill_mode" in clip_columns and "crop_data" in clip_columns
    db_module.dispose_db()
    get_settings.cache_clear()


def test_alembic_stamps_legacy_db_and_adds_fill_mode(tmp_path, monkeypatch):
    """Database pra-Alembic (tanpa alembic_version, tanpa fill_mode) â†’ stamp baseline lalu upgrade."""
    from alembic import command
    from alembic.config import Config

    data = tmp_path / "data"
    data.mkdir()
    db_path = data / "aiclip.db"
    engine_dir = PROJECT_ROOT / "local-engine"
    cfg = Config(str(engine_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(engine_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    command.upgrade(cfg, "0001_baseline")
    connection = sqlite3.connect(db_path)
    connection.execute("DROP TABLE alembic_version")
    connection.execute("INSERT INTO projects (id, name, description, status, created_at, updated_at) VALUES ('p1','Legacy','','active','2026-01-01','2026-01-01')")
    connection.commit()
    connection.close()

    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setenv("LOGS_DIR", str(tmp_path / "logs"))
    from app.core.config import get_settings
    from app.storage import db as db_module

    get_settings.cache_clear()
    db_module.dispose_db()
    db_module.init_db()
    connection = sqlite3.connect(db_path)
    try:
        versions = [row[0] for row in connection.execute("SELECT version_num FROM alembic_version")]
        clip_columns = {row[1] for row in connection.execute("PRAGMA table_info(clips)")}
        project_names = [row[0] for row in connection.execute("SELECT name FROM projects")]
    finally:
        connection.close()
    assert versions == ["0005_job_history_translation"]
    assert "fill_mode" in clip_columns
    assert project_names == ["Legacy"]  # data lama tidak hilang
    db_module.dispose_db()
    get_settings.cache_clear()


# ------------------------------------------------------------------ storage & models


def test_storage_summary_and_cleanup(client, auth_headers, sample_video):
    from app.core.config import get_settings

    settings = get_settings()
    project = client.post("/api/projects", json={"name": "Cleanup Test"}, headers=auth_headers).json()
    uploaded = _upload(client, auth_headers, project["id"], sample_video)
    assert uploaded["job"]["status"] == "completed"
    video_id = uploaded["payload"]["source_video_id"]

    # File yatim yang harus dihapus
    orphan_work = settings.data_path / "work" / "orphan-video" / "audio.wav"
    orphan_work.parent.mkdir(parents=True, exist_ok=True)
    orphan_work.write_bytes(b"x" * 2048)
    render_tmp = settings.data_path / "work" / "render" / "job-123" / "render.mp4"
    render_tmp.parent.mkdir(parents=True, exist_ok=True)
    render_tmp.write_bytes(b"y" * 1024)
    orphan_thumb = settings.data_path / "thumbnails" / "orphan-video" / "preview.jpg"
    orphan_thumb.parent.mkdir(parents=True, exist_ok=True)
    orphan_thumb.write_bytes(b"z" * 512)
    orphan_upload = settings.data_path / "uploads" / "ghost-project" / "ghost-video" / "a.mp4"
    orphan_upload.parent.mkdir(parents=True, exist_ok=True)
    orphan_upload.write_bytes(b"w" * 256)
    # File yang harus dipertahankan: audio video sah + file output
    legit_audio = settings.data_path / "work" / video_id / "audio.wav"
    output_file = settings.output_path / "keep-me.mp4"
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(b"o" * 4096)

    summary = client.get("/api/storage/summary", headers=auth_headers).json()
    assert set(summary["folders"]) >= {"uploads", "work", "thumbnails", "models", "output", "logs", "backups"}
    assert summary["disk"]["free_bytes"] > 0 and summary["total_managed_bytes"] > 0

    dry = client.post("/api/storage/cleanup", json={"dry_run": True}, headers=auth_headers).json()
    assert dry["dry_run"] is True and dry["removed"] >= 4 and dry["freed_bytes"] >= 3840
    assert orphan_work.exists() and render_tmp.exists()

    real = client.post("/api/storage/cleanup", json={}, headers=auth_headers).json()
    assert real["dry_run"] is False and real["removed"] >= 4
    assert not orphan_work.exists() and not orphan_work.parent.exists()
    assert not render_tmp.exists() and not orphan_thumb.parent.exists() and not orphan_upload.parent.exists()
    assert legit_audio.is_file() and output_file.is_file()


def test_whisper_model_manager(client, auth_headers, monkeypatch):
    from app.core.config import get_settings
    from app.transcription import service as transcription_service

    settings = get_settings()
    assert client.get("/api/models/whisper", headers=auth_headers).json()["items"]
    tiny_dir = settings.whisper_models_path / "models--Systran--faster-whisper-tiny"
    tiny_dir.mkdir(parents=True, exist_ok=True)
    (tiny_dir / "model.bin").write_bytes(b"m" * 4096)

    listed = {item["model"]: item for item in client.get("/api/models/whisper", headers=auth_headers).json()["items"]}
    assert listed["tiny"]["downloaded"] is True and listed["tiny"]["bytes"] == 4096
    assert listed["small"]["downloaded"] is False
    assert sum(1 for item in listed.values() if item["active"]) == 1  # model default dari konfigurasi

    # Model yang sedang dimuat di memori tidak bisa dihapus
    key = ("base", settings.whisper_device, settings.whisper_compute_type, str(settings.whisper_models_path))
    transcription_service._model_cache[key] = object()
    try:
        blocked = client.delete("/api/models/whisper/base", headers=auth_headers)
        assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "MODEL_IN_USE"
        items = {item["model"]: item for item in client.get("/api/models/whisper", headers=auth_headers).json()["items"]}
        assert items["base"]["loaded"] is True
    finally:
        transcription_service._model_cache.pop(key, None)

    assert client.delete("/api/models/whisper/tiny", headers=auth_headers).status_code == 204
    assert not tiny_dir.exists()
    assert client.delete("/api/models/whisper/unknown-model", headers=auth_headers).status_code == 422

    # Endpoint unduh memakai job model_download; fungsi unduh sebenarnya di-monkeypatch
    import app.api.reliability as reliability

    monkeypatch.setattr(reliability, "whisper_available", lambda: True)

    def fake_download(model: str) -> str:
        target = settings.whisper_models_path / f"models--Systran--faster-whisper-{model}"
        target.mkdir(parents=True, exist_ok=True)
        (target / "model.bin").write_bytes(b"d" * 8192)
        return str(target)

    monkeypatch.setattr(reliability, "_download_model_sync", fake_download)
    for model in ("tiny", "base", "small", "medium", "large-v3"):
        client.delete(f"/api/models/whisper/{model}", headers=auth_headers)  # pastikan belum terunduh
    started = client.post("/api/models/whisper/small/download", headers=auth_headers)
    assert started.status_code == 200, started.text
    job = _wait(client, auth_headers, f"/api/jobs/{started.json()['job_id']}", timeout=20)
    assert job["status"] == "completed" and job["type"] == "model_download" and job["result"]["model"] == "small"
    assert (settings.whisper_models_path / "models--Systran--faster-whisper-small" / "model.bin").is_file()


# ------------------------------------------------------------------ backup & restore


def _zip_project_ids(db_file: Path) -> list[str]:
    connection = sqlite3.connect(db_file)
    try:
        return [row[0] for row in connection.execute("SELECT id FROM projects ORDER BY id")]
    finally:
        connection.close()


def test_backup_and_restore_roundtrip(client, auth_headers):
    from app.core.config import get_settings

    settings = get_settings()
    first = client.post("/api/projects", json={"name": "Sebelum Backup"}, headers=auth_headers).json()
    created = client.post("/api/storage/backup", headers=auth_headers)
    assert created.status_code == 201, created.text
    backup = created.json()
    assert backup["name"].startswith("aiclip-backup-") and backup["name"].endswith(".zip")
    archive = settings.backups_path / backup["name"]
    assert archive.is_file()
    with zipfile.ZipFile(archive) as zf:
        assert {"aiclip.db", "manifest.json"} <= set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["counts"]["projects"] == 1 and manifest["schema_revision"] == "0005_job_history_translation"

    second = client.post("/api/projects", json={"name": "Setelah Backup"}, headers=auth_headers).json()
    assert {first["id"], second["id"]} <= set(_zip_project_ids(settings.db_path))

    restored = client.post(f"/api/storage/backups/{backup['name']}/restore", headers=auth_headers)
    assert restored.status_code == 200, restored.text
    assert restored.json()["restored"] == backup["name"]
    projects_after = client.get("/api/projects", headers=auth_headers).json()["items"]
    assert [p["name"] for p in projects_after] == ["Sebelum Backup"]

    names = [item["name"] for item in client.get("/api/storage/backups", headers=auth_headers).json()["items"]]
    assert backup["name"] in names and any(name.startswith("pre-restore-") for name in names)

    # Hapus backup & validasi nama
    assert client.delete(f"/api/storage/backups/{backup['name']}", headers=auth_headers).status_code == 204
    assert client.delete(f"/api/storage/backups/{backup['name']}", headers=auth_headers).status_code == 404
    assert client.delete("/api/storage/backups/evil.txt", headers=auth_headers).status_code == 422


def test_restore_rejects_corrupt_archive_and_active_jobs(client, auth_headers):
    from app.core.config import get_settings

    settings = get_settings()
    settings.backups_path.mkdir(parents=True, exist_ok=True)
    corrupt = settings.backups_path / "aiclip-backup-20260101-000000.zip"
    corrupt.write_bytes(b"this is not a zip")
    response = client.post(f"/api/storage/backups/{corrupt.name}/restore", headers=auth_headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_BACKUP"

    # Zip tanpa aiclip.db â†’ ditolak
    empty_zip = settings.backups_path / "aiclip-backup-20260101-000001.zip"
    with zipfile.ZipFile(empty_zip, "w") as zf:
        zf.writestr("readme.txt", "kosong")
    missing_db = client.post(f"/api/storage/backups/{empty_zip.name}/restore", headers=auth_headers)
    assert missing_db.status_code == 422 and missing_db.json()["error"]["code"] == "INVALID_BACKUP"

    valid = client.post("/api/storage/backup", headers=auth_headers).json()
    jobs = client.app.state.jobs
    active = jobs.create("video_import", "uji aktif")
    blocked = client.post(f"/api/storage/backups/{valid['name']}/restore", headers=auth_headers)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "RESTORE_BLOCKED"
    jobs.cancel(active.id)
    ghost = settings.backups_path / "tidak-ada.zip"
    assert client.post(f"/api/storage/backups/{ghost.name}/restore", headers=auth_headers).status_code == 404


# ------------------------------------------------------------------ security & logs


def test_rotate_token_invalidates_old_token(client, auth_headers):
    from tests.conftest import TEST_TOKEN

    response = client.post("/api/security/rotate-token", headers=auth_headers)
    assert response.status_code == 200
    new_token = response.json()["token"]
    assert new_token != TEST_TOKEN and len(new_token) >= 48
    assert client.get("/api/status", headers={**auth_headers, "X-Engine-Token": TEST_TOKEN}).status_code == 403
    assert client.get("/api/status", headers={**auth_headers, "X-Engine-Token": new_token}).status_code == 200
    saved = json.loads(client.app.state.settings.token_file.read_text(encoding="utf-8"))
    assert saved["token"] == new_token
    assert client.app.state.engine_token == new_token


def test_logs_tail_redacts_secrets(client, auth_headers):
    from app.core.config import get_settings

    log_file = get_settings().logs_path / "engine.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as handle:
        handle.write("baris biasa\n")
        handle.write("GET /api/videos/abc/file?token=RAHASIA123&x=1\n")
        handle.write("api key sk-supersecret999 dipakai\n")
        handle.write("Authorization: Bearer tokenXYZ\n")
    for index in range(80):
        with log_file.open("a", encoding="utf-8") as handle:
            handle.write(f"baris tambahan {index}\n")
    response = client.get("/api/logs/tail?lines=9999", headers=auth_headers).json()
    joined = "\n".join(response["lines"])
    assert response["count"] <= 1000 and response["count"] >= 50
    assert "RAHASIA123" not in joined and "token=[REDACTED]" in joined
    assert "sk-supersecret999" not in joined and "tokenXYZ" not in joined
    assert "baris tambahan 79" in joined


def test_security_headers_present(client, auth_headers):
    response = client.get("/api/status", headers=auth_headers)
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


# ------------------------------------------------------------------ import reliability


def test_duplicate_video_requires_confirmation(client, auth_headers, sample_video):
    project = client.post("/api/projects", json={"name": "Duplikat"}, headers=auth_headers).json()
    first = _upload(client, auth_headers, project["id"], sample_video)
    assert first["job"]["status"] == "completed"

    duplicate = _upload(client, auth_headers, project["id"], sample_video)
    assert duplicate["job"]["status"] == "failed"
    assert duplicate["job"]["error"]["code"] == "DUPLICATE_VIDEO"
    assert "Duplikat" in duplicate["job"]["error"]["message"] and "Tetap impor" in duplicate["job"]["error"]["message"]
    assert len(client.get(f"/api/projects/{project['id']}/videos", headers=auth_headers).json()["items"]) == 1

    allowed = _upload(client, auth_headers, project["id"], sample_video, query="?allow_duplicate=true")
    assert allowed["job"]["status"] == "completed", allowed["job"]
    assert len(client.get(f"/api/projects/{project['id']}/videos", headers=auth_headers).json()["items"]) == 2


def test_import_busy_and_disk_guard(client, auth_headers, sample_video, monkeypatch):
    import app.core.disk as disk
    from app.core.config import get_settings

    settings = get_settings()
    limit = settings.max_concurrent_imports
    project = client.post("/api/projects", json={"name": "Busy"}, headers=auth_headers).json()
    blockers = [client.app.state.jobs.create("video_import", "uji") for _ in range(limit)]
    try:
        busy = client.post(f"/api/projects/{project['id']}/videos/from-url", json={"url": "https://example.com/v.mp4"}, headers=auth_headers)
        assert busy.status_code == 409 and busy.json()["error"]["code"] == "IMPORT_BUSY"
    finally:
        for job in blockers:
            client.app.state.jobs.cancel(job.id)

    monkeypatch.setattr(disk, "free_bytes", lambda path=None: 10 * 1024 * 1024)
    with sample_video.open("rb") as handle:
        response = client.post(f"/api/projects/{project['id']}/videos/upload", files={"file": ("x.mp4", handle, "video/mp4")}, headers=auth_headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "INSUFFICIENT_DISK_SPACE"


# ------------------------------------------------------------------ fill mode blur (API + FFmpeg nyata)


def test_fill_mode_blur_validation_and_real_render(client, auth_headers, sample_video):
    if not FFMPEG.exists() or not FFPROBE.exists():
        pytest.skip("FFmpeg project tidak tersedia")
    project = client.post("/api/projects", json={"name": "Blur Test"}, headers=auth_headers).json()
    uploaded = _upload(client, auth_headers, project["id"], sample_video)
    video_id = uploaded["payload"]["source_video_id"]
    clip = client.post("/api/clips", json={"source_video_id": video_id, "title": "Blur Clip", "start_time": 0, "end_time": 1.2}, headers=auth_headers).json()
    assert clip["fill_mode"] == "crop"

    invalid = client.patch(f"/api/clips/{clip['id']}", json={"fill_mode": "stretch"}, headers=auth_headers)
    assert invalid.status_code == 422
    blur = client.patch(f"/api/clips/{clip['id']}", json={"fill_mode": "blur"}, headers=auth_headers)
    assert blur.status_code == 200 and blur.json()["fill_mode"] == "blur"

    started = client.post(f"/api/clips/{clip['id']}/render", json={"filename": "Blur Hasil"}, headers=auth_headers)
    assert started.status_code == 200, started.text
    done = _wait(client, auth_headers, f"/api/render/jobs/{started.json()['id']}")
    assert done["status"] == "completed", done
    output_path = Path(done["output"]["file_path"])
    assert output_path.is_file() and output_path.name == "Blur Hasil.mp4"
    probe = subprocess.run([str(FFPROBE), "-v", "error", "-print_format", "json", "-show_streams", str(output_path)], capture_output=True, text=True, timeout=60, shell=False)
    streams = json.loads(probe.stdout)["streams"]
    video_stream = next(s for s in streams if s["codec_type"] == "video")
    assert (video_stream["width"], video_stream["height"]) == (1080, 1920)


def test_render_disk_guard(client, auth_headers, sample_video, monkeypatch):
    import app.core.disk as disk

    project = client.post("/api/projects", json={"name": "Render Disk"}, headers=auth_headers).json()
    uploaded = _upload(client, auth_headers, project["id"], sample_video)
    clip = client.post("/api/clips", json={"source_video_id": uploaded["payload"]["source_video_id"], "title": "Disk", "start_time": 0, "end_time": 1.2}, headers=auth_headers).json()
    monkeypatch.setattr(disk, "free_bytes", lambda path=None: 100 * 1024 * 1024)
    response = client.post(f"/api/clips/{clip['id']}/render", json={}, headers=auth_headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "INSUFFICIENT_DISK_SPACE"
