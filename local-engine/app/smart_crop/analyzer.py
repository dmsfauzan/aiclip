"""Smart Crop analyzer: sampling frame via FFmpeg + deteksi wajah OpenCV.

- Detektor: YuNet (ONNX, jika model tersedia) → fallback Haar cascade bawaan OpenCV.
- Fokus crop mengikuti wajah terbesar (stabil terhadap fokus sebelumnya), dihaluskan
  dengan moving average, dan diinterpolasi untuk frame tanpa deteksi.
- Tidak ada wajah / gagal → fallback center crop.
"""
from __future__ import annotations

import shutil
import subprocess
import uuid
from pathlib import Path

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.smart_crop.geometry import build_face_plan, center_plan, crop_size

logger = get_logger(__name__)

SCALE_FILTER = "scale='min(960,iw)':-2"
SMOOTHING_WINDOW = 5
YUNET_SCORE_THRESHOLD = 0.6


class FaceDetectorUnavailable(Exception):
    pass


# ------------------------------------------------------------------ detector


class HaarDetector:
    name = "haar"

    def __init__(self) -> None:
        import cv2

        cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        classifier = cv2.CascadeClassifier(str(cascade_path))
        if classifier.empty():
            raise FaceDetectorUnavailable("Cascade Haar tidak dapat dimuat.")
        self._cv2 = cv2
        self._classifier = classifier

    def detect(self, image) -> list[tuple[float, float, float, float]]:
        cv2 = self._cv2
        height, width = image.shape[:2]
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        gray = cv2.equalizeHist(gray)
        min_side = max(24, width // 12)
        boxes = self._classifier.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(min_side, min_side))
        result = []
        for (x, y, w, h) in boxes:
            result.append((x / width, y / height, w / width, h / height))
        return result


class YuNetDetector:
    name = "yunet"

    def __init__(self, model_path: Path, score_threshold: float = YUNET_SCORE_THRESHOLD) -> None:
        import cv2

        if not model_path.is_file():
            raise FaceDetectorUnavailable("Model YuNet tidak ditemukan.")
        self._cv2 = cv2
        self._detector = cv2.FaceDetectorYN.create(str(model_path), "", (320, 320), float(score_threshold), 0.3, 5000)

    def detect(self, image) -> list[tuple[float, float, float, float]]:
        height, width = image.shape[:2]
        self._detector.setInputSize((width, height))
        _retval, faces = self._detector.detect(image)
        if faces is None:
            return []
        result = []
        for face in faces:
            x, y, w, h = (float(face[0]), float(face[1]), float(face[2]), float(face[3]))
            result.append((x / width, y / height, w / width, h / height))
        return result


def create_detector(model_path: Path | None = None) -> HaarDetector | YuNetDetector:
    """YuNet jika model ONNX tersedia dan bisa dimuat; selain itu Haar cascade offline."""
    settings = get_settings()
    path = model_path or settings.face_model_file
    try:
        import cv2  # noqa: F401
    except Exception as exc:  # pragma: no cover - tergantung environment
        raise FaceDetectorUnavailable("OpenCV belum terpasang. Jalankan scripts\\setup.ps1.") from exc
    if path and Path(path).is_file():
        try:
            return YuNetDetector(Path(path), score_threshold=settings.face_score_threshold)
        except Exception as exc:
            logger.warning("YuNet gagal dimuat (%s); beralih ke Haar cascade.", exc)
    try:
        return HaarDetector()
    except Exception as exc:
        raise FaceDetectorUnavailable(f"Detektor wajah tidak tersedia: {exc}") from exc


# ------------------------------------------------------------------ fokus & plan


MIN_FACE_FRACTION = 0.04  # wajah lebih kecil dari 4% lebar/tinggi frame diabaikan (noise latar)


