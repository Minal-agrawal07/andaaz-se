"""Mocked offline tests for Safe Delete Recipe service and UI flow."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from streamlit.testing.v1 import AppTest

from src.aws.s3_service import S3StorageError
from src.models import Recipe, RecipeIngredient
from src.services.library_service import (
    RecipeDeleteFailedItem,
    RecipeDeleteResult,
    RecipeLibraryEntry,
    RecipeLibraryResult,
    RecipeLibraryService,
    RecipeMemoryAssets,
    RecipeProvenance,
)

_APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")


def _sample_entry(
    recipe_id: str = "rec_delete_01",
    *,
    title: str = "Dadi ka Aloo Paratha",
    audio_key: str | None = None,
    raw_key: str | None = None,
    corrected_key: str | None = None,
    photo_keys: tuple[str, ...] | None = None,
) -> RecipeLibraryEntry:
    recipe = Recipe(
        recipe_id=recipe_id,
        recipe_title=title,
        description="Crispy stuffed flatbread.",
        language="hi-IN",
        ingredients=[RecipeIngredient(name="Potatoes", quantity="2", unit=None)],
        preparation_steps=["Boil potatoes.", "Roast paratha with ghee."],
        preparation_time="15 minutes",
        cooking_time="20 minutes",
        servings="4",
        cuisine="North Indian",
        category="Breakfast",
        source_transcript="Raw paratha transcript",
        contributor_name="Dadi",
    )
    resolved_audio = audio_key if audio_key is not None else f"audio/{recipe_id}/paratha.wav"
    resolved_raw = raw_key if raw_key is not None else f"transcripts/{recipe_id}/transcript.json"
    resolved_corrected = (
        corrected_key
        if corrected_key is not None
        else f"transcripts/{recipe_id}/corrected_transcript.json"
    )
    resolved_photos = (
        photo_keys
        if photo_keys is not None
        else (
            f"photos/{recipe_id}/img1.jpg",
            f"photos/{recipe_id}/img2.png",
        )
    )
    return RecipeLibraryEntry(
        recipe=recipe,
        s3_key=f"recipes/{recipe_id}/recipe.json",
        provenance=RecipeProvenance(
            provider="google-ai-studio",
            model="gemini-3.5-flash-lite",
            created_at_utc="2026-12-19T08:00:00+00:00",
            audio_s3_key=resolved_audio,
            raw_transcript_s3_key=resolved_raw,
            corrected_transcript_s3_key=resolved_corrected,
            photo_s3_keys=resolved_photos,
        ),
    )


def _sample_assets(recipe_id: str = "rec_delete_01") -> RecipeMemoryAssets:
    return RecipeMemoryAssets(
        audio_s3_key=f"audio/{recipe_id}/paratha.wav",
        presigned_audio_url="https://example.invalid/audio",
        audio_content_type="audio/wav",
        audio_error=None,
        raw_transcript_text="Raw text",
        raw_transcript_s3_key=f"transcripts/{recipe_id}/transcript.json",
        raw_transcript_payload=None,
        raw_transcript_error=None,
        corrected_transcript_text="Corrected text",
        corrected_transcript_s3_key=f"transcripts/{recipe_id}/corrected_transcript.json",
        corrected_transcript_payload=None,
        corrected_transcript_error=None,
    )


def test_delete_recipe_removes_only_target_recipe_objects_and_deletes_recipe_json_last() -> None:
    """Deleting a recipe removes its audio, transcripts, photos, and recipe JSON while keeping other recipes intact."""
    target_id = "rec_delete_01"
    other_id = "other_recipe_99"
    store: dict[str, bytes] = {
        f"recipes/{target_id}/recipe.json": b"{}",
        f"audio/{target_id}/paratha.wav": b"wav",
        f"transcripts/{target_id}/transcript.json": b"{}",
        f"transcripts/{target_id}/corrected_transcript.json": b"{}",
        f"photos/{target_id}/img1.jpg": b"jpg",
        f"photos/{target_id}/img2.png": b"png",
        # Other recipe objects that MUST remain untouched
        f"recipes/{other_id}/recipe.json": b"{}",
        f"audio/{other_id}/chai.wav": b"wav2",
        f"transcripts/{other_id}/transcript.json": b"{}",
        f"photos/{other_id}/chai.jpg": b"jpg2",
    }
    delete_order: list[str] = []

    mock_s3 = MagicMock()
    mock_s3.object_exists.side_effect = lambda key: key in store

    def _delete_object(key: str) -> None:
        delete_order.append(key)
        store.pop(key, None)

    mock_s3.delete_object.side_effect = _delete_object

    service = RecipeLibraryService(mock_s3)
    entry = _sample_entry(target_id)
    result = service.delete_recipe(entry)

    assert result.succeeded is True
    assert result.failed_items == ()
    assert result.remaining_keys == ()
    assert result.skipped_missing_keys == ()
    assert delete_order[-1] == f"recipes/{target_id}/recipe.json"
    assert set(result.deleted_keys) == {
        f"photos/{target_id}/img1.jpg",
        f"photos/{target_id}/img2.png",
        f"transcripts/{target_id}/corrected_transcript.json",
        f"transcripts/{target_id}/transcript.json",
        f"audio/{target_id}/paratha.wav",
        f"recipes/{target_id}/recipe.json",
    }
    # Other recipe objects remain untouched
    assert set(store.keys()) == {
        f"recipes/{other_id}/recipe.json",
        f"audio/{other_id}/chai.wav",
        f"transcripts/{other_id}/transcript.json",
        f"photos/{other_id}/chai.jpg",
    }


def test_delete_recipe_skips_missing_objects_gracefully() -> None:
    """Missing optional files (e.g. corrected transcript or deleted photo) do not fail deletion."""
    target_id = "rec_missing_02"
    store: dict[str, bytes] = {
        f"recipes/{target_id}/recipe.json": b"{}",
        f"transcripts/{target_id}/transcript.json": b"{}",
    }

    mock_s3 = MagicMock()
    mock_s3.object_exists.side_effect = lambda key: key in store
    mock_s3.delete_object.side_effect = lambda key: store.pop(key, None)

    service = RecipeLibraryService(mock_s3)
    entry = _sample_entry(target_id)
    result = service.delete_recipe(entry)

    assert result.succeeded is True
    assert set(result.deleted_keys) == {
        f"transcripts/{target_id}/transcript.json",
        f"recipes/{target_id}/recipe.json",
    }
    assert set(result.skipped_missing_keys) == {
        f"photos/{target_id}/img1.jpg",
        f"photos/{target_id}/img2.png",
        f"transcripts/{target_id}/corrected_transcript.json",
        f"audio/{target_id}/paratha.wav",
    }
    assert store == {}


def test_delete_recipe_partial_failure_preserves_recipe_json_and_reports_remaining() -> None:
    """When a supporting file fails to delete, recipe.json stays intact and partial failure is reported accurately."""
    target_id = "rec_partial_03"
    failing_photo = f"photos/{target_id}/img2.png"
    store: dict[str, bytes] = {
        f"recipes/{target_id}/recipe.json": b"{}",
        f"audio/{target_id}/paratha.wav": b"wav",
        f"transcripts/{target_id}/transcript.json": b"{}",
        f"transcripts/{target_id}/corrected_transcript.json": b"{}",
        f"photos/{target_id}/img1.jpg": b"jpg",
        failing_photo: b"png",
    }

    mock_s3 = MagicMock()
    mock_s3.object_exists.side_effect = lambda key: key in store

    def _delete_object(key: str) -> None:
        if key == failing_photo:
            raise S3StorageError("Simulated S3 delete failure", code="AccessDenied")
        store.pop(key, None)

    mock_s3.delete_object.side_effect = _delete_object

    service = RecipeLibraryService(mock_s3)
    result = service.delete_recipe(_sample_entry(target_id))

    assert result.succeeded is False
    assert f"photos/{target_id}/img1.jpg" in result.deleted_keys
    assert failing_photo in result.remaining_keys
    # recipe.json MUST remain intact so the user can retry deletion
    assert f"recipes/{target_id}/recipe.json" in store
    assert f"recipes/{target_id}/recipe.json" in result.remaining_keys
    assert len(result.failed_items) == 1
    assert result.failed_items[0].s3_key == failing_photo


def test_delete_recipe_handles_recipe_json_failure_after_assets_deleted() -> None:
    """If deleting recipe.json itself fails, result reports succeeded=False and recipe.json remaining."""
    target_id = "rec_partial_json_04"
    recipe_key = f"recipes/{target_id}/recipe.json"
    store: dict[str, bytes] = {
        recipe_key: b"{}",
        f"audio/{target_id}/paratha.wav": b"wav",
    }

    mock_s3 = MagicMock()
    mock_s3.object_exists.side_effect = lambda key: key in store

    def _delete_object(key: str) -> None:
        if key == recipe_key:
            raise S3StorageError("Simulated throttling", code="SlowDown")
        store.pop(key, None)

    mock_s3.delete_object.side_effect = _delete_object

    service = RecipeLibraryService(mock_s3)
    entry = _sample_entry(target_id, photo_keys=(), corrected_key="", raw_key="")
    result = service.delete_recipe(entry)

    assert result.succeeded is False
    assert result.deleted_keys == (f"audio/{target_id}/paratha.wav",)
    assert result.remaining_keys == (recipe_key,)
    assert len(result.failed_items) == 1
    assert result.failed_items[0].s3_key == recipe_key


@pytest.mark.parametrize(
    ("bad_kwargs",),
    [
        ({"photo_keys": ("photos/other_recipe/steal.jpg",)},),
        ({"audio_key": "audio/other_recipe/steal.wav"},),
        ({"raw_key": "transcripts/other_recipe/transcript.json"},),
        ({"corrected_key": "transcripts/other_recipe/corrected_transcript.json"},),
        ({"photo_keys": ("photos/rec_safe_05/../other_recipe/steal.jpg",)},),
    ],
)
def test_delete_recipe_blocks_cross_recipe_or_traversal_keys_before_any_s3_call(
    bad_kwargs: dict[str, object],
) -> None:
    """Any key pointing outside the selected recipe's ownership prefix raises ValueError with zero deletions."""
    mock_s3 = MagicMock()
    service = RecipeLibraryService(mock_s3)
    entry = _sample_entry("rec_safe_05", **bad_kwargs)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Refused to delete"):
        service.delete_recipe(entry)

    mock_s3.object_exists.assert_not_called()
    mock_s3.delete_object.assert_not_called()


