"""Enkripsi API key lokal dengan Fernet.

Kunci dibuat per-install di data/secrets/fernet.key. File tersebut hanya berada
lokal; di Windows ACL user adalah proteksi utama. API tidak pernah mengembalikan
plaintext key.
"""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


def _fernet() -> Fernet:
    settings = get_settings()
    key = settings.ai_settings_encryption_key.strip()
    if key:
        return Fernet(key.encode())
    path = settings.fernet_key_file
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        key_bytes = path.read_bytes().strip()
    else:
        key_bytes = Fernet.generate_key()
        path.write_bytes(key_bytes)
    try:
        from app.core.security import secure_secret_file

        secure_secret_file(path)
    except Exception:  # pragma: no cover
        pass
    return Fernet(key_bytes)


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        logger.warning("API key terenkripsi tidak dapat dibaca")
        return None


def redact_secret(value: str | None) -> tuple[bool, str | None]:
    if not value:
        return False, None
    return True, f"••••••••{value[-4:]}" if len(value) >= 4 else "••••"
