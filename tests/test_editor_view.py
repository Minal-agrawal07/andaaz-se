"""Mocked offline unit tests for Milestone 3 recipe editor UI helpers and S3 recipe saving."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from src.aws.s3_service import JsonUploadResult
from src.config import AppConfig
from src.models import Recipe, RecipeIngredient, RecipeValidationError
from src.providers.gemini_transcribe_provider import GeminiTranscribeProvider
from src.services.ai_errors import MissingAPIKeyError
from src.services.transcription_service import CorrectedTranscript, TranscriptionResult
from src.ui.editor_view import (
    build_edited_recipe_dict,
    build_recipe_service_from_config,
    clear_recipe_editor_state,
    populate_editor_session_state,
    resolve_recipe_input_transcript,
    rows_to_ingredients,
    save_final_recipe_to_s3,
)
from src.ui.upload_view import _build_transcription_service


def _test_config(*, gemini_key: str = "fake-gemini-key") -> AppConfig:
    return AppConfig(
        aws_profile="andaaz-se",
        aws_region="ap-south-1",
        s3_bucket_name="test-private-bucket",
        bedrock_model_id="",
        log_level="INFO",
        max_audio_size_mb=25,
        default_language_code="hi-IN",
        whisper_model_size="small",
        whisper_device="cpu",
        whisper_compute_type="int8",
        gemini_api_key=gemini_key,
        gemini_recipe_model="gemini-3.5-flash-lite",
        gemini_transcribe_model="gemini-transcribe-1",
    )


def _sample_raw_transcript(recipe_id: str = "rec101") -> TranscriptionResult:
    return TranscriptionResult(
        recipe_id=recipe_id,
        text="Raw transcript with typo.",
        selected_language_code="hi-IN",
        whisper_language="hi",
        detected_language="hi",
        language_probability=1.0,
        duration_seconds=12.0,
        model_size="gemini-transcribe-1",
        device="cloud",
        compute_type="api",
        audio_s3_key=f"audio/{recipe_id}/clip.wav",
        audio_s3_uri=f"s3://test-private-bucket/audio/{recipe_id}/clip.wav",
        created_at_utc="2026-12-18T00:00:00+00:00",
        segments=[],
    )


def test_resolve_recipe_input_transcript_prefers_corrected_transcript() -> None:
    """Recipe generator prefers saved corrected transcript over raw transcript."""
    raw = _sample_raw_transcript("rec101")
    corrected = CorrectedTranscript(
        recipe_id="rec101",
        corrected_text="Two boiled potatoes, chopped coriander, salt andaaz se.",
        original_transcript_s3_key="transcripts/rec101/transcript.json",
        language="hi-IN",
        updated_at_utc="2026-12-18T01:00:00+00:00",
    )
    state: dict[str, Any] = {
        "m2_transcript_result": raw,
        "m2_corrected_result": corrected,
    }

    text, label = resolve_recipe_input_transcript("rec101", state)
    assert text == "Two boiled potatoes, chopped coriander, salt andaaz se."
    assert "Corrected" in label


def test_resolve_recipe_input_transcript_falls_back_to_raw_when_not_corrected() -> None:
    """When user hasn't corrected transcript yet, raw transcript is used cleanly."""
    state: dict[str, Any] = {"m2_transcript_result": _sample_raw_transcript("rec102")}
    text, label = resolve_recipe_input_transcript("rec102", state)
    assert text == "Raw transcript with typo."
    assert label == "Original Raw Transcript"


def test_build_recipe_service_from_config_requires_api_key() -> None:
    """Missing GEMINI_API_KEY raises MissingAPIKeyError without live calls."""
    with pytest.raises(MissingAPIKeyError):
        build_recipe_service_from_config(_test_config(gemini_key=""))

    service, provider_name, model_name = build_recipe_service_from_config(_test_config(gemini_key="demo"))
    assert service is not None
    assert provider_name == "google-ai-studio"
    assert model_name == "gemini-3.5-flash-lite"


def test_editor_state_populate_and_clear() -> None:
    """Editor session state stores per-recipe values and clears cleanly on reset."""
    recipe = Recipe(
        recipe_id="rec103",
        recipe_title="Dadi ka Aloo Paratha",
        description="Family weekend breakfast",
        language="hi-IN",
        ingredients=[
            RecipeIngredient(name="Boiled potatoes", quantity="2", unit=None, notes="mashed"),
            RecipeIngredient(name="Salt", quantity=None, unit=None, notes="andaaz se"),
        ],
        preparation_steps=["Mix potatoes and salt.", "Stuff dough and roast with ghee."],
        preparation_time=None,
        cooking_time="15 minutes",
        servings=None,
        cuisine="North Indian",
        category="Breakfast",
        source_transcript="Do uble aloo aur namak andaaz se.",
        contributor_name="Dadi",
    )
    state: dict[str, Any] = {"m3_recipe_result": recipe}
    populate_editor_session_state(recipe, state)

    assert state["m3_editor_rec103_title"] == "Dadi ka Aloo Paratha"
    assert state["m3_editor_rec103_prep_time"] == ""
    assert state["m3_editor_rec103_ingredients"][1]["quantity"] == ""
    assert state["m3_editor_rec103_ingredients"][1]["notes"] == "andaaz se"

    clear_recipe_editor_state(state)
    assert "m3_recipe_result" not in state
    assert "m3_editor_rec103_title" not in state


