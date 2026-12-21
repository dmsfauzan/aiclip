"""Test PHASE 9: creator polish (audio, overlay, varian render, AI copy, cover, musik/aset)."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.clips.schemas import AudioProfile, HeadlineStyle, ProgressBarStyle, WatermarkStyle
from app.core.errors import ValidationAppError
from app.rendering.builder import RenderSpec, build_command
from app.rendering.presets import PRESETS

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FFMPEG = PROJECT_ROOT / ".tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
FFPROBE = PROJECT_ROOT / ".tools" / "ffmpeg" / "bin" / "ffprobe.exe"


def _wait(client, headers, url, timeout=180.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(url, headers=headers).json()
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.2)
    raise AssertionError(f"Job {url} tidak selesai")


# ------------------------------------------------------------------ unit: schema & builder


def test_phase9_schema_ranges_and_colors():
    assert AudioProfile().target_lufs == -14.0
    assert HeadlineStyle(text="  Halo   dunia ").text == "Halo dunia"
    assert WatermarkStyle(position="top-left").width_percent == 16
    assert ProgressBarStyle(color="#ffe600").color == "#FFE600"
    for bad in (
        lambda: AudioProfile(target_lufs=-40),
        lambda: AudioProfile(fade_in=11),
        lambda: AudioProfile(music_volume_db=5),
        lambda: HeadlineStyle(text_color="merah"),
        lambda: HeadlineStyle(font_size=10),
        lambda: WatermarkStyle(opacity=0),
        lambda: WatermarkStyle(width_percent=90),
        lambda: ProgressBarStyle(height=100),
    ):
        with pytest.raises(ValueError):
            bad()


def _spec(tmp_path: Path, **overrides) -> RenderSpec:
    values = dict(
        source_path=tmp_path / "src.mp4", workdir=tmp_path, output_temp=tmp_path / "render.mp4", ass_filename="captions.ass",
        start_time=0.0, duration=10.0, preset=PRESETS["tiktok"], crop_w=608, crop_h=1080,
        crop_x_expr="0", crop_y_expr="0", has_audio=True,
    )
    values.update(overrides)
    return RenderSpec(**values)


def test_builder_audio_polish_graph(tmp_path):
    music = tmp_path / "music.mp3"
    graph = build_command("ffmpeg", _spec(tmp_path, music_path=music))[-1] if False else build_command("ffmpeg", _spec(tmp_path, music_path=music))
    filters = graph[graph.index("-filter_complex") + 1]
    assert "-stream_loop" in graph and "-i" in graph
    assert "loudnorm" not in filters and "afade" not in filters
    assert "volume=-18.0dB" in filters and "sidechaincompress" in filters and "amix=inputs=2" in filters
    assert "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo" in filters

    polished = build_command("ffmpeg", _spec(
        tmp_path, music_path=music, normalize_loudness=True, target_lufs=-16.0, fade_in=0.5, fade_out=1.5,
        music_ducking=False, music_loop=False,
    ))
    polished_filters = polished[polished.index("-filter_complex") + 1]
    assert "loudnorm=I=-16.0:TP=-1.5:LRA=11" in polished_filters
    assert "afade=t=in:st=0:d=0.500" in polished_filters and "afade=t=out:st=8.500:d=1.500" in polished_filters
    assert "sidechaincompress" not in polished_filters and "-stream_loop" not in polished


def test_builder_silent_video_with_music_has_audio(tmp_path):
    args = build_command("ffmpeg", _spec(tmp_path, has_audio=False, music_path=tmp_path / "music.mp3"))
    filters = args[args.index("-filter_complex") + 1]
    assert "anullsrc" not in args
    assert "[0:a]" not in filters and "[1:a]atrim=0:10.000" in filters and "anull[a]" in filters


def test_builder_watermark_and_progress_bar(tmp_path):
    logo = tmp_path / "logo.png"
    args = build_command("ffmpeg", _spec(
        tmp_path, watermark_path=logo, watermark_opacity=0.7, watermark_width_px=172,
        watermark_x="W-w-43", watermark_y="H-h-43", progress_bar={"enabled": True, "color": "#00FF00", "height": 12, "position": "top"},
    ))
    filters = args[args.index("-filter_complex") + 1]
    assert "format=rgba,colorchannelmixer=aa=0.70,scale=172:-2[wm]" in filters
    assert "overlay=x='W-w-43':y='H-h-43'[vwm]" in filters
    assert "color=c=0x00FF00:s=1080x12:r=25" in args
    assert "[2:v]format=rgba[pbar]" in filters
    assert "[vwm][pbar]overlay=x='-W+W*t/10.000':y=0[vbar]" in filters
    assert "[vbar]subtitles=captions.ass[v]" in filters


def test_ass_headline_style_and_dialogue():
    from app.rendering.ass import build_ass

    headline = {"enabled": True, "text": "Rahasia Sukses 2026", "font_family": "Arial", "font_size": 72, "uppercase": True,
                "text_color": "#FFFFFF", "outline_color": "#000000", "outline_width": 4, "background_color": "#000000",
                "background_opacity": 0.4, "position": "top", "margin_v": 8}
    ass = build_ass([{"start_time": 0, "end_time": 2, "text": "caption"}], {"text_color": "#FFFFFF"}, 1080, 1920, headline=headline, duration=12.0)
    assert "Style: Headline," in ass and "RAHASIA SUKSES 2026" in ass
    assert "Dialogue: 0,0:00:00.00,0:00:12.00,Headline,,0,0,0,,RAHASIA SUKSES 2026" in ass
    assert build_ass([], {}, 1080, 1920, headline={**headline, "enabled": False}, duration=5.0).count("Headline") == 0


def test_naming_pattern_validation():
    from app.rendering.service import DEFAULT_NAMING_PATTERN, validate_naming_pattern

    assert validate_naming_pattern(DEFAULT_NAMING_PATTERN) == "{title}-{preset}"
    assert validate_naming_pattern("{project}_{date}") == "{project}_{date}"
    for bad in ("", "   ", "{title}-{unknown}", "{title", "judul}"):
        with pytest.raises(ValidationAppError) as exc:
            validate_naming_pattern(bad)
        assert exc.value.code == "INVALID_NAMING_PATTERN"


# ------------------------------------------------------------------ integration: media library, render, AI copy


@pytest.fixture()
def seeded(client, auth_headers, sample_video):
    """Video 1.2 dtk + clip landscape 0–1.2 dtk."""
    from app.storage.db import session_scope
    from app.storage.models import SourceVideo

    project = client.post("/api/projects", json={"name": "Phase 9 Test"}, headers=auth_headers).json()
    with sample_video.open("rb") as handle:
        payload = client.post(
            f"/api/projects/{project['id']}/videos/upload",
            files={"file": ("sample.mp4", handle, "video/mp4")},
            headers=auth_headers,
        ).json()
    job = _wait(client, auth_headers, f"/api/video-import-jobs/{payload['job_id']}")
    assert job["status"] == "completed", job
    video_id = payload["source_video_id"]
    with session_scope() as session:
        video = session.get(SourceVideo, video_id)
        video.duration_seconds = 1.2
        video.width = 320
        video.height = 240
    clip = client.post("/api/clips", json={"source_video_id": video_id, "title": "Klip Phase 9", "start_time": 0.0, "end_time": 1.2}, headers=auth_headers)
    assert clip.status_code == 201, clip.text
    body = clip.json()
    patched = client.patch(f"/api/clips/{body['id']}", json={"aspect_ratio": "16:9"}, headers=auth_headers)
    assert patched.status_code == 200, patched.text
    return {"project_id": project["id"], "video_id": video_id, "clip_id": body["id"]}


def _make_music(tmp_path: Path) -> bytes:
    target = tmp_path / "music.wav"
    result = subprocess.run(
        [str(FFMPEG), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=2", str(target)],
        capture_output=True, timeout=60, shell=False,
    )
    assert result.returncode == 0, result.stderr[-300:]
    return target.read_bytes()


def _make_logo(tmp_path: Path) -> bytes:
    import cv2
    import numpy as np

    target = tmp_path / "logo.png"
    image = np.zeros((40, 80, 4), dtype=np.uint8)
    image[:, :, 3] = 255
    image[:, :, 2] = 255
    assert cv2.imwrite(str(target), image)
    return target.read_bytes()


def test_music_and_asset_library(client, auth_headers, tmp_path):
    if not FFMPEG.exists():
        pytest.skip("FFmpeg project tidak tersedia")
    uploaded = client.post("/api/music", files={"file": ("musik.wav", _make_music(tmp_path), "audio/wav")}, headers=auth_headers)
    assert uploaded.status_code == 201, uploaded.text
    track = uploaded.json()
    assert track["duration_seconds"] and track["duration_seconds"] > 1.0 and track["title"] == "musik"
    assert client.get("/api/music", headers=auth_headers).json()["items"][0]["id"] == track["id"]
    assert client.get(f"/api/music/{track['id']}/file", headers=auth_headers).status_code == 200
    bad = client.post("/api/music", files={"file": ("catatan.txt", b"halo", "text/plain")}, headers=auth_headers)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"
    broken = client.post("/api/music", files={"file": ("rusak.mp3", b"bukan audio", "audio/mpeg")}, headers=auth_headers)
    assert broken.status_code == 422 and broken.json()["error"]["code"] == "INVALID_AUDIO_FILE"

    asset = client.post("/api/assets", files={"file": ("logo.png", _make_logo(tmp_path), "image/png")}, headers=auth_headers)
    assert asset.status_code == 201, asset.text
    logo = asset.json()
    assert logo["width"] == 80 and logo["height"] == 40 and logo["kind"] == "image"
    assert client.get(f"/api/assets/{logo['id']}/file", headers=auth_headers).status_code == 200
    bad_image = client.post("/api/assets", files={"file": ("logo.svg", b"<svg/>", "image/svg+xml")}, headers=auth_headers)
    assert bad_image.status_code == 422

    assert client.delete(f"/api/assets/{logo['id']}", headers=auth_headers).status_code == 204
    assert client.delete(f"/api/music/{track['id']}", headers=auth_headers).status_code == 204
    assert client.get(f"/api/music/{track['id']}/file", headers=auth_headers).status_code == 404


def test_clip_phase9_patch_validation(client, auth_headers, seeded, tmp_path):
    if not FFMPEG.exists():
        pytest.skip("FFmpeg project tidak tersedia")
    clip_id = seeded["clip_id"]
    missing_music = client.patch(f"/api/clips/{clip_id}", json={"audio_profile": {"music_id": "a" * 32}}, headers=auth_headers)
    assert missing_music.status_code == 422 and missing_music.json()["error"]["code"] == "MUSIC_NOT_FOUND"
    empty_headline = client.patch(f"/api/clips/{clip_id}", json={"headline": {"enabled": True, "text": " "}}, headers=auth_headers)
    assert empty_headline.status_code == 422 and empty_headline.json()["error"]["code"] == "HEADLINE_TEXT_REQUIRED"
    no_asset = client.patch(f"/api/clips/{clip_id}", json={"watermark": {"enabled": True}}, headers=auth_headers)
    assert no_asset.status_code == 422 and no_asset.json()["error"]["code"] == "WATERMARK_ASSET_REQUIRED"

    asset = client.post("/api/assets", files={"file": ("logo.png", _make_logo(tmp_path), "image/png")}, headers=auth_headers).json()
    music = client.post("/api/music", files={"file": ("musik.wav", _make_music(tmp_path), "audio/wav")}, headers=auth_headers).json()
    patched = client.patch(f"/api/clips/{clip_id}", json={
        "audio_profile": {"normalize": True, "target_lufs": -16.0, "fade_in": 0.2, "fade_out": 0.2, "music_id": music["id"], "music_volume_db": -20.0, "music_ducking": True, "music_loop": True},
        "headline": {"enabled": True, "text": "Hook Utama", "uppercase": True},
        "watermark": {"enabled": True, "asset_id": asset["id"], "position": "top-left", "opacity": 0.6, "width_percent": 20, "margin_percent": 5},
        "progress_bar": {"enabled": True, "color": "#00ff00", "height": 12, "position": "top"},
    }, headers=auth_headers)
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["audio_profile"]["music_id"] == music["id"] and body["audio_profile"]["target_lufs"] == -16.0
    assert body["headline"]["text"] == "Hook Utama" and body["watermark"]["asset_id"] == asset["id"]
    assert body["progress_bar"]["color"] == "#00FF00"


def _render_and_wait(client, headers, clip_id, payload):
    response = client.post(f"/api/clips/{clip_id}/render", json=payload, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    jobs = body.get("jobs") or [body]
    finished = []
    for job in jobs:
        final = _wait(client, headers, f"/api/render/jobs/{job['id']}")
        assert final["status"] == "completed", final
        finished.append(final)
    return finished


def test_render_with_audio_overlay_cover_and_variants(client, auth_headers, seeded, tmp_path):
    if not (FFMPEG.exists() and FFPROBE.exists()):
        pytest.skip("FFmpeg project tidak tersedia")
    clip_id = seeded["clip_id"]
    asset = client.post("/api/assets", files={"file": ("logo.png", _make_logo(tmp_path), "image/png")}, headers=auth_headers).json()
    music = client.post("/api/music", files={"file": ("musik.wav", _make_music(tmp_path), "audio/wav")}, headers=auth_headers).json()
    patched = client.patch(f"/api/clips/{clip_id}", json={
        "audio_profile": {"normalize": True, "target_lufs": -16.0, "fade_in": 0.2, "fade_out": 0.2, "music_id": music["id"], "music_volume_db": -20.0, "music_ducking": True, "music_loop": True},
        "headline": {"enabled": True, "text": "Hook Utama", "uppercase": True},
        "watermark": {"enabled": True, "asset_id": asset["id"], "position": "bottom-right", "opacity": 0.7, "width_percent": 20, "margin_percent": 5},
        "progress_bar": {"enabled": True, "color": "#00FF00", "height": 12, "position": "bottom"},
    }, headers=auth_headers)
    assert patched.status_code == 200, patched.text

    full = _render_and_wait(client, auth_headers, clip_id, {"preset": "landscape"})[0]
    output = full["output"]
    assert (output["width"], output["height"]) == (1920, 1080)
    assert output["cover_path"] and Path(output["cover_path"]).is_file()
    cover = client.get(f"/api/render/outputs/{output['id']}/cover", headers=auth_headers)
    assert cover.status_code == 200 and cover.headers["content-type"].startswith("image/jpeg")
    probe = subprocess.run(
        [str(FFPROBE), "-v", "error", "-show_entries", "stream=codec_type,width,height", "-of", "json", output["file_path"]],
        capture_output=True, text=True, timeout=60, shell=False,
    )
    streams = json.loads(probe.stdout)["streams"]
    assert any(s["codec_type"] == "audio" for s in streams)
    assert any(s["codec_type"] == "video" and s["width"] == 1920 and s["height"] == 1080 for s in streams)

    variants = _render_and_wait(client, auth_headers, clip_id, {"variants": ["tiktok", "square"]})
    assert len(variants) == 2
    assert variants[0]["output_filename"].endswith("-tiktok.mp4") and variants[1]["output_filename"].endswith("-square.mp4")
    assert (variants[0]["output"]["width"], variants[0]["output"]["height"]) == (1080, 1920)
    assert (variants[1]["output"]["width"], variants[1]["output"]["height"]) == (1080, 1080)
    assert variants[0]["batch_id"] == variants[1]["batch_id"]

    low = _render_and_wait(client, auth_headers, clip_id, {"preset": "landscape", "quality": "720p"})[0]
    assert (low["output"]["width"], low["output"]["height"]) == (1280, 720) and low["quality"] == "720p"

    # Hapus output juga menghapus cover.
    assert client.delete(f"/api/render/outputs/{output['id']}", headers=auth_headers).status_code == 204
    assert not Path(output["cover_path"]).exists()
    assert client.get(f"/api/render/outputs/{output['id']}/cover", headers=auth_headers).status_code == 404


def test_render_music_deleted_fails_clearly(client, auth_headers, seeded, tmp_path):
    if not (FFMPEG.exists() and FFPROBE.exists()):
        pytest.skip("FFmpeg project tidak tersedia")
    clip_id = seeded["clip_id"]
    music = client.post("/api/music", files={"file": ("musik.wav", _make_music(tmp_path), "audio/wav")}, headers=auth_headers).json()
    assert client.patch(f"/api/clips/{clip_id}", json={"audio_profile": {"music_id": music["id"]}}, headers=auth_headers).status_code == 200
    assert client.delete(f"/api/music/{music['id']}", headers=auth_headers).status_code == 204
    response = client.post(f"/api/clips/{clip_id}/render", json={"preset": "landscape"}, headers=auth_headers)
    job = _wait(client, auth_headers, f"/api/render/jobs/{response.json()['id']}")
    assert job["status"] == "failed" and job["error_code"] == "AUDIO_ASSET_MISSING"


def test_render_variants_and_quality_validation(client, auth_headers, seeded):
    clip_id = seeded["clip_id"]
    bad_variant = client.post(f"/api/clips/{clip_id}/render", json={"variants": ["disco"]}, headers=auth_headers)
    assert bad_variant.status_code == 422 and bad_variant.json()["error"]["code"] == "INVALID_VARIANTS"
    duplicate = client.post(f"/api/clips/{clip_id}/render", json={"variants": ["tiktok", "tiktok"]}, headers=auth_headers)
    assert duplicate.status_code == 422 and duplicate.json()["error"]["code"] == "INVALID_VARIANTS"
    empty = client.post(f"/api/clips/{clip_id}/render", json={"variants": []}, headers=auth_headers)
    assert empty.status_code == 422 and empty.json()["error"]["code"] == "INVALID_VARIANTS"
    bad_quality = client.post(f"/api/clips/{clip_id}/render", json={"preset": "landscape", "quality": "4k"}, headers=auth_headers)
    assert bad_quality.status_code == 422 and bad_quality.json()["error"]["code"] == "INVALID_QUALITY"


def test_naming_pattern_applied_to_default_filename(client, auth_headers, seeded):
    pattern = "{project}-{title}-{preset}-{date}"
    saved = client.put("/api/settings/preferences", json={"key": "render_naming_pattern", "value": pattern}, headers=auth_headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()["items"]["render_naming_pattern"] == pattern
    invalid = client.put("/api/settings/preferences", json={"key": "render_naming_pattern", "value": "{judul}"}, headers=auth_headers)
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_NAMING_PATTERN"

    from app.storage.db import session_scope
    from app.storage.models import Clip, Project

    with session_scope() as session:
        clip = session.get(Clip, seeded["clip_id"])
        project = session.get(Project, seeded["project_id"])
        from app.rendering.service import default_output_filename

        name = default_output_filename(clip, "landscape", pattern, project.name)
        assert name.startswith("phase-9-test-klip-phase-9-landscape-")
        assert name.endswith(".mp4")


# ------------------------------------------------------------------ AI copy


class _FakeCopyManager:
    handler = None
    available = True

    def __init__(self, settings=None):
        pass

    def config_from_values(self, provider, model=None, base_url=None, api_key=None, temperature=0.4, max_tokens=None, timeout_seconds=None):
        return SimpleNamespace(provider="ollama", model=model or "fake-model", base_url="http://127.0.0.1:1", api_key=None, temperature=temperature, max_tokens=max_tokens)

    async def health(self, **kwargs):
        return SimpleNamespace(available=type(self).available, provider="ollama", model=kwargs.get("model"), message="ok" if type(self).available else "down", latency_ms=1.0)

    async def complete(self, prompt, system=None, *, json_mode=False, **kwargs):
        return SimpleNamespace(text=type(self).handler(prompt), provider="ollama", model=kwargs.get("model"))


@pytest.fixture()
def fake_copy(monkeypatch):
    _FakeCopyManager.available = True
    _FakeCopyManager.handler = lambda prompt: json.dumps({
        "titles": ["Judul Satu", "Judul Dua", "Judul Satu"],
        "hooks": ["Hook pembuka singkat"],
        "description": "Deskripsi  klip.",
        "hashtags": ["#fyp", "viral", "fyp", "tag yang terlalu panjang sekali melebihi batas"],
        "cta": "Ikuti untuk part 2",
    })
    monkeypatch.setattr("app.ai.copywriting.AIProviderManager", _FakeCopyManager)
    return _FakeCopyManager


def test_ai_copy_success_and_persistence(client, auth_headers, seeded, fake_copy):
    response = client.post(f"/api/clips/{seeded['clip_id']}/ai-copy", json={"platform": "tiktok", "language": "id"}, headers=auth_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["platform"] == "tiktok" and body["language"] == "id" and body["provider"] == "ollama"
    result = body["result"]
    assert result["titles"] == ["Judul Satu", "Judul Dua"]
    assert result["hashtags"] == ["fyp", "viral", "tagyangterlalupanjangsekalimel"]
    assert result["description"] == "Deskripsi klip."
    stored = client.get(f"/api/clips/{seeded['clip_id']}", headers=auth_headers).json()
    assert stored["ai_copy"]["result"]["titles"] == ["Judul Satu", "Judul Dua"]


def test_ai_copy_invalid_json_repair_and_failure(client, auth_headers, seeded, fake_copy):
    calls = {"count": 0}

    def broken(prompt):
        calls["count"] += 1
        return "bukan json"

    fake_copy.handler = broken
    response = client.post(f"/api/clips/{seeded['clip_id']}/ai-copy", json={}, headers=auth_headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "AI_COPY_INVALID"
    assert calls["count"] == 2  # 1 panggilan awal + 1 repair

    fake_copy.available = False
    down = client.post(f"/api/clips/{seeded['clip_id']}/ai-copy", json={}, headers=auth_headers)
    assert down.status_code == 503 and down.json()["error"]["code"] == "AI_COPY_UNAVAILABLE"
