"""Offline unit tests for Streamlit UI helpers (mic fallback, session state, corrected save)."""

from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.aws.s3_service import JsonUploadResult
from src.config import AppConfig
from src.services.transcription_service import TranscriptionResult
from src.ui import upload_view


def _sample_config() -> AppConfig:
    """Build a test AppConfig without touching local .env or AWS."""
    return AppConfig(
        aws_profile="andaaz-se",
        aws_region="ap-south-1",
        s3_bucket_name="andaaz-se-test-bucket",
        bedrock_model_id="",
        log_level="INFO",
        max_audio_size_mb=25,
        default_language_code="en-IN",
        whisper_model_size="base",
        whisper_device="cpu",
        whisper_compute_type="int8",
    )


def test_save_corrected_transcript_saves_separate_s3_json_and_updates_session_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Saving a corrected transcript writes corrected_transcript.json without overwriting raw transcript."""
    fake_session_state: dict[str, object] = {}
    errors: list[str] = []
    monkeypatch.setattr(upload_view.st, "session_state", fake_session_state)
    monkeypatch.setattr(upload_view.st, "error", errors.append)

    mock_s3_service = MagicMock()
    mock_s3_service.upload_json_object.return_value = JsonUploadResult(
        recipe_id="rec42",
        bucket="andaaz-se-test-bucket",
        s3_key="transcripts/rec42/corrected_transcript.json",
        s3_uri="s3://andaaz-se-test-bucket/transcripts/rec42/corrected_transcript.json",
        size_bytes=210,
    )
    monkeypatch.setattr(upload_view.S3StorageService, "from_config", lambda cfg: mock_s3_service)

    transcript = TranscriptionResult(
        recipe_id="rec42",
        text="raw whisper text",
        selected_language_code="hi-IN",
        whisper_language="hi",
        detected_language="hi",
        language_probability=1.0,
        duration_seconds=12.0,
        model_size="small",
        device="cpu",
        compute_type="int8",
        audio_s3_key="audio/rec42/mic.wav",
        audio_s3_uri="s3://andaaz-se-test-bucket/audio/rec42/mic.wav",
        created_at_utc="2026-12-17T18:00:00+00:00",
        segments=[],
    )
    raw_json = JsonUploadResult(
        recipe_id="rec42",
        bucket="andaaz-se-test-bucket",
        s3_key="transcripts/rec42/transcript.json",
        s3_uri="s3://andaaz-se-test-bucket/transcripts/rec42/transcript.json",
        size_bytes=350,
    )

    upload_view._save_corrected_transcript(
        config=_sample_config(),
        transcript=transcript,
        raw_json_result=raw_json,
        edited_text="2 boiled potatoes, 1 tsp red chilli powder",
    )

    assert not errors
    _, kwargs = mock_s3_service.upload_json_object.call_args
    assert kwargs["recipe_id"] == "rec42"
    assert kwargs["s3_key"] == "transcripts/rec42/corrected_transcript.json"
    assert kwargs["payload"]["original_transcript_s3_key"] == "transcripts/rec42/transcript.json"
    assert kwargs["payload"]["corrected_text"] == "2 boiled potatoes, 1 tsp red chilli powder"
    assert kwargs["payload"]["language"] == "hi-IN"
    assert "updated_at_utc" in kwargs["payload"]

    assert fake_session_state["m2_corrected_s3_result"].s3_key == "transcripts/rec42/corrected_transcript.json"
    assert fake_session_state["m2_corrected_result"].corrected_text == "2 boiled potatoes, 1 tsp red chilli powder"


def test_save_corrected_transcript_rejects_blank_text_without_calling_s3(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Empty corrected text displays a validation error and skips S3 writes."""
    fake_session_state: dict[str, object] = {}
    errors: list[str] = []
    monkeypatch.setattr(upload_view.st, "session_state", fake_session_state)
    monkeypatch.setattr(upload_view.st, "error", errors.append)

    from_config_mock = MagicMock()
    monkeypatch.setattr(upload_view.S3StorageService, "from_config", from_config_mock)

    transcript = TranscriptionResult(
        recipe_id="rec43",
        text="raw text",
        selected_language_code="en-IN",
        whisper_language="en",
        detected_language="en",
        language_probability=0.98,
        duration_seconds=5.0,
        model_size="base",
        device="cpu",
        compute_type="int8",
        audio_s3_key="audio/rec43/clip.wav",
        audio_s3_uri="s3://andaaz-se-test-bucket/audio/rec43/clip.wav",
        created_at_utc="2026-12-17T18:00:00+00:00",
        segments=[],
    )

    upload_view._save_corrected_transcript(
        config=_sample_config(),
        transcript=transcript,
        raw_json_result=None,
        edited_text="   ",
    )

    from_config_mock.assert_not_called()
    assert errors and "Corrected transcript text cannot be empty" in errors[0]