def test_delete_recipe_blocks_mismatched_recipe_entry_key() -> None:
    """An entry whose primary recipe.json key belongs to another recipe is rejected before touching S3."""
    mock_s3 = MagicMock()
    service = RecipeLibraryService(mock_s3)
    base = _sample_entry("rec_safe_06")
    tampered = RecipeLibraryEntry(
        recipe=base.recipe,
        s3_key="recipes/another_recipe/recipe.json",
        provenance=base.provenance,
    )

    with pytest.raises(ValueError, match="Refused to delete"):
        service.delete_recipe(tampered)

    mock_s3.delete_object.assert_not_called()


def test_ui_delete_recipe_cancel_preserves_recipe_and_never_calls_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clicking Delete Recipe shows confirmation with recipe name; Cancel aborts without deleting."""
    entry = _sample_entry("rec_ui_01", title="Nani ki Masala Chai")
    fake_service = MagicMock()
    fake_service.list_recipes.return_value = RecipeLibraryResult(entries=[entry], errors=[])
    fake_service.load_memory_assets.return_value = _sample_assets("rec_ui_01")
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_service)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")

    at = AppTest.from_file(_APP_PATH).run(timeout=15)
    next(b for b in at.button if b.label == "Explore Recipes").click().run(timeout=15)
    next(b for b in at.button if b.label == "Open Recipe").click().run(timeout=15)

    # Trigger Delete Recipe confirmation
    next(b for b in at.button if b.label == "Delete Recipe").click().run(timeout=15)
    assert not at.exception
    assert any("Nani ki Masala Chai" in w.value for w in at.warning)
    fake_service.delete_object.assert_not_called()
    fake_service.delete_recipe.assert_not_called()

    # Cancel deletion
    next(b for b in at.button if b.label == "Cancel").click().run(timeout=15)
    assert not at.exception
    fake_service.delete_recipe.assert_not_called()
    assert not any("Permanently delete" in w.value for w in at.warning)
    assert any("Nani ki Masala Chai" in s.value for s in at.subheader)


def test_ui_delete_recipe_confirm_deletes_and_refreshes_library(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Confirming deletion deletes the recipe, refreshes the library list, and shows a friendly notice."""
    target = _sample_entry("rec_ui_02", title="Dadi ka Aloo Paratha")
    remaining = _sample_entry("rec_ui_keep", title="Nani ki Kheer")

    fake_service = MagicMock()
    fake_service.list_recipes.side_effect = [
        RecipeLibraryResult(entries=[target, remaining], errors=[]),
        RecipeLibraryResult(entries=[remaining], errors=[]),
    ]
    fake_service.load_memory_assets.return_value = _sample_assets("rec_ui_02")
    fake_service.delete_recipe.return_value = RecipeDeleteResult(
        recipe_id="rec_ui_02",
        recipe_title="Dadi ka Aloo Paratha",
        deleted_keys=(
            "photos/rec_ui_02/img1.jpg",
            "audio/rec_ui_02/paratha.wav",
            "recipes/rec_ui_02/recipe.json",
        ),
        skipped_missing_keys=(),
        remaining_keys=(),
        failed_items=(),
    )
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_service)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")

    at = AppTest.from_file(_APP_PATH).run(timeout=15)
    next(b for b in at.button if b.label == "Explore Recipes").click().run(timeout=15)
    next(b for b in at.button if b.label == "Open Recipe").click().run(timeout=15)

    next(b for b in at.button if b.label == "Delete Recipe").click().run(timeout=15)
    next(b for b in at.button if b.label == "Yes, Delete Permanently").click().run(timeout=15)
    assert not at.exception

    fake_service.delete_recipe.assert_called_once()
    assert fake_service.list_recipes.call_count == 2
    assert any(h.value == "My Family Recipes" for h in at.header)
    assert any("Deleted 'Dadi ka Aloo Paratha'" in s.value for s in at.success)
    markdown_text = "\n".join(m.value for m in at.markdown)
    assert "Nani ki Kheer" in markdown_text
    assert "Dadi ka Aloo Paratha" not in markdown_text


