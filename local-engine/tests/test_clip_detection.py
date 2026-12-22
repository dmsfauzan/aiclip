from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from app.clip_detection.parser import (
    DraftCandidate,
    OutputParseError,
    extract_json,
    fit_to_target,
    parse_candidates,
)
from app.clip_detection.prompts import SYSTEM_PROMPT, build_repair_prompt, build_user_prompt
from app.clip_detection.service import (
    PRESETS,
    merge_candidates,
    overlap_ratio,
    resolve_options,
)
from app.clip_detection.windowing import SegmentView, TranscriptWindow, build_windows
from app.core.errors import AppError, ValidationAppError
from app.core.jobs import JobRegistry, JobStatus


def _segments(count: int, duration: float = 5.0) -> list[SegmentView]:
    return [SegmentView(index=i, start_time=i * duration, end_time=(i + 1) * duration, text=f"Kalimat nomor {i}.") for i in range(count)]


# ------------------------------------------------------------------ windowing


def test_build_windows_empty():
    assert build_windows([]) == []


def test_build_windows_short_transcript_single_window():
    windows = build_windows(_segments(4), window_seconds=90, overlap_ratio=0.25)
    assert len(windows) == 1
    assert [s.index for s in windows[0].segments] == [0, 1, 2, 3]
    assert windows[0].start_time == 0 and windows[0].end_time == 20


def test_build_windows_long_transcript_overlap_and_coverage():
    segments = _segments(60)  # 300 detik
    windows = build_windows(segments, window_seconds=90, overlap_ratio=0.25)
    assert len(windows) >= 4
    covered = {s.index for w in windows for s in w.segments}
    assert covered == {s.index for s in segments}
    for window in windows:
        duration = window.end_time - window.start_time
        assert duration <= 90 or len(window.segments) == 1
        assert [s.index for s in window.segments] == list(range(window.first_index, window.last_index + 1))
    for previous, current in zip(windows, windows[1:]):
        overlap_indices = {s.index for s in previous.segments} & {s.index for s in current.segments}
        assert overlap_indices, "window berurutan harus berbagi konteks"
        assert current.first_index > previous.first_index
    assert windows[-1].last_index == 59


def test_build_windows_giant_segment_and_progress():
    segments = [
        SegmentView(index=0, start_time=0, end_time=200, text="Satu segmen sangat panjang."),
        SegmentView(index=1, start_time=200, end_time=205, text="Penutup."),
    ]
    windows = build_windows(segments, window_seconds=90, overlap_ratio=0.25)
    assert len(windows) == 2
    assert [s.index for s in windows[0].segments] == [0]
    assert [s.index for s in windows[1].segments] == [1]


# ------------------------------------------------------------------ parser


def test_extract_json_variants():
    assert extract_json('{"candidates": []}') == {"candidates": []}
    assert extract_json('```json\n{"candidates": [1]}\n```') == {"candidates": [1]}
    assert extract_json('Berikut hasilnya: {"candidates": [{"a": 1}]} semoga membantu') == {"candidates": [{"a": 1}]}
    assert extract_json("[1, 2, 3]") == [1, 2, 3]
    with pytest.raises(OutputParseError):
        extract_json("")
    with pytest.raises(OutputParseError):
        extract_json("maaf saya tidak bisa")


def test_parse_candidates_valid_and_sanitized():
    window = build_windows(_segments(20))[0]
    payload = {
        "candidates": [
            {"title": "  Judul   bagus ", "hook": "Hook", "reason": "Alasan", "score": 180, "segment_start_index": 2, "segment_end_index": 8},
            {"title": "", "hook": "", "reason": "", "score": -20, "segment_start_index": 10, "segment_end_index": 13},
            {"title": "Terbalik", "hook": "h", "reason": "r", "score": 55, "segment_start_index": 3, "segment_end_index": 2},  # 15-30 detik? 3 seg = 15 dtk
        ]
    }
    candidates, rejected = parse_candidates(json.dumps(payload), window, target_min=15, target_max=30, tolerance=0.2, max_candidates=5)
    assert rejected == 0
    by_score = sorted(candidates, key=lambda c: c.score, reverse=True)
    assert by_score[0].score == 100.0
    assert by_score[0].title == "Judul bagus"
    assert by_score[0].start_time == 10.0 and by_score[0].end_time == 45.0
    assert by_score[0].transcript_text == " ".join(f"Kalimat nomor {i}." for i in range(2, 9))
    assert by_score[0].duration == 35.0
    low = by_score[-1]
    assert low.score == 0.0
    assert low.title.startswith("Klip ")
    swapped = next(c for c in candidates if c.title == "Terbalik")
    assert swapped.start_time == 10.0 and swapped.end_time == 25.0


