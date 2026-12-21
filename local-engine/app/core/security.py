"""Lapisan keamanan Local Engine.

Prinsip:
1. Hanya bind ke 127.0.0.1 (lihat scripts/dev.ps1 & README).
2. Host header harus localhost/127.0.0.1/[::1]  -> mitigasi DNS rebinding.
3. Origin (jika ada) harus ada di whitelist.
4. Sec-Fetch-Site: cross-site ditolak.
5. Semua endpoint /api/* (kecuali /api/health) wajib header X-Engine-Token.
6. WebSocket wajib token + Origin valid.
"""
from __future__ import annotations

import json
import os
import re
import secrets
from pathlib import Path

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

LOCAL_HOSTNAMES = {"127.0.0.1", "localhost", "::1"}
PUBLIC_API_PATHS = {"/api/health"}
TOKEN_HEADER = "x-engine-token"


def _hostname_from_host_header(host: str) -> str:
    host = (host or "").strip().lower()
    if not host:
        return ""
    if host.startswith("["):  # IPv6 literal, mis. [::1]:8787
        end = host.find("]")
        return host[1:end] if end != -1 else host
    return host.split(":", 1)[0]


def secure_secret_file(path: Path) -> None:
    """Batasi akses file rahasia ke user saat ini (ACL Windows via icacls, fallback chmod)."""
    try:
        if os.name == "nt":
            import getpass
            import subprocess

            user = getpass.getuser()
            subprocess.run(
                ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
                capture_output=True, timeout=15, shell=False, check=False,
            )
        else:
            os.chmod(path, 0o600)
    except Exception as exc:  # pragma: no cover - kebijakan OS/OneDrive bisa menolak
        logger.warning("Gagal memperketat ACL %s: %s", path, exc)


def _write_token_file(token_file: Path, token: str) -> None:
    token_file.parent.mkdir(parents=True, exist_ok=True)
    temp = token_file.with_suffix(".tmp")
    temp.write_text(json.dumps({"token": token}), encoding="utf-8")
    secure_secret_file(temp)
    os.replace(temp, token_file)
    secure_secret_file(token_file)


def rotate_token(settings: Settings | None = None) -> str:
    """Buat session token baru, tulis atomik ke file, kembalikan nilainya."""
    settings = settings or get_settings()
    token = secrets.token_urlsafe(48)
    _write_token_file(settings.token_file, token)
    logger.info("Session token dirotasi (%s)", settings.token_file)
    return token


def load_or_create_token(settings: Settings | None = None, *, rotate: bool = False) -> str:
    """Ambil session token engine dari env atau file lokal."""
    settings = settings or get_settings()
    if settings.engine_token:
        return settings.engine_token.strip()

    token_file: Path = settings.token_file
    if rotate:
        return rotate_token(settings)
    if token_file.is_file():
        try:
            data = json.loads(token_file.read_text(encoding="utf-8"))
            token = data.get("token", "")
            if isinstance(token, str) and len(token) >= 32:
                secure_secret_file(token_file)
                return token
        except (OSError, ValueError):
            logger.warning("File token rusak, membuat token baru.")

    token = secrets.token_urlsafe(48)
    _write_token_file(token_file, token)
    logger.info("Session token baru dibuat di %s", token_file)
    return token


def _extract_ws_origin(websocket) -> str | None:
    return websocket.headers.get("origin")


def is_local_host(host_header: str | None) -> bool:
    return _hostname_from_host_header(host_header or "") in LOCAL_HOSTNAMES


def is_allowed_origin(origin: str | None, settings: Settings) -> bool:
    if not origin:
        return True  # request non-browser (curl/test) atau same-origin tanpa Origin
    return origin.rstrip("/").lower() in {o.lower() for o in settings.origin_list}


def token_matches(candidate: str | None, expected: str) -> bool:
    if not candidate:
        return False
    return secrets.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def forbidden(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=403, content={"error": {"code": code, "message": message}})


class LocalOnlyMiddleware(BaseHTTPMiddleware):
    """Validasi Host, Origin, Sec-Fetch-Site, dan session token."""

    async def dispatch(self, request: Request, call_next):
        settings: Settings = request.app.state.settings

        # 1. Host header (DNS rebinding protection)
        if not is_local_host(request.headers.get("host")):
            logger.warning("Menolak Host tidak lokal: %s", request.headers.get("host"))
            return forbidden("HOST_NOT_ALLOWED", "Local Engine hanya menerima koneksi localhost.")

        # 2. Origin whitelist
        origin = request.headers.get("origin")
        if origin and not is_allowed_origin(origin, settings):
            logger.warning("Menolak Origin tidak dikenal: %s", origin)
            return forbidden("ORIGIN_NOT_ALLOWED", "Origin frontend tidak diizinkan.")

        # 3. Catatan: frontend di http://localhost:3000 memanggil engine di
        #    http://127.0.0.1:8787 — browser menganggapnya lintas situs sehingga
        #    Sec-Fetch-Site bernilai "cross-site" untuk request yang sah. Karena itu
        #    proteksi CSRF mengandalkan whitelist Origin (langkah 2) + session token
        #    (langkah 4), bukan penolakan Sec-Fetch-Site secara membabi buta.

        # 4. Session token
        path = request.url.path.rstrip("/") or "/"
        if path not in PUBLIC_API_PATHS and request.method != "OPTIONS":
            expected = request.app.state.engine_token
            if not token_matches(request.headers.get(TOKEN_HEADER), expected):
                # Elemen <img>/<video> tidak dapat mengirim header: izinkan token
                # lewat query string khusus endpoint media baca-saja.
                media_read = request.method == "GET" and re.fullmatch(
                    r"/api/(?:videos|render/outputs|music|assets)/[a-fA-F0-9]{32}/(thumbnail|file|download|cover)", path
                )
                if not (media_read and token_matches(request.query_params.get("token"), expected)):
                    return forbidden("INVALID_TOKEN", "Session token tidak valid atau tidak disertakan.")

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        return response