def test_save_final_recipe_to_s3_saves_metadata_without_overwriting_audio_or_transcripts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Saving final recipe writes recipes/<id>/recipe.json with metadata & preserves missing nulls."""
    fake_s3_service = MagicMock()
    fake_s3_service.upload_json_object.return_value = JsonUploadResult(
        recipe_id="rec104",
        bucket="test-private-bucket",
        s3_key="recipes/rec104/recipe.json",
        s3_uri="s3://test-private-bucket/recipes/rec104/recipe.json",
        size_bytes=512,
    )
    monkeypatch.setattr(
        "src.ui.editor_view.S3StorageService.from_config",
        lambda cfg: fake_s3_service,
    )

    edited = build_edited_recipe_dict(
        recipe_title="Adrak Chai",
        description="",
        contributor_name="Nani",
        cuisine="Indian",
        category="Beverage",
        preparation_time="",
        cooking_time="10 minutes",
        servings="",
        ingredient_rows=[
            {"name": "Tea leaves", "quantity": "2", "unit": "tsp", "notes": ""},
            {"name": "Ginger", "quantity": "", "unit": "", "notes": "andaaz se crushed"},
            {"name": "", "quantity": "", "unit": "", "notes": ""},
        ],
        steps_text="Boil water with ginger.\nAdd tea leaves and milk.\n",
    )

    recipe, upload_res, payload = save_final_recipe_to_s3(
        config=_test_config(),
        edited_data=edited,
        recipe_id="rec104",
        language="hi-IN",
        source_transcript="Adrak thoda koot kar chai mein daalein.",
        provider_name="google-ai-studio",
        model_name="gemini-3.5-flash-lite",
        audio_s3_key="audio/rec104/chai.wav",
        raw_transcript_s3_key="transcripts/rec104/transcript.json",
        corrected_transcript_s3_key="transcripts/rec104/corrected_transcript.json",
    )

    assert upload_res.s3_key == "recipes/rec104/recipe.json"
    assert recipe.preparation_time is None
    assert recipe.servings is None
    assert recipe.ingredients[1].quantity is None
    assert recipe.contributor_name == "Nani"

    fake_s3_service.upload_json_object.assert_called_once()
    call_kwargs = fake_s3_service.upload_json_object.call_args.kwargs
    assert call_kwargs["recipe_id"] == "rec104"
    assert call_kwargs["s3_key"] == "recipes/rec104/recipe.json"
    assert payload["metadata"]["provider"] == "google-ai-studio"
    assert payload["metadata"]["model"] == "gemini-3.5-flash-lite"
    assert payload["metadata"]["audio_s3_key"] == "audio/rec104/chai.wav"
    assert payload["metadata"]["raw_transcript_s3_key"] == "transcripts/rec104/transcript.json"
    assert payload["metadata"]["corrected_transcript_s3_key"] == "transcripts/rec104/corrected_transcript.json"
    assert payload["metadata"]["created_at_utc"]


def test_save_final_recipe_rejects_incomplete_or_invalid_recipe_before_s3(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing title, missing ingredients, or missing steps raises RecipeValidationError without S3 upload."""
    fake_s3_service = MagicMock()
    monkeypatch.setattr(
        "src.ui.editor_view.S3StorageService.from_config",
        lambda cfg: fake_s3_service,
    )

    incomplete = build_edited_recipe_dict(
        recipe_title="",
        description="",
        contributor_name="",
        cuisine="",
        category="",
        preparation_time="",
        cooking_time="",
        servings="",
        ingredient_rows=[{"name": "Water", "quantity": "", "unit": "", "notes": ""}],
        steps_text="",
    )

    with pytest.raises(RecipeValidationError):
        save_final_recipe_to_s3(
            config=_test_config(),
            edited_data=incomplete,
            recipe_id="rec105",
            language="en-IN",
            source_transcript="Some audio",
            provider_name="google-ai-studio",
            model_name="gemini-3.5-flash-lite",
        )

    fake_s3_service.upload_json_object.assert_not_called()


def test_rows_to_ingredients_supports_dataframe_like_output() -> None:
    """st.data_editor DataFrame-like objects normalize identically to list of dicts."""
    fake_df = MagicMock()
    fake_df.to_dict.return_value = [
        {"name": "Sugar", "quantity": "1", "unit": "tbsp", "notes": ""},
        {"name": "", "quantity": "", "unit": "", "notes": ""},
    ]
    parsed = rows_to_ingredients(fake_df)
    assert parsed == [{"name": "Sugar", "quantity": "1", "unit": "tbsp", "notes": None}]


def test_build_transcription_service_wires_gemini_primary_and_whisper_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When GEMINI_API_KEY is present, GeminiTranscribeProvider is primary with Faster-Whisper fallback."""
    fake_whisper = MagicMock()
    monkeypatch.setattr("src.ui.upload_view._get_cached_transcription_service", lambda *a: fake_whisper)

    with_key = _build_transcription_service(_test_config(gemini_key="test-key"))
    assert isinstance(with_key._primary, GeminiTranscribeProvider)
    assert with_key._fallback is fake_whisper

    without_key = _build_transcription_service(_test_config(gemini_key=""))
    assert without_key._primary is None
    assert without_key._fallback is fake_whisper
