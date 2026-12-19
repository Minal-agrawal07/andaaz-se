"""Mocked offline tests for Milestone 4 Recipe Library & Detail Streamlit UI."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from streamlit.testing.v1 import AppTest

from src.models import Recipe, RecipeIngredient
from src.services.library_service import (
    RecipeLibraryEntry,
    RecipeLibraryLoadError,
    RecipeLibraryResult,
    RecipeMemoryAssets,
    RecipeProvenance,
)
from src.ui.library_view import build_recipe_card_meta, format_ingredient_line

_APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")


def _sample_entry(
    recipe_id: str = "26eae2cc58a0",
    *,
    title: str = "Dadi ka Aloo Paratha",
    contributor: str | None = "Dadi",
    cuisine: str | None = "North Indian",
    category: str | None = "Breakfast",
) -> RecipeLibraryEntry:
    recipe = Recipe(
        recipe_id=recipe_id,
        recipe_title=title,
        description="Crispy stuffed potato flatbread shared by Dadi.",
        language="hi-IN",
        ingredients=[
            RecipeIngredient(name="Boiled Potatoes", quantity="2", unit=None, notes="mashed"),
            RecipeIngredient(name="Salt", quantity=None, unit=None, notes="andaaz se"),
        ],
        preparation_steps=["Boil and mash potatoes.", "Stuff dough balls and roast on tawa with ghee."],
        preparation_time="15 minutes",
        cooking_time="20 minutes",
        servings="4",
        cuisine=cuisine,
        category=category,
        source_transcript="Raw source transcript",
        contributor_name=contributor,
    )
    return RecipeLibraryEntry(
        recipe=recipe,
        s3_key=f"recipes/{recipe_id}/recipe.json",
        provenance=RecipeProvenance(
            provider="google-ai-studio",
            model="gemini-3.5-flash-lite",
            created_at_utc="2026-12-18T06:00:00+00:00",
            audio_s3_key=f"audio/{recipe_id}/paratha.wav",
            raw_transcript_s3_key=f"transcripts/{recipe_id}/transcript.json",
            corrected_transcript_s3_key=f"transcripts/{recipe_id}/corrected_transcript.json",
        ),
    )


def test_format_ingredient_line_and_card_meta() -> None:
    """Ingredient formatter preserves optional quantities and notes without inventing blanks."""
    assert (
        format_ingredient_line(RecipeIngredient(name="Wheat Flour", quantity="2", unit="cups", notes="sifted"))
        == "**Wheat Flour** — 2 cups (sifted)"
    )
    assert (
        format_ingredient_line(RecipeIngredient(name="Salt", quantity=None, unit=None, notes="andaaz se"))
        == "**Salt** — _andaaz se_"
    )
    meta = build_recipe_card_meta(_sample_entry(contributor=None))
    assert meta["title"] == "Dadi ka Aloo Paratha"
    assert meta["contributor"] == "Not specified"
    assert meta["cuisine"] == "North Indian"


def test_app_navigation_renders_empty_library_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switching to My Family Recipes shows an empty state when no S3 recipes exist."""
    fake_service = MagicMock()
    fake_service.list_recipes.return_value = RecipeLibraryResult(entries=[], errors=[])
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_service)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")

    at = AppTest.from_file(_APP_PATH).run(timeout=15)
    assert not at.exception

    # Navigate to My Family Recipes via Explore Recipes CTA
    next(b for b in at.button if b.label == "Explore Recipes").click().run(timeout=15)
    assert not at.exception
    assert any(h.value == "My Family Recipes" for h in at.header)
    assert any("No saved family recipes found" in info.value for info in at.info)


def test_app_library_cards_filter_and_open_recipe_detail_view(monkeypatch: pytest.MonkeyPatch) -> None:
    """Library lists cards, filters by query, opens Recipe Detail with numbered steps and preserved memories."""
    entry1 = _sample_entry("26eae2cc58a0", title="Dadi ka Aloo Paratha", contributor="Dadi", cuisine="North Indian")
    entry2 = _sample_entry("rec777", title="Nani ki Masala Chai", contributor="Nani", cuisine="Indian", category="Beverage")

    fake_service = MagicMock()
    fake_service.list_recipes.return_value = RecipeLibraryResult(
        entries=[entry1, entry2],
        errors=[RecipeLibraryLoadError(s3_key="recipes/bad/recipe.json", recipe_id="bad", reason="Malformed JSON")],
    )
    fake_service.load_memory_assets.return_value = RecipeMemoryAssets(
        audio_s3_key="audio/26eae2cc58a0/paratha.wav",
        presigned_audio_url="https://test-private-bucket.s3.ap-south-1.amazonaws.com/signed-paratha",
        audio_content_type="audio/wav",
        audio_error=None,
        raw_transcript_text="Original raw whisper text",
        raw_transcript_s3_key="transcripts/26eae2cc58a0/transcript.json",
        raw_transcript_payload=None,
        raw_transcript_error=None,
        corrected_transcript_text="Corrected Aloo Paratha text",
        corrected_transcript_s3_key="transcripts/26eae2cc58a0/corrected_transcript.json",
        corrected_transcript_payload=None,
        corrected_transcript_error=None,
    )
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_service)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")

    at = AppTest.from_file(_APP_PATH).run(timeout=15)
    next(b for b in at.button if b.label == "Explore Recipes").click().run(timeout=15)
    assert not at.exception
    assert any("Malformed JSON" in w.value for w in at.warning)

    # Filter to Dadi's recipe using search box
    search_box = next(t for t in at.text_input if "Search by title or contributor" in t.label)
    search_box.set_value("Dadi").run(timeout=15)
    assert not at.exception

    # Click Open Recipe button for 26eae2cc58a0
    open_btn = next(b for b in at.button if b.label == "Open Recipe")
    open_btn.click().run(timeout=15)
    assert not at.exception

    assert any("Dadi ka Aloo Paratha" in s.value for s in at.subheader)
    assert any("Crispy stuffed potato flatbread shared by Dadi." in info.value for info in at.info)
    markdown_text = "\n".join(m.value for m in at.markdown)
    assert "1. Boil and mash potatoes." in markdown_text
    assert "2. Stuff dough balls and roast on tawa with ghee." in markdown_text
    assert "**Boiled Potatoes** — 2 (mashed)" in markdown_text

    # Preserved raw and corrected transcripts appear separately in read-only text areas
    text_area_values = [ta.value for ta in at.text_area]
    assert "Original raw whisper text" in text_area_values
    assert "Corrected Aloo Paratha text" in text_area_values

    # Click Back button to return to library list
    back_btn = next(b for b in at.button if "Back to My Family Recipes" in b.label)
    back_btn.click().run(timeout=15)
    assert not at.exception
    assert any(h.value == "My Family Recipes" for h in at.header)
