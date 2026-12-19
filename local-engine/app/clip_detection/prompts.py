"""Prompt untuk AI Clip Detection: kontekstual, JSON ketat, rubrik skor jelas."""
from __future__ import annotations

from app.clip_detection.windowing import TranscriptWindow


def _ts(seconds: float) -> str:
    total = max(0.0, float(seconds))
    minutes = int(total // 60)
    secs = total - minutes * 60
    return f"{minutes:02d}:{secs:04.1f}"


SYSTEM_PROMPT = (
    "You are an expert short-form video editor who finds the most engaging moments in long videos "
    "(podcasts, interviews, tutorials, speeches) for TikTok, Instagram Reels, and YouTube Shorts. "
    "You always analyse the conversation in context, never isolated sentences. "
    "You reply with STRICT JSON only — no markdown, no code fences, no commentary."
)

OUTPUT_SCHEMA = """{
  "candidates": [
    {
      "title": "short catchy title (max 70 chars)",
      "hook": "why the first seconds grab attention (1 sentence)",
      "reason": "why this segment works as a standalone short clip (1-2 sentences, in Bahasa Indonesia)",
      "score": 0,
      "segment_start_index": 0,
      "segment_end_index": 0
    }
  ]
}"""

RUBRIC = """Scoring rubric (score is an internal quality estimate, NOT a guarantee of virality):
- Hook strength in the first seconds: 25 points
- Complete, clear story or piece of information: 25 points
- Clean start and end (no cut-off sentences or ideas): 20 points
- Audience appeal / shareability: 20 points
- Duration fits the target range: 10 points
Total 0-100. Be honest and calibrated: reserve 85+ for truly exceptional moments."""


def build_user_prompt(
    window: TranscriptWindow,
    *,
    window_count: int,
    target_min: float,
    target_max: float,
    max_candidates: int,
    language: str | None,
    transcript_duration: float,
) -> str:
    lines = [
        f"Transcript language: {language or 'auto-detected'}.",
        f"Full transcript duration: {_ts(transcript_duration)}. You are analysing window {window.index + 1} of {window_count}.",
        f"Window time range: {_ts(window.start_time)} - {_ts(window.end_time)}.",
        f"Target clip duration: {target_min:.0f}-{target_max:.0f} seconds (strictly inside this range if possible).",
        f"Return at most {max_candidates} best candidates from THIS window, sorted by score descending.",
        "",
        "Transcript segments (format: [global_index] start-end text):",
    ]
    for segment in window.segments:
        clean = " ".join(segment.text.split())
        lines.append(f"[{segment.index}] {_ts(segment.start_time)}-{_ts(segment.end_time)} {clean}")
    lines += [
        "",
        "Selection criteria:",
        "1. Strong hook at the beginning that makes viewers stop scrolling.",
        "2. Clear, complete information or story with a satisfying ending.",
        "3. Reasonable start and end: never cut a sentence, question, or idea in the middle.",
        "4. Interesting to a broad audience even without watching the full video.",
        "5. Duration fits the target range.",
        "",
        "Rules:",
        "- Use ONLY segment indices that appear in this window.",
        "- segment_start_index is the first segment included; segment_end_index is the last segment included (inclusive).",
        "- The selected range must read as a coherent standalone clip and must respect the target duration.",
        "- Write title and hook in the same language as the transcript. Write reason in Bahasa Indonesia.",
        "- Prefer fewer, high-quality candidates over weak ones. Return {\"candidates\": []} if nothing is good enough.",
        "",
        RUBRIC,
        "",
        "Return ONLY valid JSON matching this schema:",
        OUTPUT_SCHEMA,
    ]
    return "\n".join(lines)


def build_repair_prompt(previous_output: str, error: str) -> str:
    snippet = previous_output.strip()[:2000]
    return (
        "Your previous reply could not be accepted: "
        f"{error}\n"
        "Reply again with ONLY a valid JSON object following the schema "
        '{"candidates":[{"title":"...","hook":"...","reason":"...","score":0,'
        '"segment_start_index":0,"segment_end_index":0}]}. No markdown, no explanation.\n\n'
        f"Previous reply:\n{snippet}"
    )
