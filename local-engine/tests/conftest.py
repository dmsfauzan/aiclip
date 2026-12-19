"""Fixture bersama untuk test local-engine."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ENGINE_DIR = Path(__file__).resolve().parents[1]
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

TEST_TOKEN = "test-session-token-0123456789abcdef0123456789abcdef"
BASE_URL = "http://127.0.0.1:8787"
ALLOWED_ORIGIN = "http://localhost:3000"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setenv("LOGS_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("ENGINE_TOKEN", TEST_TOKEN)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("NINE_ROUTER_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("AI_REQUEST_TIMEOUT_SECONDS", "1")

    from app.core.config import get_settings
    from app.storage.db import dispose_db

    get_settings.cache_clear()
    dispose_db()

    from app.main import create_app

    app = create_app()
    with TestClient(app, base_url=BASE_URL) as test_client:
        yield test_client

    dispose_db()
    get_settings.cache_clear()


@pytest.fixture()
def auth_headers():
    return {"X-Engine-Token": TEST_TOKEN, "Origin": ALLOWED_ORIGIN}


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    """Cegah test tidak sengaja memanggil Ollama/9Router sungguhan."""
    os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory):
    """Video uji kecil (320x240, 25 fps, 1.2 dtk, ada audio) dibuat dengan FFmpeg project."""
    import subprocess

    root = Path(__file__).resolve().parents[2]
    ffmpeg = root / ".tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
    if not ffmpeg.exists():
        pytest.skip("FFmpeg project tidak tersedia")
    output = tmp_path_factory.mktemp("media") / "sample.mp4"
    result = subprocess.run(
        [
            str(ffmpeg), "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=1.2",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(output),
        ],
        capture_output=True, text=True, timeout=120, shell=False,
    )
    if result.returncode != 0:
        pytest.skip(f"Gagal membuat video uji: {result.stderr[-300:]}")
    return output
