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


def build_ass(captions: list[dict], style: dict | None, width: int, height: int) -> str:
    """Bangun isi file .ass. Waktu caption relatif terhadap awal klip."""
    merged = {**DEFAULT_CAPTION_STYLE, **(style or {})}
    font_family = str(merged.get("font_family") or "Arial")
    font_size = int(merged.get("font_size") or 56)
    bold = -1 if merged.get("bold", True) else 0
    uppercase = bool(merged.get("uppercase", False))
    primary = ass_colour(str(merged.get("text_color") or "#FFFFFF"))
    outline_colour = ass_colour(str(merged.get("outline_color") or "#000000"))
    background_colour = ass_colour(str(merged.get("background_color") or "#000000"), float(merged.get("background_opacity") or 0.0))
    outline_width = int(merged.get("outline_width") or 0)
    background_active = float(merged.get("background_opacity") or 0.0) > 0.0
    border_style = 3 if background_active else 1
    outline_px = max(4, int(round(font_size * 0.12))) if background_active else outline_width
    alignment = ALIGNMENT.get(str(merged.get("position") or "bottom"), 2)
    margin_v = int(round(height * float(merged.get("margin_v") or 10) / 100.0))
    margin_lr = int(round(width * 0.05))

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
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for caption in sorted(captions, key=lambda c: float(c.get("start_time", 0.0))):
        text = str(caption.get("text") or "").strip()
        if not text:
            continue
        if uppercase:
            text = text.upper()
        start = float(caption.get("start_time", 0.0) or 0.0)
        end = float(caption.get("end_time", 0.0) or 0.0)
        if end <= start:
            continue
        lines.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Default,,0,0,0,,{escape_ass_text(text)}")
    return "\n".join(lines) + "\n"
