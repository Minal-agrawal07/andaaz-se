"""Offline unit tests for recipe extraction prompts and JSON extraction."""

from __future__ import annotations

import pytest

from src.core.prompts import build_recipe_extraction_prompts, extract_json_object
from src.models import RecipeValidationError


def test_build_recipe_extraction_prompts_contains_guardrails_and_transcript() -> None:
    """Prompt instructs any future provider not to invent values and to preserve transcript."""
    system_prompt, user_prompt = build_recipe_extraction_prompts(
        recipe_id="rec101",
        transcript_text="दो उबले आलू में स्वादानुसार नमक डालें।",
        language="hi-IN",
        contributor_name="Dadi",
    )

    assert "NEVER invent" in system_prompt
    assert "JSON null" in system_prompt
    assert "Return ONLY valid JSON" in system_prompt
    assert "recipe_id: rec101" in user_prompt
    assert "language: hi-IN" in user_prompt
    assert "contributor_name: Dadi" in user_prompt
    assert "दो उबले आलू में स्वादानुसार नमक डालें।" in user_prompt


def test_build_recipe_extraction_prompts_validates_inputs() -> None:
    """Empty recipe_id, transcript, or language fail validation cleanly."""
    with pytest.raises(RecipeValidationError, match="recipe_id"):
        build_recipe_extraction_prompts(recipe_id=" ", transcript_text="hello", language="en-IN")

    with pytest.raises(RecipeValidationError, match="source_transcript"):
        build_recipe_extraction_prompts(recipe_id="rec1", transcript_text="   ", language="en-IN")

    with pytest.raises(RecipeValidationError, match="language"):
        build_recipe_extraction_prompts(recipe_id="rec1", transcript_text="hello", language="")


def test_extract_json_object_handles_raw_fenced_and_wrapped_json() -> None:
    """JSON extractor handles plain JSON, markdown code fences, and wrapped text."""
    assert extract_json_object('{"recipe_title": "Dal"}') == {"recipe_title": "Dal"}

    fenced = '```json\n{"recipe_title": "Khichdi", "cooking_time": null}\n```'
    assert extract_json_object(fenced) == {"recipe_title": "Khichdi", "cooking_time": None}

    wrapped = 'Here is the JSON:\n{"recipe_title": "Poha"}\nThank you!'
    assert extract_json_object(wrapped) == {"recipe_title": "Poha"}


@pytest.mark.parametrize(
    ("bad_output", "error_fragment"),
    [
        ("", "empty response"),
        ("No JSON here at all", "did not contain a valid JSON object"),
        ("{bad json: true}", "Could not parse AI provider response as JSON"),
        ('["not", "an", "object"]', "must be a JSON object"),
    ],
)
def test_extract_json_object_rejects_malformed_output(bad_output: str, error_fragment: str) -> None:
    """Empty, non-JSON, or non-object provider output raises RecipeValidationError."""
    with pytest.raises(RecipeValidationError, match=error_fragment):
        extract_json_object(bad_output)
