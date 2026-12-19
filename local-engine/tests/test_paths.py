from __future__ import annotations

import pytest

from app.core.errors import ValidationAppError
from app.core.paths import sanitize_filename, validate_extension, validate_managed_path


@pytest.fixture(autouse=True)
def _settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "output"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    (tmp_path / "data").mkdir()
    (tmp_path / "output").mkdir()
    yield
    get_settings.cache_clear()


def test_managed_path_accepts_data_dir(_settings, tmp_path):
    target = tmp_path / "data" / "uploads" / "video.mp4"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"x")
    assert validate_managed_path(target, must_exist=True) == target.resolve()


def test_managed_path_rejects_traversal(_settings, tmp_path):
    with pytest.raises(ValidationAppError) as exc:
        validate_managed_path(tmp_path / "data" / ".." / "outside.txt")
    assert exc.value.code == "PATH_NOT_ALLOWED"


def test_managed_path_requires_existing(_settings, tmp_path):
    with pytest.raises(ValidationAppError) as exc:
        validate_managed_path(tmp_path / "data" / "missing.mp4", must_exist=True)
    assert exc.value.code == "PATH_NOT_FOUND"


def test_sanitize_filename_strips_traversal():
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("..\\..\\windows\\system32\\evil.mp4") == "evil.mp4"
    assert sanitize_filename("clip: 01?.mp4") == "clip_ 01_.mp4"


def test_sanitize_filename_reserved_and_empty():
    assert sanitize_filename("CON") == "_CON"
    assert sanitize_filename("   ") == "file"
    assert len(sanitize_filename("a" * 300 + ".mp4")) <= 120


def test_validate_extension():
    assert validate_extension("video.MP4", {".mp4", ".mov"}) == ".mp4"
    with pytest.raises(ValidationAppError) as exc:
        validate_extension("script.exe", {".mp4"})
    assert exc.value.code == "UNSUPPORTED_FILE_TYPE"
