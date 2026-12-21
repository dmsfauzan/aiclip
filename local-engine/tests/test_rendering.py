from __future__ import annotations

import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.core.errors import AppError, ValidationAppError
from app.core.jobs import JobRegistry, JobStatus
from app.rendering.ass import ass_colour, ass_time, build_ass, escape_ass_text
from app.rendering.builder import RenderSpec, build_command
from app.rendering.crop_expr import build_axis_expression, prepare_crop_keys, simplify_keyframes
from app.rendering.presets import PRESETS, presets_to_list, resolve_preset
from app.rendering.runner import _parse_progress_line, _render_sync
from app.rendering.service import normalize_output_filename, slugify

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FFMPEG = PROJECT_ROOT / ".tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
FFPROBE = PROJECT_ROOT / ".tools" / "ffmpeg" / "bin" / "ffprobe.exe"


# ------------------------------------------------------------------ presets


def test_preset_resolution_and_validation():
    tiktok = resolve_preset("9:16")
    assert (tiktok.key, tiktok.width, tiktok.height) == ("tiktok", 1080, 1920)
    assert resolve_preset("1:1").key == "square"
    assert resolve_preset("16:9", "landscape").width == 1920
    with pytest.raises(ValidationAppError) as exc:
        resolve_preset("9:16", "square")
    assert exc.value.code == "PRESET_ASPECT_MISMATCH"
    with pytest.raises(ValidationAppError) as exc:
        resolve_preset("9:16", "cinema")
    assert exc.value.code == "INVALID_PRESET"
    listed = presets_to_list()
    assert [p["key"] for p in listed] == ["tiktok", "square", "landscape"]
    assert set(PRESETS) == {"tiktok", "square", "landscape"}


# ------------------------------------------------------------------ ASS subtitle


def test_ass_colours_and_time():
    # #FF0000 → BGR 0000FF, opaque → alpha 00
    assert ass_colour("#FF0000") == "&H000000FF"
    assert ass_colour("#00FF00", 1.0) == "&H0000FF00"
    # opacity 0.5 → alpha 0x80
    assert ass_colour("#000000", 0.5) == "&H80000000"
    # opacity 0 → transparan penuh
    assert ass_colour("#FFFFFF", 0.0) == "&HFFFFFFFF"
    assert ass_colour("bukan-hex") == "&H00FFFFFF"
    assert ass_time(0) == "0:00:00.00"
    assert ass_time(1.5) == "0:00:01.50"
    assert ass_time(3661.239) == "1:01:01.24"


def test_ass_escape_and_build():
    assert escape_ass_text("a{b}c\\d\ne") == "a\\{b\\}c\\\\d\\Ne"
    captions = [
        {"start_time": 0.0, "end_time": 1.5, "text": "halo {dunia}"},
        {"start_time": 1.5, "end_time": 3.0, "text": "baris satu\nbaris dua"},
        {"start_time": 3.0, "end_time": 3.0, "text": "durasi nol dilewati"},
        {"start_time": 3.0, "end_time": 4.0, "text": "   "},
    ]
    style = {
        "font_family": "Impact", "font_size": 72, "bold": True, "uppercase": True, "text_color": "#FF0000",
        "outline_color": "#00FF00", "outline_width": 4, "background_color": "#0000FF", "background_opacity": 0.5,
        "position": "top", "margin_v": 10,
    }
    ass = build_ass(captions, style, 1080, 1920)
    assert "PlayResX: 1080" in ass and "PlayResY: 1920" in ass
    style_line = next(line for line in ass.splitlines() if line.startswith("Style: Default,"))
    fields = style_line.split(",", 1)[1].split(",")
    # Setelah "Style: Default," → Fontname, Fontsize, Primary, Secondary, Outline, Back, Bold, ..., BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
    assert fields[0] == "Impact" and fields[1] == "72"
    assert fields[2] == "&H000000FF"  # teks merah
    assert fields[4] == "&H0000FF00"  # outline hijau
    assert fields[5] == "&H80FF0000"  # background biru, alpha 0x80 (opacity 0.5)
    assert fields[6] == "-1"  # bold
    # BorderStyle 3 (box) aktif karena background opacity > 0; padding box = 12% font size; shadow 0; alignment 8 (atas)
    assert fields[14] == "3" and fields[15] == str(max(4, round(72 * 0.12))) and fields[16] == "0" and fields[17] == "8"
    assert fields[20] == str(int(round(1920 * 0.10)))  # MarginV 10%
    dialogues = [line for line in ass.splitlines() if line.startswith("Dialogue:")]
    assert len(dialogues) == 2
    assert "0:00:00.00,0:00:01.50,Default,,0,0,0,,HALO \\{DUNIA\\}" in dialogues[0]
    assert dialogues[1].endswith("BARIS SATU\\NBARIS DUA")


