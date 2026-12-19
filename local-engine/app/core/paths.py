"""Validasi path dan nama file.

Semua path yang berasal dari input pengguna / frontend wajib melewati modul ini
agar tidak bisa keluar dari folder yang diizinkan (path traversal, symlink, dll).
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from app.core.config import get_settings
from app.core.errors import ValidationAppError

_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def allowed_roots() -> list[Path]:
    settings = get_settings()
    return [settings.data_path.resolve(), settings.output_path.resolve()]


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def validate_managed_path(raw: str | Path, *, must_exist: bool = False) -> Path:
    """Pastikan path berada di dalam data/ atau output/.

    - Path relatif dianggap relatif terhadap project root.
    - Symlink / `..` di-resolve lebih dulu sebelum pengecekan.
    """
    settings = get_settings()
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = settings.project_root / candidate
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:  # pragma: no cover - path tidak valid di OS
        raise ValidationAppError("INVALID_PATH", f"Path tidak valid: {raw}") from exc

    if not any(_is_inside(resolved, root) for root in allowed_roots()):
        raise ValidationAppError(
            "PATH_NOT_ALLOWED",
            "Path berada di luar folder data/ atau output/ yang diizinkan.",
        )
    if must_exist and not resolved.exists():
        raise ValidationAppError("PATH_NOT_FOUND", "File atau folder tidak ditemukan.")
    return resolved


def sanitize_filename(name: str, *, default: str = "file", max_length: int = 120) -> str:
    """Ubah nama file menjadi nama aman untuk Windows.

    - Buang ekstensi ganda / komponen folder
    - Buang karakter terlarang dan karakter kontrol
    - Tolak nama perangkat Windows (CON, NUL, ...)
    """
    if not isinstance(name, str):
        raise ValidationAppError("INVALID_FILENAME", "Nama file tidak valid.")
    normalized = unicodedata.normalize("NFKC", name).strip()
    # Ambil komponen terakhir saja untuk membuang upaya `../`
    normalized = normalized.replace("\\", "/").split("/")[-1]
    normalized = _INVALID_FILENAME_CHARS.sub("_", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip(" .")
    if not normalized:
        normalized = default

    stem = Path(normalized).stem
    if stem.upper() in _WINDOWS_RESERVED:
        normalized = f"_{normalized}"
    if len(normalized) > max_length:
        suffix = Path(normalized).suffix[:16]
        normalized = normalized[: max_length - len(suffix)] + suffix
    return normalized


def validate_extension(filename: str, allowed: set[str]) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in allowed:
        raise ValidationAppError(
            "UNSUPPORTED_FILE_TYPE",
            f"Tipe file '{ext or '(tanpa ekstensi)'}' tidak didukung. Diizinkan: {', '.join(sorted(allowed))}",
        )
    return ext
