"""Mocked offline unit tests for GeminiTranscribeProvider and FallbackTranscriptionService."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from src.providers.gemini_transcribe_provider import GeminiTranscribeProvider
from src.services.ai_errors import (
    AIProviderError,
    AuthenticationError,
    FallbackExhaustedError,
    MissingAPIKeyError,
    QuotaExhaustedError,
    RateLimitError,
    TemporaryServiceError,
)
from src.services.transcription_service import FallbackTranscriptionService, TranscriptionResult


class _FakeResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        json_data: Any = None,
        headers: dict[str, str] | None = None,
        text: str = "",
        json_exc: Exception | None = None,
    ) -> None:
        self.status_code = status_code
        self._json_data = json_data
        self.headers = headers or {}
        self.text = text
        self._json_exc = json_exc

    def json(self) -> Any:
        if self._json_exc is not None:
            raise self._json_exc
        return self._json_data


def test_missing_api_key_raises_immediately() -> None:
    """Missing or whitespace GEMINI_API_KEY fails without making HTTP requests."""
    with pytest.raises(MissingAPIKeyError, match="GEMINI_API_KEY"):
        GeminiTranscribeProvider(api_key="   ")


def test_small_audio_uses_inline_interactions_api() -> None:
    """Clips <= inline_max_bytes use base64 inline input to v1beta/interactions."""
    captured: list[dict[str, Any]] = []

    def fake_post(url: str, *, headers: dict[str, str], json: Any = None, data: Any = None, timeout: float = 0) -> _FakeResponse:
        captured.append({"url": url, "headers": headers, "json": json, "data": data})
        return _FakeResponse(
            status_code=200,
            json_data={
                "steps": [
                    {
                        "content": [
                            {"type": "text", "text": "Namaste, do uble aloo aur thoda namak daal dijiye."}
                        ]
                    }
                ]
            },
        )

    provider = GeminiTranscribeProvider(api_key="test-fake-key", http_post=fake_post)
    stages: list[str] = []
    result = provider.transcribe_audio_bytes(
        audio_bytes=b"RIFFsmallaudio",
        filename="aloo.wav",
        language_code="hi-IN",
        recipe_id="rec001",
        audio_s3_key="audio/rec001/aloo.wav",
        audio_s3_uri="s3://bucket/audio/rec001/aloo.wav",
        progress_callback=stages.append,
    )

    assert len(captured) == 1
    assert captured[0]["url"] == "https://generativelanguage.googleapis.com/v1beta/interactions"
    assert captured[0]["headers"]["x-goog-api-key"] == "test-fake-key"
    assert captured[0]["json"]["model"] == "gemini-transcribe-1"
    input_item = captured[0]["json"]["input"][0]
    assert input_item["type"] == "audio"
    assert input_item["mime_type"] == "audio/wav"
    assert "data" in input_item
    assert "uri" not in input_item
    assert result.text == "Namaste, do uble aloo aur thoda namak daal dijiye."
    assert result.model_size == "gemini-transcribe-1"
    assert result.whisper_language == "hi"
    assert any("inline" in msg for msg in stages)


def test_large_audio_uses_resumable_files_api_then_interactions() -> None:
    """Clips > inline_max_bytes upload via Files API resumable protocol and pass file.uri."""
    calls: list[dict[str, Any]] = []

    def fake_post(url: str, *, headers: dict[str, str], json: Any = None, data: Any = None, timeout: float = 0) -> _FakeResponse:
        calls.append({"url": url, "headers": headers, "json": json, "data": data})
        if len(calls) == 1:
            assert url == "https://generativelanguage.googleapis.com/upload/v1beta/files"
            assert headers["X-Goog-Upload-Command"] == "start"
            return _FakeResponse(
                status_code=200,
                headers={"x-goog-upload-url": "https://upload.example.invalid/session-123"},
            )
        if len(calls) == 2:
            assert url == "https://upload.example.invalid/session-123"
            assert headers["X-Goog-Upload-Command"] == "upload, finalize"
            assert data == b"A" * 2048
            return _FakeResponse(
                status_code=200,
                json_data={"file": {"uri": "https://generativelanguage.googleapis.com/v1beta/files/abc123"}},
            )
        assert url == "https://generativelanguage.googleapis.com/v1beta/interactions"
        return _FakeResponse(
            status_code=200,
            json_data={"outputs": [{"text": "Boil two cups of water with ginger."}]},
        )

    provider = GeminiTranscribeProvider(
        api_key="test-fake-key",
        inline_max_bytes=512,
        http_post=fake_post,
    )
    result = provider.transcribe_audio_bytes(
        audio_bytes=b"A" * 2048,
        filename="chai.mp3",
        language_code="en-IN",
        recipe_id="rec002",
        audio_s3_key="audio/rec002/chai.mp3",
        audio_s3_uri="s3://bucket/audio/rec002/chai.mp3",
    )

    assert len(calls) == 3
    input_item = calls[2]["json"]["input"][0]
    assert input_item["uri"] == "https://generativelanguage.googleapis.com/v1beta/files/abc123"
    assert input_item["mime_type"] == "audio/mpeg"
    assert result.text == "Boil two cups of water with ginger."
    assert result.whisper_language == "en"


def test_authentication_error_does_not_retry() -> None:
    """HTTP 401/403 raises AuthenticationError immediately with 0 retries."""
    attempts = 0

    def fake_post(*args: Any, **kwargs: Any) -> _FakeResponse:
        nonlocal attempts
        attempts += 1
        return _FakeResponse(
            status_code=403,
            json_data={"error": {"message": "API key invalid"}},
        )

    provider = GeminiTranscribeProvider(api_key="bad-key", max_retries=3, http_post=fake_post)
    with pytest.raises(AuthenticationError, match="Google AI Studio authentication failed"):
        provider.transcribe_audio_bytes(
            audio_bytes=b"RIFFdemo",
            filename="clip.wav",
            language_code="en-IN",
            recipe_id="rec003",
            audio_s3_key="audio/rec003/clip.wav",
            audio_s3_uri="s3://bucket/audio/rec003/clip.wav",
        )
    assert attempts == 1


def test_quota_and_rate_limit_classification() -> None:
    """Daily RPD quota raises QuotaExhaustedError; short-term RPM raises RateLimitError."""
    def fake_quota(*args: Any, **kwargs: Any) -> _FakeResponse:
        return _FakeResponse(
            status_code=429,
            json_data={"error": {"message": "Daily quota limit per day (RPD) exceeded"}},
        )

    quota_provider = GeminiTranscribeProvider(api_key="key", max_retries=2, http_post=fake_quota)
    with pytest.raises(QuotaExhaustedError, match="free-tier quota is exhausted"):
        quota_provider.transcribe_audio_bytes(
            audio_bytes=b"RIFFdemo",
            filename="clip.wav",
            language_code="en-IN",
            recipe_id="rec004",
            audio_s3_key="audio/rec004/clip.wav",
            audio_s3_uri="s3://bucket/audio/rec004/clip.wav",
        )

    def fake_rpm(*args: Any, **kwargs: Any) -> _FakeResponse:
        return _FakeResponse(
            status_code=429,
            json_data={"error": {"message": "Too many requests per minute"}},
        )

    rpm_provider = GeminiTranscribeProvider(api_key="key", max_retries=0, http_post=fake_rpm)
    with pytest.raises(RateLimitError, match="rate limit"):
        rpm_provider.transcribe_audio_bytes(
            audio_bytes=b"RIFFdemo",
            filename="clip.wav",
            language_code="en-IN",
            recipe_id="rec005",
            audio_s3_key="audio/rec005/clip.wav",
            audio_s3_uri="s3://bucket/audio/rec005/clip.wav",
        )


def test_temporary_503_retries_then_succeeds() -> None:
    """Transient HTTP 503 uses bounded backoff retry before succeeding."""
    sleeps: list[float] = []
    calls = 0

    def fake_post(*args: Any, **kwargs: Any) -> _FakeResponse:
        nonlocal calls
        calls += 1
        if calls < 3:
            return _FakeResponse(status_code=503, json_data={"error": {"message": "Service unavailable"}})
        return _FakeResponse(status_code=200, json_data={"output_text": "Recovered transcript."})

    provider = GeminiTranscribeProvider(
        api_key="key",
        max_retries=2,
        initial_backoff_seconds=0.5,
        http_post=fake_post,
        sleep_fn=sleeps.append,
    )
    res = provider.transcribe_audio_bytes(
        audio_bytes=b"RIFFdemo",
        filename="clip.wav",
        language_code="en-IN",
        recipe_id="rec006",
        audio_s3_key="audio/rec006/clip.wav",
        audio_s3_uri="s3://bucket/audio/rec006/clip.wav",
    )
    assert calls == 3
    assert sleeps == [0.5, 1.0]
    assert res.text == "Recovered transcript."


def test_invalid_or_empty_interaction_payload_raises_provider_error() -> None:
    """Missing transcript text or malformed JSON raises AIProviderError."""
    bad_provider = GeminiTranscribeProvider(
        api_key="key",
        http_post=lambda *a, **kw: _FakeResponse(status_code=200, json_data={"steps": []}),
    )
    with pytest.raises(AIProviderError, match="no recognized transcript text"):
        bad_provider.transcribe_audio_bytes(
            audio_bytes=b"RIFFdemo",
            filename="clip.wav",
            language_code="en-IN",
            recipe_id="rec007",
            audio_s3_key="audio/rec007/clip.wav",
            audio_s3_uri="s3://bucket/audio/rec007/clip.wav",
        )


def test_fallback_to_faster_whisper_when_gemini_exhausted() -> None:
    """When GeminiTranscribeProvider hits QuotaExhaustedError, FallbackTranscriptionService calls Faster-Whisper."""
    def fake_quota(*args: Any, **kwargs: Any) -> _FakeResponse:
        return _FakeResponse(
            status_code=429,
            json_data={"error": {"message": "Quota exceeded per day"}},
        )

    primary = GeminiTranscribeProvider(api_key="key", http_post=fake_quota)
    whisper_result = TranscriptionResult(
        recipe_id="rec008",
        text="Fallback local Faster-Whisper text.",
        selected_language_code="hi-IN",
        whisper_language="hi",
        detected_language="hi",
        language_probability=0.98,
        duration_seconds=5.0,
        model_size="small",
        device="cpu",
        compute_type="int8",
        audio_s3_key="audio/rec008/clip.wav",
        audio_s3_uri="s3://bucket/audio/rec008/clip.wav",
        created_at_utc="2026-12-18T00:00:00+00:00",
        segments=[],
    )
    mock_whisper = MagicMock()
    mock_whisper.transcribe_audio_bytes.return_value = whisper_result

    service = FallbackTranscriptionService(primary=primary, fallback=mock_whisper)
    stages: list[str] = []
    result = service.transcribe_audio_bytes(
        audio_bytes=b"RIFFdemo",
        filename="clip.wav",
        language_code="hi-IN",
        recipe_id="rec008",
        audio_s3_key="audio/rec008/clip.wav",
        audio_s3_uri="s3://bucket/audio/rec008/clip.wav",
        progress_callback=stages.append,
    )

    assert result is whisper_result
    mock_whisper.transcribe_audio_bytes.assert_called_once()
    assert any("falling back" in msg.lower() for msg in stages)


def test_temporary_service_error_exhausted_propagates_to_fallback() -> None:
    """When retries exhaust on 503 with no fallback, FallbackExhaustedError is raised cleanly."""
    def fake_503(*args: Any, **kwargs: Any) -> _FakeResponse:
        return _FakeResponse(status_code=503, json_data={"error": {"message": "down"}})

    primary = GeminiTranscribeProvider(
        api_key="key",
        max_retries=1,
        initial_backoff_seconds=0.1,
        http_post=fake_503,
        sleep_fn=lambda _: None,
    )
    service = FallbackTranscriptionService(primary=primary, fallback=None)
    with pytest.raises(FallbackExhaustedError, match="original audio remains safely stored"):
        service.transcribe_audio_bytes(
            audio_bytes=b"RIFFdemo",
            filename="clip.wav",
            language_code="en-IN",
            recipe_id="rec009",
            audio_s3_key="audio/rec009/clip.wav",
            audio_s3_uri="s3://bucket/audio/rec009/clip.wav",
        )
