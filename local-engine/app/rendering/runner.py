"""Eksekusi FFmpeg untuk satu render job: progress, cancel, timeout, verifikasi output."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.clips.schemas import (
    DEFAULT_AUDIO_PROFILE,
    DEFAULT_CAPTION_STYLE,
    DEFAULT_HEADLINE,
    DEFAULT_PROGRESS_BAR,
    DEFAULT_WATERMARK,
)
from app.core.config import get_settings
from app.core.errors import AppError, ValidationAppError
from app.core.jobs import JobRegistry
from app.core.logging import get_logger
from app.core.paths import sanitize_filename, validate_managed_path
from app.rendering.ass import build_ass
from app.rendering.builder import RenderSpec, build_command
from app.rendering.crop_expr import build_axis_expression, prepare_crop_keys
from app.rendering.presets import PRESETS
from app.smart_crop.geometry import center_plan
from app.storage.db import session_scope
from app.storage.models import BrandAsset, Clip, MusicTrack, RenderJob, RenderOutput, SourceVideo, utcnow

logger = get_logger(__name__)


def _set_job(render_job_id: str, **fields) -> None:
    with session_scope() as session:
        row = session.get(RenderJob, render_job_id)
        if row is None:
            return
        for key, value in fields.items():
            setattr(row, key, value)


def _terminate(process: subprocess.Popen) -> None:
    try:
        process.terminate()
        process.wait(timeout=5)
    except Exception:
        try:
            process.kill()
            process.wait(timeout=5)
        except Exception:  # pragma: no cover
            logger.warning("Gagal menghentikan proses FFmpeg")


def _snapshot(render_job_id: str) -> dict:
    """Ambil snapshot spec dari DB; edit clip setelah titik ini tidak memengaruhi hasil render."""
    settings = get_settings()
    with session_scope() as session:
        job = session.get(RenderJob, render_job_id)
        if job is None:
            raise AppError("RENDER_JOB_NOT_FOUND", "Job render tidak ditemukan.", 404)
        clip = session.scalars(
            select(Clip).options(selectinload(Clip.captions)).where(Clip.id == job.clip_id)
        ).first()
        if clip is None:
            raise AppError("CLIP_NOT_FOUND", "Clip tidak ditemukan.", 404)
        video = session.get(SourceVideo, clip.source_video_id)
        if video is None:
            raise AppError("VIDEO_NOT_FOUND", "Video sumber tidak ditemukan.", 404)

        preset = PRESETS.get(job.preset)
        if preset is None:
            raise ValidationAppError("INVALID_PRESET", f"Preset '{job.preset}' tidak dikenal.")
        src_w, src_h = int(video.width or 0), int(video.height or 0)
        if src_w < 2 or src_h < 2:
            raise ValidationAppError("INVALID_SOURCE_SIZE", "Resolusi video sumber tidak diketahui; impor ulang video.")

        crop_data = clip.crop_data if isinstance(clip.crop_data, dict) else None
        use_face_plan = bool(
            clip.crop_mode == "face" and crop_data and crop_data.get("mode") == "face"
            and crop_data.get("aspect_ratio") == preset.aspect_ratio and crop_data.get("keyframes")
        )
        plan = crop_data if use_face_plan else center_plan(preset.aspect_ratio, src_w, src_h)
        crop_w, crop_h = int(plan["crop_width"]), int(plan["crop_height"])
        plan_w = int(plan.get("source_width") or src_w)
        plan_h = int(plan.get("source_height") or src_h)
        keys = prepare_crop_keys(list(plan.get("keyframes") or []))
        x_expr = build_axis_expression(keys, "x", max(0, plan_w - crop_w))
        y_expr = build_axis_expression(keys, "y", max(0, plan_h - crop_h))

        captions = [
            {
                "start_time": c.start_time, "end_time": c.end_time, "text": c.text,
                "words": [{"start_time": w.start_time, "end_time": w.end_time, "word": w.word} for w in (getattr(c, "words", []) or [])],
            }
            for c in sorted(clip.captions, key=lambda c: c.sort_order)
        ]
        style = {**DEFAULT_CAPTION_STYLE, **(clip.caption_style or {})}
        caption_mode = getattr(clip, "caption_mode", "normal") or "normal"
        source_path = validate_managed_path(video.stored_path, must_exist=True)
        duration = float(clip.duration or (clip.end_time - clip.start_time))
        start_time = float(clip.start_time)
        has_audio = bool(video.has_audio)
        fill_mode = getattr(clip, "fill_mode", "crop") or "crop"
        audio_profile = dict(getattr(clip, "audio_profile", None) or {})
        headline = dict(getattr(clip, "headline", None) or {})
        watermark = dict(getattr(clip, "watermark", None) or {})
        progress_bar = dict(getattr(clip, "progress_bar", None) or {})
        output_filename = job.output_filename
        preview_only = bool(getattr(job, "preview_only", False))
        quality = getattr(job, "quality", "full") or "full"

        music_path: str | None = None
        if audio_profile.get("music_id"):
            track = session.get(MusicTrack, audio_profile["music_id"])
            if track is None:
                raise AppError("AUDIO_ASSET_MISSING", "Musik yang dipilih untuk clip ini sudah tidak ada di library.", 422)
            music_path = str(validate_managed_path(track.stored_path, must_exist=True))

        watermark_path: str | None = None
        if watermark.get("enabled"):
            asset = session.get(BrandAsset, watermark.get("asset_id") or "")
            if asset is None:
                raise AppError("ASSET_NOT_FOUND", "Aset watermark untuk clip ini tidak ditemukan.", 422)
            watermark_path = str(validate_managed_path(asset.stored_path, must_exist=True))

    from app.rendering.presets import Preset

    effective_preset = preset
    crf, x264_preset = int(settings.render_crf), settings.render_x264_preset
    if preview_only:
        preview_dims = {"9:16": (270, 480), "1:1": (480, 480), "16:9": (854, 480)}.get(preset.aspect_ratio, (270, 480))
        effective_preset = Preset(key=f"preview_{preset.key}", label="Draft Preview", width=preview_dims[0], height=preview_dims[1], aspect_ratio=preset.aspect_ratio)
        duration = max(0.5, min(duration, float(settings.render_preview_seconds)))
        crf, x264_preset = 30, "ultrafast"
        output_filename = f"preview-{output_filename}"
    elif quality == "720p":
        dims_720 = {"9:16": (720, 1280), "1:1": (720, 720), "16:9": (1280, 720)}.get(preset.aspect_ratio)
        if dims_720:
            effective_preset = Preset(key=preset.key, label=preset.label, width=dims_720[0], height=dims_720[1], aspect_ratio=preset.aspect_ratio)

    # Skala font/outline subtitle & headline mengikuti lebar efektif agar proporsi sama saat 720p/preview.
    width_scale = effective_preset.width / float(preset.width) if preset.width else 1.0

    def scaled_style(data: dict) -> dict:
        result = dict(data)
        if "font_size" in result:
            result["font_size"] = max(12, int(round(float(result["font_size"]) * width_scale)))
        if "outline_width" in result:
            result["outline_width"] = max(1, int(round(float(result["outline_width"]) * width_scale))) if float(result.get("outline_width") or 0) > 0 else 0
        return result

    style = scaled_style(style)
    headline_style = scaled_style({**DEFAULT_HEADLINE, **headline}) if headline else None

    wm_values: dict = {}
    if watermark_path is not None:
        watermark = {**DEFAULT_WATERMARK, **watermark}
        margin_px = max(1, int(round(effective_preset.width * float(watermark["margin_percent"]) / 100.0)))
        wm_width = max(8, int(round(effective_preset.width * float(watermark["width_percent"]) / 100.0)))
        position = watermark.get("position", "bottom-right")
        x_expr_wm = f"{margin_px}" if position.endswith("left") else f"W-w-{margin_px}"
        y_expr_wm = f"{margin_px}" if position.startswith("top") else f"H-h-{margin_px}"
        wm_values = {
            "watermark_path": Path(watermark_path), "watermark_opacity": float(watermark["opacity"]),
            "watermark_width_px": wm_width, "watermark_x": x_expr_wm, "watermark_y": y_expr_wm,
        }

    bar_values: dict = {}
    if progress_bar.get("enabled"):
        bar_values = {"progress_bar": {**DEFAULT_PROGRESS_BAR, **progress_bar}}

    workdir = settings.data_path / "work" / "render" / render_job_id
    if workdir.exists():
        shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True, exist_ok=True)
    ass_filename = "captions.ass"
    (workdir / ass_filename).write_text(
        build_ass(captions, style, effective_preset.width, effective_preset.height, caption_mode=caption_mode, headline=headline_style, duration=duration),
        encoding="utf-8",
    )

    merged_audio = {**DEFAULT_AUDIO_PROFILE, **audio_profile} if audio_profile else dict(DEFAULT_AUDIO_PROFILE)
    spec = RenderSpec(
        source_path=Path(source_path), workdir=workdir, output_temp=workdir / "render.mp4", ass_filename=ass_filename,
        start_time=start_time, duration=duration, preset=effective_preset, crop_w=crop_w, crop_h=crop_h,
        crop_x_expr=x_expr, crop_y_expr=y_expr, has_audio=has_audio, fill_mode=fill_mode if fill_mode in {"crop", "blur"} else "crop",
        crf=crf, x264_preset=x264_preset, audio_bitrate=settings.render_audio_bitrate,
        music_path=Path(music_path) if music_path else None, music_volume_db=float(merged_audio.get("music_volume_db", -18.0)),
        music_ducking=bool(merged_audio.get("music_ducking", True)), music_loop=bool(merged_audio.get("music_loop", True)),
        normalize_loudness=bool(merged_audio.get("normalize", False)), target_lufs=float(merged_audio.get("target_lufs", -14.0)),
        fade_in=float(merged_audio.get("fade_in", 0.0) or 0.0), fade_out=float(merged_audio.get("fade_out", 0.0) or 0.0),
        **wm_values, **bar_values,
    )
    return {"spec": spec, "workdir": workdir, "duration": duration, "output_filename": output_filename, "preset": effective_preset, "preview": preview_only}


def _probe_output(ffprobe: str, path: Path) -> dict:
    result = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, timeout=60, shell=False,
    )
    if result.returncode != 0:
        raise AppError("RENDER_OUTPUT_INVALID", "Hasil render tidak dapat dibaca oleh FFprobe.", 422)
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise AppError("RENDER_OUTPUT_INVALID", "FFprobe mengembalikan data tidak valid.", 422) from exc
    video_stream = next((s for s in payload.get("streams", []) if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in payload.get("streams", []) if s.get("codec_type") == "audio"), None)
    if video_stream is None or audio_stream is None:
        raise AppError("RENDER_OUTPUT_INVALID", "Hasil render tidak memiliki stream video & audio lengkap.", 422)
    fmt = payload.get("format") or {}
    duration = float(fmt.get("duration") or 0.0)
    return {"width": int(video_stream.get("width") or 0), "height": int(video_stream.get("height") or 0), "duration": duration, "size": int(fmt.get("size") or path.stat().st_size)}


def _unique_output_path(output_dir: Path, filename: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    safe = sanitize_filename(filename, default="clip.mp4")
    stem, suffix = (safe[:-4], safe[-4:]) if safe.lower().endswith(".mp4") else (safe, ".mp4")
    candidate = output_dir / f"{stem}{suffix}"
    counter = 2
    while candidate.exists():
        candidate = output_dir / f"{stem}-{counter}{suffix}"
        counter += 1
    return candidate


def _parse_progress_line(line: str) -> tuple[str, float] | None:
    text = (line or "").strip()
    if text.startswith("out_time_us=") or text.startswith("out_time_ms="):
        try:
            return "time", max(0.0, int(text.split("=", 1)[1]) / 1_000_000.0)
        except ValueError:
            return None
    if text.startswith("out_time="):
        value = text.split("=", 1)[1].strip()
        try:
            hours, minutes, seconds = value.split(":")
            return "time", max(0.0, int(hours) * 3600 + int(minutes) * 60 + float(seconds))
        except ValueError:
            return None
    if text == "progress=end":
        return "end", 1.0
    return None


def _fail(render_job_id: str, jobs: JobRegistry, code: str, message: str) -> None:
    _set_job(render_job_id, status="failed", error_code=code, error_message=message, message=message, finished_at=utcnow())
    try:
        jobs.fail(render_job_id, code, message)
    except AppError:
        pass


def _cancel(render_job_id: str, jobs: JobRegistry) -> None:
    _set_job(render_job_id, status="cancelled", message="Dibatalkan oleh pengguna", finished_at=utcnow())
    try:
        jobs.cancel(render_job_id)
    except AppError:
        pass


def _render_sync(render_job_id: str, jobs: JobRegistry, snapshot: dict) -> None:
    spec: RenderSpec = snapshot["spec"]
    duration: float = snapshot["duration"]
    preset = snapshot["preset"]
    settings = get_settings()
    ffmpeg = settings.resolve_ffmpeg("ffmpeg")
    ffprobe = settings.resolve_ffmpeg("ffprobe")
    if not ffmpeg or not ffprobe:
        raise AppError("FFMPEG_NOT_FOUND", "FFmpeg/FFprobe tidak ditemukan. Jalankan scripts\\setup.ps1.", 503)

    args = build_command(ffmpeg, spec)
    stderr_path = spec.workdir / "ffmpeg.stderr.log"
    started = time.monotonic()
    last_progress = -1.0
    timed_out = False
    with stderr_path.open("w", encoding="utf-8", errors="replace") as stderr_file:
        process = subprocess.Popen(args, cwd=str(spec.workdir), stdout=subprocess.PIPE, stderr=stderr_file, text=True, encoding="utf-8", errors="replace", shell=False)
        try:
            assert process.stdout is not None
            for line in process.stdout:
                if jobs.is_cancelled(render_job_id):
                    _terminate(process)
                    _cancel(render_job_id, jobs)
                    return
                if time.monotonic() - started > settings.render_timeout_seconds:
                    timed_out = True
                    _terminate(process)
                    break
                parsed = _parse_progress_line(line)
                if parsed is None:
                    continue
                kind, seconds = parsed
                if kind == "end":
                    continue
                progress = min(99.0, seconds / duration * 100.0) if duration > 0 else 0.0
                if progress - last_progress >= 1.0 or progress >= 99.0:
                    last_progress = progress
                    message = f"Merender… {int(seconds // 60):02d}:{int(seconds % 60):02d} / {int(duration // 60):02d}:{int(duration % 60):02d}"
                    _set_job(render_job_id, progress=round(progress, 1), message=message)
                    jobs.update_progress(render_job_id, progress, message)
            exit_code = process.wait(timeout=30)
        finally:
            if process.poll() is None:
                _terminate(process)
            if process.stdout is not None:
                process.stdout.close()

    if jobs.is_cancelled(render_job_id):
        _cancel(render_job_id, jobs)
        return
    if timed_out:
        raise AppError("RENDER_TIMEOUT", f"Render melewati batas waktu {settings.render_timeout_seconds} detik.", 408)
    if exit_code != 0:
        stderr_tail = stderr_path.read_text(encoding="utf-8", errors="replace").strip()[-500:]
        logger.warning("FFmpeg gagal untuk job %s (exit %s): %s", render_job_id, exit_code, stderr_tail)
        raise AppError("FFMPEG_FAILED", "FFmpeg gagal merender clip. Periksa logs\\engine.log untuk detail.", 422, {"stderr": stderr_tail})
    if not spec.output_temp.is_file() or spec.output_temp.stat().st_size == 0:
        raise AppError("RENDER_OUTPUT_INVALID", "File hasil render tidak ditemukan atau kosong.", 422)

    info = _probe_output(ffprobe, spec.output_temp)
    if info["width"] != preset.width or info["height"] != preset.height:
        raise AppError("RENDER_OUTPUT_INVALID", f"Resolusi hasil render {info['width']}×{info['height']} tidak sesuai preset {preset.width}×{preset.height}.", 422)
    if abs(info["duration"] - duration) > 0.75:
        raise AppError("RENDER_OUTPUT_INVALID", f"Durasi hasil render {info['duration']:.2f} dtk tidak sesuai durasi clip {duration:.2f} dtk.", 422)
    if info["size"] <= 0:
        raise AppError("RENDER_OUTPUT_INVALID", "Ukuran file hasil render tidak valid.", 422)

    elapsed = max(0.001, time.monotonic() - started)
    render_speed = round(duration / elapsed, 3)
    if snapshot.get("preview"):
        preview_dir = settings.data_path / "work" / "previews" / render_job_id
        preview_dir.mkdir(parents=True, exist_ok=True)
        final_path = preview_dir / "preview.mp4"
        shutil.move(str(spec.output_temp), str(final_path))
    else:
        final_path = _unique_output_path(settings.output_path, snapshot["output_filename"])
        shutil.move(str(spec.output_temp), str(final_path))
    validate_managed_path(final_path, must_exist=True)
    completed_message = "Preview selesai" if snapshot.get("preview") else "Render selesai"

    # PHASE 9: cover JPG otomatis untuk render final (bukan draft preview)
    cover_path: str | None = None
    if not snapshot.get("preview"):
        cover_target = final_path.with_name(f"{final_path.stem}-cover.jpg")
        seek = min(1.0, max(0.0, duration * 0.2))
        try:
            cover_result = subprocess.run(
                [ffmpeg, "-y", "-loglevel", "error", "-ss", f"{seek:.3f}", "-i", str(final_path), "-frames:v", "1", "-q:v", "2", str(cover_target)],
                capture_output=True, timeout=60, shell=False,
            )
            if cover_result.returncode == 0 and cover_target.is_file() and cover_target.stat().st_size > 0:
                cover_path = str(validate_managed_path(cover_target, must_exist=True))
            else:
                logger.warning("Gagal membuat cover untuk %s: %s", final_path.name, cover_result.stderr[-200:])
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("Gagal membuat cover untuk %s: %s", final_path.name, exc)

    with session_scope() as session:
        row = session.get(RenderJob, render_job_id)
        if row is None:
            final_path.unlink(missing_ok=True)
            raise AppError("RENDER_JOB_NOT_FOUND", "Job render tidak ditemukan.", 404)
        output = RenderOutput(
            render_job_id=render_job_id, file_path=str(final_path), file_size_bytes=final_path.stat().st_size,
            width=info["width"], height=info["height"], duration_seconds=round(info["duration"], 3), cover_path=cover_path,
        )
        session.add(output)
        session.flush()
        row.status = "completed"
        row.progress = 100.0
        row.message = completed_message
        row.error_code = None
        row.error_message = None
        row.render_speed = render_speed
        row.finished_at = utcnow()
        result = {
            "render_job_id": render_job_id,
            "output": {
                "id": output.id, "file_path": output.file_path, "filename": final_path.name,
                "width": output.width, "height": output.height, "duration_seconds": output.duration_seconds,
                "file_size_bytes": output.file_size_bytes, "cover_path": output.cover_path,
            },
            "render_speed": render_speed,
            "preview": bool(snapshot.get("preview")),
        }
    jobs.complete(render_job_id, result, completed_message)


def run_render(render_job_id: str, jobs: JobRegistry) -> None:
    """Entry point worker (sinkron, dijalankan di thread). Tidak pernah melempar keluar."""
    workdir: Path | None = None
    try:
        if jobs.is_cancelled(render_job_id):
            _cancel(render_job_id, jobs)
            return
        snapshot = _snapshot(render_job_id)
        workdir = snapshot["workdir"]
        _set_job(render_job_id, status="processing", started_at=utcnow(), error_code=None, error_message=None, message="Menyiapkan render…", progress=0.0)
        jobs.mark_processing(render_job_id, "Menyiapkan render…")
        _render_sync(render_job_id, jobs, snapshot)
    except AppError as exc:
        logger.warning("Render job %s gagal: %s — %s", render_job_id, exc.code, exc.message)
        _fail(render_job_id, jobs, exc.code, exc.message)
    except Exception:  # pragma: no cover - pengaman terakhir
        logger.exception("Render job %s gagal tak terduga", render_job_id)
        _fail(render_job_id, jobs, "RENDER_FAILED", "Render gagal karena kesalahan internal. Periksa logs\\engine.log.")
    finally:
        if workdir is not None:
            shutil.rmtree(workdir, ignore_errors=True)
        elif workdir is None:
            settings = get_settings()
            shutil.rmtree(settings.data_path / "work" / "render" / render_job_id, ignore_errors=True)
