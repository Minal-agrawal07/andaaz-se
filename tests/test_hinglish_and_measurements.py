"""Offline unit tests for Milestone 5 Step 1: Hinglish support and traditional andaaz-se measurements."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from streamlit.testing.v1 import AppTest

from src.aws.s3_service import JsonUploadResult
from src.config import SUPPORTED_INPUT_LANGUAGES, AppConfig, load_config
from src.core.prompts import build_recipe_extraction_prompts
from src.models import Recipe, RecipeIngredient, classify_quantity_kind
from src.providers.gemini_transcribe_provider import GeminiTranscribeProvider
from src.services.recipe_service import RecipeGenerationService, build_recipe_s3_payload
from src.services.transcription_service import (
    FasterWhisperTranscriptionService,
    detect_transcript_language,
    map_language_code,
    resolve_recipe_language,
)
from src.ui.editor_view import build_edited_recipe_dict, ingredients_to_rows, save_final_recipe_to_s3


class _FakeRecipeProvider:
    """Deterministic local RecipeLLMProvider mock capturing prompts without live API calls."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.calls: list[tuple[str, str]] = []

    def generate_recipe_json(self, *, system_prompt: str, user_prompt: str) -> str:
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


def test_supported_input_languages_include_auto_hinglish_hi_and_en(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auto-detect and Hinglish are supported cleanly in configuration."""
    monkeypatch.delenv("DEFAULT_LANGUAGE_CODE", raising=False)
    assert SUPPORTED_INPUT_LANGUAGES == ("auto", "hinglish", "hi-IN", "en-IN")
    assert map_language_code("auto") is None
    assert map_language_code("hinglish") is None
    assert map_language_code("hi-IN") == "hi"
    assert map_language_code("en-IN") == "en"

    env_file = tmp_path / ".env"
    env_file.write_text("DEFAULT_LANGUAGE_CODE=hinglish\n", encoding="utf-8")
    cfg = load_config(env_file=env_file)
    assert cfg.default_language_code == "hinglish"


def test_detect_transcript_language_and_auto_whisper_hinglish() -> None:
    """Hinglish sentences switching Hindi and English are detected automatically."""
    hinglish_text = (
        "Pehle potatoes boil kar lena, phir unko mash karna. "
        "Uske baad thoda sa namak aur mirchi daal dena."
    )
    lang, prob = detect_transcript_language(hinglish_text)
    assert lang == "hinglish"
    assert prob >= 0.85
    assert resolve_recipe_language("auto", lang) == "hinglish"

    hi_lang, _ = detect_transcript_language("दो उबले आलू में थोड़ा सा नमक डालें।")
    assert hi_lang == "hi"
    assert resolve_recipe_language("auto", hi_lang) == "hi-IN"

    en_lang, _ = detect_transcript_language("Boil two potatoes and add salt to taste.")
    assert en_lang == "en"
    assert resolve_recipe_language("auto", en_lang) == "en-IN"

    # Faster-Whisper passes language=None when set to auto so speaker isn't forced.
    fake_model = MagicMock()
    fake_model.transcribe.return_value = (
        [SimpleNamespace(start=0.0, end=4.5, text=hinglish_text)],
        SimpleNamespace(language="hi", language_probability=0.88, duration=4.5),
    )
    whisper = FasterWhisperTranscriptionService(model_loader=lambda *a: fake_model)
    result = whisper.transcribe_audio_bytes(
        audio_bytes=b"RIFFaudio",
        filename="hinglish.wav",
        language_code="auto",
        recipe_id="rec_hinglish_01",
        audio_s3_key="audio/rec_hinglish_01/hinglish.wav",
        audio_s3_uri="s3://bucket/audio/rec_hinglish_01/hinglish.wav",
    )
    assert fake_model.transcribe.call_args.kwargs["language"] is None
    assert result.text == hinglish_text
    assert result.detected_language == "hinglish"

    # GeminiTranscribeProvider also supports auto/hinglish and preserves exact transcript.
    gemini_transcribe = GeminiTranscribeProvider(
        api_key="fake-key",
        http_post=lambda *a, **kw: _FakeHttpResponse(200, {"output_text": hinglish_text}),
    )
    gem_result = gemini_transcribe.transcribe_audio_bytes(
        audio_bytes=b"RIFFaudio",
        filename="hinglish.wav",
        language_code="hinglish",
        recipe_id="rec_hinglish_02",
        audio_s3_key="audio/rec_hinglish_02/hinglish.wav",
        audio_s3_uri="s3://bucket/audio/rec_hinglish_02/hinglish.wav",
    )
    assert gem_result.text == hinglish_text
    assert gem_result.detected_language == "hinglish"
    assert gem_result.whisper_language == "hinglish"


@pytest.mark.parametrize(
    ("phrase", "notes"),
    [
        ("thoda sa", None),
        ("Ek mutthi", None),
        ("Swaad anusaar", None),
        ("Zaroorat ke hisaab se", None),
        ("Andaaz se", None),
        ("As required", None),
        ("A little", None),
        ("To taste", None),
        (None, "swaad anusaar"),
        (None, "thoda sa andaaz se"),
    ],
)
def test_traditional_expressions_classified_as_approximate(phrase: str | None, notes: str | None) -> None:
    """Traditional expressions are distinguished from exact numeric measurements."""
    assert classify_quantity_kind(phrase, None, notes) == "approximate"


def test_numeric_and_approximate_quantities_distinguished_accurately() -> None:
    """Numeric quantities classify as exact while andaaz expressions classify as approximate."""
    exact_ing = RecipeIngredient(name="Basmati rice", quantity="2", unit="cups", notes="washed")
    approx_ing = RecipeIngredient(name="Namak", quantity="thoda sa", unit=None, notes="swaad anusaar")
    handful_ing = RecipeIngredient(name="Fresh dhaniya", quantity="ek mutthi", unit=None, notes="chopped")
    missing_ing = RecipeIngredient(name="Oil", quantity=None, unit=None, notes=None)

    assert exact_ing.quantity_kind == "exact"
    assert approx_ing.quantity_kind == "approximate"
    assert handful_ing.quantity_kind == "approximate"
    assert missing_ing.quantity_kind == "unspecified"


def test_hinglish_recipe_extraction_preserves_mixed_language_and_original_transcript() -> None:
    """Hinglish mixed sentence extracts mixed-language ingredients without translating or inventing amounts."""
    hinglish_transcript = (
        "Pehle potatoes boil kar lena, phir unko mash karna. "
        "Uske baad thoda sa namak aur mirchi daal dena."
    )
    sys_prompt, user_prompt = build_recipe_extraction_prompts(
        recipe_id="hing_01",
        transcript_text=hinglish_transcript,
        language="hinglish",
    )
    assert "Do NOT translate everything into English" in sys_prompt
    assert "thoda sa" in sys_prompt
    assert "ek mutthi" in sys_prompt
    assert "swaad anusaar" in sys_prompt
    assert "zaroorat ke hisaab se" in sys_prompt
    assert hinglish_transcript in user_prompt

    provider = _FakeRecipeProvider(
        {
            "recipe_id": "hing_01",
            "recipe_title": "Mashed Masala Potatoes",
            "description": None,
            "language": "hinglish",
            "ingredients": [
                {"name": "Potatoes", "quantity": None, "unit": None, "notes": "boiled and mashed", "measurement_type": "unspecified"},
                {"name": "Namak", "quantity": "thoda sa", "unit": None, "notes": None, "measurement_type": "approximate"},
                {"name": "Mirchi", "quantity": "thoda sa", "unit": None, "notes": None, "measurement_type": "approximate"},
            ],
            "preparation_steps": [
                "Pehle potatoes boil kar lena, phir unko mash karna.",
                "Uske baad thoda sa namak aur mirchi daal dena.",
            ],
            "preparation_time": None,
            "cooking_time": None,
            "servings": None,
            "cuisine": "Indian",
            "category": None,
            "source_transcript": "AI must not overwrite",
            "contributor_name": None,
        }
    )
    service = RecipeGenerationService(provider=provider)
    recipe = service.extract_recipe(
        recipe_id="hing_01",
        transcript_text=hinglish_transcript,
        language="hinglish",
    )

    assert recipe.source_transcript == hinglish_transcript
    assert recipe.preparation_time is None
    assert recipe.cooking_time is None
    assert recipe.servings is None
    assert recipe.ingredients[1].name == "Namak"
    assert recipe.ingredients[1].quantity == "thoda sa"
    assert recipe.ingredients[1].unit is None
    assert recipe.ingredients[1].quantity_kind == "approximate"
    assert recipe.ingredients[2].name == "Mirchi"
    assert recipe.ingredients[2].quantity == "thoda sa"


def test_hindi_and_english_only_recipes_preserve_numeric_and_approximate_mix() -> None:
    """Both pure Hindi and pure English recipes preserve exact + andaaz quantities cleanly."""
    hindi_text = "दो कप आटा लें, उसमें ज़रूरत के हिसाब से पानी और एक मुट्ठी हरा धनिया मिलाएं।"
    hindi_provider = _FakeRecipeProvider(
        {
            "recipe_id": "hi_mix_01",
            "recipe_title": "धनिया आटा रोटी",
            "description": None,
            "language": "hi-IN",
            "ingredients": [
                {"name": "आटा", "quantity": "2", "unit": "कप", "notes": None},
                {"name": "पानी", "quantity": "zaroorat ke hisaab se", "unit": None, "notes": "गूंथने के लिए"},
                {"name": "हरा धनिया", "quantity": "ek mutthi", "unit": None, "notes": None},
            ],
            "preparation_steps": ["आटा, हरा धनिया और पानी मिलाकर नरम आटा गूंथ लें।"],
            "preparation_time": None,
            "cooking_time": None,
            "servings": None,
            "cuisine": "Indian",
            "category": "Bread",
            "source_transcript": hindi_text,
        }
    )
    hi_recipe = RecipeGenerationService(provider=hindi_provider).extract_recipe(
        recipe_id="hi_mix_01",
        transcript_text=hindi_text,
        language="hi-IN",
    )
    assert hi_recipe.ingredients[0].quantity_kind == "exact"
    assert hi_recipe.ingredients[1].quantity_kind == "approximate"
    assert hi_recipe.ingredients[2].quantity_kind == "approximate"
    assert hi_recipe.source_transcript == hindi_text

    en_text = "Take 2 cups oats, add a little honey and cinnamon as required."
    en_provider = _FakeRecipeProvider(
        {
            "recipe_id": "en_mix_01",
            "recipe_title": "Warm Cinnamon Oats",
            "description": None,
            "language": "en-IN",
            "ingredients": [
                {"name": "Oats", "quantity": "2", "unit": "cups", "notes": None},
                {"name": "Honey", "quantity": "a little", "unit": None, "notes": None},
                {"name": "Cinnamon", "quantity": "as required", "unit": None, "notes": "to taste"},
            ],
            "preparation_steps": ["Simmer oats and top with honey and cinnamon as required."],
            "preparation_time": None,
            "cooking_time": None,
            "servings": None,
            "cuisine": None,
            "category": "Breakfast",
            "source_transcript": en_text,
        }
    )
    en_recipe = RecipeGenerationService(provider=en_provider).extract_recipe(
        recipe_id="en_mix_01",
        transcript_text=en_text,
        language="en-IN",
    )
    assert en_recipe.ingredients[0].quantity_kind == "exact"
    assert en_recipe.ingredients[1].quantity_kind == "approximate"
    assert en_recipe.ingredients[2].quantity_kind == "approximate"
    assert en_recipe.cooking_time is None


def test_editor_and_s3_payload_preserve_traditional_expressions_and_measurement_types(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Editing and saving to S3 keeps traditional wording intact and writes measurement_type in JSON."""
    recipe = Recipe.from_dict(
        {
            "recipe_id": "hing_save_01",
            "recipe_title": "Jeera Aloo",
            "language": "hinglish",
            "ingredients": [
                {"name": "Potatoes", "quantity": "4", "unit": "pieces", "notes": "boiled"},
                {"name": "Namak", "quantity": "thoda sa", "unit": None, "notes": "swaad anusaar"},
                {"name": "Fresh dhaniya", "quantity": "ek mutthi", "unit": None, "notes": "andaaz se"},
            ],
            "preparation_steps": ["Potatoes mash karke thoda sa namak aur dhaniya mix karein."],
            "source_transcript": "Potatoes boil karke thoda sa namak aur ek mutthi dhaniya daal do.",
        }
    )

    rows = ingredients_to_rows(recipe.ingredients)
    assert rows[0]["type"] == "exact"
    assert rows[1]["type"] == "approximate"
    assert rows[1]["quantity"] == "thoda sa"
    assert rows[1]["notes"] == "swaad anusaar"
    assert rows[2]["type"] == "approximate"

    fake_s3 = MagicMock()
    fake_s3.upload_json_object.return_value = JsonUploadResult(
        recipe_id="hing_save_01",
        bucket="test-private-bucket",
        s3_key="recipes/hing_save_01/recipe.json",
        s3_uri="s3://test-private-bucket/recipes/hing_save_01/recipe.json",
        size_bytes=400,
    )
    monkeypatch.setattr("src.ui.editor_view.S3StorageService.from_config", lambda cfg: fake_s3)

    edited = build_edited_recipe_dict(
        recipe_title="Jeera Aloo",
        description="Mixed Hinglish family recipe",
        contributor_name="Dadi",
        cuisine="North Indian",
        category="Lunch",
        preparation_time="",
        cooking_time="",
        servings="",
        ingredient_rows=rows,
        steps_text="Potatoes boil karke thoda sa namak aur ek mutthi dhaniya daal do.",
    )
    saved_recipe, _, payload = save_final_recipe_to_s3(
        config=_test_config(),
        edited_data=edited,
        recipe_id="hing_save_01",
        language="hinglish",
        source_transcript="Potatoes boil karke thoda sa namak aur ek mutthi dhaniya daal do.",
        provider_name="google-ai-studio",
        model_name="gemini-3.5-flash-lite",
    )

    assert saved_recipe.ingredients[1].quantity == "thoda sa"
    assert saved_recipe.ingredients[1].notes == "swaad anusaar"
    assert payload["ingredients"][0]["measurement_type"] == "exact"
    assert payload["ingredients"][1]["measurement_type"] == "approximate"
    assert payload["ingredients"][2]["measurement_type"] == "approximate"
    assert payload["preparation_time"] is None


def test_streamlit_ui_shows_auto_detect_and_hinglish_options(monkeypatch: pytest.MonkeyPatch) -> None:
    """Streamlit UI defaults to Auto-Detect and lists Hinglish without forcing manual language choice."""
    fake_service = MagicMock()
    fake_service.list_recipes.return_value = MagicMock(entries=[], errors=[])
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_service)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run(timeout=15)
    assert not at.exception
    next(b for b in at.button if b.label == "Preserve a Recipe").click().run(timeout=15)
    assert not at.exception
    lang_box = next(sb for sb in at.selectbox if "Spoken audio language" in sb.label)
    assert lang_box.value == "auto"
    assert list(lang_box.options) == [
        "Auto-Detect (Hindi / English / Hinglish)",
        "Hinglish (Mixed Hindi + English)",
        "Hindi (India) — hi-IN",
        "English (India) — en-IN",
    ]
