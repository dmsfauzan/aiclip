from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.clips.captions import (
    adjust_captions_for_range,
    generate_captions,
    merge_caption_items,
    parse_subtitles,
    serialize_srt,
    serialize_vtt,
    split_caption,
    validate_captions,
)
from app.core.errors import AppError, ValidationAppError
from app.core.jobs import JobRegistry, JobStatus
from app.rendering.presets import PRESETS

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FFPROBE = PROJECT_ROOT / ".tools" / "ffmpeg" / "bin" / "ffprobe.exe"


# ------------------------------------------------------------------ unit: captions + words


def test_generate_captions_maps_transcript_words():
    segments = [(0.0, 10.0, "satu dua tiga empat lima enam tujuh delapan sembilan sepuluh")]
    words = [(i * 1.0, i * 1.0 + 0.8, f"w{i + 1}") for i in range(10)]
    captions = generate_captions(segments, 0.0, 10.0, max_words=5, words=words)
    assert len(captions) == 2
    first = captions[0]
    assert first["words"], "caption pertama harus punya kata"
    assert all(0.0 <= w["start_time"] <= w["end_time"] <= first["end_time"] + 0.001 for w in first["words"])
    assert " ".join(w["word"] for w in first["words"]).startswith("w1")
    # Rentang klip mulai 2 dtk â†’ kata digeser relatif terhadap awal klip
    shifted = generate_captions([(0.0, 6.0, "a b c d e f")], 2.0, 6.0, max_words=4, words=[(2.0, 2.5, "a"), (3.0, 3.5, "b"), (4.2, 4.7, "c"), (5.0, 5.8, "d")])
    assert shifted[0]["words"][0]["start_time"] == 0.0
    assert all(0.0 <= w["start_time"] <= 4.0 for w in shifted[0]["words"])


def test_adjust_captions_shifts_words():
    items = [{"start_time": 0.0, "end_time": 4.0, "text": "a b", "words": [{"start_time": 0.0, "end_time": 1.0, "word": "a"}, {"start_time": 1.0, "end_time": 2.0, "word": "b"}], "edited": False}]
    shifted = adjust_captions_for_range(items, old_start=10.0, new_start=12.0, new_duration=25.0)
    assert shifted[0]["start_time"] == 0.0 and shifted[0]["end_time"] == 2.0
    assert shifted[0]["words"][0]["start_time"] == 0.0 and shifted[0]["words"][0]["end_time"] == 0.0
    forward = adjust_captions_for_range(items, old_start=10.0, new_start=8.0, new_duration=25.0)
    assert forward[0]["words"][1]["start_time"] == 3.0


def test_split_caption_with_words_and_text_only():
    item = {
        "start_time": 0.0, "end_time": 4.0, "text": "Halo semua ini uji coba",
        "words": [
            {"start_time": 0.0, "end_time": 0.8, "word": "Halo"}, {"start_time": 0.8, "end_time": 1.6, "word": "semua"},
            {"start_time": 2.2, "end_time": 2.9, "word": "ini"}, {"start_time": 2.9, "end_time": 3.8, "word": "uji"},
        ],
    }
    left, right = split_caption(item, 2.0)
    assert left["text"] == "Halo semua" and right["text"] == "ini uji"
    assert left["end_time"] == 2.0 and right["start_time"] == 2.0 and left["edited"] and right["edited"]
    assert len(left["words"]) == 2 and len(right["words"]) == 2
    no_words = {"start_time": 0.0, "end_time": 4.0, "text": "satu dua tiga empat"}
    left2, right2 = split_caption(no_words, 2.0)
    assert left2["text"] == "satu dua" and right2["text"] == "tiga empat"
    with pytest.raises(ValidationAppError) as exc:
        split_caption(item, 0.01)
    assert exc.value.code == "INVALID_SPLIT_TIME"
    with pytest.raises(ValidationAppError) as exc:
        split_caption({"start_time": 0, "end_time": 2, "text": "tunggal"}, 1.0)
    assert exc.value.code == "CAPTION_TOO_SHORT"


def test_merge_caption_items_adjacent_rules():
    a = {"start_time": 0.0, "end_time": 2.0, "text": "Halo semua", "words": [{"start_time": 0.0, "end_time": 0.9, "word": "Halo"}, {"start_time": 0.9, "end_time": 2.0, "word": "semua"}]}
    b = {"start_time": 2.0, "end_time": 4.0, "text": "apa kabar", "words": [{"start_time": 2.0, "end_time": 3.0, "word": "apa"}, {"start_time": 3.0, "end_time": 4.0, "word": "kabar"}]}
    merged = merge_caption_items(a, b)
    assert merged["text"] == "Halo semua apa kabar" and merged["start_time"] == 0.0 and merged["end_time"] == 4.0
    assert len(merged["words"]) == 4 and merged["edited"] is True
    edited = {**b, "text": "diubah manual"}
    assert merge_caption_items(a, edited)["words"] == []  # teks tidak cocok dengan kata â†’ kata dibuang
    overlap = {**b, "start_time": 1.0}
    with pytest.raises(ValidationAppError) as exc:
        merge_caption_items(a, overlap)
    assert exc.value.code == "CAPTION_OVERLAP"


