"""Offline unit tests for provider-independent RecipeGenerationService (no external APIs)."""

from __future__ import annotations

import json

import pytest

from src.models import RecipeValidationError
from src.services.ai_errors import AuthenticationError, FallbackExhaustedError, QuotaExhaustedError
from src.services.recipe_service import RecipeGenerationService


class _FakeProvider:
    """Deterministic local mock implementing RecipeLLMProvider."""

    def __init__(self, response_text: str) -> None:
        self.response_text = response_text
        self.calls: list[tuple[str, str]] = []

    def generate_recipe_json(self, *, system_prompt: str, user_prompt: str) -> str:
        self.calls.append((system_prompt, user_prompt))
        return self.response_text


def test_extract_recipe_from_synthetic_hindi_transcript_with_mock_provider() -> None:
    """Synthetic Hindi transcript converts into a validated Recipe JSON without inventing times."""
    hindi_transcript = (
        "सर्दियों में गाजर को कद्दूकस करके कड़ाही में थोड़ा घी डालें और तब तक भूनें "
        "जब तक गाजर का रंग गहरा न हो जाए और खुशबू न आने लगे। फिर आधा लीटर दूध डालकर "
        "धीमी आंच पर पकाएं और स्वादानुसार चीनी मिलाएं।"
    )

    mock_json = json.dumps(
        {
            "recipe_id": "ignored-by-service",
            "recipe_title": "Dadi's Gajar ka Halwa",
            "description": "Traditional winter carrot halwa cooked slowly with visual and aroma cues.",
            "language": "hi-IN",
            "ingredients": [
                {"name": "Carrots", "quantity": None, "unit": None, "notes": "grated"},
                {"name": "Ghee", "quantity": "thoda", "unit": None, "notes": "andaaz se"},
                {"name": "Milk", "quantity": "1/2", "unit": "litre", "notes": None},
                {"name": "Sugar", "quantity": "swaad anusaar", "unit": None, "notes": "to taste"},
            ],
            "preparation_steps": [
                "Heat a little ghee in a kadhai and roast the grated carrots until their color deepens and a roasted aroma rises.",
                "Add 1/2 litre milk and simmer on low heat until thickened.",
                "Mix in sugar to taste before serving.",
            ],
            "preparation_time": None,
            "cooking_time": None,
            "servings": None,
            "cuisine": "North Indian",
            "category": "Dessert",
            "source_transcript": "shortened",
            "contributor_name": "Dadi Ji",
        },
        ensure_ascii=False,
    )

    provider = _FakeProvider(mock_json)
    service = RecipeGenerationService(provider=provider)

    recipe = service.extract_recipe(
        recipe_id="halwa_2026_01",
        transcript_text=hindi_transcript,
        language="hi-IN",
        contributor_name="Dadi Ji",
    )

    assert len(provider.calls) == 1
    assert recipe.recipe_id == "halwa_2026_01"
    assert recipe.recipe_title == "Dadi's Gajar ka Halwa"
    assert recipe.language == "hi-IN"
    assert recipe.preparation_time is None
    assert recipe.cooking_time is None
    assert recipe.servings is None
    assert recipe.source_transcript == hindi_transcript
    assert recipe.contributor_name == "Dadi Ji"
    assert len(recipe.ingredients) == 4
    assert len(recipe.preparation_steps) == 3


