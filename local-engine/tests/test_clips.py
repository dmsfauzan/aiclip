from __future__ import annotations

import time

import pytest
from pydantic import ValidationError

from app.clips.captions import adjust_captions_for_range, generate_captions, validate_captions
from app.clips.schemas import DEFAULT_CAPTION_STYLE, CaptionStyle
from app.core.errors import ValidationAppError

# ------------------------------------------------------------------ unit: captions


def test_generate_captions_splits_long_segments_and_shifts_time():
    segments = [
        (0.0, 4.0, "Kalimat pembuka yang singkat."),
        (4.0, 16.0, "satu dua tiga empat lima enam tujuh delapan sembilan sepuluh sebelas dua belas tiga belas empat belas"),
        (20.0, 25.0, "di luar rentang klip"),
    ]
    captions = generate_captions(segments, 2.0, 14.0, max_words=5, max_chars=40)
    assert captions, "harus menghasilkan caption"
    for item in captions:
        assert 0.0 <= item["start_time"] < item["end_time"] <= 12.0 + 1e-6
        assert len(item["text"].split()) <= 5
        assert "di luar rentang" not in item["text"]
    texts = " ".join(c["text"] for c in captions)
    assert "pembuka" in texts and "empat belas" in texts
    # terurut dan tidak overlap
    for a, b in zip(captions, captions[1:]):
        assert a["end_time"] <= b["start_time"] + 1e-6
    assert captions[0]["start_time"] == 0.0
    assert abs(captions[-1]["end_time"] - 12.0) <= 0.01


def test_generate_captions_empty_or_outside_range():
    assert generate_captions([], 0, 10) == []
    assert generate_captions([(30, 40, "jauh")], 0, 10) == []
    assert generate_captions([(0, 5, "   ")], 0, 10) == []
    assert generate_captions([(0, 5, "x")], 5, 5) == []


def test_generate_captions_respects_max_items():
    segments = [(i * 2.0, (i + 1) * 2.0, f"teks {i}") for i in range(50)]
    captions = generate_captions(segments, 0, 100, max_items=7)
    assert len(captions) == 7


def test_adjust_captions_for_range_shifts_clips_and_drops():
    items = [
        {"start_time": 0.0, "end_time": 4.0, "text": "pertama", "edited": True},
        {"start_time": 4.0, "end_time": 9.0, "text": "kedua", "edited": False},
        {"start_time": 20.0, "end_time": 28.0, "text": "ketiga", "edited": False},
    ]
    # Trim start 10 → 15 (mundur 5 dtk), durasi baru 15 dtk:
    # "pertama" (0–4 → −5..−1) dibuang; "kedua" (4–9 → −1..4) di-clamp ke 0..4; "ketiga" (20–28 → 15..23) dipotong ke 15..15 → dibuang.
    adjusted = adjust_captions_for_range(items, old_start=10.0, new_start=15.0, new_duration=15.0)
    assert [(c["text"], c["start_time"], c["end_time"]) for c in adjusted] == [("kedua", 0.0, 4.0)]
    assert adjusted[0]["edited"] is False
    # Durasi baru 25 dtk → "ketiga" ikut masuk (15..23) dan flag edited dipertahankan
    wider = adjust_captions_for_range(items, old_start=10.0, new_start=15.0, new_duration=25.0)
    assert [(c["text"], c["start_time"], c["end_time"]) for c in wider] == [("kedua", 0.0, 4.0), ("ketiga", 15.0, 23.0)]
    untouched = adjust_captions_for_range([{**items[0]}], old_start=10.0, new_start=10.0, new_duration=25.0)
    assert untouched[0]["edited"] is True and untouched[0]["start_time"] == 0.0
    # Trim start mundur 10 → 5 (klip mulai lebih awal): caption bergeser +5 dtk, akhir dipotong ke durasi baru
    forward = adjust_captions_for_range(items, old_start=10.0, new_start=5.0, new_duration=30.0)
    assert [(c["text"], c["start_time"], c["end_time"]) for c in forward] == [
        ("pertama", 5.0, 9.0),
        ("kedua", 9.0, 14.0),
        ("ketiga", 25.0, 30.0),
    ]