def test_microphone_tab_handles_widget_error_and_records_audio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mic tab handles unsupported/denied mic errors gracefully and uploads recorded WAV via shared flow."""
    errors: list[str] = []
    infos: list[str] = []
    audios: list[bytes] = []
    monkeypatch.setattr(upload_view.st, "info", infos.append)
    monkeypatch.setattr(upload_view.st, "error", errors.append)
    monkeypatch.setattr(upload_view.st, "caption", lambda *a, **k: None)
    monkeypatch.setattr(upload_view.st, "audio", lambda data, **k: audios.append(data))

    def broken_mic(*args, **kwargs):
        raise RuntimeError("Microphone permission denied")

    monkeypatch.setattr(upload_view.st, "audio_input", broken_mic)
    upload_view._render_microphone_tab(_sample_config(), "hi-IN")
    assert errors and "Microphone recording could not start" in errors[0]

    errors.clear()
    fake_recording = SimpleNamespace(name="audio.wav", getvalue=lambda: b"RIFFmicbytes")
    monkeypatch.setattr(upload_view.st, "audio_input", lambda *a, **k: fake_recording)
    monkeypatch.setattr(upload_view.st, "button", lambda *a, **k: True)

    submitted: list[dict[str, object]] = []
    monkeypatch.setattr(upload_view, "_submit_audio_to_s3", lambda **kwargs: submitted.append(kwargs))

    upload_view._render_microphone_tab(_sample_config(), "hi-IN")
    assert not errors
    assert audios == [b"RIFFmicbytes"]
    assert len(submitted) == 1
    assert submitted[0]["audio_bytes"] == b"RIFFmicbytes"
    assert submitted[0]["selected_language"] == "hi-IN"
    assert str(submitted[0]["filename"]).endswith(".wav")


def test_submit_audio_to_s3_stores_session_state_and_clears_stale_transcript(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shared S3 submission saves upload metadata and clears previous recipe transcript keys."""
    fake_session_state: dict[str, object] = {
        "m2_transcript_result": "stale",
        "corrected_text_old123": "stale edit",
    }
    monkeypatch.setattr(upload_view.st, "session_state", fake_session_state)
    monkeypatch.setattr(upload_view.st, "progress", lambda *a, **k: MagicMock())
    monkeypatch.setattr(
        upload_view.st,
        "status",
        lambda *a, **k: nullcontext(SimpleNamespace(write=lambda *x: None, update=lambda **x: None)),
    )

    mock_s3_service = MagicMock()
    mock_s3_service.upload_audio_bytes.return_value = SimpleNamespace(
        recipe_id="new123",
        bucket="andaaz-se-test-bucket",
        s3_key="audio/new123/mic.wav",
        s3_uri="s3://andaaz-se-test-bucket/audio/new123/mic.wav",
        original_filename="mic.wav",
        content_type="audio/wav",
        size_bytes=12,
    )
    mock_s3_service.generate_presigned_audio_url.return_value = "https://signed.example/audio"
    monkeypatch.setattr(upload_view.S3StorageService, "from_config", lambda cfg: mock_s3_service)

    upload_view._submit_audio_to_s3(
        config=_sample_config(),
        audio_bytes=b"RIFFmicbytes",
        filename="mic.wav",
        selected_language="en-IN",
    )

    mock_s3_service.ensure_bucket_region_verified.assert_called_once_with()
    mock_s3_service.verify_bucket_region.assert_not_called()
    assert "m2_transcript_result" not in fake_session_state
    assert "corrected_text_old123" not in fake_session_state
    assert fake_session_state["m1_upload_result"].recipe_id == "new123"
    assert fake_session_state["m1_presigned_url"] == "https://signed.example/audio"
    assert fake_session_state["m1_selected_language"] == "en-IN"
    assert fake_session_state["m1_audio_bytes"] == b"RIFFmicbytes"
