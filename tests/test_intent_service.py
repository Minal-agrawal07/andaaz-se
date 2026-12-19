"""Mocked offline unit tests for Milestone 6 Step 1: Recipe Intent Validation."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.aws.s3_service import AudioUploadResult
from src.config import AppConfig
from src.core.prompts import build_intent_validation_prompts
from src.models import Recipe, RecipeValidationError
from src.providers.gemini_recipe_provider import INTENT_RESPONSE_SCHEMA, GeminiRecipeProvider
from src.services.ai_errors import AuthenticationError, QuotaExhaustedError
from src.services.intent_service import RecipeIntentResult, RecipeIntentValidationService
from src.services.recipe_service import RecipeGenerationService
from src.services.transcription_service import CorrectedTranscript, TranscriptionResult
from src.ui.editor_view import _run_recipe_generation, validate_and_extract_recipe


class _FakeIntentProvider:
    """Deterministic offline mock for IntentClassifierProvider."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.calls: list[tuple[str, str]] = []

    def classify_intent_json(self, *, system_prompt: str, user_prompt: str) -> str:
        self.calls.append((system_prompt, user_prompt))
        return json.dumps(self.payload, ensure_ascii=False)


class _FakeHttpResponse:
    def __init__(self, status_code: int, json_data: Any) -> None:
        self.status_code = status_code
        self._json_data = json_data
        self.headers: dict[str, str] = {}
        self.text = ""

    def json(self) -> Any:
        return self._json_data


def _test_config() -> AppConfig:
    return AppConfig(
        aws_profile="andaaz-se",
        aws_region="ap-south-1",
        s3_bucket_name="test-private-bucket",
        bedrock_model_id="",
        log_level="INFO",
        max_audio_size_mb=25,
        default_language_code="auto",
        whisper_model_size="small",
        whisper_device="cpu",
        whisper_compute_type="int8",
        gemini_api_key="fake-key",
        gemini_recipe_model="gemini-3.5-flash-lite",
        gemini_transcribe_model="gemini-transcribe-1",
    )


def _sample_recipe_obj(recipe_id: str, language: str, transcript: str) -> Recipe:
    return Recipe.from_dict(
        {
            "recipe_id": recipe_id,
            "recipe_title": "Test Dish",
            "language": language,
            "ingredients": [{"name": "Salt", "quantity": "thoda sa", "unit": None, "notes": "andaaz se"}],
            "preparation_steps": ["Cook gently."],
            "source_transcript": transcript,
        }
    )


@pytest.mark.parametrize(
    ("transcript", "language", "explanation"),
    [
        (
            "दो उबले आलू लें, थोड़ा सा नमक और स्वादानुसार मिर्ची डालकर तवे पर सेकें।",
            "hi-IN",
            "Contains clear Hindi ingredients and cooking steps.",
        ),
        (
            "Boil two cups of water, add ginger and tea leaves, and simmer with milk.",
            "en-IN",
            "Describes ingredients and step-by-step preparation.",
        ),
        (
            "Um... pehle potatoes boil kar lena, phir unko mash karna, aur thoda sa namak andaaz se daal dena.",
            "hinglish",
            "Natural Hinglish family narration with ingredients and cooking actions.",
        ),
    ],
)
def test_intent_validation_accepts_hindi_english_and_hinglish_recipes(
    transcript: str,
    language: str,
    explanation: str,
) -> None:
    """Valid Hindi, English, and informal Hinglish recipes pass validation and proceed to extraction."""
    intent_provider = _FakeIntentProvider(
        {"intent": "RECIPE", "confidence": 0.94, "explanation": explanation}
    )
    intent_service = RecipeIntentValidationService(provider=intent_provider)

    mock_recipe_service = MagicMock(spec=RecipeGenerationService)
    expected_recipe = _sample_recipe_obj("rec_ok", language, transcript)
    mock_recipe_service.extract_recipe.return_value = expected_recipe

    intent_result, recipe = validate_and_extract_recipe(
        intent_service=intent_service,
        recipe_service=mock_recipe_service,
        recipe_id="rec_ok",
        transcript_text=transcript,
        language=language,
    )

    assert len(intent_provider.calls) == 1
    sys_prompt, user_prompt = intent_provider.calls[0]
    assert "thoda sa" in sys_prompt
    assert "andaaz se" in sys_prompt
    assert transcript in user_prompt
    assert intent_result.intent == "RECIPE"
    assert intent_result.is_recipe is True
    assert intent_result.confidence == 0.94
    assert recipe is expected_recipe
    mock_recipe_service.extract_recipe.assert_called_once()


