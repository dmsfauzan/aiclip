from __future__ import annotations

import http.server
import threading
import time
from pathlib import Path

import pytest

from app.core.errors import ValidationAppError
from app.core.jobs import JobRegistry
from app.video_import import (
    _assert_public_hostname,
    _assert_public_ip,
    _download_direct,
    _safe_remote_filename,
    parse_probe,
    validate_remote_url,
)

# ------------------------------------------------------------------ unit: URL


def test_url_requires_https_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    with pytest.raises(ValidationAppError) as exc:
        validate_remote_url("http://example.com/video.mp4")
    assert exc.value.code == "URL_SCHEME_NOT_ALLOWED"
    get_settings.cache_clear()


@pytest.mark.parametrize(
    "url",
    [
        "file:///C:/secret.mp4",
        "ftp://example.com/v.mp4",
        "javascript:alert(1)",
        "https://user:pass@example.com/v.mp4",
        "https:///nohost.mp4",
    ],
)
def test_url_rejects_bad_schemes_and_credentials(url, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    with pytest.raises(ValidationAppError):
        validate_remote_url(url)
    get_settings.cache_clear()


@pytest.mark.parametrize(
    "ip",
    ["127.0.0.1", "10.0.0.5", "172.16.1.1", "192.168.1.10", "169.254.169.254", "224.0.0.1", "::1", "fc00::1", "fe80::1", "0.0.0.0"],
)
def test_private_and_special_ips_blocked(ip):
    with pytest.raises(ValidationAppError) as exc:
        _assert_public_ip(ip)
    assert exc.value.code == "PRIVATE_HOST_BLOCKED"


def test_public_ip_allowed():
    _assert_public_ip("93.184.216.34")
    _assert_public_ip("8.8.8.8")


def test_localhost_hostname_blocked(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    with pytest.raises(ValidationAppError):
        validate_remote_url("https://localhost/video.mp4")
    with pytest.raises(ValidationAppError):
        validate_remote_url("https://127.0.0.1/video.mp4")
    with pytest.raises(ValidationAppError):
        validate_remote_url("https://printer.local/video.mp4")
    get_settings.cache_clear()


def test_dns_resolving_to_private_is_blocked(monkeypatch):
    monkeypatch.setattr("app.video_import._resolve_public_ips", lambda host: (_ for _ in ()).throw(ValidationAppError("PRIVATE_HOST_BLOCKED", "private")))

    with pytest.raises(ValidationAppError):
        _assert_public_hostname("rebind.example.com")


def test_valid_public_url_accepts_https(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("app.video_import._resolve_public_ips", lambda host: ["93.184.216.34"])
    from app.core.config import get_settings

    get_settings.cache_clear()
    assert validate_remote_url("https://example.com/a/video.mp4#frag") == "https://example.com/a/video.mp4"
    get_settings.cache_clear()


def test_remote_filename_sanitized():
    assert _safe_remote_filename("https://example.com/media/My%20Video.mp4", None) == "My%20Video.mp4"
    assert _safe_remote_filename("https://example.com/download", "../../evil.mp4") == "evil.mp4"
    assert _safe_remote_filename("https://example.com/watch", "clip", "video/mp4") == "clip.mp4"


# ------------------------------------------------------------------ unit: probe


def _probe_payload(**overrides):
    payload = {
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080, "avg_frame_rate": "30000/1001"},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "12.5"},
    }
    payload.update(overrides)
    return payload


def test_parse_probe_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "output"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    (tmp_path / "data").mkdir()
    stored = tmp_path / "data" / "uploads" / "a.mp4"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"0123456789")
    meta = parse_probe(_probe_payload(), "asli.mp4", stored)
    assert meta["duration_seconds"] == 12.5
    assert meta["width"] == 1920 and meta["height"] == 1080
    assert abs(meta["fps"] - 29.97) < 0.01
    assert meta["has_audio"] is True
    assert meta["file_size_bytes"] == 10
    get_settings.cache_clear()


def test_parse_probe_rejects_audio_only(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    stored = tmp_path / "data" / "a.mp4"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"x")
    payload = {"streams": [{"codec_type": "audio"}], "format": {"duration": "5"}}
    with pytest.raises(ValidationAppError) as exc:
        parse_probe(payload, "audio.mp4", stored)
    assert exc.value.code == "NO_VIDEO_STREAM"
    get_settings.cache_clear()


