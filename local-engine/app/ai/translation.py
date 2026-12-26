"""Terjemahan subtitle otomatis untuk caption klip (memakai provider AI yang sama)."""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.ai.copywriting import _extract_json, _resolve_provider_config
from app.ai.manager import AIProviderManager
from app.clips.repo import get_clip_or_404
from app.core.config import get_settings
from app.core.errors import AppError, ProviderUnavailableError, ValidationAppError
from app.core.logging import get_logger
from app.storage.models import iso_utc, utcnow
from app.storage.repo import resolve_ai_config

logger = get_logger(__name__)

SYSTEM_PROMPT = (
    "You are a professional subtitle translator for short-form social videos. "
    "Translate each subtitle line naturally and concisely, preserving the original meaning and tone. "
    "Reply ONLY with valid JSON, no markdown, no commentary."
)
CHUNK_SIZE = 30
LANGUAGE_LABELS = {
    "en": "English",
    "id": "Bahasa Indonesia",
    "ms": "Bahasa Melayu",
    "jv": "Basa Jawa",
    "su": "Basa Sunda",
    "zh": "Chinese (Simplified)",
    "ja": "Japanese",
    "ko": "Korean",
    "ar": "Arabic",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "hi": "Hindi",
    "ru": "Russian",
    "th": "Thai",
    "vi": "Vietnamese",
}


def _language_label(code: str) -> str:
    code = (code or "en").strip().lower()[:16] or "en"
    return LANGUAGE_LABELS.get(code, f"language code '{code}'")


def _clean_translations(data: dict, expected: int) -> list[str]:
    raw = data.get("translations")
    if not isinstance(raw, list):
        raise ValueError("field 'translations' harus berupa array")
    if len(raw) != expected:
        raise ValueError(f"jumlah terjemahan {len(raw)} tidak sama dengan {expected}")
    cleaned: list[str] = []
    for item in raw:
        text = " ".join(str(item or "").split()).strip()
        if not text:
            raise ValueError("terjemahan tidak boleh kosong")
        cleaned.append(text[:300])
    return cleaned


async def _translate_chunk(
    manager: AIProviderManager, ai_config: dict, texts: list[str], language_label: str,
) -> tuple[list[str], dict]:
    prompt = (
        f"Translate each subtitle string below into {language_label}. "
        "Keep each line short enough for on-screen captions. Do not merge or split lines. "
        f"Return ONLY JSON: {{\"translations\": [...]}} with exactly {len(texts)} strings in the same order.\n\n"
        f"{json.dumps({'captions': texts}, ensure_ascii=False)}"
    )
    response = await manager.complete(prompt, SYSTEM_PROMPT, json_mode=True, **ai_config)
    try:
        return _clean_translations(_extract_json(response.text), len(texts)), response
    except ValueError as first_error:
        repair_prompt = (
            f"{prompt}\n\nPrevious response was invalid ({first_error}). "
            "Return ONLY valid JSON with exactly the same number of translated strings."
        )
        try:
            repaired = await manager.complete(repair_prompt, SYSTEM_PROMPT, json_mode=True, **ai_config)
            return _clean_translations(_extract_json(repaired.text), len(texts)), repaired
        except (ValueError, AppError) as repair_error:
            raise ValidationAppError(
                "AI_TRANSLATION_INVALID",
                f"Model AI tidak mengembalikan terjemahan yang valid: {repair_error}",
            ) from repair_error
        except Exception as repair_error:
            raise AppError("AI_TRANSLATION_UNAVAILABLE", f"Provider AI gagal saat repair: {repair_error}", 503) from repair_error


async def translate_clip_captions(
    session: Session, clip_id: str, target_language: str = "en", manager: AIProviderManager | None = None,
) -> dict:
    settings = get_settings()
    clip = get_clip_or_404(session, clip_id)
    captions = sorted(clip.captions, key=lambda c: c.sort_order)
    if not captions:
        raise ValidationAppError("NO_CAPTIONS", "Clip belum memiliki caption untuk diterjemahkan.")
    code = (target_language or "en").strip().lower()[:16] or "en"
    language_label = _language_label(code)

    ai_config = resolve_ai_config(session)
    if not (ai_config.get("model") or "").strip():
        raise ValidationAppError("AI_MODEL_NOT_CONFIGURED", "Model AI belum diatur. Buka halaman AI Settings untuk memilih model.")
    if ai_config.get("provider") == "9router" and not ai_config.get("api_key"):
        raise ProviderUnavailableError("API key 9Router belum dikonfigurasi. Isi di halaman AI Settings.", {"provider": "9router"})

    ai_manager = manager or AIProviderManager(settings)
    try:
        ai_config = await _resolve_provider_config(ai_manager, ai_config, settings)
    except AppError as exc:
        if exc.code == "AI_COPY_UNAVAILABLE":
            raise AppError("AI_TRANSLATION_UNAVAILABLE", exc.message, 503, exc.details) from exc
        raise

    translated: list[str] = []
    provider = str(ai_config.get("provider"))
    model = str(ai_config.get("model"))
    texts = [c.text for c in captions]
    try:
        for start in range(0, len(texts), CHUNK_SIZE):
            chunk = texts[start:start + CHUNK_SIZE]
            chunk_result, response = await _translate_chunk(ai_manager, ai_config, chunk, language_label)
            translated.extend(chunk_result)
            provider = str(getattr(response, "provider", provider) or provider)
            model = str(getattr(response, "model", model) or model)
    except ProviderUnavailableError as exc:
        raise AppError("AI_TRANSLATION_UNAVAILABLE", exc.message, 503, exc.details) from exc
    except AppError:
        raise
    except Exception as exc:
        raise AppError("AI_TRANSLATION_UNAVAILABLE", f"Provider AI gagal: {exc}", 503) from exc

    items = [
        {"start_time": caption.start_time, "end_time": caption.end_time, "text": text}
        for caption, text in zip(captions, translated, strict=True)
    ]
    payload = {
        "language": code,
        "language_label": language_label,
        "items": items,
        "count": len(items),
        "provider": provider,
        "model": model,
        "generated_at": iso_utc(utcnow()),
    }
    clip.caption_translation = payload
    session.commit()
    return payload