def test_validate_captions_accepts_and_rejects():
    valid = validate_captions(
        [{"start_time": 0, "end_time": 2, "text": "  halo   dunia "}, {"start_time": 2, "end_time": 4.5, "text": "lanjut"}],
        5.0,
    )
    assert valid[0]["text"] == "halo dunia" and valid[1]["end_time"] == 4.5
    assert validate_captions([], 5.0) == []

    cases = [
        ([{"start_time": 0, "end_time": 2, "text": "a"}, {"start_time": 1.5, "end_time": 3, "text": "b"}], "overlap"),
        ([{"start_time": 0, "end_time": 6, "text": "a"}], "melebihi durasi"),
        ([{"start_time": 3, "end_time": 2, "text": "a"}], "start >= end"),
        ([{"start_time": 0, "end_time": 2, "text": "   "}], "teks kosong"),
        ([{"start_time": 0, "end_time": 2, "text": "a" * 301}], "terlalu panjang"),
        ([{"start_time": 2, "end_time": 3, "text": "a"}, {"start_time": 0, "end_time": 1, "text": "b"}], "tidak terurut"),
    ]
    for items, _label in cases:
        with pytest.raises(ValidationAppError) as exc:
            validate_captions(items, 5.0)
        assert exc.value.code == "INVALID_CAPTIONS"


def test_caption_style_validation_and_defaults():
    style = CaptionStyle()
    assert style.model_dump() == DEFAULT_CAPTION_STYLE
    assert CaptionStyle(font_family="Impact", text_color="#ff00aa", font_size=80).text_color == "#FF00AA"
    for kwargs in (
        {"text_color": "red"},
        {"outline_color": "#12345"},
        {"font_family": "Comic Papyrus"},
        {"font_size": 10},
        {"outline_width": 99},
        {"background_opacity": 1.5},
        {"margin_v": 1},
        {"position": "left"},
    ):
        with pytest.raises(ValidationError):
            CaptionStyle(**kwargs)


# ------------------------------------------------------------------ API integration


def _wait_job(client, headers, url, timeout=40.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(url, headers=headers).json()
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.15)
    raise AssertionError("Job tidak selesai tepat waktu")


@pytest.fixture()
def seeded(client, auth_headers, sample_video):
    """Video siap + durasi 120 dtk (metadata) + transkrip 24 segmen + 1 kandidat klip (10–40 dtk)."""
    from app.storage.db import session_scope
    from app.storage.models import ClipCandidate, SourceVideo, Transcript, TranscriptSegment

    project = client.post("/api/projects", json={"name": "Clip Editor Test"}, headers=auth_headers).json()
    with sample_video.open("rb") as handle:
        payload = client.post(
            f"/api/projects/{project['id']}/videos/upload",
            files={"file": ("sample.mp4", handle, "video/mp4")},
            headers=auth_headers,
        ).json()
    job = _wait_job(client, auth_headers, f"/api/video-import-jobs/{payload['job_id']}")
    assert job["status"] == "completed", job
    video_id = payload["source_video_id"]
    with session_scope() as session:
        video = session.get(SourceVideo, video_id)
        video.duration_seconds = 120.0
        video.width = 1920
        video.height = 1080
        video.fps = 30.0
        transcript = Transcript(source_video_id=video_id, model_name="tiny", language="id", language_probability=0.99, status="completed")
        session.add(transcript)
        session.flush()
        for i in range(24):
            session.add(TranscriptSegment(
                transcript_id=transcript.id, segment_index=i, start_time=i * 5.0, end_time=(i + 1) * 5.0,
                text=f"segmen {i} berisi kalimat pendek untuk caption",
            ))
        candidate = ClipCandidate(
            project_id=project["id"], source_video_id=video_id, transcript_id=transcript.id,
            title="Kandidat Utama", start_time=10.0, end_time=40.0, duration=30.0,
            hook="Hook kuat", reason="Alasan", score=80.0, transcript_text="isi kandidat",
            target_duration_preset="30-60", provider="ollama", model="test",
        )
        session.add(candidate)
        session.flush()
        return {"project_id": project["id"], "video_id": video_id, "candidate_id": candidate.id, "transcript_id": transcript.id}


