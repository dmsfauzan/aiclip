"""Penyusun argumen FFmpeg untuk rendering (tanpa shell, tanpa input mentah frontend)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.rendering.presets import Preset


@dataclass(frozen=True)
class RenderSpec:
    source_path: Path
    workdir: Path
    output_temp: Path
    ass_filename: str
    start_time: float
    duration: float
    preset: Preset
    crop_w: int
    crop_h: int
    crop_x_expr: str
    crop_y_expr: str
    has_audio: bool
    fill_mode: str = "crop"
    crf: int = 20
    x264_preset: str = "veryfast"
    audio_bitrate: str = "192k"


def build_command(ffmpeg: str, spec: RenderSpec) -> list[str]:
    """Bangun argumen FFmpeg: trim → crop (animasi) → scale → subtitle ASS → H.264/AAC MP4."""
    preset = spec.preset
    args: list[str] = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostats",
        "-ss", f"{max(0.0, spec.start_time):.3f}",
        "-t", f"{spec.duration:.3f}",
        "-i", str(spec.source_path),
    ]
    if spec.has_audio:
        audio_source = "[0:a]"
    else:
        args += ["-f", "lavfi", "-t", f"{spec.duration:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        audio_source = "[1:a]"

    if spec.fill_mode == "blur":
        # Video utuh di-fit ke tengah di atas latar versi blur (tanpa crop diskriminatif).
        video_chain = (
            f"[0:v]split[bg][fg];"
            f"[bg]scale={preset.width}:{preset.height}:force_original_aspect_ratio=increase,crop={preset.width}:{preset.height},boxblur=20:2[bgb];"
            f"[fg]scale={preset.width}:{preset.height}:force_original_aspect_ratio=decrease[fgs];"
            f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1,subtitles={spec.ass_filename}[v]"
        )
    else:
        video_chain = (
            f"[0:v]crop={int(spec.crop_w)}:{int(spec.crop_h)}:x='{spec.crop_x_expr}':y='{spec.crop_y_expr}',"
            f"scale={preset.width}:{preset.height}:flags=lanczos,setsar=1,"
            f"subtitles={spec.ass_filename}[v]"
        )
    audio_chain = f"{audio_source}aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a]"
    args += [
        "-filter_complex", f"{video_chain};{audio_chain}",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", spec.x264_preset, "-crf", str(int(spec.crf)), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", spec.audio_bitrate, "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart", "-shortest",
        "-progress", "pipe:1",
        str(spec.output_temp),
    ]
    return args
