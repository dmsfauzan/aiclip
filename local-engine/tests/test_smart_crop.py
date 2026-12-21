from __future__ import annotations

from pathlib import Path

import pytest

from app.core.errors import ValidationAppError
from app.smart_crop.analyzer import (
    _fill_and_clamp,
    analyze_crop_plan,
    build_crop_plan,
    create_detector,
    pick_face,
)
from app.smart_crop.geometry import (
    ASPECT_RATIOS,
    build_face_plan,
    center_plan,
    clamp_top_left,
    crop_at,
    crop_size,
    plan_brief,
    target_dimensions,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def crop_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "output"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    (tmp_path / "data").mkdir()
    yield tmp_path
    get_settings.cache_clear()


def test_target_dimensions_and_invalid_aspect():
    assert target_dimensions("9:16") == (1080, 1920)
    assert target_dimensions("1:1") == (1080, 1080)
    assert target_dimensions("16:9") == (1920, 1080)
    with pytest.raises(ValidationAppError) as exc:
        target_dimensions("4:3")
    assert exc.value.code == "UNSUPPORTED_ASPECT_RATIO"


def test_crop_size_landscape_source_all_aspects():
    assert crop_size(1920, 1080, "16:9") == (1920, 1080)
    w, h = crop_size(1920, 1080, "9:16")
    assert h == 1080 and w == 608 and w % 2 == 0
    assert abs((w / h) - (9 / 16)) < 0.01
    assert crop_size(1920, 1080, "1:1") == (1080, 1080)


def test_crop_size_portrait_and_square_source():
    w, h = crop_size(1080, 1920, "9:16")
    assert (w, h) == (1080, 1920)
    w, h = crop_size(1080, 1920, "16:9")
    assert w == 1080 and h == 608 and h % 2 == 0
    assert crop_size(1080, 1080, "9:16") == (608, 1080)
    assert crop_size(1080, 1080, "16:9") == (1080, 608)
    w, h = crop_size(320, 240, "9:16")
    assert crop_size(320, 240, "9:16") == (134, 240) or (w, h) == (134, 240)


def test_center_plan_and_crop_at():
    plan = center_plan("9:16", 1920, 1080)
    assert plan["mode"] == "center" and plan["crop_width"] == 608 and plan["crop_height"] == 1080
    assert plan["keyframes"] == [{"time": 0.0, "x": 656, "y": 0}]
    assert crop_at(plan, 0.0) == (656, 0, 608, 1080)
    assert crop_at(None, 5.0) == (0, 0, 0, 0)
    brief = plan_brief(plan)
    assert brief["keyframe_count"] == 1 and brief["mode"] == "center"
    assert plan_brief(None) is None


def test_build_face_plan_and_interpolation_with_clamp():
    plan = build_face_plan("9:16", 1920, 1080, [(0.0, 0.5, 0.5), (2.0, 0.75, 0.5)], sample_fps=1.0, frames_analyzed=3, faces_found=2, detector="haar")
    assert plan["mode"] == "face" and plan["face_focus"] is True and len(plan["keyframes"]) == 2
    x0, y0, cw, ch = crop_at(plan, 0.0)
    x1, _, _, _ = crop_at(plan, 2.0)
    xm, _, _, _ = crop_at(plan, 1.0)
    assert x0 == 656 and y0 == 0
    assert x1 == round(0.75 * 1920 - 608 / 2)  # 1136
    assert abs(xm - (x0 + x1) / 2) <= 1
    assert crop_at(plan, -5)[0] == x0
    assert crop_at(plan, 99)[0] == x1
    # clamp agar crop tetap di dalam frame
    extreme = build_face_plan("9:16", 1920, 1080, [(0.0, 0.0, 0.0), (1.0, 1.0, 1.0)], sample_fps=1.0, frames_analyzed=2, faces_found=2)
    assert extreme["keyframes"][0]["x"] == 0 and extreme["keyframes"][0]["y"] == 0
    assert extreme["keyframes"][1]["x"] == 1312 and extreme["keyframes"][1]["y"] == 0  # 1920-608, 1080-1080
    assert clamp_top_left(-50, 9999, 608, 1080, 1920, 1080) == (0, 0)


def test_pick_face_prefers_largest_then_nearest_to_previous():
    boxes = [(0.10, 0.20, 0.20, 0.20), (0.60, 0.20, 0.30, 0.30), (0.40, 0.60, 0.10, 0.10)]
    # Tanpa fokus sebelumnya → wajah terbesar (0.60..0.90 → center 0.75, 0.35)
    assert pick_face(boxes) == (0.75, 0.35)
    # Dengan fokus sebelumnya dekat wajah kecil (0.10..0.30, area 0.04 = 44% area terbesar 0.09 → <50%, tetap pilih terbesar)
    near = pick_face(boxes, (0.2, 0.3))
    assert near == (0.75, 0.35)
    # Tambah kandidat besar kedua yang dekat fokus sebelumnya → pilih yang dekat
    boxes2 = [(0.05, 0.05, 0.30, 0.30), (0.70, 0.05, 0.30, 0.30)]
    assert pick_face(boxes2, (0.15, 0.15)) == (0.2, 0.2)
    assert pick_face([], (0.5, 0.5)) is None


def test_fill_and_clamp_interpolates_missing_and_clamps(crop_env):
    samples = [(0.0, (0.95, 0.5)), (0.5, None), (1.0, (0.05, 0.5))]
    filled = _fill_and_clamp(samples, "9:16", 1920, 1080)
    assert len(filled) == 3
    half_x = 608 / (2 * 1920)
    for _t, fx, fy in filled:
        assert half_x <= fx <= 1 - half_x
        assert 0.5 <= fy <= 0.5
    # Nilai ekstrem di-clamp ke batas sebelum smoothing (tanpa clamp, fx bisa < 0 atau > 1)
    assert all(0.0 < fx < 1.0 for _t, fx, _fy in filled)
    # Rangkaian panjang: smoothing tetap berada di dalam batas clamp
    long_samples = [(i * 0.5, (0.98 if i % 2 == 0 else 0.02, 0.5)) for i in range(8)]
    for _t, fx, _fy in _fill_and_clamp(long_samples, "9:16", 1920, 1080):
        assert half_x - 1e-9 <= fx <= 1 - half_x + 1e-9


def test_build_crop_plan_fallbacks():
    no_face = build_crop_plan("9:16", 1920, 1080, [(0.0, None), (1.0, None)], sample_fps=1.0, frames_analyzed=2, faces_found=0, detector="haar")
    assert no_face["mode"] == "center" and no_face["fallback_reason"] == "no_faces_detected"
    assert len(no_face["keyframes"]) == 1
    reason = build_crop_plan("1:1", 1920, 1080, [(0.0, None)], sample_fps=1.0, frames_analyzed=1, faces_found=3, detector="yunet", fallback_reason="detector_error")
    assert reason["mode"] == "center" and reason["fallback_reason"] == "detector_error"
    some = build_crop_plan("9:16", 1920, 1080, [(0.0, None), (0.5, (0.4, 0.5)), (1.0, None), (1.5, (0.6, 0.5))], sample_fps=2.0, frames_analyzed=4, faces_found=2, detector="haar")
    assert some["mode"] == "face" and len(some["keyframes"]) == 4
    # Fokus awal (None) memakai nilai tetangga terdekat, lalu dihaluskan (moving average)
    assert abs(some["keyframes"][0]["x"] - some["keyframes"][1]["x"]) <= 100
    assert all(0 <= kf["x"] <= 1920 - 608 for kf in some["keyframes"])


def test_detector_creation_prefers_yunet_then_haar(crop_env):
    haar = create_detector(Path(crop_env) / "tidak-ada.onnx")
    assert haar.name == "haar"
    yunet_path = PROJECT_ROOT / "data" / "models" / "face_detection_yunet.onnx"
    if yunet_path.is_file():
        yunet = create_detector(yunet_path)
        assert yunet.name == "yunet"
        import cv2
        import numpy as np

        blank = np.zeros((240, 320, 3), dtype=np.uint8)
        assert yunet.detect(blank) == []
    else:
        pytest.skip("Model YuNet belum diunduh")


def test_analyze_crop_plan_real_frames_fallback_center(crop_env, sample_video):
    plan = analyze_crop_plan("smoke-clip", sample_video, 0.0, 1.2, "9:16", 320, 240)
    assert plan["source_width"] == 320 and plan["source_height"] == 240
    assert plan["crop_width"] == 134 and plan["crop_height"] == 240
    assert plan["frames_analyzed"] >= 1
    assert plan["mode"] in {"center", "face"}
    if plan["mode"] == "center":
        assert plan["fallback_reason"] in {"no_faces_detected", "face_detector_unavailable", "frame_extraction_failed"}
        assert len(plan["keyframes"]) == 1
    # Folder kerja sementara dibersihkan
    crops_dir = Path(crop_env) / "data" / "work" / "crops"
    assert not crops_dir.exists() or not any(crops_dir.iterdir())
    assert ASPECT_RATIOS["9:16"] == (1080, 1920)
