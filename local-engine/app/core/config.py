"""Konfigurasi aplikasi local-engine.

Semua nilai dapat dioverride lewat environment variable atau file `.env`
di root project / `local-engine/.env`. Tidak ada rahasia yang di-hardcode.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

APP_VERSION = "0.1.0-phase1"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "local-engine/.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AI Video Clipper Local Engine"
    app_env: str = "development"
    log_level: str = "INFO"

    # ---- Local Engine -----------------------------------------------------
    engine_host: str = "127.0.0.1"
    engine_port: int = 8787
    allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:3100,http://127.0.0.1:3100"
    # Token statis opsional. Jika kosong, token acak dibuat di data/engine-token.json.
    engine_token: str = ""

    # ---- Lokasi folder ----------------------------------------------------
    data_dir: str = ""
    output_dir: str = ""
    logs_dir: str = ""

    # ---- Binary eksternal -------------------------------------------------
    ffmpeg_binary: str = ""
    ffprobe_binary: str = ""

    # ---- AI default (bisa diubah dari UI, disimpan di SQLite) -------------
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_default_model: str = "qwen2.5:7b"
    nine_router_base_url: str = "http://127.0.0.1:20128/v1"
    nine_router_api_key: str = ""
    nine_router_default_model: str = ""
    # Dipakai untuk request generasi LLM (analisis transkrip bisa lama di CPU)
    ai_request_timeout_seconds: float = 180.0

    # ---- Keamanan ---------------------------------------------------------
    # Jika kosong, kunci Fernet dibuat otomatis di data/secrets/fernet.key
    ai_settings_encryption_key: str = ""

    # ---- Import video (PHASE 2) -------------------------------------------
    max_video_size_mb: int = 4096
    max_video_duration_seconds: int = 7200
    max_download_seconds: int = 3600
    max_redirects: int = 5
    allow_http_imports: bool = False
    enable_ytdlp_import: bool = True
    ytdlp_max_height: int = 1080
    max_concurrent_imports: int = 2
    disk_reserve_mb: int = 500

    # ---- Transkripsi (PHASE 3) --------------------------------------------
    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_models_dir: str = ""
    whisper_beam_size: int = 5
    whisper_vad_filter: bool = True

    # ---- AI Clip Detection (PHASE 4) ---------------------------------------
    clip_window_seconds: float = 90.0
    clip_window_overlap: float = 0.25
    clip_max_candidates: int = 8
    clip_duration_tolerance: float = 0.2
    clip_max_candidates_per_window: int = 3
    ai_detection_concurrency: int = 2

    # ---- Clip Editor & Smart Crop (PHASE 5) --------------------------------
    crop_max_frames: int = 120
    clip_min_duration_seconds: float = 1.0
    caption_max_words: int = 8
    caption_max_chars: int = 48
    caption_max_items: int = 500

    # ---- Rendering (PHASE 6) ----------------------------------------------
    render_crf: int = 20
    render_x264_preset: str = "veryfast"
    render_audio_bitrate: str = "192k"
    render_timeout_seconds: int = 3600
    render_max_batch: int = 20

    # ---- Polish & Reliability (PHASE 7) -------------------------------------
    face_score_threshold: float = 0.6
    rotate_token_on_start: bool = False
    backup_keep: int = 10

    # ---- Pro Editor & Smart Captions (PHASE 8) -----------------------------
    ai_fallback_enabled: bool = False
    ai_fallback_provider: str = "ollama"
    render_preview_seconds: int = 5
    render_preview_ttl_hours: int = 24
    timeline_frames_max: int = 16
    waveform_peaks: int = 400

    @property
    def project_root(self) -> Path:
        return Path(__file__).resolve().parents[3]

    @property
    def origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def data_path(self) -> Path:
        return Path(self.data_dir) if self.data_dir else self.project_root / "data"

    @property
    def output_path(self) -> Path:
        return Path(self.output_dir) if self.output_dir else self.project_root / "output"

    @property
    def logs_path(self) -> Path:
        return Path(self.logs_dir) if self.logs_dir else self.project_root / "logs"

    @property
    def tools_path(self) -> Path:
        return self.project_root / ".tools"

    @property
    def db_path(self) -> Path:
        return self.data_path / "aiclip.db"

    @property
    def whisper_models_path(self) -> Path:
        return Path(self.whisper_models_dir) if self.whisper_models_dir else self.data_path / "models"

    @property
    def face_model_file(self) -> Path:
        """Model YuNet opsional; jika tidak ada, analyzer memakai Haar cascade."""
        return self.whisper_models_path / "face_detection_yunet.onnx"

    @property
    def token_file(self) -> Path:
        return self.data_path / "engine-token.json"

    @property
    def fernet_key_file(self) -> Path:
        return self.data_path / "secrets" / "fernet.key"

    @property
    def backups_path(self) -> Path:
        return self.data_path / "backups"

    def resolve_ffmpeg(self, which: str = "ffmpeg") -> str | None:
        """Cari binary ffmpeg/ffprobe: config -> .tools -> PATH."""
        configured = self.ffmpeg_binary if which == "ffmpeg" else self.ffprobe_binary
        exe = f"{which}.exe" if not which.lower().endswith(".exe") else which
        candidates: list[Path] = []
        if configured:
            candidates.append(Path(configured))
        candidates.append(self.tools_path / "ffmpeg" / "bin" / exe)
        for c in candidates:
            if c.is_file():
                return str(c)
        import shutil

        return shutil.which(which)


@lru_cache
def get_settings() -> Settings:
    return Settings()
