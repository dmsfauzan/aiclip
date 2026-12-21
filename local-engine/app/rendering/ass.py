"""Generator subtitle ASS (libass) dari caption klip + caption_style."""
from __future__ import annotations

from app.clips.schemas import DEFAULT_CAPTION_STYLE

ALIGNMENT = {"top": 8, "middle": 5, "bottom": 2}


def ass_colour(hex_color: str, opacity: float = 1.0) -> str:
    """'#RRGGBB' → '&HAABBGGRR' (AA: 00 opaque … FF transparan)."""
    value = (hex_color or "#FFFFFF").lstrip("#")
    if len(value) != 6:
        value = "FFFFFF"
    try:
        red, green, blue = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    except ValueError:
        red = green = blue = 255
    alpha = int(round((1.0 - min(1.0, max(0.0, float(opacity)))) * 255))
    return f"&H{alpha:02X}{blue:02X}{green:02X}{red:02X}"


def ass_time(seconds: float) -> str:
    centis = int(round(max(0.0, float(seconds)) * 100))
    hours, rem = divmod(centis, 360000)
    minutes, rem = divmod(rem, 6000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def escape_ass_text(text: str) -> str:
    value = (text or "").replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    value = value.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\N")
    return value


def _bgr(ass_color: str) -> str:
    """'&H00BBGGRR' → 'BBGGRR' untuk override inline \\c&HBBGGRR&."""
    value = (ass_color or "&H00FFFFFF").upper()
    if value.startswith("&H") and len(value) == 10:
        return value[4:10]
    return "FFFFFF"


def _clean_words(caption: dict, uppercase: bool) -> list[dict]:
    raw = caption.get("words") or []
    words = []
    for item in sorted(raw, key=lambda w: float(w.get("start_time", 0.0))):
        text = str(item.get("word") or "").strip()
        if not text:
            continue
        if uppercase:
            text = text.upper()
        words.append({"start_time": float(item.get("start_time", 0.0)), "end_time": float(item.get("end_time", 0.0)), "word": escape_ass_text(text)})
    return words


def _mode_dialogues(caption: dict, words: list[dict], mode: str, primary: str, highlight: str, uppercase: bool) -> list[str]:
    start = float(caption.get("start_time", 0.0) or 0.0)
    end = float(caption.get("end_time", 0.0) or 0.0)
    if not words or mode not in {"word_highlight", "karaoke"}:
        text = str(caption.get("text") or "").strip()
        if not text:
            return []
        if uppercase:
            text = text.upper()
        return [f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Default,,0,0,0,,{escape_ass_text(text)}"]

    events: list[str] = []
    count = len(words)
    primary_bgr, highlight_bgr = _bgr(primary), _bgr(highlight)
    for index, word in enumerate(words):
        seg_start = start if index == 0 else max(start, word["start_time"])
        seg_end = words[index + 1]["start_time"] if index + 1 < count else end
        seg_end = min(end, max(seg_start + 0.02, seg_end))
        if seg_start >= end or seg_end <= seg_start:
            continue
        if mode == "word_highlight":
            pieces = []
            for j, other in enumerate(words):
                if j == index:
                    pieces.append(f"{{\\c&H{highlight_bgr}&}}{other['word']}{{\\c&H{primary_bgr}&}}")
                else:
                    pieces.append(other["word"])
            text = " ".join(pieces)
        else:  # karaoke: teks tumbuh mengikuti kata yang sudah diucapkan
            text = " ".join(other["word"] for other in words[:index + 1])
        events.append(f"Dialogue: 0,{ass_time(seg_start)},{ass_time(max(seg_end, seg_start + 0.02))},Default,,0,0,0,,{text}")
    return events


def _extra_style(name: str, data: dict, width: int, height: int, default_alignment: int = 2) -> str:
    """Bangun baris Style ASS untuk headline/overlay teks dari dict gaya (font, warna, posisi)."""
    font_family = str(data.get("font_family") or "Arial")
    font_size = int(data.get("font_size") or 56)
    bold = -1 if data.get("bold", True) else 0
    primary = ass_colour(str(data.get("text_color") or "#FFFFFF"))
    outline_colour = ass_colour(str(data.get("outline_color") or "#000000"))
    background_opacity = float(data.get("background_opacity") or 0.0)
    background_colour = ass_colour(str(data.get("background_color") or "#000000"), background_opacity)
    outline_width = int(data.get("outline_width") or 0)
    border_style = 3 if background_opacity > 0 else 1
    outline_px = max(4, int(round(font_size * 0.12))) if border_style == 3 else outline_width
    alignment = ALIGNMENT.get(str(data.get("position") or "top"), default_alignment)
    margin_v = int(round(height * float(data.get("margin_v") or 8) / 100.0))
    margin_lr = int(round(width * 0.05))
    return (
        f"Style: {name},{font_family},{font_size},{primary},{primary},{outline_colour},{background_colour},"
        f"{bold},0,0,0,100,100,0,0,{border_style},{outline_px},0,{alignment},{margin_lr},{margin_lr},{margin_v},1"
    )


def build_ass(captions: list[dict], style: dict | None, width: int, height: int, caption_mode: str = "normal", headline: dict | None = None, duration: float | None = None) -> str:
    """Bangun isi file .ass. Waktu caption relatif terhadap awal klip; mode: normal/word_highlight/karaoke; headline opsional."""
    merged = {**DEFAULT_CAPTION_STYLE, **(style or {})}
    font_family = str(merged.get("font_family") or "Arial")
    font_size = int(merged.get("font_size") or 56)
    bold = -1 if merged.get("bold", True) else 0
    uppercase = bool(merged.get("uppercase", False))
    primary = ass_colour(str(merged.get("text_color") or "#FFFFFF"))
    highlight = ass_colour(str(merged.get("highlight_color") or "#FFE600"))
    outline_colour = ass_colour(str(merged.get("outline_color") or "#000000"))
    background_colour = ass_colour(str(merged.get("background_color") or "#000000"), float(merged.get("background_opacity") or 0.0))
    outline_width = int(merged.get("outline_width") or 0)
    background_active = float(merged.get("background_opacity") or 0.0) > 0.0
    border_style = 3 if background_active else 1
    outline_px = max(4, int(round(font_size * 0.12))) if background_active else outline_width
    alignment = ALIGNMENT.get(str(merged.get("position") or "bottom"), 2)
    margin_v = int(round(height * float(merged.get("margin_v") or 10) / 100.0))
    margin_lr = int(round(width * 0.05))
    effective_mode = caption_mode if caption_mode in {"word_highlight", "karaoke"} else "normal"

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {int(width)}",
        f"PlayResY: {int(height)}",
        "ScaledBorderAndShadow: yes",
        "WrapStyle: 0",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        (
            f"Style: Default,{font_family},{font_size},{primary},{primary},{outline_colour},{background_colour},"
            f"{bold},0,0,0,100,100,0,0,{border_style},{outline_px},0,{alignment},{margin_lr},{margin_lr},{margin_v},1"
        ),
    ]
    headline_text = ""
    if headline and headline.get("enabled"):
        headline_text = str(headline.get("text") or "").strip()
        if headline.get("uppercase"):
            headline_text = headline_text.upper()
        if headline_text:
            lines.append(_extra_style("Headline", headline, int(width), int(height), default_alignment=8))
    lines += [
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for caption in sorted(captions, key=lambda c: float(c.get("start_time", 0.0))):
        start = float(caption.get("start_time", 0.0) or 0.0)
        end = float(caption.get("end_time", 0.0) or 0.0)
        if end <= start:
            continue
        words = _clean_words(caption, uppercase)
        lines.extend(_mode_dialogues(caption, words, effective_mode, primary, highlight, uppercase))
    if headline_text and duration and duration > 0:
        lines.append(f"Dialogue: 0,{ass_time(0)},{ass_time(duration)},Headline,,0,0,0,,{escape_ass_text(headline_text)}")
    return "\n".join(lines) + "\n"