def test_srt_vtt_serialize_and_parse_roundtrip():
    items = [{"start_time": 0.0, "end_time": 2.35, "text": "Halo semua"}, {"start_time": 2.35, "end_time": 65.5, "text": "Baris kedua"}]
    srt = serialize_srt(items)
    assert "00:00:00,000 --> 00:00:02,350" in srt and "00:01:05,500" in srt
    parsed = parse_subtitles(srt)
    assert [(c["start_time"], c["end_time"], c["text"]) for c in parsed] == [(0.0, 2.35, "Halo semua"), (2.35, 65.5, "Baris kedua")]
    vtt = serialize_vtt(items)
    assert vtt.startswith("WEBVTT") and "00:00:00.000 --> 00:00:02.350" in vtt
    assert parse_subtitles(vtt) == parsed
    # VTT dengan cue id + setting + tag HTML
    vtt2 = "WEBVTT\n\nNOTE komentar\n\ncue-1\n00:00:01.000 --> 00:00:03.000 align:start\n<i>Miring</i>\nlanjut\n"
    parsed2 = parse_subtitles(vtt2)
    assert parsed2 == [{"start_time": 1.0, "end_time": 3.0, "text": "Miring lanjut"}]


def test_parse_subtitles_invalid():
    for bad in ("", "   ", "teks tanpa cue", "1\n00:00:05,000 --> 00:00:02,000\nmundur\n", "1\n99:99:99,000 --> 00:00:02,000\nrusak\n"):
        with pytest.raises(ValidationAppError):
            parse_subtitles(bad)


# ------------------------------------------------------------------ unit: ASS caption modes


def _ass_captions():
    return [{"start_time": 0.0, "end_time": 4.0, "text": "Halo semua", "words": [
        {"start_time": 0.0, "end_time": 1.0, "word": "Halo"}, {"start_time": 1.0, "end_time": 2.0, "word": "semua"},
        {"start_time": 2.0, "end_time": 3.0, "word": "kawan"}, {"start_time": 3.0, "end_time": 4.0, "word": "semua"},
    ]}]


def test_ass_word_highlight_and_karaoke_modes():
    from app.rendering.ass import build_ass

    style = {"text_color": "#FFFFFF", "highlight_color": "#FFE600", "uppercase": False}
    normal = build_ass(_ass_captions(), style, 1080, 1920, caption_mode="normal")
    assert normal.count("Dialogue:") == 1
    highlight = build_ass(_ass_captions(), style, 1080, 1920, caption_mode="word_highlight")
    events = [line for line in highlight.splitlines() if line.startswith("Dialogue:")]
    assert len(events) == 4
    # highlight #FFE600 â†’ BGR 00E6FF; kata aktif dibungkus override \c lalu dikembalikan ke putih
    assert "{\\c&H00E6FF&}Halo{\\c&HFFFFFF&} semua kawan semua" in events[0]
    assert "Halo semua {\\c&H00E6FF&}kawan{\\c&HFFFFFF&} semua" in events[2]
    assert events[1].split(",")[1] == "0:00:01.00" and events[1].split(",")[2] == "0:00:02.00"
    karaoke = build_ass(_ass_captions(), style, 1080, 1920, caption_mode="karaoke")
    k_events = [line for line in karaoke.splitlines() if line.startswith("Dialogue:")]
    assert len(k_events) == 4
    texts = [line.rsplit(",,", 1)[1] for line in k_events]
    assert texts == ["Halo", "Halo semua", "Halo semua kawan", "Halo semua kawan semua"]
    # Tanpa data kata â†’ fallback ke caption biasa
    plain = build_ass([{"start_time": 0, "end_time": 2, "text": "Tanpa kata"}], style, 1080, 1920, caption_mode="word_highlight")
    assert plain.count("Dialogue:") == 1


# ------------------------------------------------------------------ API integration helpers


def _wait(client, headers, url, timeout=90.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(url, headers=headers).json()
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.2)
    raise AssertionError(f"Job {url} tidak selesai")