def test_ass_without_background_and_middle_alignment():
    style = {"position": "middle", "background_opacity": 0.0, "bold": False, "outline_width": 5, "font_size": 40}
    ass = build_ass([{"start_time": 0, "end_time": 1, "text": "Teks"}], style, 1080, 1080)
    fields = next(line for line in ass.splitlines() if line.startswith("Style: Default,")).split(",", 1)[1].split(",")
    assert fields[6] == "0"  # tidak bold
    assert fields[14] == "1" and fields[15] == "5"  # outline biasa, tebal 5
    assert fields[17] == "5"  # tengah
    assert fields[20] == "108"  # MarginV 10% dari 1080


def test_ass_empty_captions_still_valid():
    ass = build_ass([], None, 1080, 1920)
    assert "[Events]" in ass and "Dialogue:" not in ass
    assert "PlayResY: 1920" in ass


# ------------------------------------------------------------------ crop expression


def test_simplify_keyframes_reduces_linear_and_keeps_shape():
    linear = [{"time": i * 0.5, "x": 100 + i * 20, "y": 10} for i in range(11)]
    simplified = simplify_keyframes(linear, tolerance=3.0)
    assert len(simplified) == 2
    assert simplified[0]["time"] == 0.0 and simplified[-1]["x"] == 100 + 200
    spike = [{"time": 0.0, "x": 0, "y": 0}, {"time": 1.0, "x": 0, "y": 80}, {"time": 2.0, "x": 0, "y": 0}]
    kept = simplify_keyframes(spike, tolerance=3.0)
    assert [k["time"] for k in kept] == [0.0, 1.0, 2.0]
    assert len(simplify_keyframes(spike[:2])) == 2


def test_prepare_crop_keys_limits_count():
    many = [{"time": i * 0.1, "x": (i * 37) % 500, "y": (i * 53) % 200} for i in range(400)]
    prepared = prepare_crop_keys(many, tolerance=1.0, limit=40)
    assert len(prepared) <= 40
    assert prepared == sorted(prepared, key=lambda k: k["time"])


def test_build_axis_expression_constant_and_piecewise():
    assert build_axis_expression([{"time": 0, "x": 656, "y": 0}], "x", 1312) == "656"
    assert build_axis_expression([{"time": 0, "x": 99999, "y": 0}], "x", 1312) == "1312"
    assert build_axis_expression([], "x", 1312) == "0"
    expr = build_axis_expression([{"time": 0.0, "x": 100, "y": 0}, {"time": 2.0, "x": 300, "y": 0}], "x", 1312)
    assert expr == "min(max(if(lt(t,2),(100+(200)*(t-0)/2),300),0),1312)"
    three = build_axis_expression(
        [{"time": 0.0, "x": 0, "y": 0}, {"time": 1.0, "x": 100, "y": 0}, {"time": 2.0, "x": 100, "y": 0}], "x", 500,
    )
    assert three == "min(max(if(lt(t,1),(0+(100)*(t-0)/1),if(lt(t,2),(100+(0)*(t-1)/1),100)),0),500)"


# ------------------------------------------------------------------ builder


def _spec(tmp_path: Path, *, has_audio: bool = True, preset_key: str = "tiktok") -> RenderSpec:
    return RenderSpec(
        source_path=tmp_path / "src.mp4", workdir=tmp_path, output_temp=tmp_path / "render.mp4", ass_filename="captions.ass",
        start_time=2.5, duration=12.0, preset=PRESETS[preset_key], crop_w=608, crop_h=1080,
        crop_x_expr="if(lt(t,2),(100+(50)*(t-0)/2),150)", crop_y_expr="0", has_audio=has_audio, crf=21, x264_preset="veryfast", audio_bitrate="192k",
    )