@pytest.mark.parametrize(
    ("transcript", "explanation"),
    [
        (
            "Kal shaam ko hum sab market gaye the aur bahut traffic mila wapas aate time.",
            "Casual family conversation about traffic with no recipe or cooking instructions.",
        ),
        (
            "La la la, aaj mausam suhana hai, chalo gaana gaate hain baarish mein.",
            "Appears to be song lyrics or casual singing rather than a cooking recipe.",
        ),
    ],
)
def test_not_recipe_conversation_or_song_never_calls_recipe_extraction(
    transcript: str,
    explanation: str,
) -> None:
    """Random conversations and songs return NOT_RECIPE and skip recipe extraction completely."""
    intent_provider = _FakeIntentProvider(
        {"intent": "NOT_RECIPE", "confidence": 0.97, "explanation": explanation}
    )
    intent_service = RecipeIntentValidationService(provider=intent_provider)
    mock_recipe_service = MagicMock(spec=RecipeGenerationService)

    intent_result, recipe = validate_and_extract_recipe(
        intent_service=intent_service,
        recipe_service=mock_recipe_service,
        recipe_id="rec_blocked",
        transcript_text=transcript,
        language="hinglish",
    )

    assert intent_result.intent == "NOT_RECIPE"
    assert intent_result.is_recipe is False
    assert intent_result.confidence == 0.97
    assert intent_result.explanation == explanation
    assert recipe is None
    mock_recipe_service.extract_recipe.assert_not_called()


@pytest.mark.parametrize("short_text", ["", "   ", "hello", "haan ji"])
def test_empty_or_very_short_transcript_returns_uncertain_without_api_call(short_text: str) -> None:
    """Empty or very short transcripts short-circuit to UNCERTAIN without invoking any API or extraction."""
    intent_provider = _FakeIntentProvider(
        {"intent": "RECIPE", "confidence": 1.0, "explanation": "Should never be called"}
    )
    intent_service = RecipeIntentValidationService(provider=intent_provider)
    mock_recipe_service = MagicMock(spec=RecipeGenerationService)

    intent_result, recipe = validate_and_extract_recipe(
        intent_service=intent_service,
        recipe_service=mock_recipe_service,
        recipe_id="rec_short",
        transcript_text=short_text,
        language="auto",
    )

    assert intent_result.intent == "UNCERTAIN"
    assert intent_result.is_recipe is False
    assert recipe is None
    assert len(intent_provider.calls) == 0
    mock_recipe_service.extract_recipe.assert_not_called()


def test_ambiguous_transcript_returns_uncertain_and_blocks_extraction() -> None:
    """Ambiguous transcripts classified as UNCERTAIN never trigger recipe extraction."""
    ambiguous_text = "Mujhe aloo aur paneer pasand hai lekin aaj kitchen mein kuch banaya nahi."
    intent_provider = _FakeIntentProvider(
        {
            "intent": "UNCERTAIN",
            "confidence": 0.62,
            "explanation": "Mentions ingredients only without cooking steps or dish preparation.",
        }
    )
    intent_service = RecipeIntentValidationService(provider=intent_provider)
    mock_recipe_service = MagicMock(spec=RecipeGenerationService)

    intent_result, recipe = validate_and_extract_recipe(
        intent_service=intent_service,
        recipe_service=mock_recipe_service,
        recipe_id="rec_ambig",
        transcript_text=ambiguous_text,
        language="hinglish",
    )

    assert intent_result.intent == "UNCERTAIN"
    assert intent_result.confidence == 0.62
    assert recipe is None
    mock_recipe_service.extract_recipe.assert_not_called()