def test_extract_recipe_from_synthetic_english_transcript_with_fenced_json() -> None:
    """Synthetic Indian-English transcript with code-fenced JSON parses and validates cleanly."""
    english_transcript = (
        "Take two boiled potatoes, mash them gently, add half a spoon of red chilli powder, "
        "a handful of fresh coriander, and salt andaaz se. Prep takes 10 minutes."
    )
    fenced_response = (
        "```json\n"
        + json.dumps(
            {
                "recipe_id": "en_01",
                "recipe_title": "Spiced Potato Filling",
                "description": None,
                "language": "en-IN",
                "ingredients": [
                    {"name": "Potatoes", "quantity": "2", "unit": "pieces", "notes": "boiled"},
                    {"name": "Red chilli powder", "quantity": "1/2", "unit": "spoon", "notes": None},
                    {"name": "Fresh coriander", "quantity": "1", "unit": "handful", "notes": None},
                    {"name": "Salt", "quantity": "andaaz se", "unit": None, "notes": "by taste"},
                ],
                "preparation_steps": [
                    "Gently mash the boiled potatoes.",
                    "Mix in red chilli powder, fresh coriander, and salt by intuition.",
                ],
                "preparation_time": "10 minutes",
                "cooking_time": None,
                "servings": None,
                "cuisine": "Indian",
                "category": "Filling",
                "source_transcript": english_transcript,
                "contributor_name": None,
            }
        )
        + "\n```"
    )

    service = RecipeGenerationService(provider=_FakeProvider(fenced_response))
    recipe = service.extract_recipe(
        recipe_id="en_01",
        transcript_text=english_transcript,
        language="en-IN",
    )

    assert recipe.recipe_title == "Spiced Potato Filling"
    assert recipe.preparation_time == "10 minutes"
    assert recipe.cooking_time is None
    assert recipe.servings is None
    assert recipe.contributor_name is None


def test_extract_recipe_error_handling_without_provider_or_on_failure() -> None:
    """Missing provider, provider exceptions, and invalid schema raise meaningful errors."""
    unconfigured = RecipeGenerationService()
    with pytest.raises(RuntimeError, match="No AI recipe provider is configured"):
        unconfigured.extract_recipe(
            recipe_id="rec_none",
            transcript_text="Add two spoons of ghee.",
            language="en-IN",
        )

    class _ExplodingProvider:
        def generate_recipe_json(self, *, system_prompt: str, user_prompt: str) -> str:
            raise ConnectionError("Provider timeout")

    failing_service = RecipeGenerationService(provider=_ExplodingProvider())
    with pytest.raises(RuntimeError, match="Recipe generation provider failed"):
        failing_service.extract_recipe(
            recipe_id="rec_fail",
            transcript_text="Add two spoons of ghee.",
            language="en-IN",
        )

    bad_schema_service = RecipeGenerationService(provider=_FakeProvider('{"recipe_title": "Incomplete"}'))
    with pytest.raises(RecipeValidationError, match="ingredients"):
        bad_schema_service.extract_recipe(
            recipe_id="rec_bad",
            transcript_text="Add two spoons of ghee.",
            language="en-IN",
        )


def test_extract_recipe_quota_exhausted_without_fallback_never_activates_paid_provider() -> None:
    """When primary quota fails and no fallback is configured, raise FallbackExhaustedError cleanly."""

    class _QuotaExhaustedPrimary:
        def generate_recipe_json(self, *, system_prompt: str, user_prompt: str) -> str:
            raise QuotaExhaustedError("Daily quota reached", status_code=429)

    service = RecipeGenerationService(provider=_QuotaExhaustedPrimary(), fallback_provider=None)
    with pytest.raises(FallbackExhaustedError, match="transcript has been preserved"):
        service.extract_recipe(
            recipe_id="rec_quota",
            transcript_text="Ek chammach jeera daalein.",
            language="hi-IN",
        )


def test_extract_recipe_auth_error_does_not_silently_switch_providers() -> None:
    """Authentication failures never silently fall back to an alternative/paid provider."""

    class _AuthFailPrimary:
        def generate_recipe_json(self, *, system_prompt: str, user_prompt: str) -> str:
            raise AuthenticationError("Invalid API key", status_code=401)

    fallback_called = False

    class _SpyFallback:
        def generate_recipe_json(self, *, system_prompt: str, user_prompt: str) -> str:
            nonlocal fallback_called
            fallback_called = True
            return "{}"

    service = RecipeGenerationService(
        provider=_AuthFailPrimary(),
        fallback_provider=_SpyFallback(),
    )
    with pytest.raises(AuthenticationError, match="Invalid API key"):
        service.extract_recipe(
            recipe_id="rec_auth",
            transcript_text="Ek chammach jeera daalein.",
            language="hi-IN",
        )
    assert fallback_called is False