def test_build_command_with_audio(tmp_path):
    args = build_command("ffmpeg.exe", _spec(tmp_path))
    assert isinstance(args, list) and all(isinstance(a, str) for a in args)
    assert args[0] == "ffmpeg.exe" and "-y" in args
    ss_index = args.index("-ss")
    assert args[ss_index + 1] == "2.500" and args[args.index("-t") + 1] == "12.000"
    assert args[args.index("-t") + 2] == "-i" and args[args.index("-i") + 1] == str(tmp_path / "src.mp4")
    graph = args[args.index("-filter_complex") + 1]
    assert graph.startswith("[0:v]crop=608:1080:x='if(lt(t,2),(100+(50)*(t-0)/2),150)':y='0'")
    assert "scale=1080:1920:flags=lanczos,setsar=1[vbase];[vbase]subtitles=captions.ass[v]" in graph
    assert "[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a]" in graph
    assert args[args.index("-c:v") + 1] == "libx264"
    assert args[args.index("-preset") + 1] == "veryfast"
    assert args[args.index("-crf") + 1] == "21"
    assert args[args.index("-pix_fmt") + 1] == "yuv420p"
    assert args[args.index("-c:a") + 1] == "aac" and args[args.index("-b:a") + 1] == "192k"
    assert args[args.index("-movflags") + 1] == "+faststart"
    assert args[args.index("-progress") + 1] == "pipe:1"
    assert args[-1] == str(tmp_path / "render.mp4")
    assert "anullsrc" not in args


def test_build_command_silent_video_uses_anullsrc(tmp_path):
    args = build_command("ffmpeg.exe", _spec(tmp_path, has_audio=False))
    assert "anullsrc=channel_layout=stereo:sample_rate=48000" in args
    assert "[1:a]" in args[args.index("-filter_complex") + 1]
    assert "[0:a]" not in args[args.index("-filter_complex") + 1]
    assert args.index("anullsrc=channel_layout=stereo:sample_rate=48000") < args.index("-filter_complex")


def test_build_command_square_and_landscape_dimensions(tmp_path):
    square = build_command("ffmpeg.exe", _spec(tmp_path, preset_key="square"))
    assert "scale=1080:1080:flags=lanczos" in square[square.index("-filter_complex") + 1]
    landscape = build_command("ffmpeg.exe", _spec(tmp_path, preset_key="landscape"))
    assert "scale=1920:1080:flags=lanczos" in landscape[landscape.index("-filter_complex") + 1]


# ------------------------------------------------------------------ filenames


def test_slug_and_filename_sanitization(tmp_path):
    assert slugify("Hook Pertama: Rahasia Sukses!") == "hook-pertama-rahasia-sukses"
    assert slugify("!!!") == "clip"
    from app.storage.models import Clip

    clip = Clip(title="Hook Pertama: Rahasia Sukses!", aspect_ratio="9:16")
    assert normalize_output_filename(None, clip, "tiktok") == "hook-pertama-rahasia-sukses-tiktok.mp4"
    assert normalize_output_filename("../../evil.mp4", clip, "tiktok") == "evil.mp4"
    assert normalize_output_filename("Hasil Uji", clip, "square") == "Hasil Uji.mp4"
    assert normalize_output_filename("video.mov", clip, "square") == "video.mp4"
    assert normalize_output_filename("   ", clip, "tiktok") == "hook-pertama-rahasia-sukses-tiktok.mp4"


# ------------------------------------------------------------------ progress parser & runner (fake process)


def test_parse_progress_line():
    assert _parse_progress_line("out_time_us=1500000") == ("time", 1.5)
    assert _parse_progress_line("out_time_ms=2000000") == ("time", 2.0)
    assert _parse_progress_line("out_time=00:00:03.250000") == ("time", 3.25)
    assert _parse_progress_line("progress=end") == ("end", 1.0)
    assert _parse_progress_line("progress=continue") is None
    assert _parse_progress_line("frame=120") is None
    assert _parse_progress_line("out_time_us=abc") is None