@pytest.fixture()
def seeded(client, auth_headers, sample_video):
    """Video 120 dtk (metadata) + transkrip 24 segmen Ã— 5 dtk dengan word timestamps + 1 kandidat (10â€“40 dtk)."""
    from app.storage.db import session_scope
    from app.storage.models import ClipCandidate, SourceVideo, Transcript, TranscriptSegment, TranscriptWord

    project = client.post("/api/projects", json={"name": "Phase 8 Test"}, headers=auth_headers).json()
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
        video.duration_seconds = 120.0
        video.width = 1920
        video.height = 1080
        transcript = Transcript(source_video_id=video_id, model_name="tiny", language="id", language_probability=0.99, status="completed")
        session.add(transcript)
        session.flush()
        for i in range(24):
            segment = TranscriptSegment(
                transcript_id=transcript.id, segment_index=i, start_time=i * 5.0, end_time=(i + 1) * 5.0,
                text=f"segmen {i} berisi kalimat pendek untuk caption",
            )
            for w in range(3):
                segment.words.append(TranscriptWord(word_index=w, word=f"s{i}w{w}", start_time=i * 5.0 + w * 1.6 + 0.1, end_time=i * 5.0 + w * 1.6 + 1.4, probability=0.9))
            session.add(segment)
        candidate = ClipCandidate(
            project_id=project["id"], source_video_id=video_id, transcript_id=transcript.id,
            title="Kandidat Utama", start_time=10.0, end_time=40.0, duration=30.0,
            hook="Hook", reason="Alasan", score=80.0, transcript_text="isi", target_duration_preset="30-60", provider="ollama", model="test",
        )
        session.add(candidate)
        session.flush()
        return {"project_id": project["id"], "video_id": video_id, "candidate_id": candidate.id, "transcript_id": transcript.id}