def pick_face(
    boxes: list[tuple[float, float, float, float]],
    previous_focus: tuple[float, float] | None = None,
) -> tuple[float, float] | None:
    """Pilih wajah: terbesar; bila ada fokus sebelumnya, prioritaskan yang berukuran
    ≥ 50% wajah terbesar dan paling dekat dengan fokus sebelumnya (tracking stabil)."""
    if not boxes:
        return None
    enriched = []
    for x, y, w, h in boxes:
        if w < MIN_FACE_FRACTION or h < MIN_FACE_FRACTION:
            continue  # wajah terlalu kecil / noise
        area = max(0.0, w) * max(0.0, h)
        enriched.append((area, x + w / 2, y + h / 2))
    if not enriched:
        return None
    max_area = max(e[0] for e in enriched)
    if previous_focus is None or max_area <= 0:
        best = max(enriched, key=lambda e: e[0])
        return best[1], best[2]
    candidates = [e for e in enriched if e[0] >= 0.5 * max_area]
    px, py = previous_focus
    best = min(candidates, key=lambda e: (e[1] - px) ** 2 + (e[2] - py) ** 2)
    return best[1], best[2]


def _fill_and_clamp(
    samples: list[tuple[float, tuple[float, float] | None]],
    aspect_ratio: str,
    src_w: int,
    src_h: int,
) -> list[tuple[float, float, float]]:
    """Interpolasi fokus yang hilang, clamp agar crop tetap di dalam frame, lalu smoothing."""
    crop_w, crop_h = crop_size(src_w, src_h, aspect_ratio)
    half_x = crop_w / (2 * src_w)
    half_y = crop_h / (2 * src_h)

    def clamp(fx: float, fy: float) -> tuple[float, float]:
        return (
            min(1.0 - half_x, max(half_x, fx)),
            min(1.0 - half_y, max(half_y, fy)),
        )

    known_indices = [i for i, (_t, focus) in enumerate(samples) if focus is not None]
    if not known_indices:
        return []
    filled: list[tuple[float, float, float]] = []
    for i, (t, focus) in enumerate(samples):
        if focus is not None:
            fx, fy = focus
        else:
            before = [k for k in known_indices if k < i]
            after = [k for k in known_indices if k > i]
            if before and after:
                k0, k1 = before[-1], after[0]
                t0, t1 = samples[k0][0], samples[k1][0]
                ratio = 0.0 if t1 <= t0 else (t - t0) / (t1 - t0)
                f0, f1 = samples[k0][1], samples[k1][1]
                assert f0 is not None and f1 is not None
                fx = f0[0] + (f1[0] - f0[0]) * ratio
                fy = f0[1] + (f1[1] - f0[1]) * ratio
            else:
                neighbour = before[-1] if before else after[0]
                fx, fy = samples[neighbour][1]  # type: ignore[misc]
        fx, fy = clamp(fx, fy)
        filled.append((t, fx, fy))

    # Moving average terpusat (jendela SMOOTHING_WINDOW)
    half_window = SMOOTHING_WINDOW // 2
    smoothed: list[tuple[float, float, float]] = []
    n = len(filled)
    for i, (t, _fx, _fy) in enumerate(filled):
        lo, hi = max(0, i - half_window), min(n - 1, i + half_window)
        count = hi - lo + 1
        avg_x = sum(filled[k][1] for k in range(lo, hi + 1)) / count
        avg_y = sum(filled[k][2] for k in range(lo, hi + 1)) / count
        cx, cy = clamp(avg_x, avg_y)
        smoothed.append((t, cx, cy))
    return smoothed


def build_crop_plan(
    aspect_ratio: str,
    src_w: int,
    src_h: int,
    samples: list[tuple[float, tuple[float, float] | None]],
    *,
    sample_fps: float,
    frames_analyzed: int,
    faces_found: int,
    detector: str | None = None,
    fallback_reason: str | None = None,
) -> dict:
    """Bangun rencana crop dari sampel fokus (time, (fx,fy)|None)."""
    if faces_found <= 0 or not any(focus is not None for _t, focus in samples):
        return center_plan(
            aspect_ratio, src_w, src_h,
            fallback_reason=fallback_reason or "no_faces_detected",
            frames_analyzed=frames_analyzed, sample_fps=sample_fps, detector=detector,
        )
    smoothed = _fill_and_clamp(samples, aspect_ratio, src_w, src_h)
    return build_face_plan(
        aspect_ratio, src_w, src_h, smoothed,
        sample_fps=sample_fps, frames_analyzed=frames_analyzed, faces_found=faces_found,
        detector=detector,
    )


