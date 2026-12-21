"""PHASE 9: AI Copywriting (judul, hook, deskripsi, hashtag, CTA) memakai provider AI yang sama."""
from __future__ import annotations

import json
import re

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.ai.manager import AIProviderManager
from app.clips.repo import get_clip_or_404
from app.core.config import get_settings
from app.core.errors import AppError, ProviderUnavailableError, ValidationAppError
from app.core.logging import get_logger
from app.storage.models import Clip, Transcript, iso_utc, utcnow
from app.storage.repo import resolve_ai_config

logger = get_logger(__name__)

SYSTEM_PROMPT = (
    "Kamu adalah copywriter media sosial untuk video pendek vertikal. "
    "Balas HANYA dengan JSON valid tanpa teks lain atau markdown."
)

PLATFORM_HINTS = {
    "tiktok": "TikTok (gaya santai, hook cepat, hashtag FYP/trending)",
    "reels": "Instagram Reels (gaya rapi, emosional, hashtag relevan)",
    "shorts": "YouTube Shorts (judul jelas, keyword kuat)",
    "general": "platform video pendek umum",
}

MAX_TITLES = 5
MAX_HOOKS = 3
MAX_HASHTAGS = 10


def _extract_json(text: str) -> dict:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("JSON tidak ditemukan")
        try:
            data = json.loads(raw[start:end + 1])
        except ValueError as exc:
            raise ValueError("JSON tidak valid") from exc
    if not isinstance(data, dict):
        raise ValueError("Root JSON harus objek")
    return data


def clean_copy(data: dict) -> dict:
    """Validasi & rapikan hasil AI Copy; minimal satu judul wajib ada."""
    def _strings(key: str, limit: int, max_len: int) -> list[str]:
        items = data.get(key) or []
        if isinstance(items, str):
            items = [items]
        if not isinstance(items, list):
            return []
        result: list[str] = []
        for item in items:
            value = " ".join(str(item or "").split())[:max_len].strip()
            if value and value not in result:
                result.append(value)
            if len(result) >= limit:
                break
        return result

    titles = _strings("titles", MAX_TITLES, 80)
    if not titles:
        raise ValueError("Minimal satu judul diperlukan")
    hooks = _strings("hooks", MAX_HOOKS, 140)
    description = " ".join(str(data.get("description") or "").split())[:500]
    cta = " ".join(str(data.get("cta") or "").split())[:160]
    hashtags: list[str] = []
    raw_tags = data.get("hashtags") or []
    if isinstance(raw_tags, str):
        raw_tags = re.split(r"[\s,]+", raw_tags)
    if isinstance(raw_tags, list):
        for tag in raw_tags:
            value = re.sub(r"\s+", "", str(tag or "")).lstrip("#")[:30]
            if value and value.lower() not in {t.lower() for t in hashtags}:
                hashtags.append(value)
            if len(hashtags) >= MAX_HASHTAGS:
                break
    return {"titles": titles, "hooks": hooks, "description": description, "hashtags": hashtags, "cta": cta}


def _build_prompt(clip: Clip, context_text: str, platform: str, language_label: str) -> str:
    return (
        f"Buat paket copywriting {PLATFORM_HINTS.get(platform, PLATFORM_HINTS['general'])} untuk klip video berikut.\n"
        f"Bahasa output: {language_label}.\n"
        f"Judul klip saat ini: {clip.title}\n"
        f"Durasi klip: {float(clip.duration or (clip.end_time - clip.start_time)):.1f} detik\n"
        f"Transkrip / isi klip:\n{context_text[:4000] or '(tidak ada transkrip)'}\n\n"
        "Kembalikan JSON dengan bentuk persis:\n"
        '{"titles": ["3 variasi judul pendek maks 80 karakter"], '
        '"hooks": ["2 kalimat pembuka maks 140 karakter"], '
        '"description": "1-2 kalimat deskripsi", '
        '"hashtags": ["8 tag tanpa tanda #"], '
        '"cta": "1 kalimat ajakan opsional"}'
    )


def _load_context(session: Session, clip_id: str) -> tuple[Clip, str, str | None]:
    clip = get_clip_or_404(session, clip_id)
    transcript = session.scalars(
        select(Transcript)
        .options(selectinload(Transcript.segments))
        .where(Transcript.source_video_id == clip.source_video_id, Transcript.status == "completed")
        .order_by(Transcript.created_at.desc())
        .limit(1)
    ).first()
    language = transcript.language if transcript is not None else None
    parts: list[str] = []
    if transcript is not None:
        for segment in transcript.segments:
            if segment.end_time >= clip.start_time and segment.start_time <= clip.end_time:
                parts.append(segment.text.strip())
    text = " ".join(p for p in parts if p).strip()
    if not text:
        text = " ".join(c.text.strip() for c in sorted(clip.captions, key=lambda c: c.sort_order) if (c.text or "").strip())
    return clip, text, language