def test_parse_candidates_uses_times_when_indices_missing():
    window = build_windows(_segments(20))[0]
    payload = {"candidates": [{"title": "Pakai waktu", "score": 70, "start_time": 10.5, "end_time": 40.2}]}
    candidates, rejected = parse_candidates(json.dumps(payload), window, target_min=15, target_max=30, tolerance=0.2, max_candidates=3)
    assert rejected == 0 and len(candidates) == 1
    assert candidates[0].segment_start_index == 2
    assert candidates[0].transcript_text.startswith("Kalimat nomor 2.")


def test_parse_candidates_rejects_out_of_window_and_garbage():
    window = TranscriptWindow(index=1, segments=tuple(_segments(20)[10:20]))
    payload = {"candidates": [{"title": "Luar", "score": 90, "segment_start_index": 0, "segment_end_index": 4}]}
    candidates, rejected = parse_candidates(json.dumps(payload), window, target_min=15, target_max=30)
    assert candidates == [] and rejected == 1

    with pytest.raises(OutputParseError):
        parse_candidates("bukan json", window, target_min=15, target_max=30)
    with pytest.raises(OutputParseError):
        parse_candidates('{"candidates": "salah"}', window, target_min=15, target_max=30)


def test_parse_candidates_limits_per_window():
    window = TranscriptWindow(index=0, segments=tuple(_segments(60)))
    items = [{"title": f"K{i}", "score": 50 + i, "segment_start_index": i * 5, "segment_end_index": i * 5 + 4} for i in range(6)]
    candidates, _ = parse_candidates(json.dumps({"candidates": items}), window, target_min=15, target_max=30, tolerance=0.2, max_candidates=3)
    assert len(candidates) == 3
    assert [c.score for c in candidates] == [55.0, 54.0, 53.0]


def test_fit_to_target_trims_and_extends():
    segments = tuple(_segments(20))  # 5 dtk per segmen
    # 8 segmen = 40 dtk → dipangkas masuk 15-30
    fitted = fit_to_target(segments, 0, 7, 15, 30, 0.2)
    assert fitted is not None
    s, e = fitted
    assert 12 <= segments[e].end_time - segments[s].start_time <= 36
    # 1 segmen = 5 dtk → diperpanjang
    fitted = fit_to_target(segments, 3, 3, 15, 30, 0.2)
    assert fitted is not None and fitted[1] > fitted[0]
    # window hanya 1 segmen 5 dtk → mustahil
    solo = TranscriptWindow(index=0, segments=(SegmentView(index=0, start_time=0, end_time=5, text="x"),))
    assert fit_to_target(solo.segments, 0, 0, 15, 30, 0.2) is None


# ------------------------------------------------------------------ merge & options


def _draft(start: float, end: float, score: float, title: str = "x") -> DraftCandidate:
    return DraftCandidate(title=title, hook="", reason="", score=score, start_time=start, end_time=end, duration=end - start, transcript_text="t", segment_start_index=0, segment_end_index=0)


def test_merge_candidates_dedupes_overlap_and_limits():
    first = _draft(0, 40, 70, "A")
    duplicate = _draft(5, 45, 85, "B")  # overlap 35/40 = 0.875
    separate = _draft(60, 100, 60, "C")
    tiny_overlap = _draft(35, 75, 50, "D")  # overlap dengan A 5/40, dengan B 10/40, dengan C 15/40
    merged = merge_candidates([first, duplicate, separate, tiny_overlap], max_candidates=10)
    titles = [c.title for c in merged]
    assert "B" in titles and "A" not in titles
    assert "C" in titles
    assert titles.index("B") < titles.index("C")
    assert overlap_ratio(first, duplicate) > 0.5
    limited = merge_candidates([first, duplicate, separate, tiny_overlap], max_candidates=2)
    assert len(limited) == 2 and limited[0].title == "B"


