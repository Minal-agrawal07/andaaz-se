"""Mocked offline tests for Feature 2: First-Time Cook Mode."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from streamlit.testing.v1 import AppTest

from src.models import Recipe, RecipeIngredient
from src.services.library_service import (
    RecipeLibraryEntry,
    RecipeLibraryResult,
    RecipeMemoryAssets,
    RecipeProvenance,
)
from src.ui.cook_view import (
    COOK_MODE_COMPLETED_KEY,
    COOK_MODE_RECIPE_KEY,
    COOK_MODE_STEP_KEY,
    compute_cook_progress,
    highlight_traditional_expressions,
)

_APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")


def _sample_recipe(
    *,
    steps: list[str] | None = None,
    family_secrets: list[str] | None = None,
) -> Recipe:
    default_steps = [
        "Heat ghee in a pan and add ek mutthi cumin seeds.",
        "Add potatoes with Thoda sa haldi and swaad anusaar salt.",
        "Roast andaaz se, adding water zaroorat ke hisaab se until fragrant.",
    ]
    return Recipe(
        recipe_id="cook001",
        recipe_title="Dadi ka Jeera Aloo",
        description="Warm comforting spiced potatoes.",
        language="hinglish",
        ingredients=[
            RecipeIngredient(name="Potatoes", quantity="4", unit="pieces", notes=None),
            RecipeIngredient(name="Turmeric", quantity="Thoda sa", unit=None, notes="andaaz se"),
        ],
        preparation_steps=default_steps if steps is None else steps,
        preparation_time="10 minutes",
        cooking_time="20 minutes",
        servings="4",
        cuisine="North Indian",
        category="Lunch",
        source_transcript="Ghee mein ek mutthi jeera aur thoda sa haldi daalo.",
        contributor_name="Dadi",
        family_secrets=list(family_secrets or []),
    )


def _sample_assets(*, audio_url: str | None = None) -> RecipeMemoryAssets:
    return RecipeMemoryAssets(
        audio_s3_key="audio/cook001/dadi.mp3" if audio_url else None,
        presigned_audio_url=audio_url,
        audio_content_type="audio/mpeg" if audio_url else None,
        audio_error=None,
        raw_transcript_text="Ghee mein ek mutthi jeera...",
        raw_transcript_s3_key="transcripts/cook001/transcript.json",
        raw_transcript_payload=None,
        raw_transcript_error=None,
        corrected_transcript_text=None,
        corrected_transcript_s3_key=None,
        corrected_transcript_payload=None,
        corrected_transcript_error=None,
    )


def _open_recipe_detail(
    monkeypatch: pytest.MonkeyPatch,
    *,
    recipe: Recipe,
    assets: RecipeMemoryAssets,
) -> AppTest:
    entry = RecipeLibraryEntry(
        recipe=recipe,
        s3_key=f"recipes/{recipe.recipe_id}/recipe.json",
        provenance=RecipeProvenance(provider="google-ai-studio", model="gemini-3.5-flash-lite"),
    )
    fake_lib = MagicMock()
    fake_lib.list_recipes.return_value = RecipeLibraryResult(entries=[entry], errors=[])
    fake_lib.load_memory_assets.return_value = assets
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_lib)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")

    at = AppTest.from_file(_APP_PATH).run(timeout=15)
    next(b for b in at.button if b.label == "Explore Recipes").click().run(timeout=15)
    next(b for b in at.button if b.label == "Open Recipe").click().run(timeout=15)
    return at


def test_highlight_traditional_expressions_preserves_original_wording_and_escapes_html() -> None:
    """Traditional expressions are highlighted verbatim without modifying original phrasing."""
    phrases = [
        "Add Thoda sa ghee, Ek mutthi dhaniya, and Swaad anusaar namak.",
        "Cook Andaaz se and add water Zaroorat ke hisaab se.",
        "Season As required with A little pepper & To taste <herbs>.",
    ]
    joined = " ".join(phrases)
    highlighted = highlight_traditional_expressions(joined)

    for expected_mark in (
        '<mark class="andaaz-cook-highlight">Thoda sa</mark>',
        '<mark class="andaaz-cook-highlight">Ek mutthi</mark>',
        '<mark class="andaaz-cook-highlight">Swaad anusaar</mark>',
        '<mark class="andaaz-cook-highlight">Andaaz se</mark>',
        '<mark class="andaaz-cook-highlight">Zaroorat ke hisaab se</mark>',
        '<mark class="andaaz-cook-highlight">As required</mark>',
        '<mark class="andaaz-cook-highlight">A little</mark>',
        '<mark class="andaaz-cook-highlight">To taste</mark>',
    ):
        assert expected_mark in highlighted

    # HTML special characters are escaped safely
    assert "&amp;" in highlighted
    assert "&lt;herbs&gt;" in highlighted
    assert "<herbs>" not in highlighted


def test_cook_mode_navigation_progress_and_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start Cooking opens Step 1 (Previous disabled), steps forward/back, and completes cleanly."""
    at = _open_recipe_detail(
        monkeypatch,
        recipe=_sample_recipe(family_secrets=["Keep flame low while roasting cumin."]),
        assets=_sample_assets(audio_url="https://example.invalid/presigned-audio.mp3"),
    )

    start_btn = next(b for b in at.button if b.label == "Start Cooking")
    start_btn.click().run(timeout=15)

    assert at.session_state[COOK_MODE_RECIPE_KEY] == "recipes/cook001/recipe.json"
    assert at.session_state[COOK_MODE_STEP_KEY] == 0
    assert at.session_state[COOK_MODE_COMPLETED_KEY] is False

    # Step 1 of 3: Previous disabled, progress bar shows 1 of 3, highlighted phrase visible
    prev_btn = next(b for b in at.button if "Previous" in b.label)
    next_btn = next(b for b in at.button if "Next" in b.label)
    assert prev_btn.disabled is True
    assert next_btn.disabled is False
    markdown_blob = "\n".join(m.value for m in at.markdown)
    assert "Step 1 of 3" in markdown_blob
    assert '<mark class="andaaz-cook-highlight">ek mutthi</mark>' in markdown_blob
    assert compute_cook_progress(0, 3, completed=False) == pytest.approx(1 / 3)

    # Next -> Step 2 of 3
    next_btn.click().run(timeout=15)
    assert at.session_state[COOK_MODE_STEP_KEY] == 1
    prev_btn = next(b for b in at.button if "Previous" in b.label)
    assert prev_btn.disabled is False
    markdown_blob = "\n".join(m.value for m in at.markdown)
    assert "Step 2 of 3" in markdown_blob
    assert '<mark class="andaaz-cook-highlight">Thoda sa</mark>' in markdown_blob
    assert '<mark class="andaaz-cook-highlight">swaad anusaar</mark>' in markdown_blob

    # Previous -> Back to Step 1 of 3
    prev_btn.click().run(timeout=15)
    assert at.session_state[COOK_MODE_STEP_KEY] == 0

    # Advance to Step 3 of 3 -> Finish Recipe button -> Completion state
    next(b for b in at.button if "Next" in b.label).click().run(timeout=15)
    next(b for b in at.button if "Next" in b.label).click().run(timeout=15)
    assert at.session_state[COOK_MODE_STEP_KEY] == 2
    finish_btn = next(b for b in at.button if "Finish Recipe" in b.label)
    finish_btn.click().run(timeout=15)

    assert at.session_state[COOK_MODE_COMPLETED_KEY] is True
    assert compute_cook_progress(2, 3, completed=True) == pytest.approx(1.0)
    assert "You did it! Dish Ready" in "\n".join(m.value for m in at.markdown)
    assert any(b.label == "Cook Again" for b in at.button)

    # Return cleanly to Recipe Details
    next(b for b in at.button if b.label == "Back to Recipe Details").click().run(timeout=15)
    assert COOK_MODE_RECIPE_KEY not in at.session_state
    assert any(b.label == "Start Cooking" for b in at.button)