def test_editor_generation_preserves_audio_and_transcript_when_blocked_or_uncertain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When intent is NOT_RECIPE or UNCERTAIN, original audio & transcripts remain untouched in session_state."""
    fake_state: dict[str, Any] = {
        "m1_upload_result": AudioUploadResult(
            recipe_id="rec_mem_01",
            bucket="test-private-bucket",
            s3_key="audio/rec_mem_01/talk.wav",
            s3_uri="s3://test-private-bucket/audio/rec_mem_01/talk.wav",
            original_filename="talk.wav",
            content_type="audio/wav",
            size_bytes=1234,
        ),
        "m1_audio_bytes": b"RIFFdemo",
        "m2_transcript_result": TranscriptionResult(
            recipe_id="rec_mem_01",
            text="Aaj dhoop bahut tez hai aur hum park ja rahe hain.",
            selected_language_code="auto",
            whisper_language="auto",
            detected_language="hinglish",
            language_probability=0.9,
            duration_seconds=4.0,
            model_size="gemini-transcribe-1",
            device="cloud",
            compute_type="api",
            audio_s3_key="audio/rec_mem_01/talk.wav",
            audio_s3_uri="s3://test-private-bucket/audio/rec_mem_01/talk.wav",
            created_at_utc="2026-12-18T10:00:00+00:00",
            segments=[],
        ),
        "m2_corrected_result": CorrectedTranscript(
            recipe_id="rec_mem_01",
            corrected_text="Aaj dhoop bahut tez hai aur hum park ja rahe hain.",
            original_transcript_s3_key="transcripts/rec_mem_01/transcript.json",
            language="auto",
            updated_at_utc="2026-12-18T10:01:00+00:00",
        ),
        "corrected_text_rec_mem_01": "Aaj dhoop bahut tez hai aur hum park ja rahe hain.",
        "m3_recipe_result": _sample_recipe_obj("rec_mem_01", "hinglish", "stale"),
    }

    fake_intent_service = MagicMock()
    fake_intent_service.validate_transcript.return_value = RecipeIntentResult(
        intent="NOT_RECIPE",
        confidence=0.95,
        explanation="General conversation about weather and going to the park.",
    )
    fake_recipe_service = MagicMock()

    monkeypatch.setattr("src.ui.editor_view.st.session_state", fake_state)
    monkeypatch.setattr("src.ui.editor_view.build_intent_service_from_config", lambda cfg: fake_intent_service)
    monkeypatch.setattr(
        "src.ui.editor_view.build_recipe_service_from_config",
        lambda cfg: (fake_recipe_service, "google-ai-studio", "gemini-3.5-flash-lite"),
    )

    _run_recipe_generation(
        config=_test_config(),
        recipe_id="rec_mem_01",
        language="hinglish",
        transcript_text="Aaj dhoop bahut tez hai aur hum park ja rahe hain.",
        contributor_name=None,
    )

    fake_recipe_service.extract_recipe.assert_not_called()
    assert fake_state["m3_intent_result"].intent == "NOT_RECIPE"
    assert "m3_recipe_result" not in fake_state
    assert "m3_saved_recipe_s3_result" not in fake_state
    assert fake_state["m1_audio_bytes"] == b"RIFFdemo"
    assert fake_state["m2_transcript_result"].text == "Aaj dhoop bahut tez hai aur hum park ja rahe hain."
    assert fake_state["m2_corrected_result"].corrected_text == "Aaj dhoop bahut tez hai aur hum park ja rahe hain."


def test_gemini_recipe_provider_classify_intent_json_uses_schema_and_handles_errors() -> None:
    """GeminiRecipeProvider.classify_intent_json uses INTENT_RESPONSE_SCHEMA and propagates typed errors."""
    captured: list[dict[str, Any]] = []

    def fake_post(url: str, *, headers: dict[str, str], json: Any, timeout: float) -> _FakeHttpResponse:
        captured.append(json)
        return _FakeHttpResponse(
            200,
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": '{"intent": "RECIPE", "confidence": 0.91, "explanation": "Valid recipe"}'
                                }
                            ]
                        }
                    }
                ]
            },
        )

    provider = GeminiRecipeProvider(api_key="fake-key", http_post=fake_post)
    sys_p, user_p = build_intent_validation_prompts(
        transcript_text="Ek cup paani ubaal kar chai patti daalein.",
        language="hi-IN",
    )
    raw = provider.classify_intent_json(system_prompt=sys_p, user_prompt=user_p)
    parsed = RecipeIntentResult.from_dict(json.loads(raw))
    assert parsed.intent == "RECIPE"
    assert captured[0]["generationConfig"]["responseSchema"] == INTENT_RESPONSE_SCHEMA

    auth_provider = GeminiRecipeProvider(
        api_key="bad-key",
        http_post=lambda *a, **kw: _FakeHttpResponse(403, {"error": {"message": "API_KEY_INVALID"}}),
    )
    with pytest.raises(AuthenticationError):
        RecipeIntentValidationService(provider=auth_provider).validate_transcript(
            transcript_text="Ek cup paani aur chai patti",
            language="hi-IN",
        )

    quota_provider = GeminiRecipeProvider(
        api_key="fake-key",
        http_post=lambda *a, **kw: _FakeHttpResponse(429, {"error": {"message": "Daily RPD quota exceeded"}}),
    )
    with pytest.raises(QuotaExhaustedError):
        RecipeIntentValidationService(provider=quota_provider).validate_transcript(
            transcript_text="Ek cup paani aur chai patti",
            language="hi-IN",
        )


def test_intent_result_validation_rejects_malformed_json_outputs() -> None:
    """Invalid intent label, out-of-range confidence, or blank explanation fail cleanly."""
    with pytest.raises(RecipeValidationError, match="Invalid recipe intent"):
        RecipeIntentResult.from_dict({"intent": "MAYBE", "confidence": 0.5, "explanation": "Unsure"})

    with pytest.raises(RecipeValidationError, match="out of bounds"):
        RecipeIntentResult.from_dict({"intent": "RECIPE", "confidence": 1.5, "explanation": "Too high"})

    with pytest.raises(RecipeValidationError, match="explanation"):
        RecipeIntentResult.from_dict({"intent": "RECIPE", "confidence": 0.8, "explanation": "   "})