def test_resolve_options():
    options = resolve_options("30-60", None, None, 5)
    assert options.preset == "30-60" and (options.target_min, options.target_max) == (30.0, 60.0) and options.max_candidates == 5
    custom = resolve_options("custom", 12, 45, None)
    assert (custom.target_min, custom.target_max) == (12.0, 45.0) and custom.max_candidates == 8
    for kwargs in (
        {"preset": "custom", "custom_min": None, "custom_max": 40},
        {"preset": "custom", "custom_min": 40, "custom_max": 40},
        {"preset": "custom", "custom_min": 2, "custom_max": 10},
        {"preset": "custom", "custom_min": 10, "custom_max": 700},
        {"preset": "nope"},
        {"preset": "15-30", "max_candidates": 1},
        {"preset": "15-30", "max_candidates": 50},
    ):
        with pytest.raises(ValidationAppError):
            resolve_options(
                kwargs["preset"], kwargs.get("custom_min"), kwargs.get("custom_max"), kwargs.get("max_candidates"),
            )
    assert set(PRESETS) == {"15-30", "30-60", "60-90"}


def test_prompt_builder_contains_context():
    window = build_windows(_segments(8))[0]
    prompt = build_user_prompt(window, window_count=3, target_min=30, target_max=60, max_candidates=3, language="id", transcript_duration=300)
    for i in range(8):
        assert f"[{i}]" in prompt
    assert "window 1 of 3" in prompt
    assert "30-60 seconds" in prompt
    assert "segment_start_index" in prompt and "candidates" in prompt
    assert "not a guarantee" in prompt.lower()
    assert "strict json" in SYSTEM_PROMPT.lower()
    repair = build_repair_prompt("bukan json", "Output AI bukan JSON yang valid.")
    assert "bukan json" in repair and "ONLY" in repair


# ------------------------------------------------------------------ providers: json_mode & timeout