def _clip_from_candidate(client, headers, seeded):
    response = client.post(f"/api/clips/from-candidate/{seeded['candidate_id']}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_transcript_words_endpoint_and_clip_words(client, auth_headers, seeded):
    body = client.get(f"/api/videos/{seeded['video_id']}/transcript/words", headers=auth_headers).json()
    assert body["available"] is True and len(body["words"]) == 72
    assert body["words"][0]["word"] == "s0w0" and "probability" in body["words"][0]
    transcript = client.get(f"/api/videos/{seeded['video_id']}/transcription", headers=auth_headers).json()["transcript"]
    assert transcript["word_timestamp_count"] == 72
    assert transcript["segments"][0]["words"][0]["word"] == "s0w0"

    clip = _clip_from_candidate(client, auth_headers, seeded)
    assert clip["caption_mode"] == "normal" and clip["caption_template_id"] is None
    first = clip["captions"][0]
    assert first["words"], "caption otomatis dari transkrip ber-word harus punya kata"
    assert first["words"][0]["start_time"] >= 0.0 and first["words"][0]["word"].startswith("s2w")
    assert clip["caption_style"]["highlight_color"] == "#FFE600"


def test_caption_templates_crud(client, auth_headers):
    listed = client.get("/api/caption-templates", headers=auth_headers).json()
    assert len(listed["items"]) == 6 and all(t["is_builtin"] for t in listed["items"])
    assert "word_highlight" in listed["modes"] and "karaoke" in listed["modes"]
    builtin = listed["items"][0]
    assert builtin["style"]["highlight_color"] == "#FFE600"

    created = client.post("/api/caption-templates", json={"name": "Template Saya", "mode": "karaoke", "style": {"font_family": "Impact", "font_size": 70, "highlight_color": "#00e5ff"}}, headers=auth_headers)
    assert created.status_code == 201, created.text
    template = created.json()
    assert template["is_builtin"] is False and template["mode"] == "karaoke" and template["style"]["font_family"] == "Impact"
    patched = client.patch(f"/api/caption-templates/{template['id']}", json={"name": "Template Baru", "mode": "word_highlight"}, headers=auth_headers).json()
    assert patched["name"] == "Template Baru" and patched["mode"] == "word_highlight"
    builtin_patch = client.patch(f"/api/caption-templates/{builtin['id']}", json={"name": "Diubah", "mode": "karaoke"}, headers=auth_headers).json()
    assert builtin_patch["name"] == builtin["name"] and builtin_patch["mode"] == "karaoke"
    assert client.delete(f"/api/caption-templates/{template['id']}", headers=auth_headers).status_code == 204
    blocked = client.delete(f"/api/caption-templates/{builtin['id']}", headers=auth_headers)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "TEMPLATE_BUILTIN"
    assert client.patch(f"/api/caption-templates/{template['id']}", json={"mode": "normal"}, headers=auth_headers).status_code == 404


def test_caption_mode_patch_and_template_assignment(client, auth_headers, seeded):
    clip = _clip_from_candidate(client, auth_headers, seeded)
    templates = client.get("/api/caption-templates", headers=auth_headers).json()["items"]
    karaoke = next(t for t in templates if t["mode"] == "karaoke")
    response = client.patch(
        f"/api/clips/{clip['id']}",
        json={"caption_mode": "karaoke", "caption_template_id": karaoke["id"], "caption_style": {**karaoke["style"]}},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["caption_mode"] == "karaoke" and body["caption_template_id"] == karaoke["id"]
    assert body["caption_style"]["highlight_color"] == karaoke["style"]["highlight_color"]
    invalid = client.patch(f"/api/clips/{clip['id']}", json={"caption_mode": "disco"}, headers=auth_headers)
    assert invalid.status_code == 422
    missing = client.patch(f"/api/clips/{clip['id']}", json={"caption_template_id": "tidak-ada"}, headers=auth_headers)
    assert missing.status_code == 404


def test_split_and_merge_captions_api(client, auth_headers, seeded):
    clip = _clip_from_candidate(client, auth_headers, seeded)
    first = clip["captions"][0]
    split = client.post(f"/api/clips/{clip['id']}/captions/{first['id']}/split", json={"split_time": 2.5}, headers=auth_headers)
    assert split.status_code == 200, split.text
    body = split.json()
    assert len(body["captions"]) == len(clip["captions"]) + 1
    left, right = body["captions"][0], body["captions"][1]
    assert left["start_time"] == 0.0 and left["end_time"] == 2.5 and right["start_time"] == 2.5 and right["end_time"] == 5.0
    assert left["text"] and right["text"] and left["edited"] and right["edited"]
    assert left["words"] or right["words"]
    edge = client.post(f"/api/clips/{clip['id']}/captions/{left['id']}/split", json={"split_time": 0.01}, headers=auth_headers)
    assert edge.status_code == 422 and edge.json()["error"]["code"] == "INVALID_SPLIT_TIME"
    assert client.post(f"/api/clips/{clip['id']}/captions/{'a' * 32}/split", json={"split_time": 1.0}, headers=auth_headers).status_code == 404

    merged = client.post(f"/api/clips/{clip['id']}/captions/merge", json={"caption_ids": [left["id"], right["id"]]}, headers=auth_headers)
    assert merged.status_code == 200, merged.text
    merged_body = merged.json()
    assert len(merged_body["captions"]) == len(clip["captions"])
    assert merged_body["captions"][0]["start_time"] == 0.0 and merged_body["captions"][0]["end_time"] == 5.0
    ids = [c["id"] for c in merged_body["captions"]]
    not_adjacent = client.post(f"/api/clips/{clip['id']}/captions/merge", json={"caption_ids": [ids[0], ids[3]]}, headers=auth_headers)
    assert not_adjacent.status_code == 422 and not_adjacent.json()["error"]["code"] == "CAPTIONS_NOT_ADJACENT"
    missing = client.post(f"/api/clips/{clip['id']}/captions/merge", json={"caption_ids": [ids[0], "x" * 32]}, headers=auth_headers)
    assert missing.status_code == 404


def test_export_captions_srt_vtt(client, auth_headers, seeded):
    clip = _clip_from_candidate(client, auth_headers, seeded)
    srt = client.get(f"/api/clips/{clip['id']}/captions/export?format=srt", headers=auth_headers)
    assert srt.status_code == 200 and "attachment" in srt.headers["content-disposition"]
    assert ".srt" in srt.headers["content-disposition"] and "-->" in srt.text and "00:00:00,000 --> 00:00:05,000" in srt.text
    vtt = client.get(f"/api/clips/{clip['id']}/captions/export?format=vtt", headers=auth_headers)
    assert vtt.status_code == 200 and vtt.text.startswith("WEBVTT") and "00:00:00.000 --> 00:00:05.000" in vtt.text
    bad = client.get(f"/api/clips/{clip['id']}/captions/export?format=ass", headers=auth_headers)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "INVALID_SUBTITLE_FORMAT"


SRT_SAMPLE = "1\n00:00:00,000 --> 00:00:02,000\nHalo dari SRT\n\n2\n00:00:02,500 --> 00:00:04,000\nCue kedua\n"


def test_import_captions_preview_apply_append_and_errors(client, auth_headers, seeded):
    clip = _clip_from_candidate(client, auth_headers, seeded)
    clip_id = clip["id"]
    preview = client.post(f"/api/clips/{clip_id}/captions/import?mode=replace&apply=false", files={"file": ("sub.srt", SRT_SAMPLE.encode(), "application/x-subrip")}, headers=auth_headers)
    assert preview.status_code == 200, preview.text
    assert preview.json()["dry_run"] is True and preview.json()["count"] == 2 and preview.json()["total_after_apply"] == 2
    assert len(client.get(f"/api/clips/{clip_id}", headers=auth_headers).json()["captions"]) == len(clip["captions"])  # belum berubah

    applied = client.post(f"/api/clips/{clip_id}/captions/import?mode=replace&apply=true", files={"file": ("sub.srt", SRT_SAMPLE.encode(), "application/x-subrip")}, headers=auth_headers)
    assert applied.status_code == 200, applied.text
    captions = applied.json()["clip"]["captions"]
    assert [c["text"] for c in captions] == ["Halo dari SRT", "Cue kedua"] and all(c["edited"] for c in captions)

    appended = client.post(f"/api/clips/{clip_id}/captions/import?mode=append&apply=true", files={"file": ("sub2.srt", b"1\n00:00:04,000 --> 00:00:06,000\nCue tambahan\n", "application/x-subrip")}, headers=auth_headers)
    assert appended.status_code == 200, appended.text
    assert [c["text"] for c in appended.json()["clip"]["captions"]] == ["Halo dari SRT", "Cue kedua", "Cue tambahan"]
    overlap = client.post(f"/api/clips/{clip_id}/captions/import?mode=append&apply=true", files={"file": ("sub3.srt", SRT_SAMPLE.encode(), "application/x-subrip")}, headers=auth_headers)
    assert overlap.status_code == 422 and overlap.json()["error"]["code"] == "INVALID_CAPTIONS"

    outside = client.post(f"/api/clips/{clip_id}/captions/import?apply=false", files={"file": ("x.srt", b"1\n00:00:50,000 --> 00:00:52,000\nterlalu jauh\n", "application/x-subrip")}, headers=auth_headers)
    assert outside.status_code == 422 and outside.json()["error"]["code"] == "SUBTITLE_OUTSIDE_CLIP"
    bad_ext = client.post(f"/api/clips/{clip_id}/captions/import?apply=false", files={"file": ("x.txt", b"halo", "text/plain")}, headers=auth_headers)
    assert bad_ext.status_code == 422 and bad_ext.json()["error"]["code"] == "INVALID_SUBTITLE_FILE"
    bad_time = client.post(f"/api/clips/{clip_id}/captions/import?apply=false", files={"file": ("x.srt", b"1\n00:00:05,000 --> 00:00:02,000\nmundur\n", "application/x-subrip")}, headers=auth_headers)
    assert bad_time.status_code == 422 and bad_time.json()["error"]["code"] == "INVALID_SUBTITLE_TIMESTAMP"

    # Subtitle dengan waktu absolut video (klip mulai 10 dtk) â†’ dikonversi relatif
    absolute = client.post(f"/api/clips/{clip_id}/captions/import?mode=replace&apply=true", files={"file": ("abs.srt", b"1\n00:00:32,000 --> 00:00:34,000\nAbsolut satu\n\n2\n00:00:35,000 --> 00:00:36,000\nAbsolut dua\n", "application/x-subrip")}, headers=auth_headers)
    assert absolute.status_code == 200, absolute.text
    converted = absolute.json()["clip"]["captions"]
    assert [(c["start_time"], c["end_time"], c["text"]) for c in converted] == [(22.0, 24.0, "Absolut satu"), (25.0, 26.0, "Absolut dua")]


def test_waveform_and_timeline_frames(client, auth_headers, seeded):
    waveform = client.get(f"/api/videos/{seeded['video_id']}/waveform", headers=auth_headers)
    assert waveform.status_code == 200, waveform.text
    body = waveform.json()
    assert body["duration"] > 0 and 0 < len(body["peaks"]) <= 400 and all(0.0 <= p <= 1.0 for p in body["peaks"])
    frames = client.get(f"/api/videos/{seeded['video_id']}/timeline-frames?start=0&end=1.2&count=4", headers=auth_headers)
    assert frames.status_code == 200, frames.text
    payload = frames.json()
    assert 2 <= len(payload["frames"]) <= 4
    assert all(frame["image"].startswith("data:image/jpeg;base64,") for frame in payload["frames"])
    assert payload["frames"][0]["time"] < payload["frames"][-1]["time"]
    bad = client.get(f"/api/videos/{seeded['video_id']}/timeline-frames?start=5&end=5&count=4", headers=auth_headers)
    assert bad.status_code == 422
    assert client.get("/api/videos/" + "a" * 32 + "/waveform", headers=auth_headers).status_code == 404


def test_preview_render_flow_and_cleanup(client, auth_headers, sample_video):
    if not FFPROBE.exists():
        pytest.skip("FFprobe project tidak tersedia")
    from app.rendering import service as render_service
    from app.storage.db import session_scope
    from app.storage.models import RenderJob

    # Pakai klip pendek 0â€“1,2 dtk agar media nyata ikut terekstrak
    project = client.post("/api/projects", json={"name": "Preview Test"}, headers=auth_headers).json()
    with sample_video.open("rb") as handle:
        upload = client.post(f"/api/projects/{project['id']}/videos/upload", files={"file": ("sample.mp4", handle, "video/mp4")}, headers=auth_headers).json()
    assert _wait(client, auth_headers, f"/api/video-import-jobs/{upload['job_id']}")["status"] == "completed"
    short_clip = client.post("/api/clips", json={"source_video_id": upload["source_video_id"], "title": "Preview Clip", "start_time": 0, "end_time": 1.2}, headers=auth_headers).json()
    started = client.post(f"/api/clips/{short_clip['id']}/preview-render", json={}, headers=auth_headers)
    assert started.status_code == 200, started.text
    job = started.json()
    assert job["preview_only"] is True and job["preview_expires_at"] and job["estimated_seconds"] and job["estimated_output_bytes"]
    assert job["output_filename"].endswith("-preview.mp4")

    done = _wait(client, auth_headers, f"/api/render/jobs/{job['id']}")
    assert done["status"] == "completed", done
    assert done["preview_only"] is True and done["render_speed"] and done["render_speed"] > 0
    output = done["output"]
    path = Path(output["file_path"])
    assert path.is_file() and path.name == "preview.mp4" and "previews" in str(path)
    assert (output["width"], output["height"]) == (270, 480)
    assert not any(p.name.endswith("preview.mp4") for p in (client.app.state.settings.output_path).glob("*"))
    inline = client.get(f"/api/render/outputs/{output['id']}/file", headers=auth_headers)
    assert inline.status_code == 200
    preview_get = client.get(f"/api/render/previews/{job['id']}", headers=auth_headers)
    assert preview_get.status_code == 200 and preview_get.json()["id"] == job["id"]
    listed = client.get(f"/api/render/jobs?clip_id={short_clip['id']}", headers=auth_headers).json()["items"]
    assert listed[0]["preview_only"] is True

    # TTL lewat â†’ cleanup_expired_previews menghapus file + baris job
    from datetime import datetime, timedelta, timezone

    with session_scope() as session:
        row = session.get(RenderJob, job["id"])
        row.preview_expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    removed = render_service.cleanup_expired_previews()
    assert removed >= 1
    assert not path.exists()
    assert client.get(f"/api/render/jobs/{job['id']}", headers=auth_headers).status_code == 404

    # Delete preview job secara eksplisit
    second = client.post(f"/api/clips/{short_clip['id']}/preview-render", json={}, headers=auth_headers).json()
    done2 = _wait(client, auth_headers, f"/api/render/jobs/{second['id']}")
    assert done2["status"] == "completed", done2
    second_path = Path(done2["output"]["file_path"])
    assert client.delete(f"/api/render/previews/{second['id']}", headers=auth_headers).status_code == 204
    assert not second_path.exists()
    final_job = client.post(f"/api/clips/{short_clip['id']}/render", json={"filename": "final-check"}, headers=auth_headers).json()
    assert final_job["preview_only"] is False and final_job["estimated_seconds"] and final_job["estimated_output_bytes"]
    final_done = _wait(client, auth_headers, f"/api/render/jobs/{final_job['id']}")
    assert final_done["status"] == "completed" and final_done["render_speed"] > 0
    assert client.delete(f"/api/render/previews/{final_job['id']}", headers=auth_headers).status_code == 422  # bukan preview


# ------------------------------------------------------------------ AI: model list, fallback, auto pipeline


class _FakeManager:
    calls: list[dict] = []
    handler = None
    primary_down = False
    fallback_models: set[str] = set()

    def __init__(self, settings=None):
        pass

    def config_from_values(self, provider, model=None, base_url=None, api_key=None, temperature=0.4, max_tokens=None, timeout_seconds=None):
        from app.core.config import get_settings

        s = get_settings()
        if provider in {"ollama", "local_llm"}:
            return SimpleNamespace(provider="ollama", model=model or s.ollama_default_model, base_url=base_url or s.ollama_base_url, api_key=None, temperature=temperature, max_tokens=max_tokens)
        return SimpleNamespace(provider="9router", model=model or s.nine_router_default_model, base_url=base_url or s.nine_router_base_url, api_key=api_key or s.nine_router_api_key, temperature=temperature, max_tokens=max_tokens)

    async def health(self, **kwargs):
        model = kwargs.get("model")
        available = not (type(self).primary_down and model not in type(self).fallback_models)
        return SimpleNamespace(available=available, provider=kwargs.get("provider", "ollama"), model=model, message="ok" if available else "Provider utama tidak tersedia", latency_ms=1.0)

    async def complete(self, prompt, system=None, *, json_mode=False, **kwargs):
        type(self).calls.append({"prompt": prompt, "model": kwargs.get("model")})
        text = type(self).handler(prompt, len(type(self).calls))
        return SimpleNamespace(text=text, provider=kwargs.get("provider", "ollama"), model=kwargs.get("model"))


@pytest.fixture()
def fake_ai(monkeypatch):
    _FakeManager.calls = []
    _FakeManager.handler = lambda prompt, call: json.dumps({"candidates": []})
    _FakeManager.primary_down = False
    _FakeManager.fallback_models = set()
    monkeypatch.setattr("app.clip_detection.service.AIProviderManager", _FakeManager)
    return _FakeManager


def test_ai_providers_and_model_listing(client, auth_headers, monkeypatch):
    providers = client.get("/api/ai/providers", headers=auth_headers).json()
    assert [p["provider"] for p in providers["providers"]] == ["ollama", "9router"]
    assert providers["active"]["provider"] == "ollama" and "fallback" in providers

    import app.api.ai as ai_module

    class FakeResponse:
        def __init__(self, payload): self.payload = payload
        def raise_for_status(self): return None
        def json(self): return self.payload

    class FakeClient:
        payload: dict = {}
        def __init__(self, timeout=None, headers=None): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        async def get(self, url, headers=None):
            if "api/tags" in url:
                return FakeResponse({"models": [{"name": "qwen2.5:3b"}, {"name": "llama3.2:3b"}]})
            return FakeResponse({"data": [{"id": "gpt-4o-mini"}, {"id": "claude-x"}]})

    monkeypatch.setattr(ai_module.httpx, "AsyncClient", FakeClient)
    ollama = client.get("/api/ai/providers/ollama/models", headers=auth_headers).json()
    assert ollama["count"] == 2 and ollama["models"][0]["id"] == "qwen2.5:3b"

    no_key = client.get("/api/ai/providers/9router/models", headers=auth_headers)
    assert no_key.status_code == 422 and no_key.json()["error"]["code"] == "AI_API_KEY_MISSING"
    with_key = client.get("/api/ai/providers/9router/models?api_key=sk-test", headers=auth_headers).json()
    assert [m["id"] for m in with_key["models"]] == ["gpt-4o-mini", "claude-x"]
    invalid = client.get("/api/ai/providers/unknown/models", headers=auth_headers)
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_AI_PROVIDER"

    class FailingClient(FakeClient):
        async def get(self, url, headers=None):
            import httpx

            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(ai_module.httpx, "AsyncClient", FailingClient)
    failed = client.get("/api/ai/providers/ollama/models", headers=auth_headers)
    assert failed.status_code == 502 and failed.json()["error"]["code"] == "AI_MODELS_FETCH_FAILED"


def test_detection_falls_back_to_secondary_provider(client, auth_headers, seeded, fake_ai, monkeypatch):
    from app.clip_detection import service as detection_service
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "ai_fallback_enabled", True)
    monkeypatch.setattr(settings, "ai_fallback_provider", "ollama")
    # Provider utama tersimpan: ollama dengan model "primary-model" (dianggap down oleh FakeManager)
    client.put("/api/settings/ai", json={"provider": "ollama", "model": "primary-model", "base_url": "http://127.0.0.1:11434", "temperature": 0.3, "max_tokens": 900}, headers=auth_headers)
    fake_ai.primary_down = True
    fake_ai.fallback_models = {settings.ollama_default_model}
    fake_ai.handler = lambda prompt, call: json.dumps({"candidates": [
        {"title": "Dari Fallback", "hook": "h", "reason": "r", "score": 71, "segment_start_index": 0, "segment_end_index": 7},
        {"title": "Dari Fallback 2", "hook": "h", "reason": "r", "score": 61, "segment_start_index": 14, "segment_end_index": 19},
    ]})
    registry = JobRegistry()
    job = registry.create("clip_detection")
    options = detection_service.resolve_options("30-60", None, None, 5)
    saved = asyncio.run(detection_service.run_detection(seeded["video_id"], options, registry, job.id))
    assert registry.get(job.id).status is JobStatus.completed
    assert saved and saved[0]["model"] == settings.ollama_default_model and saved[0]["title"] == "Dari Fallback"
    assert all(call["model"] == settings.ollama_default_model for call in fake_ai.calls)

    # Tanpa fallback â†’ job gagal jelas
    monkeypatch.setattr(settings, "ai_fallback_enabled", False)
    registry2 = JobRegistry()
    job2 = registry2.create("clip_detection")
    with pytest.raises(AppError) as exc:
        asyncio.run(detection_service.run_detection(seeded["video_id"], options, registry2, job2.id))
    assert exc.value.code == "AI_PROVIDER_UNAVAILABLE"


def test_auto_pipeline_with_existing_transcript(client, auth_headers, seeded, fake_ai):
    fake_ai.handler = lambda prompt, call: json.dumps({"candidates": [
        {"title": "Pipeline A", "hook": "h", "reason": "r", "score": 85, "segment_start_index": 0, "segment_end_index": 7},
        {"title": "Pipeline B", "hook": "h", "reason": "r", "score": 70, "segment_start_index": 14, "segment_end_index": 19},
    ]})
    started = client.post(f"/api/videos/{seeded['video_id']}/auto-clip-pipeline", json={"target_duration_preset": "30-60", "create_top_clips": 1, "max_candidates": 5}, headers=auth_headers)
    assert started.status_code == 200, started.text
    assert started.json()["needs_transcription"] is False
    job = _wait(client, auth_headers, f"/api/auto-pipeline/jobs/{started.json()['job_id']}")
    assert job["status"] == "completed", job
    result = job["result"]
    assert result["transcribed"] is False and result["candidates"] == 2 and len(result["clip_ids"]) == 1
    assert result["detection_job_id"]
    clips = client.get(f"/api/clips?video_id={seeded['video_id']}", headers=auth_headers).json()["items"]
    created = next(c for c in clips if c["id"] == result["clip_ids"][0])
    assert created["title"] == "Pipeline A"
    # Kandidat kedua belum dibuat clip
    assert sum(1 for c in clips if c["candidate_id"] in set(result["candidate_ids"])) == 1
    status_alias = client.get(f"/api/auto-pipeline/jobs/{started.json()['job_id']}", headers=auth_headers)
    assert status_alias.status_code == 200 and status_alias.json()["id"] == job["id"]


def test_auto_pipeline_transcribes_first_then_creates_clips(client, auth_headers, fake_ai, sample_video, monkeypatch):
    """Video tanpa transkrip â†’ pipeline menjalankan transkripsi (fungsi di-mock) lalu deteksi + clip."""
    from app.clip_detection import pipeline as pipeline_module

    project = client.post("/api/projects", json={"name": "Pipeline Test"}, headers=auth_headers).json()
    with sample_video.open("rb") as handle:
        payload = client.post(f"/api/projects/{project['id']}/videos/upload", files={"file": ("sample.mp4", handle, "video/mp4")}, headers=auth_headers).json()
    assert _wait(client, auth_headers, f"/api/video-import-jobs/{payload['job_id']}")["status"] == "completed"
    video_id = payload["source_video_id"]
    from app.storage.db import session_scope
    from app.storage.models import SourceVideo

    with session_scope() as session:
        video = session.get(SourceVideo, video_id)
        video.duration_seconds = 100.0
        video.width = 1920
        video.height = 1080

    def fake_transcription(vid, model_name, language, jobs, job_id):
        from app.storage.db import session_scope as scope
        from app.storage.models import Transcript, TranscriptSegment

        jobs.mark_processing(job_id, "transkripsi palsu")
        jobs.update_progress(job_id, 50, "transkripsi palsu")
        with scope() as session:
            transcript = Transcript(source_video_id=vid, model_name=model_name, language="id", language_probability=0.9, status="completed")
            session.add(transcript)
            session.flush()
            for i in range(20):
                session.add(TranscriptSegment(transcript_id=transcript.id, segment_index=i, start_time=i * 5.0, end_time=(i + 1) * 5.0, text=f"kalimat {i} untuk pipeline"))
            return transcript.id

    monkeypatch.setattr(pipeline_module, "run_transcription", fake_transcription)
    fake_ai.handler = lambda prompt, call: json.dumps({"candidates": [
        {"title": "Hasil Transkrip", "hook": "h", "reason": "r", "score": 77, "segment_start_index": 0, "segment_end_index": 7},
    ]})
    started = client.post(f"/api/videos/{video_id}/auto-clip-pipeline", json={"target_duration_preset": "30-60", "create_top_clips": 2, "whisper_model": "tiny"}, headers=auth_headers)
    assert started.status_code == 200, started.text
    assert started.json()["needs_transcription"] is True
    job = _wait(client, auth_headers, f"/api/auto-pipeline/jobs/{started.json()['job_id']}")
    assert job["status"] == "completed", job
    result = job["result"]
    assert result["transcribed"] is True and result["transcription_job_id"] and result["detection_job_id"]
    assert result["candidates"] == 1 and len(result["clip_ids"]) == 1
    clips = client.get(f"/api/clips?video_id={video_id}", headers=auth_headers).json()["items"]
    assert clips and clips[0]["title"] == "Hasil Transkrip"


def test_auto_pipeline_failure_and_audio_validation(client, auth_headers, seeded, fake_ai):
    from app.storage.db import session_scope
    from app.storage.models import SourceVideo

    # Deteksi gagal (output AI bukan JSON) â†’ pipeline gagal, tidak ada clip dibuat
    fake_ai.handler = lambda prompt, call: "bukan json sama sekali"
    started = client.post(f"/api/videos/{seeded['video_id']}/auto-clip-pipeline", json={"target_duration_preset": "30-60", "create_top_clips": 2}, headers=auth_headers)
    job = _wait(client, auth_headers, f"/api/auto-pipeline/jobs/{started.json()['job_id']}")
    assert job["status"] == "failed" and job["error"]["code"] == "PIPELINE_DETECTION_FAILED"
    assert client.get(f"/api/clips?video_id={seeded['video_id']}", headers=auth_headers).json()["items"] == []

    # Video tanpa audio & tanpa transkrip â†’ 422 AUDIO_UNAVAILABLE
    project = client.post("/api/projects", json={"name": "No Audio Pipeline"}, headers=auth_headers).json()
    with session_scope() as session:
        video = SourceVideo(project_id=project["id"], original_filename="x.mp4", stored_path="data/uploads/x.mp4", source_type="upload", status="ready", audio_status="unavailable", has_audio=False)
        session.add(video)
        session.flush()
        missing_audio_video = video.id

    response = client.post(f"/api/videos/{missing_audio_video}/auto-clip-pipeline", json={}, headers=auth_headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "AUDIO_UNAVAILABLE"
    assert client.post("/api/videos/" + "a" * 32 + "/auto-clip-pipeline", json={}, headers=auth_headers).status_code == 404
    assert client.get("/api/auto-pipeline/jobs/" + "b" * 32, headers=auth_headers).status_code == 404


def test_estimate_render_seconds_uses_history(client, auth_headers, seeded):
    from app.rendering.service import estimate_render_seconds
    from app.storage.db import session_scope
    from app.storage.models import Clip, RenderJob

    clip_id = _clip_from_candidate(client, auth_headers, seeded)["id"]
    with session_scope() as session:
        # default 0.6x realtime â†’ 30 dtk / 0.6 = 50 dtk
        assert estimate_render_seconds(session, "tiktok", 30.0) == 50.0
        for speed in (1.5, 2.5):
            session.add(RenderJob(clip_id=clip_id, status="completed", progress=100.0, preset="tiktok", output_filename="h.mp4", render_speed=speed))
        session.flush()
        assert estimate_render_seconds(session, "tiktok", 30.0) == 15.0  # rata-rata 1.5 & 2.5 = 2.0x
        assert estimate_render_seconds(session, "square", 30.0) == 50.0  # preset lain â†’ default