async def _resolve_provider_config(manager: AIProviderManager, ai_config: dict, settings) -> dict:
    health = await manager.health(**ai_config)
    if not health.available and settings.ai_fallback_enabled:
        fallback_provider = (settings.ai_fallback_provider or "ollama").strip().lower()
        try:
            fb_config = manager.config_from_values(
                provider=fallback_provider,
                temperature=float(ai_config.get("temperature") or 0.7),
                max_tokens=ai_config.get("max_tokens"),
            )
        except ValueError:
            fb_config = None
        if fb_config is not None:
            fb_dict = {
                "provider": fb_config.provider, "model": fb_config.model, "base_url": fb_config.base_url,
                "api_key": fb_config.api_key, "temperature": fb_config.temperature, "max_tokens": fb_config.max_tokens,
            }
            same = all(fb_dict.get(k) == ai_config.get(k) for k in ("provider", "model", "base_url", "api_key"))
            if not same:
                fb_health = await manager.health(**fb_dict)
                if fb_health.available:
                    logger.info("AI Copy: provider utama gagal (%s), memakai fallback %s/%s", health.message, fb_dict["provider"], fb_dict["model"])
                    return fb_dict
    if not health.available:
        raise AppError("AI_COPY_UNAVAILABLE", f"Provider AI tidak tersedia: {health.message}", 503)
    return ai_config


async def generate_ai_copy(
    session: Session, clip_id: str, platform: str = "general", language: str = "auto",
    manager: AIProviderManager | None = None,
) -> dict:
    settings = get_settings()
    clip, context_text, transcript_language = _load_context(session, clip_id)
    if language == "auto":
        code = (transcript_language or "id").strip().lower()[:2] or "id"
        language_label = "Bahasa Indonesia" if code == "id" else ("English" if code == "en" else f"bahasa kode '{code}'")
    elif language == "id":
        code, language_label = "id", "Bahasa Indonesia"
    else:
        code, language_label = "en", "English"

    ai_config = resolve_ai_config(session)
    if not (ai_config.get("model") or "").strip():
        raise ValidationAppError("AI_MODEL_NOT_CONFIGURED", "Model AI belum diatur. Buka halaman AI Settings untuk memilih model.")
    if ai_config.get("provider") == "9router" and not ai_config.get("api_key"):
        raise ProviderUnavailableError("API key 9Router belum dikonfigurasi. Isi di halaman AI Settings.", {"provider": "9router"})

    ai_manager = manager or AIProviderManager(settings)
    ai_config = await _resolve_provider_config(ai_manager, ai_config, settings)
    prompt = _build_prompt(clip, context_text, platform, language_label)

    try:
        response = await ai_manager.complete(prompt, SYSTEM_PROMPT, json_mode=True, **ai_config)
    except ProviderUnavailableError as exc:
        raise AppError("AI_COPY_UNAVAILABLE", exc.message, 503, exc.details) from exc
    except AppError:
        raise
    except Exception as exc:
        raise AppError("AI_COPY_UNAVAILABLE", f"Provider AI gagal: {exc}", 503) from exc

    try:
        result = clean_copy(_extract_json(response.text))
    except ValueError as exc:
        repair_prompt = (
            f"{prompt}\n\nOutput sebelumnya tidak valid ({exc}). "
            f"Perbaiki dan balas HANYA JSON valid sesuai bentuk di atas."
        )
        try:
            repaired = await ai_manager.complete(repair_prompt, SYSTEM_PROMPT, json_mode=True, **ai_config)
            result = clean_copy(_extract_json(repaired.text))
        except (ValueError, AppError) as repair_exc:
            raise ValidationAppError("AI_COPY_INVALID", f"Model AI tidak mengembalikan copy yang valid: {repair_exc}") from repair_exc
        except Exception as repair_exc:
            raise AppError("AI_COPY_UNAVAILABLE", f"Provider AI gagal saat repair: {repair_exc}", 503) from repair_exc

    payload = {
        "platform": platform,
        "language": code,
        "result": result,
        "provider": str(ai_config.get("provider")),
        "model": str(ai_config.get("model")),
        "generated_at": iso_utc(utcnow()),
    }
    clip.ai_copy = payload
    session.commit()
    return payload