def _create_clip_from_candidate(client, headers, seeded):
    response = client.post(f"/api/clips/from-candidate/{seeded['candidate_id']}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_editor_options(client, auth_headers):
    body = client.get("/api/clips/editor/options", headers=auth_headers).json()
    assert "Arial" in body["fonts"] and "Impact" in body["fonts"]
    assert [a["key"] for a in body["aspect_ratios"]] == ["9:16", "1:1", "16:9"]
    assert body["default_style"]["font_size"] == 56 and body["min_duration"] == 1.0


def test_create_clip_from_candidate_generates_captions_and_is_idempotent(client, auth_headers, seeded):
    clip = _create_clip_from_candidate(client, auth_headers, seeded)
    assert clip["title"] == "Kandidat Utama"
    assert clip["candidate_id"] == seeded["candidate_id"]
    assert clip["start_time"] == 10.0 and clip["end_time"] == 40.0 and clip["duration"] == 30.0
    assert clip["aspect_ratio"] == "9:16" and clip["crop_mode"] == "center"
    assert clip["caption_style"] == DEFAULT_CAPTION_STYLE
    assert clip["crop_data"] is None and clip["crop_analyzed_at"] is None
    # Caption relatif terhadap awal klip: segmen 2..7 (10–40 dtk) → 0–30 dtk
    captions = clip["captions"]
    assert len(captions) == 6
    assert captions[0]["start_time"] == 0.0 and captions[0]["end_time"] == 5.0
    assert captions[0]["text"].startswith("segmen 2 ")
    assert captions[-1]["start_time"] == 25.0 and captions[-1]["end_time"] == 30.0
    assert captions[-1]["text"].startswith("segmen 7 ")
    assert all(c["edited"] is False for c in captions)
    assert clip["video"]["id"] == seeded["video_id"] and clip["video"]["width"] == 1920

    again = _create_clip_from_candidate(client, auth_headers, seeded)
    assert again["id"] == clip["id"]
    listed = client.get(f"/api/clips?video_id={seeded['video_id']}", headers=auth_headers).json()["items"]
    assert len(listed) == 1 and listed[0]["id"] == clip["id"] and listed[0]["caption_count"] == 6

    missing = client.post("/api/clips/from-candidate/" + "a" * 32, headers=auth_headers)
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "CANDIDATE_NOT_FOUND"


def test_create_manual_clip_and_range_validation(client, auth_headers, seeded):
    created = client.post("/api/clips", json={"source_video_id": seeded["video_id"], "title": "Manual", "start_time": 0, "end_time": 20}, headers=auth_headers)
    assert created.status_code == 201, created.text
    clip = created.json()
    assert clip["title"] == "Manual" and clip["duration"] == 20.0 and clip["candidate_id"] is None
    assert len(clip["captions"]) == 4 and clip["captions"][0]["text"].startswith("segmen 0 ")

    default_title = client.post("/api/clips", json={"source_video_id": seeded["video_id"], "start_time": 65, "end_time": 75}, headers=auth_headers)
    assert default_title.status_code == 201 and default_title.json()["title"] == "Klip 01:05–01:15"

    for payload in (
        {"start_time": 0, "end_time": 121},
        {"start_time": -1, "end_time": 10},
        {"start_time": 20, "end_time": 20},
        {"start_time": 10, "end_time": 10.5},
    ):
        response = client.post("/api/clips", json={"source_video_id": seeded["video_id"], **payload}, headers=auth_headers)
        assert response.status_code == 422, payload
        assert response.json()["error"]["code"] in {"INVALID_CLIP_RANGE", "VALIDATION_ERROR"}


def test_patch_title_and_partial_caption_style(client, auth_headers, seeded):
    clip = _create_clip_from_candidate(client, auth_headers, seeded)
    response = client.patch(
        f"/api/clips/{clip['id']}",
        json={"title": "Judul Baru", "caption_style": {"font_size": 80, "text_color": "#ff0000", "position": "top", "background_opacity": 0.5}},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "Judul Baru"
    style = body["caption_style"]
    assert style["font_size"] == 80 and style["text_color"] == "#FF0000" and style["position"] == "top"
    assert style["background_opacity"] == 0.5
    # Field lain yang tidak dikirim tetap nilai sebelumnya
    assert style["font_family"] == "Arial" and style["outline_width"] == 3 and style["margin_v"] == 10

    bad = client.patch(f"/api/clips/{clip['id']}", json={"caption_style": {"text_color": "merah"}}, headers=auth_headers)
    assert bad.status_code == 422
    empty_title = client.patch(f"/api/clips/{clip['id']}", json={"title": "   "}, headers=auth_headers)
    assert empty_title.status_code == 422


def test_patch_trim_shifts_and_crops_captions(client, auth_headers, seeded):
    clip = _create_clip_from_candidate(client, auth_headers, seeded)
    # 10–40 → 15–45: mulai maju 5 dtk, durasi tetap 30
    trimmed = client.patch(f"/api/clips/{clip['id']}", json={"start_time": 15, "end_time": 45}, headers=auth_headers)
    assert trimmed.status_code == 200, trimmed.text
    body = trimmed.json()
    assert body["start_time"] == 15 and body["end_time"] == 45 and body["duration"] == 30
    captions = body["captions"]
    assert len(captions) == 5  # caption segmen 2 (0–5) terpotong penuh → dibuang
    assert captions[0]["start_time"] == 0.0 and captions[0]["end_time"] == 5.0
    assert captions[0]["text"].startswith("segmen 3 ")
    # Caption terakhir (segmen 7 = 35–40 dtk pada klip 15–45) berakhir di 25 dtk, bukan 30 dtk
    assert captions[-1]["text"].startswith("segmen 7 ") and captions[-1]["end_time"] == 25.0
    for item in captions:
        assert 0.0 <= item["start_time"] < item["end_time"] <= 30.0

    # Perpendek akhir ke 35 (durasi 20): caption setelah 20 dtk dipotong/dibuang
    shorter = client.patch(f"/api/clips/{clip['id']}", json={"end_time": 35}, headers=auth_headers).json()
    assert shorter["duration"] == 20.0
    assert all(c["end_time"] <= 20.0 for c in shorter["captions"])
    assert shorter["captions"][-1]["text"].startswith("segmen 6 ")

    # Rentang tidak valid tidak mengubah apa pun
    invalid = client.patch(f"/api/clips/{clip['id']}", json={"end_time": 500}, headers=auth_headers)
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_CLIP_RANGE"
    unchanged = client.get(f"/api/clips/{clip['id']}", headers=auth_headers).json()
    assert unchanged["end_time"] == 35 and len(unchanged["captions"]) == len(shorter["captions"])


def test_put_captions_validation_and_resync(client, auth_headers, seeded):
    clip = _create_clip_from_candidate(client, auth_headers, seeded)
    custom = [
        {"start_time": 0.0, "end_time": 3.0, "text": "Halo semua"},
        {"start_time": 3.5, "end_time": 8.0, "text": "Ini caption hasil edit manual."},
    ]
    saved = client.put(f"/api/clips/{clip['id']}/captions", json={"items": custom}, headers=auth_headers)
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert [c["text"] for c in body["captions"]] == ["Halo semua", "Ini caption hasil edit manual."]
    assert all(c["edited"] is True for c in body["captions"])
    assert client.get(f"/api/clips/{clip['id']}", headers=auth_headers).json()["captions"] == body["captions"]

    # Overlap → 422, data lama tidak berubah
    overlap = client.put(
        f"/api/clips/{clip['id']}/captions",
        json={"items": [{"start_time": 0, "end_time": 4, "text": "a"}, {"start_time": 3, "end_time": 6, "text": "b"}]},
        headers=auth_headers,
    )
    assert overlap.status_code == 422 and overlap.json()["error"]["code"] == "INVALID_CAPTIONS"
    assert overlap.json()["error"]["details"]["errors"]
    beyond = client.put(f"/api/clips/{clip['id']}/captions", json={"items": [{"start_time": 0, "end_time": 31, "text": "a"}]}, headers=auth_headers)
    assert beyond.status_code == 422 and beyond.json()["error"]["code"] == "INVALID_CAPTIONS"
    empty = client.put(f"/api/clips/{clip['id']}/captions", json={"items": [{"start_time": 0, "end_time": 2, "text": "   "}]}, headers=auth_headers)
    assert empty.status_code == 422
    assert [c["text"] for c in client.get(f"/api/clips/{clip['id']}", headers=auth_headers).json()["captions"]] == ["Halo semua", "Ini caption hasil edit manual."]

    # Resync dari transkrip → kembali ke 6 caption otomatis, edited False
    resynced = client.post(f"/api/clips/{clip['id']}/captions/resync", headers=auth_headers)
    assert resynced.status_code == 200
    captions = resynced.json()["captions"]
    assert len(captions) == 6 and captions[0]["text"].startswith("segmen 2 ")
    assert all(c["edited"] is False for c in captions)


def test_resync_without_transcript_returns_409(client, auth_headers, sample_video):
    project = client.post("/api/projects", json={"name": "No Transcript Clip"}, headers=auth_headers).json()
    with sample_video.open("rb") as handle:
        payload = client.post(
            f"/api/projects/{project['id']}/videos/upload",
            files={"file": ("sample.mp4", handle, "video/mp4")},
            headers=auth_headers,
        ).json()
    assert _wait_job(client, auth_headers, f"/api/video-import-jobs/{payload['job_id']}")["status"] == "completed"
    created = client.post("/api/clips", json={"source_video_id": payload["source_video_id"], "start_time": 0, "end_time": 1.2}, headers=auth_headers)
    assert created.status_code == 201 and created.json()["captions"] == []
    resync = client.post(f"/api/clips/{created.json()['id']}/captions/resync", headers=auth_headers)
    assert resync.status_code == 409 and resync.json()["error"]["code"] == "TRANSCRIPT_NOT_READY"


def test_aspect_change_resets_crop_and_face_mode_requires_plan(client, auth_headers, seeded):
    from app.storage.db import session_scope
    from app.storage.models import Clip

    clip = _create_clip_from_candidate(client, auth_headers, seeded)
    not_ready = client.patch(f"/api/clips/{clip['id']}", json={"crop_mode": "face"}, headers=auth_headers)
    assert not_ready.status_code == 409 and not_ready.json()["error"]["code"] == "CROP_NOT_ANALYZED"

    # Simulasikan rencana crop face yang valid tersimpan
    face_plan = {
        "mode": "face", "aspect_ratio": "9:16", "source_width": 1920, "source_height": 1080,
        "crop_width": 608, "crop_height": 1080, "keyframes": [{"time": 0.0, "x": 100, "y": 0}, {"time": 1.0, "x": 300, "y": 0}],
    }
    with session_scope() as session:
        row = session.get(Clip, clip["id"])
        row.crop_data = face_plan
    face = client.patch(f"/api/clips/{clip['id']}", json={"crop_mode": "face"}, headers=auth_headers)
    assert face.status_code == 200 and face.json()["crop_mode"] == "face"

    # Ganti rasio → rencana crop lama tidak valid lagi
    changed = client.patch(f"/api/clips/{clip['id']}", json={"aspect_ratio": "1:1"}, headers=auth_headers)
    assert changed.status_code == 200
    body = changed.json()
    assert body["aspect_ratio"] == "1:1" and body["crop_mode"] == "center"
    assert body["crop_data"] is None and body["crop_analyzed_at"] is None
    invalid_aspect = client.patch(f"/api/clips/{clip['id']}", json={"aspect_ratio": "4:3"}, headers=auth_headers)
    assert invalid_aspect.status_code == 422


def test_crop_analyze_fallback_center_on_real_video(client, auth_headers, seeded):
    # Media uji asli berdurasi 1,2 dtk → pakai klip 0–1,2 dtk agar frame nyata benar-benar terekstrak.
    clip = client.post("/api/clips", json={"source_video_id": seeded["video_id"], "title": "Crop Test", "start_time": 0, "end_time": 1.2}, headers=auth_headers).json()
    analyzed = client.post(f"/api/clips/{clip['id']}/crop/analyze", headers=auth_headers)
    assert analyzed.status_code == 200, analyzed.text
    body = analyzed.json()
    plan = body["crop_data"]
    # Video uji FFmpeg testsrc tidak memiliki wajah → fallback center crop
    assert plan["mode"] == "center"
    assert plan["aspect_ratio"] == "9:16"
    assert plan["source_width"] == 1920 and plan["source_height"] == 1080
    assert plan["crop_width"] == 608 and plan["crop_height"] == 1080
    assert plan["fallback_reason"] in {"no_faces_detected", "face_detector_unavailable", "frame_extraction_failed"}
    assert plan["frames_analyzed"] >= 1
    assert len(plan["keyframes"]) == 1
    assert body["crop_mode"] == "center" and body["crop_analyzed_at"] is not None
    # Mode face ditolak karena analisis tidak menemukan wajah
    rejected = client.patch(f"/api/clips/{clip['id']}", json={"crop_mode": "face"}, headers=auth_headers)
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "CROP_NOT_ANALYZED"
    # Tersimpan di database
    fetched = client.get(f"/api/clips/{clip['id']}", headers=auth_headers).json()
    assert fetched["crop_data"] == plan


def test_delete_clip_cascades_but_keeps_candidate(client, auth_headers, seeded):
    clip = _create_clip_from_candidate(client, auth_headers, seeded)
    deleted = client.delete(f"/api/clips/{clip['id']}", headers=auth_headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/clips/{clip['id']}", headers=auth_headers).status_code == 404
    assert client.delete(f"/api/clips/{clip['id']}", headers=auth_headers).status_code == 404
    # Kandidat tetap ada dan bisa dibuat clip baru lagi
    candidates = client.get(f"/api/videos/{seeded['video_id']}/clip-candidates", headers=auth_headers).json()["items"]
    assert any(c["id"] == seeded["candidate_id"] for c in candidates)
    again = _create_clip_from_candidate(client, auth_headers, seeded)
    assert again["id"] != clip["id"] and len(again["captions"]) == 6

    from app.storage.db import session_scope
    from app.storage.models import ClipCaption

    with session_scope() as session:
        remaining = session.query(ClipCaption).filter(ClipCaption.clip_id == clip["id"]).count()
    assert remaining == 0
