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
    # ---- PHASE 9: audio polish
    music_path: Path | None = None
    music_volume_db: float = -18.0
    music_ducking: bool = True
    music_loop: bool = True
    normalize_loudness: bool = False
    target_lufs: float = -14.0
    fade_in: float = 0.0
    fade_out: float = 0.0
    # ---- PHASE 9: overlay
    watermark_path: Path | None = None
    watermark_opacity: float = 0.85
    watermark_width_px: int = 160
    watermark_x: str = "W-w-40"
    watermark_y: str = "H-h-40"
    progress_bar: dict | None = None


def _hex_color(value: str) -> str:
    return "0x" + (value or "#FFFFFF").lstrip("#").upper()


def _audio_filters(spec: RenderSpec) -> str:
    chain = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
    if spec.normalize_loudness:
        chain += f",loudnorm=I={spec.target_lufs:.1f}:TP=-1.5:LRA=11"
    if spec.fade_in and spec.fade_in > 0:
        chain += f",afade=t=in:st=0:d={spec.fade_in:.3f}"
    if spec.fade_out and spec.fade_out > 0:
        start = max(0.0, spec.duration - spec.fade_out)
        chain += f",afade=t=out:st={start:.3f}:d={spec.fade_out:.3f}"
    return chain


def build_command(ffmpeg: str, spec: RenderSpec) -> list[str]:
    """Bangun argumen FFmpeg: trim → crop (animasi) → scale → watermark → progress bar → subtitle ASS → audio polish → H.264/AAC MP4."""
    preset = spec.preset
    width, height, duration = preset.width, preset.height, spec.duration
    args: list[str] = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostats",
        "-ss", f"{max(0.0, spec.start_time):.3f}",
        "-t", f"{duration:.3f}",
        "-i", str(spec.source_path),
    ]
    next_index = 1
    have_music = spec.music_path is not None

    voice_label: str | None = None
    if spec.has_audio:
        voice_label = "[0:a]"
    elif not have_music:
        args += ["-f", "lavfi", "-t", f"{duration:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        voice_label = f"[{next_index}:a]"
        next_index += 1

    music_index: int | None = None
    if have_music:
        if spec.music_loop:
            args += ["-stream_loop", "-1"]
        args += ["-i", str(spec.music_path)]
        music_index = next_index
        next_index += 1

    watermark_index: int | None = None
    if spec.watermark_path is not None:
        args += ["-i", str(spec.watermark_path)]
        watermark_index = next_index
        next_index += 1

    progress_index: int | None = None
    if spec.progress_bar and spec.progress_bar.get("enabled", True):
        bar = spec.progress_bar
        bar_height = max(1, int(bar.get("height", 10)))
        bar_colour = _hex_color(str(bar.get("color", "#FFE600")))
        args += ["-f", "lavfi", "-t", f"{duration:.3f}", "-i", f"color=c={bar_colour}:s={width}x{bar_height}:r=25"]
        progress_index = next_index
        next_index += 1

    graph: list[str] = []

    # ---- video chain
    if spec.fill_mode == "blur":
        graph.append(
            f"[0:v]split[bg][fg];"
            f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},boxblur=20:2[bgb];"
            f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease[fgs];"
            f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1[vbase]"
        )
    else:
        graph.append(
            f"[0:v]crop={int(spec.crop_w)}:{int(spec.crop_h)}:x='{spec.crop_x_expr}':y='{spec.crop_y_expr}',"
            f"scale={width}:{height}:flags=lanczos,setsar=1[vbase]"
        )
    video_label = "[vbase]"
    if watermark_index is not None:
        graph.append(
            f"[{watermark_index}:v]format=rgba,colorchannelmixer=aa={spec.watermark_opacity:.2f},"
            f"scale={int(spec.watermark_width_px)}:-2[wm]"
        )
        graph.append(f"{video_label}[wm]overlay=x='{spec.watermark_x}':y='{spec.watermark_y}'[vwm]")
        video_label = "[vwm]"

    if progress_index is not None:
        # Progress bar: strip warna penuh digeser dari kiri (x=-W → 0) sehingga tampak tumbuh mengikuti waktu.
        bar = spec.progress_bar or {}
        bar_height = max(1, int(bar.get("height", 10)))
        bar_y = 0 if bar.get("position", "bottom") == "top" else max(0, height - bar_height)
        graph.append(f"[{progress_index}:v]format=rgba[pbar]")
        graph.append(f"{video_label}[pbar]overlay=x='-W+W*t/{max(0.001, duration):.3f}':y={bar_y}[vbar]")
        video_label = "[vbar]"
    graph.append(f"{video_label}subtitles={spec.ass_filename}[v]")

    # ---- audio chain
    audio_filters = _audio_filters(spec)
    if have_music and music_index is not None:
        if voice_label is not None:
            graph.append(f"{voice_label}{audio_filters}[voicep]")
            graph.append(
                f"[{music_index}:a]atrim=0:{duration:.3f},asetpts=N/SR/TB,{audio_filters},volume={spec.music_volume_db:.1f}dB[musicp]"
            )
            if spec.music_ducking:
                graph.append("[voicep]asplit=2[voiceA][voiceB]")
                graph.append("[musicp][voiceA]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[musicd]")
                graph.append("[voiceB][musicd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
            else:
                graph.append("[voicep][musicp]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
        else:
            graph.append(f"[{music_index}:a]atrim=0:{duration:.3f},asetpts=N/SR/TB,{audio_filters},volume={spec.music_volume_db:.1f}dB,anull[a]")
    else:
        assert voice_label is not None
        graph.append(f"{voice_label}{audio_filters}[a]")

    args += [
        "-filter_complex", ";".join(graph),
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", spec.x264_preset, "-crf", str(int(spec.crf)), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", spec.audio_bitrate, "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart", "-shortest",
        "-progress", "pipe:1",
        str(spec.output_temp),
    ]
    return args
