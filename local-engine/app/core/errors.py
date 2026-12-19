"""Error terstruktur untuk API local-engine."""
from __future__ import annotations


class AppError(Exception):
    """Error yang aman ditampilkan ke pengguna.

    code    : kode mesin, mis. `PROJECT_NOT_FOUND`
    message : pesan jelas berbahasa manusia
    status  : HTTP status code
    details : informasi tambahan opsional (tidak boleh berisi rahasia)
    """

    def __init__(self, code: str, message: str, status: int = 400, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}

    def to_dict(self) -> dict:
        payload: dict = {"code": self.code, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return {"error": payload}


class NotFoundError(AppError):
    def __init__(self, code: str, message: str):
        super().__init__(code, message, status=404)


class ConflictError(AppError):
    def __init__(self, code: str, message: str):
        super().__init__(code, message, status=409)


class ValidationAppError(AppError):
    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(code, message, status=422, details=details)


class ProviderUnavailableError(AppError):
    def __init__(self, message: str, details: dict | None = None):
        super().__init__("AI_PROVIDER_UNAVAILABLE", message, status=503, details=details)
