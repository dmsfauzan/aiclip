"""Disk space guards and safe directory summaries."""
from __future__ import annotations

import shutil
from pathlib import Path

from app.core.config import get_settings
from app.core.errors import ValidationAppError


def free_bytes(path: Path | None = None) -> int:
    target = path or get_settings().data_path
    return int(shutil.disk_usage(target).free)


def ensure_free_space(needed_bytes: int, *, path: Path | None = None, reserve_mb: int = 500) -> None:
    required = max(0, int(needed_bytes)) + max(0, int(reserve_mb)) * 1024 * 1024
    available = free_bytes(path)
    if available < required:
        raise ValidationAppError(
            "INSUFFICIENT_DISK_SPACE",
            f"Ruang disk tidak cukup. Dibutuhkan sekitar {required / 1024 / 1024:.0f} MB termasuk cadangan, tersedia {available / 1024 / 1024:.0f} MB.",
            {"required_bytes": required, "available_bytes": available},
        )


def directory_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def storage_summary() -> dict:
    settings = get_settings()
    folders = {
        "uploads": settings.data_path / "uploads",
        "work": settings.data_path / "work",
        "thumbnails": settings.data_path / "thumbnails",
        "models": settings.data_path / "models",
        "backups": settings.data_path / "backups",
        "output": settings.output_path,
        "logs": settings.logs_path,
    }
    sizes = {name: directory_size(path) for name, path in folders.items()}
    sizes["database"] = settings.db_path.stat().st_size if settings.db_path.exists() else 0
    usage = shutil.disk_usage(settings.data_path)
    return {
        "folders": {name: {"path": str(path), "bytes": size} for (name, path), size in zip(folders.items(), sizes.values())},
        "database": {"path": str(settings.db_path), "bytes": sizes["database"]},
        "disk": {"total_bytes": usage.total, "used_bytes": usage.used, "free_bytes": usage.free},
        "total_managed_bytes": sum(sizes.values()),
    }