# ------------------------------------------------------------------ sampling & analyze


def sample_frames(ffmpeg: str, source: Path, clip_start: float, clip_end: float, out_dir: Path, max_frames: int) -> tuple[list[Path], float]:
    duration = max(0.0, clip_end - clip_start)
    if duration <= 0:
        return [], 0.0
    fps = min(2.0, max_frames / duration)
    fps = max(0.02, fps)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Letakkan -ss setelah input agar short MP4/codec yang tidak mendukung
    # fast seek tetap menghasilkan frame secara konsisten.
    command = [
        ffmpeg, "-y", "-loglevel", "error",
        "-i", str(source),
        "-ss", f"{max(0.0, clip_start):.3f}", "-t", f"{duration:.3f}",
        "-vf", f"fps={fps:.4f},{SCALE_FILTER}",
        "-q:v", "4",
        str(out_dir / "frame_%05d.jpg"),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=max(60, int(duration * 2)), shell=False)
    if result.returncode != 0:
        raise AppError("FRAME_EXTRACTION_FAILED", "Gagal mengekstrak frame untuk analisis crop.", 422, {"stderr": (result.stderr or "")[-300:]})
    frames = sorted(out_dir.glob("frame_*.jpg"))
    return frames, fps


def analyze_crop_plan(clip_id: str, source: Path, clip_start: float, clip_end: float, aspect_ratio: str, src_w: int, src_h: int) -> dict:
    """Jalankan analisis penuh. Selalu mengembalikan rencana crop (fallback center bila gagal)."""
    settings = get_settings()
    ffmpeg = settings.resolve_ffmpeg("ffmpeg")
    if not ffmpeg:
        raise AppError("FFMPEG_NOT_FOUND", "FFmpeg tidak ditemukan. Jalankan scripts\\setup.ps1.", 503)
    if src_w < 2 or src_h < 2:
        raise AppError("INVALID_SOURCE_SIZE", "Resolusi video sumber tidak diketahui; impor ulang video.", 422)

    work_dir = settings.data_path / "work" / "crops" / f"{clip_id}-{uuid.uuid4().hex[:8]}"
    try:
        try:
            frames, fps = sample_frames(ffmpeg, source, clip_start, clip_end, work_dir, settings.crop_max_frames)
        except AppError as exc:
            logger.warning("Sampling frame gagal untuk clip %s: %s", clip_id, exc.message)
            return center_plan(aspect_ratio, src_w, src_h, fallback_reason="frame_extraction_failed")
        if not frames:
            return center_plan(aspect_ratio, src_w, src_h, fallback_reason="no_frames_extracted")

        try:
            import cv2

            detector = create_detector(settings.face_model_file)
        except Exception as exc:
            logger.warning("Detektor wajah tidak tersedia: %s", exc)
            return center_plan(aspect_ratio, src_w, src_h, fallback_reason="face_detector_unavailable", frames_analyzed=len(frames), sample_fps=round(fps, 3))

        samples: list[tuple[float, tuple[float, float] | None]] = []
        previous_focus: tuple[float, float] | None = None
        faces_found = 0
        for index, frame_path in enumerate(frames):
            t_rel = min(max(0.0, clip_end - clip_start), (index + 0.5) / fps)
            image = cv2.imread(str(frame_path))
            if image is None:
                samples.append((t_rel, None))
                continue
            try:
                boxes = detector.detect(image)
            except Exception as exc:  # error OpenCV pada frame tertentu tidak boleh menggagalkan analisis
                logger.warning("Deteksi wajah gagal pada frame %s: %s", frame_path.name, exc)
                boxes = []
            focus = pick_face(boxes, previous_focus)
            if focus is not None:
                faces_found += 1
                previous_focus = focus
            samples.append((round(t_rel, 3), focus))

        return build_crop_plan(
            aspect_ratio, src_w, src_h, samples,
            sample_fps=round(fps, 3), frames_analyzed=len(frames), faces_found=faces_found,
            detector=getattr(detector, "name", None),
            fallback_reason=None if faces_found else "no_faces_detected",
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