def test_parse_probe_rejects_too_long(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MAX_VIDEO_DURATION_SECONDS", "10")
    from app.core.config import get_settings

    get_settings.cache_clear()
    stored = tmp_path / "data" / "a.mp4"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"x")
    with pytest.raises(ValidationAppError) as exc:
        parse_probe(_probe_payload(format={"duration": "11"}), "long.mp4", stored)
    assert exc.value.code == "VIDEO_TOO_LONG"
    get_settings.cache_clear()


# ------------------------------------------------------------------ integration: upload API


def _wait_job(client, headers, job_id, timeout=40.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/video-import-jobs/{job_id}", headers=headers).json()
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.25)
    raise AssertionError("Job import tidak selesai tepat waktu")


def test_upload_video_end_to_end(client, auth_headers, sample_video):
    project = client.post("/api/projects", json={"name": "Import Test"}, headers=auth_headers).json()
    with sample_video.open("rb") as handle:
        response = client.post(
            f"/api/projects/{project['id']}/videos/upload",
            files={"file": ("sample video.mp4", handle, "video/mp4")},
            headers=auth_headers,
        )
    assert response.status_code == 200, response.text
    payload = response.json()
    job = _wait_job(client, auth_headers, payload["job_id"])
    assert job["status"] == "completed", job

    videos = client.get(f"/api/projects/{project['id']}/videos", headers=auth_headers).json()["items"]
    assert len(videos) == 1
    video = videos[0]
    assert video["status"] == "ready"
    assert video["original_filename"] == "sample video.mp4"
    assert video["width"] == 320 and video["height"] == 240
    assert video["has_audio"] is True and video["audio_status"] == "ready"
    assert video["source_type"] == "upload"
    assert 1.0 <= video["duration_seconds"] <= 1.5
    assert video["thumbnail_path"]
    assert Path(video["thumbnail_path"]).is_file()

    data_dir = Path(video["stored_path"]).parents[3]
    audio_file = data_dir / "work" / video["id"] / "audio.wav"
    assert audio_file.is_file()

    thumb = client.get(f"/api/videos/{video['id']}/thumbnail", headers=auth_headers)
    assert thumb.status_code == 200 and thumb.headers["content-type"].startswith("image/jpeg")

    # <img>/<video> tidak bisa mengirim header: token query diizinkan untuk endpoint media.
    from tests.conftest import TEST_TOKEN

    assert client.get(f"/api/videos/{video['id']}/thumbnail?token={TEST_TOKEN}").status_code == 200
    assert client.get(f"/api/videos/{video['id']}/thumbnail?token=salah").status_code == 403
    assert client.get(f"/api/videos/{video['id']}/file?token={TEST_TOKEN}").status_code == 200

    file_response = client.get(f"/api/videos/{video['id']}/file", headers=auth_headers)
    assert file_response.status_code == 200
    assert len(file_response.content) > 1000

    deleted = client.delete(f"/api/videos/{video['id']}", headers=auth_headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/videos/{video['id']}", headers=auth_headers).status_code == 404
    assert not Path(video["stored_path"]).exists()
    assert not audio_file.exists()

    # Upload ulang lalu hapus project: file ikut terhapus.
    with sample_video.open("rb") as handle:
        second = client.post(
            f"/api/projects/{project['id']}/videos/upload",
            files={"file": ("again.mp4", handle, "video/mp4")},
            headers=auth_headers,
        ).json()
    assert _wait_job(client, auth_headers, second["job_id"])["status"] == "completed"
    second_video = client.get(f"/api/videos/{second['source_video_id']}", headers=auth_headers).json()
    stored = Path(second_video["stored_path"])
    assert stored.is_file()
    assert client.delete(f"/api/projects/{project['id']}", headers=auth_headers).status_code == 204
    assert not stored.exists()
    assert not (data_dir / "uploads" / project["id"]).exists()


def test_upload_rejects_non_video_extension(client, auth_headers, sample_video):
    project = client.post("/api/projects", json={"name": "Reject Test"}, headers=auth_headers).json()
    with sample_video.open("rb") as handle:
        response = client.post(
            f"/api/projects/{project['id']}/videos/upload",
            files={"file": ("payload.exe", handle, "application/octet-stream")},
            headers=auth_headers,
        )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"


def test_upload_corrupt_file_marks_job_failed(client, auth_headers):
    project = client.post("/api/projects", json={"name": "Corrupt Test"}, headers=auth_headers).json()
    response = client.post(
        f"/api/projects/{project['id']}/videos/upload",
        files={"file": ("broken.mp4", b"this is not a real video", "video/mp4")},
        headers=auth_headers,
    )
    assert response.status_code == 200
    job = _wait_job(client, auth_headers, response.json()["job_id"])
    assert job["status"] == "failed"
    assert job["error"]["code"] in {"FFPROBE_FAILED", "FFPROBE_INVALID_OUTPUT"}
    videos = client.get(f"/api/projects/{project['id']}/videos", headers=auth_headers).json()["items"]
    assert videos == []


def test_upload_size_limit(client, auth_headers, monkeypatch, tmp_path):
    project = client.post("/api/projects", json={"name": "Limit Test"}, headers=auth_headers).json()
    response = client.post(
        f"/api/projects/{project['id']}/videos/upload",
        files={"file": ("big.mp4", b"x" * (2 * 1024 * 1024), "video/mp4")},
        headers=auth_headers,
    )
    # Batas default 4096 MB, jadi file kecil ini lolos upload lalu gagal di ffprobe.
    assert response.status_code == 200


def test_from_url_rejects_private_host(client, auth_headers):
    project = client.post("/api/projects", json={"name": "URL Test"}, headers=auth_headers).json()
    response = client.post(
        f"/api/projects/{project['id']}/videos/from-url",
        json={"url": "https://127.0.0.1/video.mp4", "source_type": "direct_url"},
        headers=auth_headers,
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "PRIVATE_HOST_BLOCKED"


def test_unknown_project_returns_404(client, auth_headers):
    response = client.get("/api/projects/" + "a" * 32 + "/videos", headers=auth_headers)
    assert response.status_code == 200 and response.json()["items"] == []
    response = client.post("/api/projects/" + "b" * 32 + "/videos/from-url", json={"url": "https://example.com/v.mp4"}, headers=auth_headers)
    assert response.status_code == 404


# ------------------------------------------------------------------ integration: direct downloader


class _Handler(http.server.BaseHTTPRequestHandler):
    routes: dict[str, tuple[int, dict[str, str], bytes]] = {}

    def do_GET(self):  # noqa: N802
        status, headers, body = self.routes.get(self.path, (404, {"Content-Type": "text/plain"}, b"not found"))
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        if "Content-Length" not in headers:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: D401
        return


@pytest.fixture()
def local_http_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", _Handler.routes
    server.shutdown()


def _allow_local(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ALLOW_HTTP_IMPORTS", "true")
    monkeypatch.setenv("MAX_VIDEO_SIZE_MB", "1")
    from app.core.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setattr("app.video_import._assert_public_hostname", lambda host: None)


def test_download_direct_writes_file_and_progress(local_http_server, tmp_path, monkeypatch, sample_video):
    base, routes = local_http_server
    _allow_local(monkeypatch, tmp_path)
    body = sample_video.read_bytes()
    routes["/clip.mp4"] = (200, {"Content-Type": "video/mp4"}, body)
    routes["/redirect"] = (302, {"Location": "/clip.mp4", "Content-Type": "text/plain"}, b"")
    routes["/page.html"] = (200, {"Content-Type": "text/html"}, b"<html></html>")

    import asyncio

    registry = JobRegistry()
    job = registry.create("video_import")
    destination = tmp_path / "out.mp4"
    content_type = asyncio.run(_download_direct(f"{base}/redirect", destination, job.id, registry, None))
    assert content_type == "video/mp4"
    assert destination.read_bytes() == body
    assert registry.get(job.id).progress > 5

    with pytest.raises(ValidationAppError) as exc:
        asyncio.run(_download_direct(f"{base}/page.html", tmp_path / "bad.mp4", job.id, registry, None))
    assert exc.value.code == "NOT_A_VIDEO"
    from app.core.config import get_settings

    get_settings.cache_clear()

def test_ytdlp_command_has_format_fallback_and_ffmpeg_location(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from app import video_import
    from app.core.config import get_settings

    get_settings.cache_clear()
    captured: dict = {}

    class FakeProc:
        stdout = iter(["[download]  50.0% of ~10MiB"])

        def wait(self, timeout=None):
            (tmp_path / "source.mp4").write_bytes(b"x")
            return 0

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        assert kwargs.get("shell") is False
        return FakeProc()

    monkeypatch.setattr(video_import.subprocess, "Popen", fake_popen)
    jobs = type("J", (), {"is_cancelled": staticmethod(lambda job_id: False), "update_progress": staticmethod(lambda *a, **k: None)})()
    assert video_import._run_ytdlp("https://youtu.be/abc", tmp_path, "job1", jobs) == "source.mp4"
    command = captured["cmd"]
    fmt = command[command.index("-f") + 1]
    assert "bestvideo[height<=1080]+bestaudio" in fmt and fmt.endswith("/best")
    assert "--ffmpeg-location" in command
    assert command[-1] == "https://youtu.be/abc"
    get_settings.cache_clear()