class _FakePopen:
    lines: list[str] = []
    exit_code: int = 0
    create_output: bool = False
    stderr_text: str = ""
    instances: list["_FakePopen"] = []

    def __init__(self, args, cwd=None, stdout=None, stderr=None, text=None, encoding=None, errors=None, shell=None):
        self.args = args
        self.lines = list(type(self).lines)
        self.returncode = None
        self.terminated = False
        self.killed = False
        self.stdout = self
        if type(self).stderr_text and stderr is not None:
            stderr.write(type(self).stderr_text)
        if type(self).create_output:
            Path(args[-1]).write_bytes(b"x" * 4096)
        type(self).instances.append(self)

    def __iter__(self):
        return iter(self.lines)

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = type(self).exit_code
        return self.returncode

    def poll(self):
        return self.returncode

    def close(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def communicate(self, input=None, timeout=None):
        return "", ""


def _snapshot(tmp_path: Path, duration: float = 2.0) -> dict:
    spec = RenderSpec(
        source_path=tmp_path / "src.mp4", workdir=tmp_path, output_temp=tmp_path / "render.mp4", ass_filename="captions.ass",
        start_time=0.0, duration=duration, preset=PRESETS["tiktok"], crop_w=608, crop_h=1080, crop_x_expr="0", crop_y_expr="0", has_audio=True,
    )
    return {"spec": spec, "workdir": tmp_path, "duration": duration, "output_filename": "x.mp4", "preset": PRESETS["tiktok"]}


@pytest.fixture()
def fake_ffmpeg(monkeypatch):
    import app.rendering.runner as runner

    _FakePopen.lines = ["out_time_us=500000\n", "progress=continue\n", "out_time_us=1000000\n", "progress=continue\n", "out_time_us=2000000\n", "progress=end\n"]
    _FakePopen.exit_code = 0
    _FakePopen.create_output = False
    _FakePopen.stderr_text = ""
    _FakePopen.instances = []
    monkeypatch.setattr(runner.subprocess, "Popen", _FakePopen)
    return _FakePopen


def test_render_sync_records_progress_and_cancels(client, tmp_path, fake_ffmpeg):
    registry = JobRegistry()
    job = registry.create("render", "test")
    registry.cancel(job.id)
    _render_sync(job.id, registry, _snapshot(tmp_path, duration=2.0))
    assert registry.get(job.id).status is JobStatus.cancelled
    assert fake_ffmpeg.instances and fake_ffmpeg.instances[0].terminated


def test_render_sync_progress_updates(client, tmp_path, fake_ffmpeg):
    # Progres diuji pada jalur yang berhenti di verifikasi output (tanpa baris RenderJob di DB)
    registry = JobRegistry()
    job = registry.create("render", "test")
    registry.mark_processing(job.id, "x")
    fake_ffmpeg.create_output = True
    with pytest.raises(AppError) as exc:
        _render_sync(job.id, registry, _snapshot(tmp_path, duration=2.0))
    assert exc.value.code == "RENDER_OUTPUT_INVALID"  # lolos loop progres, berhenti di ffprobe
    current = registry.get(job.id)
    assert current.progress >= 90.0
    assert "Merender" in current.message


def test_render_sync_ffmpeg_failure_raises_with_stderr(client, tmp_path, fake_ffmpeg):
    fake_ffmpeg.exit_code = 1
    fake_ffmpeg.stderr_text = "Unknown encoder 'libx264'"
    registry = JobRegistry()
    job = registry.create("render", "test")
    with pytest.raises(AppError) as exc:
        _render_sync(job.id, registry, _snapshot(tmp_path))
    assert exc.value.code == "FFMPEG_FAILED"
    assert "libx264" in exc.value.details["stderr"]


def test_render_sync_missing_output_and_invalid_probe(client, tmp_path, fake_ffmpeg, monkeypatch):
    import app.rendering.runner as runner

    fake_ffmpeg.create_output = False
    registry = JobRegistry()
    job = registry.create("render", "test")
    with pytest.raises(AppError) as exc:
        _render_sync(job.id, registry, _snapshot(tmp_path))
    assert exc.value.code == "RENDER_OUTPUT_INVALID"

    # Output ada tapi resolusi salah → RENDER_OUTPUT_INVALID
    fake_ffmpeg.create_output = True
    monkeypatch.setattr(runner, "_probe_output", lambda ffprobe, path: {"width": 1920, "height": 1080, "duration": 2.0, "size": 4096})
    with pytest.raises(AppError) as exc:
        _render_sync(job.id, registry, _snapshot(tmp_path))
    assert exc.value.code == "RENDER_OUTPUT_INVALID"
    assert "tidak sesuai preset" in exc.value.message


def test_render_sync_timeout(client, tmp_path, fake_ffmpeg, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "render_timeout_seconds", -1)
    registry = JobRegistry()
    job = registry.create("render", "test")
    with pytest.raises(AppError) as exc:
        _render_sync(job.id, registry, _snapshot(tmp_path))
    assert exc.value.code == "RENDER_TIMEOUT"
    assert fake_ffmpeg.instances[0].terminated


# ------------------------------------------------------------------ API + FFmpeg integration


def _wait_import(client, headers, job_id, timeout=40.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/video-import-jobs/{job_id}", headers=headers).json()
        if job["status"] in {"completed", "failed"}:
            return job
        time.sleep(0.15)
    raise AssertionError("Import tidak selesai")


def _wait_render(client, headers, render_job_id, timeout=120.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/render/jobs/{render_job_id}", headers=headers).json()
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.25)
    raise AssertionError(f"Render {render_job_id} tidak selesai tepat waktu")


def _upload_video(client, headers, project_id, path: Path, name: str = "sample.mp4") -> str:
    with path.open("rb") as handle:
        payload = client.post(f"/api/projects/{project_id}/videos/upload", files={"file": (name, handle, "video/mp4")}, headers=headers).json()
    assert _wait_import(client, headers, payload["job_id"])["status"] == "completed"
    return payload["source_video_id"]


def _probe(path: Path) -> dict:
    result = subprocess.run([str(FFPROBE), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], capture_output=True, text=True, timeout=60, shell=False)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.fixture()
def render_ctx(client, auth_headers, sample_video, tmp_path):
    if not FFMPEG.exists() or not FFPROBE.exists():
        pytest.skip("FFmpeg project tidak tersedia")
    project = client.post("/api/projects", json={"name": "Render Test"}, headers=auth_headers).json()
    video_id = _upload_video(client, auth_headers, project["id"], sample_video)
    clip = client.post("/api/clips", json={"source_video_id": video_id, "title": "Hook Pertama: Rahasia Sukses!", "start_time": 0, "end_time": 1.2}, headers=auth_headers).json()
    captions = client.put(
        f"/api/clips/{clip['id']}/captions",
        json={"items": [
            {"start_time": 0.0, "end_time": 0.55, "text": "Halo semua"},
            {"start_time": 0.6, "end_time": 1.1, "text": "Uji render subtitle"},
        ]},
        headers=auth_headers,
    )
    assert captions.status_code == 200
    styled = client.patch(
        f"/api/clips/{clip['id']}",
        json={"caption_style": {"font_size": 64, "text_color": "#FFE600", "background_color": "#000000", "background_opacity": 0.45, "position": "bottom", "outline_width": 4}},
        headers=auth_headers,
    )
    assert styled.status_code == 200
    # Rencana crop face beranimasi: keyframe bergerak dari x=0 ke x=186 (maks) pada video 320×240
    from app.storage.db import session_scope
    from app.storage.models import Clip

    face_plan = {
        "mode": "face", "aspect_ratio": "9:16", "source_width": 320, "source_height": 240,
        "crop_width": 134, "crop_height": 240, "faces_found": 3, "frames_analyzed": 3, "sample_fps": 2.0,
        "fallback_reason": None, "detector": "haar",
        "keyframes": [{"time": 0.0, "x": 0, "y": 0}, {"time": 0.6, "x": 100, "y": 0}, {"time": 1.2, "x": 186, "y": 0}],
    }
    with session_scope() as session:
        row = session.get(Clip, clip["id"])
        row.crop_data = face_plan
        row.crop_mode = "face"
    return {"project": project, "video_id": video_id, "clip": client.get(f"/api/clips/{clip['id']}", headers=auth_headers).json(), "output_dir": tmp_path / "output"}


def test_render_presets_endpoint(client, auth_headers):
    body = client.get("/api/render/presets", headers=auth_headers).json()
    assert [p["key"] for p in body["presets"]] == ["tiktok", "square", "landscape"]
    assert body["encoding"]["video_codec"] == "libx264" and body["encoding"]["container"] == "mp4"
    assert body["max_batch"] == 20 and body["encoding"]["faststart"] is True


def test_render_validation_errors(client, auth_headers, render_ctx):
    clip_id = render_ctx["clip"]["id"]
    mismatch = client.post(f"/api/clips/{clip_id}/render", json={"preset": "square"}, headers=auth_headers)
    assert mismatch.status_code == 422 and mismatch.json()["error"]["code"] == "PRESET_ASPECT_MISMATCH"
    invalid = client.post(f"/api/clips/{clip_id}/render", json={"preset": "cinema"}, headers=auth_headers)
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_PRESET"
    missing = client.post("/api/clips/" + "a" * 32 + "/render", json={}, headers=auth_headers)
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "CLIP_NOT_FOUND"
    batch_empty = client.post("/api/render/batch", json={"items": []}, headers=auth_headers)
    assert batch_empty.status_code == 422
    batch_large = client.post("/api/render/batch", json={"items": [{"clip_id": clip_id} for _ in range(21)]}, headers=auth_headers)
    assert batch_large.status_code == 422
    assert client.get("/api/render/jobs/" + "b" * 32, headers=auth_headers).status_code == 404


def test_render_clip_end_to_end_and_outputs(client, auth_headers, render_ctx):
    from tests.conftest import TEST_TOKEN

    clip = render_ctx["clip"]
    started = client.post(f"/api/clips/{clip['id']}/render", json={"filename": "Hasil Uji"}, headers=auth_headers)
    assert started.status_code == 200, started.text
    job = started.json()
    assert job["status"] == "pending" and job["output_filename"] == "Hasil Uji.mp4" and job["preset"] == "tiktok"

    # Clip yang sama masih aktif → 409
    duplicate = client.post(f"/api/clips/{clip['id']}/render", json={}, headers=auth_headers)
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "RENDER_ALREADY_ACTIVE"

    done = _wait_render(client, auth_headers, job["id"])
    assert done["status"] == "completed", done
    assert done["progress"] == 100.0 and done["started_at"] and done["finished_at"]

    registry_job = client.get(f"/api/jobs/{job['id']}", headers=auth_headers).json()
    assert registry_job["status"] == "completed"
    assert registry_job["result"]["output"]["width"] == 1080 and registry_job["result"]["output"]["height"] == 1920

    output = done["output"]
    assert output is not None
    output_path = Path(output["file_path"])
    assert output_path.is_file() and output_path.parent == render_ctx["output_dir"].resolve()
    assert output_path.name == "Hasil Uji.mp4"
    probe = _probe(output_path)
    video_stream = next(s for s in probe["streams"] if s["codec_type"] == "video")
    audio_stream = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    assert (video_stream["width"], video_stream["height"]) == (1080, 1920)
    assert video_stream["codec_name"] == "h264" and video_stream["pix_fmt"] == "yuv420p"
    assert audio_stream["codec_name"] == "aac"
    assert 0.6 <= float(probe["format"]["duration"]) <= 2.0
    assert output["duration_seconds"] and output["file_size_bytes"] > 10_000

    # Putar (Range) & unduh; token query diizinkan untuk endpoint media output
    inline = client.get(f"/api/render/outputs/{output['id']}/file", headers=auth_headers)
    assert inline.status_code == 200 and inline.headers["content-type"].startswith("video/mp4")
    ranged = client.get(f"/api/render/outputs/{output['id']}/file", headers={**auth_headers, "Range": "bytes=0-99"})
    assert ranged.status_code == 206 and len(ranged.content) == 100
    assert client.get(f"/api/render/outputs/{output['id']}/file?token={TEST_TOKEN}").status_code == 200
    download = client.get(f"/api/render/outputs/{output['id']}/download", headers=auth_headers)
    assert download.status_code == 200 and "attachment" in download.headers["content-disposition"]

    # Nama sama → file unik berikutnya
    second = client.post(f"/api/clips/{clip['id']}/render", json={"filename": "Hasil Uji"}, headers=auth_headers).json()
    done2 = _wait_render(client, auth_headers, second["id"])
    assert done2["status"] == "completed", done2
    assert Path(done2["output"]["file_path"]).name == "Hasil Uji-2.mp4"
    assert output_path.is_file()

    listed = client.get("/api/render/jobs", headers=auth_headers).json()["items"]
    assert {item["id"] for item in listed} >= {job["id"], second["id"]}
    assert all(item["clip_title"] == clip["title"] and item["project_name"] == "Render Test" for item in listed)
    filtered = client.get(f"/api/render/jobs?clip_id={clip['id']}&status=completed", headers=auth_headers).json()["items"]
    assert len(filtered) == 2

    # Hapus output → file hilang, baris hilang; riwayat job tetap
    assert client.delete(f"/api/render/outputs/{output['id']}", headers=auth_headers).status_code == 204
    assert not output_path.exists()
    assert client.get(f"/api/render/outputs/{output['id']}/file", headers=auth_headers).status_code == 404
    after_delete = client.get(f"/api/render/jobs/{job['id']}", headers=auth_headers).json()
    assert after_delete["status"] == "completed" and after_delete["output"] is None

    # Hapus riwayat → file tetap ada
    second_path = Path(done2["output"]["file_path"])
    assert client.delete(f"/api/render/jobs/{second['id']}", headers=auth_headers).status_code == 204
    assert client.get(f"/api/render/jobs/{second['id']}", headers=auth_headers).status_code == 404
    assert second_path.is_file()


def test_render_traversal_filename_stays_in_output(client, auth_headers, render_ctx):
    clip = render_ctx["clip"]
    job = client.post(f"/api/clips/{clip['id']}/render", json={"filename": "../../evil.mp4"}, headers=auth_headers).json()
    assert job["output_filename"] == "evil.mp4"
    done = _wait_render(client, auth_headers, job["id"])
    assert done["status"] == "completed", done
    path = Path(done["output"]["file_path"])
    assert path.parent == render_ctx["output_dir"].resolve() and path.name == "evil.mp4"


def test_render_batch_cancel_pending_and_delete_rules(client, auth_headers, render_ctx):
    clip = render_ctx["clip"]
    second_clip = client.post("/api/clips", json={"source_video_id": render_ctx["video_id"], "title": "Clip Kedua", "start_time": 0, "end_time": 1.0}, headers=auth_headers).json()
    third_clip = client.post("/api/clips", json={"source_video_id": render_ctx["video_id"], "title": "Clip Ketiga", "start_time": 0, "end_time": 1.0}, headers=auth_headers).json()

    dup = client.post("/api/render/batch", json={"items": [{"clip_id": clip["id"]}, {"clip_id": clip["id"]}]}, headers=auth_headers)
    assert dup.status_code == 422 and dup.json()["error"]["code"] == "DUPLICATE_CLIP_IN_BATCH"

    batch = client.post("/api/render/batch", json={"items": [{"clip_id": clip["id"]}, {"clip_id": second_clip["id"]}, {"clip_id": third_clip["id"]}]}, headers=auth_headers)
    assert batch.status_code == 200, batch.text
    body = batch.json()
    assert body["batch_id"] and len(body["jobs"]) == 3
    first, second, third = body["jobs"]
    assert all(j["status"] == "pending" and j["batch_id"] == body["batch_id"] for j in body["jobs"])
    assert first["output_filename"] == "hook-pertama-rahasia-sukses-tiktok.mp4"
    assert second["output_filename"] == "clip-kedua-tiktok.mp4"
    # Posisi antrean naik berurutan (job pertama mungkin sudah diambil worker saat respons dibuat)
    positions = [j["queue_position"] for j in body["jobs"]]
    assert None not in positions and positions == sorted(positions) and len(set(positions)) == 3

    # Job aktif tidak bisa dihapus riwayatnya
    active_delete = client.delete(f"/api/render/jobs/{second['id']}", headers=auth_headers)
    assert active_delete.status_code == 409 and active_delete.json()["error"]["code"] == "RENDER_JOB_ACTIVE"

    # Cancel job ketiga yang masih menunggu di antrean
    cancelled = client.post(f"/api/render/jobs/{third['id']}/cancel", headers=auth_headers)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"

    done_first = _wait_render(client, auth_headers, first["id"])
    done_second = _wait_render(client, auth_headers, second["id"])
    assert done_first["status"] == "completed" and done_second["status"] == "completed"
    assert done_first["output_filename"] == "hook-pertama-rahasia-sukses-tiktok.mp4"

    third_after = client.get(f"/api/render/jobs/{third['id']}", headers=auth_headers).json()
    assert third_after["status"] == "cancelled" and third_after["output"] is None
    assert client.post(f"/api/render/jobs/{third['id']}/cancel", headers=auth_headers).json()["status"] == "cancelled"
    assert client.post(f"/api/render/jobs/{first['id']}/cancel", headers=auth_headers).json()["status"] == "completed"


def test_render_silent_video_adds_silent_audio_track(client, auth_headers, tmp_path):
    if not FFMPEG.exists():
        pytest.skip("FFmpeg project tidak tersedia")
    silent = tmp_path / "silent.mp4"
    subprocess.run([str(FFMPEG), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(silent)], check=True, timeout=60, shell=False)
    project = client.post("/api/projects", json={"name": "Silent Render"}, headers=auth_headers).json()
    video_id = _upload_video(client, auth_headers, project["id"], silent, "silent.mp4")
    video = client.get(f"/api/videos/{video_id}", headers=auth_headers).json()
    assert video["has_audio"] is False
    clip = client.post("/api/clips", json={"source_video_id": video_id, "title": "Tanpa Audio", "start_time": 0, "end_time": 1.0}, headers=auth_headers).json()
    # Ubah rasio clip ke 1:1 agar preset square cocok, lalu render
    assert client.patch(f"/api/clips/{clip['id']}", json={"aspect_ratio": "1:1"}, headers=auth_headers).status_code == 200
    job = client.post(f"/api/clips/{clip['id']}/render", json={"preset": "square"}, headers=auth_headers).json()
    done = _wait_render(client, auth_headers, job["id"])
    assert done["status"] == "completed", done
    probe = _probe(Path(done["output"]["file_path"]))
    streams = {s["codec_type"] for s in probe["streams"]}
    assert {"video", "audio"} <= streams
    video_stream = next(s for s in probe["streams"] if s["codec_type"] == "video")
    assert (video_stream["width"], video_stream["height"]) == (1080, 1080)


def test_recover_stale_render_jobs_marks_failed(client, auth_headers, render_ctx):
    from app.rendering.service import recover_stale_render_jobs
    from app.storage.db import session_scope
    from app.storage.models import Clip, Project, RenderJob, SourceVideo

    clip_id = render_ctx["clip"]["id"]
    with session_scope() as session:
        clip = session.get(Clip, clip_id)
        stale = RenderJob(clip_id=clip_id, status="processing", progress=40.0, preset="tiktok", output_filename="stale.mp4", message="Merender…")
        pending = RenderJob(clip_id=clip_id, status="pending", progress=0.0, preset="tiktok", output_filename="pending.mp4")
        done = RenderJob(clip_id=clip_id, status="completed", progress=100.0, preset="tiktok", output_filename="done.mp4")
        session.add_all([stale, pending, done])
        session.flush()
        ids = (stale.id, pending.id, done.id)
    assert recover_stale_render_jobs() >= 2
    with session_scope() as session:
        stale_row, pending_row, done_row = (session.get(RenderJob, i) for i in ids)
        assert stale_row.status == "failed" and stale_row.error_code == "ENGINE_RESTARTED" and stale_row.finished_at is not None
        assert pending_row.status == "failed" and pending_row.error_code == "ENGINE_RESTARTED"
        assert done_row.status == "completed"
