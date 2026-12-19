"""Offline unit and Streamlit AppTest tests for the full-viewport Andaaz Se homepage."""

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
from src.ui.home_view import get_home_page_css, load_hero_background_data_uri

_APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")


def _sample_entry(recipe_id: str, title: str, created_at_utc: str) -> RecipeLibraryEntry:
    recipe = Recipe(
        recipe_id=recipe_id,
        recipe_title=title,
        description="Simmered slowly with family notes and andaaz se spices.",
        language="hinglish",
        ingredients=[RecipeIngredient(name="Ghee", quantity="2", unit="tbsp")],
        preparation_steps=["Roast gently until aromatic."],
        preparation_time=None,
        cooking_time="20 minutes",
        servings="4",
        contributor_name="Dadi",
        cuisine="North Indian",
        category="Dessert",
        source_transcript="Ghee mein bhuno",
    )
    return RecipeLibraryEntry(
        recipe=recipe,
        s3_key=f"recipes/{recipe_id}/recipe.json",
        provenance=RecipeProvenance(
            provider="google-ai-studio",
            model="gemini-3.5-flash-lite",
            created_at_utc=created_at_utc,
            audio_s3_key=f"audio/{recipe_id}/clip.wav",
            raw_transcript_s3_key=f"transcripts/{recipe_id}/transcript.json",
            corrected_transcript_s3_key=None,
        ),
    )


def test_hero_background_asset_loads_as_jpeg_data_uri() -> None:
    """Bundled winter kitchen hero illustration encodes cleanly as a CSS data URI."""
    uri = load_hero_background_data_uri()
    assert uri is not None
    assert uri.startswith("data:image/jpeg;base64,")
    css = get_home_page_css(uri)
    assert '[data-testid="stMain"]::before' in css
    assert "height: 100vh;" in css
    assert "background-size: cover;" in css


def test_homepage_omits_top_nav_bar_and_recent_recipes_section_while_scoping_backdrop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Homepage renders hero only (no top radio bar or recent cards) and keeps backdrop off inner pages."""
    fake_service = MagicMock()
    fake_service.list_recipes.return_value = RecipeLibraryResult(entries=[], errors=[])
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_service)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")

    at = AppTest.from_file(_APP_PATH).run(timeout=15)
    assert not at.exception
    assert len(at.radio) == 0
    assert at.session_state["m4_nav_page"] == "Home"

    home_markdown = "\n".join(m.value for m in at.markdown)
    assert "Every recipe has a" in home_markdown
    assert '[data-testid="stMain"]::before' in home_markdown
    assert "Recently Preserved Family Recipes" not in home_markdown
    assert [b.label for b in at.button] == ["Preserve a Recipe", "Explore Recipes"]

    # Preserve a Recipe -> Add / Record Recipe with Back to Home link and no kitchen backdrop
    next(b for b in at.button if b.label == "Preserve a Recipe").click().run(timeout=15)
    assert not at.exception
    assert at.session_state["m4_nav_page"] == "Add / Record Recipe"
    assert any(b.label == "← Back to Home" for b in at.button)
    assert any("Spoken audio language" in sb.label for sb in at.selectbox)
    assert '[data-testid="stMain"]::before' not in "\n".join(m.value for m in at.markdown)

    # Back to Home returns cleanly to homepage
    next(b for b in at.button if b.label == "← Back to Home").click().run(timeout=15)
    assert not at.exception
    assert at.session_state["m4_nav_page"] == "Home"
    assert '[data-testid="stMain"]::before' in "\n".join(m.value for m in at.markdown)

    # Explore Recipes -> My Family Recipes with Back to Home link and no kitchen backdrop
    next(b for b in at.button if b.label == "Explore Recipes").click().run(timeout=15)
    assert not at.exception
    assert at.session_state["m4_nav_page"] == "My Family Recipes"
    assert any(b.label == "← Back to Home" for b in at.button)
    assert '[data-testid="stMain"]::before' not in "\n".join(m.value for m in at.markdown)


def test_user_facing_pages_omit_technical_developer_jargon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Normal rendered UI pages keep AWS, Gemini, Whisper, presigned URL, and JSON terms hidden."""
    entry = _sample_entry("clean1", "Gajar Ka Halwa", "2026-12-18T12:00:00+00:00")
    fake_service = MagicMock()
    fake_service.list_recipes.return_value = RecipeLibraryResult(entries=[entry], errors=[])
    fake_service.load_memory_assets.return_value = RecipeMemoryAssets(
        audio_s3_key="audio/clean1/clip.wav",
        presigned_audio_url="https://example.invalid/audio.wav",
        audio_content_type="audio/wav",
        audio_error=None,
        raw_transcript_text="Gajar kaddukas karein.",
        raw_transcript_s3_key="transcripts/clean1/transcript.json",
        raw_transcript_payload=None,
        raw_transcript_error=None,
        corrected_transcript_text=None,
        corrected_transcript_s3_key=None,
        corrected_transcript_payload=None,
        corrected_transcript_error=None,
    )
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_service)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")

    forbidden_terms = (
        "Amazon S3",
        "Private S3",
        "Faster-Whisper",
        "presigned",
        "S3_BUCKET_NAME",
        "GEMINI_API_KEY",
        "gemini-3.5",
        "gemini-transcribe",
        "Provenance",
    )

    at = AppTest.from_file(_APP_PATH).run(timeout=15)
    views = [("Home", at)]

    next(b for b in at.button if b.label == "Preserve a Recipe").click().run(timeout=15)
    views.append(("Add / Record Recipe", at))

    next(b for b in at.button if b.label == "← Back to Home").click().run(timeout=15)
    next(b for b in at.button if b.label == "Explore Recipes").click().run(timeout=15)
    next(b for b in at.button if b.label == "Open Recipe").click().run(timeout=15)
    views.append(("Recipe Detail", at))

    for page_name, app_state in views:
        assert not app_state.exception
        rendered_text = "\n".join(
            [
                *(m.value for m in app_state.markdown),
                *(c.value for c in app_state.caption),
                *(b.label for b in app_state.button),
            ]
        )
        for term in forbidden_terms:
            assert term.lower() not in rendered_text.lower(), f"Found '{term}' on '{page_name}'"
