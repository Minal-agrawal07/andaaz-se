"""Mocked offline tests for Feature 1: Grandma's Secret - Family Secrets & Special Tips."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from streamlit.testing.v1 import AppTest

from src.aws.s3_service import JsonUploadResult, S3StorageService
from src.config import AppConfig
from src.models import Recipe, RecipeIngredient
from src.services import recipe_card_service
from src.services.library_service import (
    RecipeLibraryEntry,
    RecipeLibraryResult,
    RecipeLibraryService,
    RecipeMemoryAssets,
    RecipeProvenance,
)
from src.services.recipe_card_service import build_recipe_card_pdf
from src.ui.editor_view import (
    add_family_secret,
    build_edited_recipe_dict,
    collect_family_secrets,
    populate_editor_session_state,
    remove_family_secret,
    save_final_recipe_to_s3,
)

_APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")


def _test_config() -> AppConfig:
    return AppConfig(
        aws_profile="andaaz-se",
        aws_region="ap-south-1",
        s3_bucket_name="test-private-bucket",
        bedrock_model_id="",
        log_level="INFO",
        max_audio_size_mb=25,
        default_language_code="auto",
        whisper_model_size="base",
        whisper_device="cpu",
        whisper_compute_type="int8",
        gemini_api_key="fake-key",
        gemini_recipe_model="gemini-3.5-flash-lite",
        gemini_transcribe_model="gemini-transcribe-1",
    )


def _sample_recipe(*, family_secrets: list[str] | None = None) -> Recipe:
    return Recipe(
        recipe_id="sec001",
        recipe_title="Dadi ka Aloo Paratha",
        description="Weekend breakfast favourite.",
        language="hinglish",
        ingredients=[
            RecipeIngredient(name="Potatoes", quantity="2", unit="pieces", notes="boiled & mashed"),
            RecipeIngredient(name="Salt", quantity="swaad anusaar", unit=None, notes="andaaz se"),
        ],
        preparation_steps=["Roast masala gently.", "Stuff dough and cook on tawa."],
        preparation_time="15 minutes",
        cooking_time="20 minutes",
        servings="4",
        cuisine="North Indian",
        category="Breakfast",
        source_transcript="Do uble aloo aur andaaz se namak.",
        contributor_name="Dadi",
        family_secrets=list(family_secrets or []),
    )


def test_save_recipe_with_multiple_tips_and_without_tips(monkeypatch: pytest.MonkeyPatch) -> None:
    """Recipes save multiple separate tips verbatim and also save cleanly with zero tips."""
    fake_s3 = MagicMock()
    fake_s3.upload_json_object.return_value = JsonUploadResult(
        recipe_id="sec001",
        bucket="test-private-bucket",
        s3_key="recipes/sec001/recipe.json",
        s3_uri="s3://test-private-bucket/recipes/sec001/recipe.json",
        size_bytes=500,
    )
    monkeypatch.setattr("src.ui.editor_view.S3StorageService.from_config", lambda cfg: fake_s3)

    tips = [
        "Don't add the potatoes until the masala smells cooked.",
        "The dough should feel soft, not sticky.",
        "Add water thoda sa at a time until consistency feels right.",
    ]
    edited_with_tips = build_edited_recipe_dict(
        recipe_title="Dadi ka Aloo Paratha",
        description="Weekend favourite",
        contributor_name="Dadi",
        cuisine="North Indian",
        category="Breakfast",
        preparation_time="15 minutes",
        cooking_time="20 minutes",
        servings="4",
        ingredient_rows=[{"name": "Potatoes", "quantity": "2", "unit": "pieces", "notes": None}],
        steps_text="Roast masala gently.\nStuff dough and cook on tawa.",
        family_secrets=tips,
    )
    saved_recipe, _, payload = save_final_recipe_to_s3(
        config=_test_config(),
        edited_data=edited_with_tips,
        recipe_id="sec001",
        language="hinglish",
        source_transcript="Do uble aloo",
        provider_name="google-ai-studio",
        model_name="gemini-3.5-flash-lite",
    )
    assert saved_recipe.family_secrets == tips
    assert payload["family_secrets"] == tips
    # Tips remain separate and are never merged into ingredients or preparation steps
    assert len(saved_recipe.ingredients) == 1
    assert len(saved_recipe.preparation_steps) == 2

    edited_no_tips = build_edited_recipe_dict(
        recipe_title="Plain Dal",
        description="",
        contributor_name="",
        cuisine="",
        category="",
        preparation_time="",
        cooking_time="",
        servings="",
        ingredient_rows=[{"name": "Moong dal", "quantity": "1", "unit": "cup", "notes": None}],
        steps_text="Boil dal with haldi and salt.",
    )
    saved_no_tips, _, payload_no_tips = save_final_recipe_to_s3(
        config=_test_config(),
        edited_data=edited_no_tips,
        recipe_id="sec002",
        language="hi-IN",
        source_transcript="Ek cup moong dal",
        provider_name="google-ai-studio",
        model_name="gemini-3.5-flash-lite",
    )
    assert saved_no_tips.family_secrets == []
    assert payload_no_tips["family_secrets"] == []


def test_editor_add_edit_and_delete_tips_in_session_state() -> None:
    """Contributors can add, edit, and remove individual tips cleanly before saving."""
    recipe = _sample_recipe(family_secrets=["Turn it when the edges start changing colour."])
    state: dict[str, Any] = {}
    populate_editor_session_state(recipe, state)

    assert collect_family_secrets("sec001", state) == [
        "Turn it when the edges start changing colour."
    ]

    assert add_family_secret("sec001", "  ", state) is False
    assert add_family_secret("sec001", "Add water little by little, andaaz se.", state) is True
    assert collect_family_secrets("sec001", state) == [
        "Turn it when the edges start changing colour.",
        "Add water little by little, andaaz se.",
    ]

    # Edit first tip verbatim
    first_id = state["m3_editor_sec001_secret_ids"][0]
    state[f"m3_editor_sec001_secret_text_{first_id}"] = "Turn only after edges turn golden."
    assert collect_family_secrets("sec001", state) == [
        "Turn only after edges turn golden.",
        "Add water little by little, andaaz se.",
    ]

    # Delete first tip without touching the second tip
    remove_family_secret("sec001", first_id, state)
    assert collect_family_secrets("sec001", state) == [
        "Add water little by little, andaaz se.",
    ]


def test_load_older_recipe_without_family_secrets_field_backward_compatible() -> None:
    """Older S3 recipe JSONs without family_secrets load smoothly with an empty tips list."""
    legacy_payload = {
        "recipe_id": "26eae2cc58a0",
        "recipe_title": "Homemade Aloo Paratha",
        "language": "hi-IN",
        "ingredients": [{"name": "Chawal", "quantity": "1", "unit": "cup"}],
        "preparation_steps": ["Wash and cook until tender."],
        "source_transcript": "Ek cup chawal lo.",
        "metadata": {
            "provider": "google-ai-studio",
            "model": "gemini-3.5-flash-lite",
        },
    }
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": BytesIO(json.dumps(legacy_payload).encode("utf-8"))}
    s3_service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    lib = RecipeLibraryService(s3_service)

    entry = lib.load_recipe_entry("recipes/26eae2cc58a0/recipe.json")
    assert entry.recipe.family_secrets == []


def test_recipe_detail_view_displays_family_secrets_when_present_and_hides_when_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Detail view renders Family Secrets & Special Tips when saved and omits section when empty."""
    entry_with = RecipeLibraryEntry(
        recipe=_sample_recipe(family_secrets=["The dough should feel soft, not sticky."]),
        s3_key="recipes/sec001/recipe.json",
        provenance=RecipeProvenance(provider="google-ai-studio", model="gemini-3.5-flash-lite"),
    )
    entry_without = RecipeLibraryEntry(
        recipe=_sample_recipe(family_secrets=[]),
        s3_key="recipes/sec002/recipe.json",
        provenance=RecipeProvenance(provider="google-ai-studio", model="gemini-3.5-flash-lite"),
    )
    empty_assets = RecipeMemoryAssets(
        audio_s3_key=None,
        presigned_audio_url=None,
        audio_content_type=None,
        audio_error=None,
        raw_transcript_text=None,
        raw_transcript_s3_key=None,
        raw_transcript_payload=None,
        raw_transcript_error=None,
        corrected_transcript_text=None,
        corrected_transcript_s3_key=None,
        corrected_transcript_payload=None,
        corrected_transcript_error=None,
    )

    fake_lib = MagicMock()
    fake_lib.load_memory_assets.return_value = empty_assets
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_lib)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")

    fake_lib.list_recipes.return_value = RecipeLibraryResult(entries=[entry_with], errors=[])
    at = AppTest.from_file(_APP_PATH).run(timeout=15)
    next(b for b in at.button if b.label == "Explore Recipes").click().run(timeout=15)
    next(b for b in at.button if b.label == "Open Recipe").click().run(timeout=15)
    assert not at.exception
    md_with = "\n".join(m.value for m in at.markdown)
    assert "Family Secrets & Special Tips" in md_with
    assert "The dough should feel soft, not sticky." in md_with

    fake_lib.list_recipes.return_value = RecipeLibraryResult(entries=[entry_without], errors=[])
    at2 = AppTest.from_file(_APP_PATH).run(timeout=15)
    next(b for b in at2.button if b.label == "Explore Recipes").click().run(timeout=15)
    next(b for b in at2.button if b.label == "Open Recipe").click().run(timeout=15)
    assert not at2.exception
    md_without = "\n".join(m.value for m in at2.markdown)
    assert "Family Secrets & Special Tips" not in md_without


def test_pdf_export_includes_family_secrets_only_when_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exported A4 PDF includes Family Secrets & Special Tips only when tips exist."""
    monkeypatch.setattr(recipe_card_service, "_FONTS_REGISTERED", True)
    monkeypatch.setattr(recipe_card_service, "_FONT_REGULAR", "Helvetica")
    monkeypatch.setattr(recipe_card_service, "_FONT_BOLD", "Helvetica-Bold")
    monkeypatch.setattr(recipe_card_service, "_FONT_ITALIC", "Helvetica-Oblique")

    pdf_with = build_recipe_card_pdf(
        _sample_recipe(family_secrets=["Don't add the potatoes until the masala smells cooked."]),
        compress=False,
    ).decode("latin-1", errors="ignore")
    assert "Family Secrets & Special Tips" in pdf_with
    assert "until the masala smells cooked." in pdf_with

    pdf_without = build_recipe_card_pdf(_sample_recipe(family_secrets=[]), compress=False).decode(
        "latin-1",
        errors="ignore",
    )
    assert "Family Secrets & Special Tips" not in pdf_without