def test_ui_delete_recipe_partial_failure_reports_removed_and_remaining_without_jargon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Partial deletion error stays accurate, reports removed vs remaining in friendly terms, and hides S3/AWS jargon."""
    target = _sample_entry("rec_ui_03", title="Gajar ka Halwa")
    fake_service = MagicMock()
    fake_service.list_recipes.return_value = RecipeLibraryResult(entries=[target], errors=[])
    fake_service.load_memory_assets.return_value = _sample_assets("rec_ui_03")
    fake_service.delete_recipe.return_value = RecipeDeleteResult(
        recipe_id="rec_ui_03",
        recipe_title="Gajar ka Halwa",
        deleted_keys=("photos/rec_ui_03/img1.jpg",),
        skipped_missing_keys=(),
        remaining_keys=(
            "audio/rec_ui_03/paratha.wav",
            "recipes/rec_ui_03/recipe.json",
        ),
        failed_items=(
            RecipeDeleteFailedItem(
                s3_key="audio/rec_ui_03/paratha.wav",
                reason="AccessDenied",
                user_message="Couldn't remove audio",
            ),
        ),
    )
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_service)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")

    at = AppTest.from_file(_APP_PATH).run(timeout=15)
    next(b for b in at.button if b.label == "Explore Recipes").click().run(timeout=15)
    next(b for b in at.button if b.label == "Open Recipe").click().run(timeout=15)
    next(b for b in at.button if b.label == "Delete Recipe").click().run(timeout=15)
    next(b for b in at.button if b.label == "Yes, Delete Permanently").click().run(timeout=15)
    assert not at.exception

    assert len(at.error) == 1
    error_text = at.error[0].value
    assert "Removed:" in error_text
    assert "Still remaining:" in error_text
    assert "Recipe photo (img1.jpg)" in error_text
    assert "Original voice recording (paratha.wav)" in error_text
    for forbidden in ("AWS", "S3", "JSON", "bucket", "AccessDenied", "Strands", "Gemini"):
        assert forbidden.lower() not in error_text.lower()
