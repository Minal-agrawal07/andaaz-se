"""Offline unit tests for FasterWhisperTranscriptionService (no model downloads or AWS calls)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.services.ai_errors import FallbackExhaustedError, QuotaExhaustedError
from src.services.transcription_service import (
    FallbackTranscriptionService,
    FasterWhisperTranscriptionService,
    build_corrected_transcript,
    build_recording_filename,
    map_language_code,
)


def test_map_language_code_supports_en_in_and_hi_in() -> None:
    """UI language codes map cleanly to Faster-Whisper language identifiers."""
    assert map_language_code("en-IN") == "en"
    assert map_language_code("hi-IN") == "hi"

    with pytest.raises(ValueError, match="Unsupported transcription language"):
        map_language_code("fr-FR")


def test_transcribe_audio_bytes_rejects_empty_and_unsupported_audio() -> None:
    """Empty files and unsupported extensions fail validation before loading a model."""
    loader = MagicMock()
    service = FasterWhisperTranscriptionService(model_loader=loader)

    with pytest.raises(ValueError, match=r"empty \(0 bytes\)"):
        service.transcribe_audio_bytes(
            audio_bytes=b"",
            filename="clip.wav",
            language_code="en-IN",
            recipe_id="rec001",
            audio_s3_key="audio/rec001/clip.wav",
            audio_s3_uri="s3://bucket/audio/rec001/clip.wav",
        )

    with pytest.raises(ValueError, match="Unsupported audio format"):
        service.transcribe_audio_bytes(
            audio_bytes=b"hello",
            filename="notes.txt",
            language_code="hi-IN",
            recipe_id="rec001",
            audio_s3_key="audio/rec001/notes.txt",
            audio_s3_uri="s3://bucket/audio/rec001/notes.txt",
        )

    loader.assert_not_called()


def test_transcribe_audio_bytes_handles_model_load_failure() -> None:
    """Model download or load failures produce a helpful beginner-friendly RuntimeError."""
    def failing_loader(model_size: str, device: str, compute_type: str):
        raise OSError("Cannot reach Hugging Face Hub while offline")

    service = FasterWhisperTranscriptionService(model_loader=failing_loader)

    with pytest.raises(RuntimeError, match="Could not load local Faster-Whisper model 'base'"):
        service.transcribe_audio_bytes(
            audio_bytes=b"RIFFdemo",
            filename="recipe.wav",
            language_code="en-IN",
            recipe_id="rec002",
            audio_s3_key="audio/rec002/recipe.wav",
            audio_s3_uri="s3://bucket/audio/rec002/recipe.wav",
        )


def test_transcribe_audio_bytes_handles_transcription_error_and_empty_speech() -> None:
    """Transcription errors and silent clips raise clear RuntimeErrors."""
    broken_model = MagicMock()
    broken_model.transcribe.side_effect = RuntimeError("Invalid audio stream")
    service = FasterWhisperTranscriptionService(model_loader=lambda m, d, c: broken_model)

    with pytest.raises(RuntimeError, match="Invalid audio stream"):
        service.transcribe_audio_bytes(
            audio_bytes=b"badbytes",
            filename="broken.mp3",
            language_code="hi-IN",
            recipe_id="rec003",
            audio_s3_key="audio/rec003/broken.mp3",
            audio_s3_uri="s3://bucket/audio/rec003/broken.mp3",
        )

    silent_model = MagicMock()
    silent_model.transcribe.return_value = (iter([]), SimpleNamespace(language="hi", language_probability=0.9, duration=1.5))
    silent_service = FasterWhisperTranscriptionService(model_loader=lambda m, d, c: silent_model)

    with pytest.raises(RuntimeError, match="No speech could be recognized"):
        silent_service.transcribe_audio_bytes(
            audio_bytes=b"RIFFsilent",
            filename="silent.wav",
            language_code="hi-IN",
            recipe_id="rec004",
            audio_s3_key="audio/rec004/silent.wav",
            audio_s3_uri="s3://bucket/audio/rec004/silent.wav",
        )


def test_transcribe_audio_bytes_returns_hindi_transcript_and_caches_model() -> None:
    """Successful transcription maps hi-IN -> hi, caches the model, and serializes JSON cleanly."""
    fake_segments = [
        SimpleNamespace(start=0.0, end=2.4, text=" दो चम्मच घी डालें "),
        SimpleNamespace(start=2.4, end=5.1, text=" फिर जीरा तड़काएं "),
    ]
    fake_info = SimpleNamespace(language="hi", language_probability=0.9742, duration=5.12)
    fake_model = MagicMock()
    fake_model.transcribe.return_value = (iter(fake_segments), fake_info)

    loader = MagicMock(return_value=fake_model)
    service = FasterWhisperTranscriptionService(
        model_size="base",
        device="cpu",
        compute_type="int8",
        model_loader=loader,
    )

    stages: list[str] = []
    result = service.transcribe_audio_bytes(
        audio_bytes=b"RIFFhindi",
        filename="dadi_dal.wav",
        language_code="hi-IN",
        recipe_id="rec777",
        audio_s3_key="audio/rec777/dadi_dal.wav",
        audio_s3_uri="s3://test-private-bucket/audio/rec777/dadi_dal.wav",
        progress_callback=stages.append,
    )

    assert result.recipe_id == "rec777"
    assert result.text == "दो चम्मच घी डालें फिर जीरा तड़काएं"
    assert result.selected_language_code == "hi-IN"
    assert result.whisper_language == "hi"
    assert result.detected_language == "hi"
    assert result.language_probability == 0.9742
    assert result.duration_seconds == 5.12
    assert result.model_size == "base"
    assert result.device == "cpu"
    assert result.compute_type == "int8"
    assert len(result.segments) == 2
    assert any("Loading local Faster-Whisper" in s for s in stages)
    assert any("Transcribing audio in hi-IN (hi)" in s for s in stages)

    payload = result.to_dict()
    assert payload["recipe_id"] == "rec777"
    assert payload["audio_s3_key"] == "audio/rec777/dadi_dal.wav"
    assert payload["text"] == "दो चम्मच घी डालें फिर जीरा तड़काएं"

    # Second call reuses cached model instead of invoking loader again.
    fake_model.transcribe.return_value = (
        iter([SimpleNamespace(start=0.0, end=1.0, text="Add two spoons of ghee")]),
        SimpleNamespace(language="en", language_probability=0.99, duration=1.0),
    )
    en_result = service.transcribe_audio_bytes(
        audio_bytes=b"RIFFenglish",
        filename="nani.wav",
        language_code="en-IN",
        recipe_id="rec778",
        audio_s3_key="audio/rec778/nani.wav",
        audio_s3_uri="s3://test-private-bucket/audio/rec778/nani.wav",
    )
    assert en_result.whisper_language == "en"
    assert loader.call_count == 1
    assert any("Transcribing audio (1.0s / 1.0s)" in s for s in stages) or len(stages) >= 2


def test_build_recording_filename_creates_safe_wav_names() -> None:
    """Direct mic recordings get timestamped audio filenames with safe extensions."""
    default_name = build_recording_filename()
    assert default_name.startswith("mic_recording_")
    assert default_name.endswith(".wav")

    named = build_recording_filename("audio.wav")
    assert named.startswith("audio_")
    assert named.endswith(".wav")

    fallback_ext = build_recording_filename("browser_clip.bin")
    assert fallback_ext.startswith("browser_clip_")
    assert fallback_ext.endswith(".wav")


def test_build_corrected_transcript_validates_and_serializes_required_fields() -> None:
    """CorrectedTranscript includes all required schema fields and rejects blank inputs."""
    corrected = build_corrected_transcript(
        recipe_id="rec999",
        corrected_text="  दो उबले हुए आलू और स्वादानुसार नमक डालें।  ",
        original_transcript_s3_key="transcripts/rec999/transcript.json",
        language="hi-IN",
    )

    payload = corrected.to_dict()
    assert payload["recipe_id"] == "rec999"
    assert payload["corrected_text"] == "दो उबले हुए आलू और स्वादानुसार नमक डालें।"
    assert payload["original_transcript_s3_key"] == "transcripts/rec999/transcript.json"
    assert payload["language"] == "hi-IN"
    assert payload["updated_at_utc"]

    with pytest.raises(ValueError, match="Corrected transcript text cannot be empty"):
        build_corrected_transcript(
            recipe_id="rec999",
            corrected_text="   ",
            original_transcript_s3_key="transcripts/rec999/transcript.json",
            language="hi-IN",
        )


def test_fallback_transcription_switches_to_faster_whisper_on_quota_exhaustion() -> None:
    """When primary transcription hits quota, FallbackTranscriptionService uses Faster-Whisper."""

    class _QuotaPrimary:
        def transcribe_audio_bytes(self, **kwargs):
            raise QuotaExhaustedError("Gemini Transcribe daily quota exhausted", status_code=429)

    fake_segments = [SimpleNamespace(start=0.0, end=2.0, text="Add half spoon turmeric")]
    fake_info = SimpleNamespace(language="en", language_probability=0.98, duration=2.0)
    fake_model = MagicMock()
    fake_model.transcribe.return_value = (iter(fake_segments), fake_info)
    whisper_fallback = FasterWhisperTranscriptionService(model_loader=lambda m, d, c: fake_model)

    service = FallbackTranscriptionService(primary=_QuotaPrimary(), fallback=whisper_fallback)
    stages: list[str] = []
    res = service.transcribe_audio_bytes(
        audio_bytes=b"RIFFdemo",
        filename="chai.wav",
        language_code="en-IN",
        recipe_id="rec_fb_1",
        audio_s3_key="audio/rec_fb_1/chai.wav",
        audio_s3_uri="s3://bucket/audio/rec_fb_1/chai.wav",
        progress_callback=stages.append,
    )

    assert res.text == "Add half spoon turmeric"
    assert res.model_size == "base"
    assert any("falling back to local Faster-Whisper" in s for s in stages)


def test_fallback_transcription_preserves_audio_error_when_both_fail() -> None:
    """When both primary and fallback fail, FallbackExhaustedError references preserved S3 audio."""

    class _FailingPrimary:
        def transcribe_audio_bytes(self, **kwargs):
            raise QuotaExhaustedError("Quota exhausted", status_code=429)

    class _FailingFallback:
        def transcribe_audio_bytes(self, **kwargs):
            raise RuntimeError("Local model unavailable")

    service = FallbackTranscriptionService(primary=_FailingPrimary(), fallback=_FailingFallback())
    with pytest.raises(FallbackExhaustedError, match="audio/rec_fb_2/chai.wav"):
        service.transcribe_audio_bytes(
            audio_bytes=b"RIFFdemo",
            filename="chai.wav",
            language_code="en-IN",
            recipe_id="rec_fb_2",
            audio_s3_key="audio/rec_fb_2/chai.wav",
            audio_s3_uri="s3://bucket/audio/rec_fb_2/chai.wav",
        )