def test_cook_mode_handles_empty_steps_gracefully(monkeypatch: pytest.MonkeyPatch) -> None:
    """Recipes without steps show an informative fallback without crashing."""
    at = _open_recipe_detail(
        monkeypatch,
        recipe=_sample_recipe(steps=[], family_secrets=[]),
        assets=_sample_assets(audio_url=None),
    )

    next(b for b in at.button if b.label == "Start Cooking").click().run(timeout=15)

    info_blob = "\n".join(i.value for i in at.info)
    assert "No cooking steps were saved for this recipe yet" in info_blob
    assert not any("Next" in b.label or "Previous" in b.label for b in at.button)
    assert any("Back to Recipe" in b.label for b in at.button)


def test_cook_mode_original_audio_and_family_secrets_visibility(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cook Mode shows original audio & Family Secrets when present and hides both when absent."""
    # Case 1: Both audio and Family Secrets present
    at_with = _open_recipe_detail(
        monkeypatch,
        recipe=_sample_recipe(family_secrets=["Add potatoes only once cumin crackles."]),
        assets=_sample_assets(audio_url="https://example.invalid/dadi-voice.mp3"),
    )
    next(b for b in at_with.button if b.label == "Start Cooking").click().run(timeout=15)
    md_with = "\n".join(m.value for m in at_with.markdown)
    captions_with = "\n".join(c.value for c in at_with.caption)
    assert "Listen to Original Voice" in md_with
    assert "plays the complete narration" in captions_with
    assert "Family Secrets & Special Tips" in md_with
    assert "Add potatoes only once cumin crackles." in md_with

    # Case 2: Both unavailable
    at_without = _open_recipe_detail(
        monkeypatch,
        recipe=_sample_recipe(family_secrets=[]),
        assets=_sample_assets(audio_url=None),
    )
    next(b for b in at_without.button if b.label == "Start Cooking").click().run(timeout=15)
    md_without = "\n".join(m.value for m in at_without.markdown)
    assert "Listen to Original Voice" not in md_without
    assert "Family Secrets & Special Tips" not in md_without