def test_ollama_json_mode_and_timeout(monkeypatch):
    from app.ai.providers import local_llm
    from app.ai.providers.base import ProviderConfig

    captured: dict = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"response": '{"candidates": []}'}

    class FakeClient:
        def __init__(self, timeout=None):
            captured["timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):
            captured["url"] = url
            captured["payload"] = json
            return FakeResponse()

    monkeypatch.setattr(local_llm.httpx, "AsyncClient", FakeClient)
    config = ProviderConfig(provider="ollama", model="qwen2.5:7b", base_url="http://127.0.0.1:11434", temperature=0.2, max_tokens=900, timeout_seconds=33)
    response = asyncio.run(local_llm.LocalLLMProvider(config).complete("halo", "sys", json_mode=True))
    assert response.text == '{"candidates": []}'
    assert captured["payload"]["format"] == "json"
    assert captured["payload"]["options"]["num_predict"] == 900
    assert captured["timeout"] == 33
    assert captured["url"].endswith("/api/generate")


def test_nine_router_json_mode_and_timeout(monkeypatch):
    from app.ai.providers import nine_router
    from app.ai.providers.base import ProviderConfig

    captured: dict = {}

    class FakeResponse:
        text = '{"choices": [{"message": {"content": "{}"}}]}'
        status_code = 200
        headers = {"content-type": "application/json"}

        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": "{}"}}]}

    class FakeClient:
        def __init__(self, timeout=None):
            captured["timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            captured["url"] = url
            captured["headers"] = headers
            captured["payload"] = json
            return FakeResponse()

    monkeypatch.setattr(nine_router.httpx, "AsyncClient", FakeClient)
    config = ProviderConfig(provider="9router", model="gpt-4o-mini", base_url="http://127.0.0.1:20128/v1", api_key="sk-test", timeout_seconds=45)
    asyncio.run(nine_router.NineRouterProvider(config).complete("halo", "sys", json_mode=True))
    assert captured["payload"]["response_format"] == {"type": "json_object"}
    assert captured["headers"]["Authorization"] == "Bearer sk-test"
    assert captured["timeout"] == 45
    assert captured["url"].endswith("/chat/completions")


def test_nine_router_retries_without_response_format_on_non_json_body(monkeypatch):
    from app.ai.providers import nine_router
    from app.ai.providers.base import ProviderConfig

    payloads: list[dict] = []

    class FakeResponse:
        def __init__(self, text, status=200, content_type="application/json"):
            self.text = text
            self.status_code = status
            self.headers = {"content-type": content_type}

        def raise_for_status(self):
            return None

    class FakeClient:
        def __init__(self, timeout=None):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            payloads.append(dict(json))
            if len(payloads) == 1:
                return FakeResponse("", 200, "text/plain")
            return FakeResponse(__import__("json").dumps({"choices": [{"message": {"content": "{\"ok\": true}"}}]}), 200, "text/event-stream")

    monkeypatch.setattr(nine_router.httpx, "AsyncClient", FakeClient)
    config = ProviderConfig(provider="9router", model="assist", base_url="http://127.0.0.1:20128/v1", api_key="sk-test", timeout_seconds=10)
    response = asyncio.run(nine_router.NineRouterProvider(config).complete("halo", "sys", json_mode=True))
    assert response.text == '{"ok": true}'
    assert "response_format" in payloads[0] and "response_format" not in payloads[1]
    assert payloads[0]["stream"] is False


def test_nine_router_retries_when_json_mode_returns_empty_content(monkeypatch):
    from app.ai.providers import nine_router
    from app.ai.providers.base import ProviderConfig

    payloads: list[dict] = []

    class FakeResponse:
        def __init__(self, payload):
            self.text = json.dumps(payload)
            self.status_code = 200
            self.headers = {"content-type": "application/json"}

        def raise_for_status(self):
            return None

    class FakeClient:
        def __init__(self, timeout=None):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            payloads.append(dict(json))
            if len(payloads) == 1:
                return FakeResponse({"choices": [{"message": {"role": "assistant", "content": "", "reasoning_content": "thinking..."}, "finish_reason": "length"}]})
            return FakeResponse({"choices": [{"message": {"role": "assistant", "content": "{\"candidates\": []}"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(nine_router.httpx, "AsyncClient", FakeClient)
    config = ProviderConfig(provider="9router", model="assist", base_url="http://127.0.0.1:20128/v1", api_key="sk-test", timeout_seconds=10)
    response = asyncio.run(nine_router.NineRouterProvider(config).complete("halo", "sys", json_mode=True))
    assert response.text == '{"candidates": []}'
    assert "response_format" in payloads[0] and "response_format" not in payloads[1]


def test_nine_router_missing_content_lists_fields(monkeypatch):
    from app.ai.providers import nine_router
    from app.ai.providers.base import ProviderConfig

    class FakeResponse:
        text = json.dumps({"choices": [{"message": {"role": "assistant", "tool_calls": [{"id": "1"}]}}]})
        status_code = 200
        headers = {"content-type": "application/json"}

        def raise_for_status(self):
            return None

    class FakeClient:
        def __init__(self, timeout=None):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            return FakeResponse()

    monkeypatch.setattr(nine_router.httpx, "AsyncClient", FakeClient)
    config = ProviderConfig(provider="9router", model="assist", base_url="http://127.0.0.1:20128/v1", api_key="sk-test", timeout_seconds=10)
    with pytest.raises(RuntimeError) as exc:
        asyncio.run(nine_router.NineRouterProvider(config).complete("halo", json_mode=True))
    message = str(exc.value)
    assert "tidak memiliki content" in message and "tool_calls" in message
    assert "sk-test" not in message


def test_nine_router_extracts_json_from_reasoning_content_when_content_empty(monkeypatch):
    from app.ai.providers import nine_router
    from app.ai.providers.base import ProviderConfig

    payloads: list[dict] = []

    class FakeResponse:
        text = json.dumps({"choices": [{"message": {"role": "assistant", "content": "", "reasoning_content": "Let me think... {\"candidates\": []} done"}}]})
        status_code = 200
        headers = {"content-type": "application/json"}

        def raise_for_status(self):
            return None

    class FakeClient:
        def __init__(self, timeout=None):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            payloads.append(dict(json))
            return FakeResponse()

    monkeypatch.setattr(nine_router.httpx, "AsyncClient", FakeClient)
    config = ProviderConfig(provider="9router", model="assist", base_url="http://127.0.0.1:20128/v1", api_key="sk-test", timeout_seconds=10)
    response = asyncio.run(nine_router.NineRouterProvider(config).complete("halo", "sys", json_mode=True))
    assert json.loads(response.text) == {"candidates": []}


def test_nine_router_handles_sse_stream_content(monkeypatch):
    from app.ai.providers import nine_router
    from app.ai.providers.base import ProviderConfig

    sse = (
        'data: {"choices":[{"delta":{"content":"{\\"candidates\\":"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"[]}"}}]}\n\n'
        "data: [DONE]\n\n"
    )

    class FakeResponse:
        text = sse
        status_code = 200
        headers = {"content-type": "text/event-stream"}

        def raise_for_status(self):
            return None

    class FakeClient:
        def __init__(self, timeout=None):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            return FakeResponse()

    monkeypatch.setattr(nine_router.httpx, "AsyncClient", FakeClient)
    config = ProviderConfig(provider="9router", model="assist", base_url="http://127.0.0.1:20128/v1", api_key="sk-test", timeout_seconds=10)
    response = asyncio.run(nine_router.NineRouterProvider(config).complete("halo", json_mode=True))
    assert response.text == '{"candidates":[]}'


def test_nine_router_error_includes_body_and_content_type(monkeypatch):
    from app.ai.providers import nine_router
    from app.ai.providers.base import ProviderConfig

    class FakeResponse:
        text = "<html><body>Bad gateway</body></html>"
        status_code = 200
        headers = {"content-type": "text/html"}

        def raise_for_status(self):
            return None

    class FakeClient:
        def __init__(self, timeout=None):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            return FakeResponse()

    monkeypatch.setattr(nine_router.httpx, "AsyncClient", FakeClient)
    config = ProviderConfig(provider="9router", model="assist", base_url="http://127.0.0.1:20128/v1", api_key="sk-test", timeout_seconds=10)
    with pytest.raises(RuntimeError) as exc:
        asyncio.run(nine_router.NineRouterProvider(config).complete("halo"))
    message = str(exc.value)
    assert "bukan JSON" in message and "text/html" in message and "Bad gateway" in message
    assert "sk-test" not in message


# ------------------------------------------------------------------ API integration


def _wait_job(client, headers, job_id, timeout=30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}", headers=headers).json()
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(0.15)
    raise AssertionError("Job deteksi tidak selesai tepat waktu")


def _seed_transcript(video_id: str, segments: list[tuple[float, float, str]]) -> str:
    from app.storage.db import session_scope
    from app.storage.models import Transcript, TranscriptSegment

    with session_scope() as session:
        transcript = Transcript(source_video_id=video_id, model_name="tiny", language="id", language_probability=0.99, status="completed")
        session.add(transcript)
        session.flush()
        for index, (start, end, text) in enumerate(segments):
            session.add(TranscriptSegment(transcript_id=transcript.id, segment_index=index, start_time=start, end_time=end, text=text))
        return transcript.id


class _FakeManager:
    calls: list[dict] = []
    handler = None

    def __init__(self, settings=None):
        pass

    async def health(self, **kwargs):
        return SimpleNamespace(available=True, provider=kwargs.get("provider", "ollama"), model=kwargs.get("model", "fake"), message="ok", latency_ms=1.0)

    async def complete(self, prompt, system=None, *, json_mode=False, **kwargs):
        _FakeManager.calls.append({"prompt": prompt, "system": system, "json_mode": json_mode, "kwargs": kwargs})
        text = _FakeManager.handler(prompt, len(_FakeManager.calls))
        return SimpleNamespace(text=text, provider="ollama", model=kwargs.get("model", "fake"))


@pytest.fixture()
def fake_ai(monkeypatch):
    _FakeManager.calls = []
    _FakeManager.handler = lambda prompt, call: json.dumps({"candidates": []})
    monkeypatch.setattr("app.clip_detection.service.AIProviderManager", _FakeManager)
    return _FakeManager


@pytest.fixture()
def video_with_transcript(client, auth_headers, sample_video):
    project = client.post("/api/projects", json={"name": "Clip Detection Test"}, headers=auth_headers).json()
    with sample_video.open("rb") as handle:
        payload = client.post(
            f"/api/projects/{project['id']}/videos/upload",
            files={"file": ("sample.mp4", handle, "video/mp4")},
            headers=auth_headers,
        ).json()
    deadline = time.time() + 40
    while time.time() < deadline:
        job = client.get(f"/api/video-import-jobs/{payload['job_id']}", headers=auth_headers).json()
        if job["status"] in {"completed", "failed"}:
            break
        time.sleep(0.2)
    assert job["status"] == "completed", job
    video = client.get(f"/api/videos/{payload['source_video_id']}", headers=auth_headers).json()
    # 20 segmen × 5 detik = 100 detik
    segments = [(i * 5.0, (i + 1) * 5.0, f"Ini adalah kalimat ke-{i} dalam transkrip uji.") for i in range(20)]
    _seed_transcript(video["id"], segments)
    return video


def test_clip_detection_options(client, auth_headers, fake_ai):
    response = client.get("/api/clip-detection/options", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert [p["key"] for p in body["presets"]] == ["15-30", "30-60", "60-90", "custom"]
    assert body["provider"]["provider"] == "ollama"
    assert body["provider"]["model_configured"] is True
    assert body["max_candidates"]["min"] == 3 and body["max_candidates"]["max"] == 15
    assert body["default_preset"] == "30-60"


def test_detect_clips_requires_transcript_and_valid_payload(client, auth_headers, fake_ai, sample_video):
    project = client.post("/api/projects", json={"name": "No Transcript"}, headers=auth_headers).json()
    with sample_video.open("rb") as handle:
        payload = client.post(
            f"/api/projects/{project['id']}/videos/upload",
            files={"file": ("sample.mp4", handle, "video/mp4")},
            headers=auth_headers,
        ).json()
    deadline = time.time() + 40
    while time.time() < deadline:
        if client.get(f"/api/video-import-jobs/{payload['job_id']}", headers=auth_headers).json()["status"] == "completed":
            break
        time.sleep(0.2)
    video_id = payload["source_video_id"]

    missing = client.post("/api/videos/" + "a" * 32 + "/detect-clips", json={"target_duration_preset": "30-60"}, headers=auth_headers)
    assert missing.status_code == 404

    no_transcript = client.post(f"/api/videos/{video_id}/detect-clips", json={"target_duration_preset": "30-60"}, headers=auth_headers)
    assert no_transcript.status_code == 409
    assert no_transcript.json()["error"]["code"] == "TRANSCRIPT_NOT_READY"
    assert fake_ai.calls == []


def test_detect_clips_validation_errors(client, auth_headers, fake_ai, video_with_transcript):
    video_id = video_with_transcript["id"]
    bad_preset = client.post(f"/api/videos/{video_id}/detect-clips", json={"target_duration_preset": "5-10"}, headers=auth_headers)
    assert bad_preset.status_code == 422
    bad_custom = client.post(f"/api/videos/{video_id}/detect-clips", json={"target_duration_preset": "custom", "custom_min_seconds": 50, "custom_max_seconds": 40}, headers=auth_headers)
    assert bad_custom.status_code == 422
    assert bad_custom.json()["error"]["code"] == "INVALID_CUSTOM_DURATION"

    # 9Router tanpa API key → 503 jelas
    saved = client.put("/api/settings/ai", json={"provider": "9router", "model": "gpt-4o-mini", "base_url": "http://127.0.0.1:20128/v1", "temperature": 0.3, "max_tokens": 900}, headers=auth_headers)
    assert saved.status_code == 200
    no_key = client.post(f"/api/videos/{video_id}/detect-clips", json={"target_duration_preset": "30-60"}, headers=auth_headers)
    assert no_key.status_code == 503
    assert no_key.json()["error"]["code"] == "AI_PROVIDER_UNAVAILABLE"

    # Model kosong → 422
    client.put("/api/settings/ai", json={"provider": "ollama", "model": "", "base_url": "http://127.0.0.1:11434", "temperature": 0.3, "max_tokens": 900}, headers=auth_headers)
    no_model = client.post(f"/api/videos/{video_id}/detect-clips", json={"target_duration_preset": "30-60"}, headers=auth_headers)
    assert no_model.status_code == 422
    assert no_model.json()["error"]["code"] == "AI_MODEL_NOT_CONFIGURED"


def test_detect_clips_end_to_end_replace_and_delete(client, auth_headers, fake_ai, video_with_transcript):
    video_id = video_with_transcript["id"]

    def handler(prompt, call):
        if call == 1:
            return "```json\n" + json.dumps({"candidates": [
                {"title": "Hook Pertama", "hook": "Pembuka kuat", "reason": "Alasan A", "score": 72, "segment_start_index": 0, "segment_end_index": 7},
                {"title": "Duplikat", "hook": "h", "reason": "r", "score": 65, "segment_start_index": 1, "segment_end_index": 8},
                {"title": "Terlalu pendek", "hook": "h", "reason": "r", "score": 60, "segment_start_index": 12, "segment_end_index": 15},
                {"title": "Luar jendela", "hook": "h", "reason": "r", "score": 90, "segment_start_index": 19, "segment_end_index": 25},
            ]}) + "\n```"
        # window kedua (segmen 14..19): 70-100 dtk = 30 dtk, overlap 60% dengan kandidat 60-85 dtk
        return json.dumps({"candidates": [
            {"title": "Hook Kedua", "hook": "Pembuka lebih kuat", "reason": "Alasan B", "score": 88, "segment_start_index": 14, "segment_end_index": 19},
        ]})

    fake_ai.handler = handler
    started = client.post(f"/api/videos/{video_id}/detect-clips", json={"target_duration_preset": "30-60", "max_candidates": 5}, headers=auth_headers)
    assert started.status_code == 200, started.text
    job = _wait_job(client, auth_headers, started.json()["job_id"])
    assert job["status"] == "completed", job
    assert job["result"]["candidates"] == 2
    assert job["result"]["provider"] == "ollama"
    assert all(call["json_mode"] is True for call in fake_ai.calls)

    items = client.get(f"/api/videos/{video_id}/clip-candidates", headers=auth_headers).json()["items"]
    assert len(items) == 2
    candidate = items[0]
    assert candidate["title"] == "Hook Kedua"
    assert candidate["score"] == 88.0
    assert candidate["start_time"] == 70.0 and candidate["end_time"] == 100.0
    assert candidate["duration"] == 30.0
    assert candidate["target_duration_preset"] == "30-60"
    assert candidate["model"] == "qwen2.5:7b"
    assert candidate["transcript"].startswith("Ini adalah kalimat ke-14") and "kalimat ke-19" in candidate["transcript"]
    assert "kalimat ke-13" not in candidate["transcript"]

    # "Hook Pertama" (0-40 dtk, skor 72) bertahan. "Duplikat" (skor 65) dibuang karena overlap.
    # "Terlalu pendek" (60-85 dtk, skor 60) diperpanjang ke 25 dtk lalu tersingkir oleh dedupe
    # karena overlap 15/25 = 60% dengan "Hook Kedua" (70-100 dtk, skor 88).
    second = items[1]
    assert second["title"] == "Hook Pertama"
    assert second["score"] == 72.0
    assert second["start_time"] == 0.0 and second["end_time"] == 40.0 and second["duration"] == 40.0

    # Deteksi ulang → replace kandidat lama
    fake_ai.calls = []
    fake_ai.handler = lambda prompt, call: json.dumps({"candidates": [
        {"title": "Hasil Baru", "hook": "Baru", "reason": "Baru", "score": 81, "segment_start_index": 4, "segment_end_index": 11},
    ]})
    rerun = client.post(f"/api/videos/{video_id}/detect-clips", json={"target_duration_preset": "30-60"}, headers=auth_headers)
    job2 = _wait_job(client, auth_headers, rerun.json()["job_id"])
    assert job2["status"] == "completed", job2
    items = client.get(f"/api/videos/{video_id}/clip-candidates", headers=auth_headers).json()["items"]
    assert [c["title"] for c in items] == ["Hasil Baru"]

    # Hapus satu & clear
    assert client.delete(f"/api/clip-candidates/{items[0]['id']}", headers=auth_headers).status_code == 204
    assert client.delete(f"/api/clip-candidates/{items[0]['id']}", headers=auth_headers).status_code == 404
    assert client.get(f"/api/videos/{video_id}/clip-candidates", headers=auth_headers).json()["items"] == []


def test_detect_clips_repair_and_partial_failure(client, auth_headers, fake_ai, video_with_transcript):
    video_id = video_with_transcript["id"]

    def handler(prompt, call):
        # window 1: output rusak (call 1) dan repair juga rusak (call 2) → window gagal
        if call in (1, 2):
            return "maaf, ini bukan json"
        return json.dumps({"candidates": [
            {"title": "Dari Window Kedua", "hook": "h", "reason": "r", "score": 77, "segment_start_index": 14, "segment_end_index": 19},
        ]})

    fake_ai.handler = handler
    started = client.post(f"/api/videos/{video_id}/detect-clips", json={"target_duration_preset": "15-30"}, headers=auth_headers)
    job = _wait_job(client, auth_headers, started.json()["job_id"])
    assert job["status"] == "completed", job
    assert job["result"]["failed_windows"] >= 1
    assert job["result"]["candidates"] >= 1
    items = client.get(f"/api/videos/{video_id}/clip-candidates", headers=auth_headers).json()["items"]
    assert items and items[0]["title"] == "Dari Window Kedua"
    assert 15 <= items[0]["duration"] <= 36


def test_detect_clips_all_windows_invalid_keeps_old_candidates(client, auth_headers, fake_ai, video_with_transcript):
    video_id = video_with_transcript["id"]
    fake_ai.handler = lambda prompt, call: json.dumps({"candidates": [
        {"title": "Kandidat Lama", "hook": "h", "reason": "r", "score": 70, "segment_start_index": 0, "segment_end_index": 7},
    ]})
    first = client.post(f"/api/videos/{video_id}/detect-clips", json={"target_duration_preset": "30-60"}, headers=auth_headers)
    assert _wait_job(client, auth_headers, first.json()["job_id"])["status"] == "completed"

    fake_ai.calls = []
    fake_ai.handler = lambda prompt, call: "tetap bukan json"
    second = client.post(f"/api/videos/{video_id}/detect-clips", json={"target_duration_preset": "30-60"}, headers=auth_headers)
    job = _wait_job(client, auth_headers, second.json()["job_id"])
    assert job["status"] == "failed"
    assert job["error"]["code"] == "AI_OUTPUT_INVALID"
    items = client.get(f"/api/videos/{video_id}/clip-candidates", headers=auth_headers).json()["items"]
    assert [c["title"] for c in items] == ["Kandidat Lama"]


def test_run_detection_cancel_preserves_existing(client, auth_headers, fake_ai, video_with_transcript, monkeypatch):
    from app.clip_detection import service

    video_id = video_with_transcript["id"]
    # percepat window agar ada beberapa window
    monkeypatch.setenv("CLIP_WINDOW_SECONDS", "40")
    from app.core.config import get_settings

    get_settings.cache_clear()

    registry = JobRegistry()
    holder: dict = {}

    def handler(prompt, call):
        registry.cancel(holder["job"].id)
        return json.dumps({"candidates": [
            {"title": "Tidak boleh tersimpan", "hook": "h", "reason": "r", "score": 70, "segment_start_index": 0, "segment_end_index": 5},
        ]})

    fake_ai.handler = handler
    options = service.resolve_options("15-30", None, None, 5)
    holder["job"] = registry.create("clip_detection")
    with pytest.raises(AppError) as exc:
        asyncio.run(service.run_detection(video_id, options, registry, holder["job"].id))
    assert exc.value.code == "DETECTION_CANCELLED"
    assert registry.get(holder["job"].id).status is JobStatus.cancelled
    assert client.get(f"/api/videos/{video_id}/clip-candidates", headers=auth_headers).json()["items"] == []
    get_settings.cache_clear()
