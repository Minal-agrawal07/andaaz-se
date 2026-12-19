"""Mocked offline unit tests for Milestone 4 RecipeLibraryService."""

from __future__ import annotations

import json
from io import BytesIO
from typing import Any
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from src.aws.s3_service import S3StorageService
from src.services.library_service import (
    RecipeLibraryService,
    collect_filter_options,
    filter_recipes,
    infer_recipe_id_from_key,
)


def _client_error(code: str, message: str = "Simulated S3 error") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, "S3Operation")


def _body(payload: Any) -> dict[str, Any]:
    raw = json.dumps(payload).encode("utf-8") if isinstance(payload, dict) else str(payload).encode("utf-8")
    return {"Body": BytesIO(raw)}


def _recipe_payload(
    recipe_id: str,
    *,
    title: str = "Aloo Paratha",
    contributor: str | None = "Dadi",
    cuisine: str | None = "North Indian",
    category: str | None = "Breakfast",
    audio_s3_key: str | None = None,
    raw_transcript_s3_key: str | None = None,
    corrected_transcript_s3_key: str | None = None,
    created_at_utc: str = "2026-12-18T06:00:00+00:00",
) -> dict[str, Any]:
    return {
        "recipe_id": recipe_id,
        "recipe_title": title,
        "description": "Weekend family favorite.",
        "language": "hi-IN",
        "ingredients": [
            {"name": "Boiled potatoes", "quantity": "2", "unit": None, "notes": "mashed"},
            {"name": "Salt", "quantity": None, "unit": None, "notes": "andaaz se"},
        ],
        "preparation_steps": ["Mash potatoes with spices.", "Stuff and roast with ghee."],
        "preparation_time": "15 minutes",
        "cooking_time": "20 minutes",
        "servings": "4",
        "cuisine": cuisine,
        "category": category,
        "source_transcript": "Do uble aloo aur namak andaaz se.",
        "contributor_name": contributor,
        "metadata": {
            "provider": "google-ai-studio",
            "model": "gemini-3.5-flash-lite",
            "created_at_utc": created_at_utc,
            "audio_s3_key": audio_s3_key or f"audio/{recipe_id}/clip.wav",
            "raw_transcript_s3_key": raw_transcript_s3_key or f"transcripts/{recipe_id}/transcript.json",
            "corrected_transcript_s3_key": corrected_transcript_s3_key,
        },
    }


def test_list_recipes_handles_s3_pagination_and_never_downloads_audio() -> None:
    """Pagination gathers recipes across pages and never downloads audio bytes."""
    mock_s3 = MagicMock()
    mock_s3.list_objects_v2.side_effect = [
        {
            "IsTruncated": True,
            "NextContinuationToken": "page-2-token",
            "Contents": [
                {"Key": "recipes/26eae2cc58a0/recipe.json"},
                {"Key": "recipes/README.txt"},
            ],
        },
        {
            "IsTruncated": False,
            "Contents": [
                {"Key": "recipes/rec002/recipe.json"},
            ],
        },
    ]

    p1 = _recipe_payload("26eae2cc58a0", title="Gajar Ka Halwa", created_at_utc="2026-12-18T07:00:00+00:00")
    p2 = _recipe_payload("rec002", title="Masala Chai", created_at_utc="2026-12-18T05:00:00+00:00")

    def fake_get_object(*, Bucket: str, Key: str) -> dict[str, Any]:
        assert Bucket == "my-private-bucket"
        assert not Key.startswith("audio/")
        return _body(p1 if "26eae2cc58a0" in Key else p2)

    mock_s3.get_object.side_effect = fake_get_object

    service = RecipeLibraryService(S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1"))
    result = service.list_recipes()

    assert [e.recipe.recipe_id for e in result.entries] == ["26eae2cc58a0", "rec002"]
    assert result.errors == []
    assert mock_s3.list_objects_v2.call_count == 2
    assert mock_s3.list_objects_v2.call_args_list[1].kwargs["ContinuationToken"] == "page-2-token"
    mock_s3.put_bucket_acl.assert_not_called()
    mock_s3.put_object_acl.assert_not_called()
    mock_s3.delete_public_access_block.assert_not_called()


def test_list_recipes_isolates_malformed_and_incomplete_json() -> None:
    """Malformed JSON or schema-invalid recipes are captured in errors without failing valid ones."""
    mock_s3 = MagicMock()
    mock_s3.list_objects_v2.return_value = {
        "IsTruncated": False,
        "Contents": [
            {"Key": "recipes/26eae2cc58a0/recipe.json"},
            {"Key": "recipes/badjson/recipe.json"},
            {"Key": "recipes/incomplete/recipe.json"},
        ],
    }

    valid = _recipe_payload("26eae2cc58a0", title="Khichdi")
    incomplete = {"recipe_id": "incomplete", "recipe_title": "Missing Steps"}

    def fake_get_object(*, Bucket: str, Key: str) -> dict[str, Any]:
        if "badjson" in Key:
            return _body("{not valid json")
        if "incomplete" in Key:
            return _body(incomplete)
        return _body(valid)

    mock_s3.get_object.side_effect = fake_get_object

    service = RecipeLibraryService(S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1"))
    result = service.list_recipes()

    assert len(result.entries) == 1
    assert result.entries[0].recipe.recipe_id == "26eae2cc58a0"
    assert len(result.errors) == 2
    assert {err.recipe_id for err in result.errors} == {"badjson", "incomplete"}


def test_list_recipes_empty_library() -> None:
    """Empty bucket or empty recipes/ prefix yields empty entries and no errors."""
    mock_s3 = MagicMock()
    mock_s3.list_objects_v2.return_value = {"IsTruncated": False}

    service = RecipeLibraryService(S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1"))
    result = service.list_recipes()

    assert result.entries == []
    assert result.errors == []


def test_search_and_filter_recipes() -> None:
    """Search matches title or contributor; cuisine and category filters narrow results."""
    mock_s3 = MagicMock()
    s3_service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    lib = RecipeLibraryService(s3_service)

    mock_s3.get_object.side_effect = [
        _body(_recipe_payload("r1", title="Moong Dal Khichdi", contributor="Dadi", cuisine="Indian", category="Main Course")),
        _body(_recipe_payload("r2", title="Gajar Halwa", contributor="Nani", cuisine="North Indian", category="Dessert")),
        _body(_recipe_payload("r3", title="Adrak Chai", contributor=None, cuisine="Indian", category="Beverage")),
    ]
    entries = [
        lib.load_recipe_entry("recipes/r1/recipe.json"),
        lib.load_recipe_entry("recipes/r2/recipe.json"),
        lib.load_recipe_entry("recipes/r3/recipe.json"),
    ]

    cuisines, categories = collect_filter_options(entries)
    assert cuisines == ["All", "Indian", "North Indian"]
    assert categories == ["All", "Beverage", "Dessert", "Main Course"]

    assert [e.recipe.recipe_id for e in filter_recipes(entries, search_query="nani")] == ["r2"]
    assert [e.recipe.recipe_id for e in filter_recipes(entries, search_query="chai")] == ["r3"]
    assert [e.recipe.recipe_id for e in filter_recipes(entries, cuisine="Indian", category="Beverage")] == ["r3"]
    assert filter_recipes(entries, search_query="nonexistent") == []


def test_load_memory_assets_handles_presigned_audio_and_missing_transcripts() -> None:
    """Presigned audio URL is generated privately and missing transcripts are handled gracefully."""
    mock_s3 = MagicMock()
    mock_s3.generate_presigned_url.return_value = "https://my-private-bucket.s3.ap-south-1.amazonaws.com/signed-audio"

    payload = _recipe_payload(
        "26eae2cc58a0",
        title="Dadi Ki Dal",
        audio_s3_key="audio/26eae2cc58a0/dal.mp3",
        raw_transcript_s3_key="transcripts/26eae2cc58a0/transcript.json",
        corrected_transcript_s3_key="transcripts/26eae2cc58a0/corrected_transcript.json",
    )

    def fake_get_object(*, Bucket: str, Key: str) -> dict[str, Any]:
        if Key == "recipes/26eae2cc58a0/recipe.json":
            return _body(payload)
        if Key == "transcripts/26eae2cc58a0/transcript.json":
            return _body({"recipe_id": "26eae2cc58a0", "text": "Original raw whisper text"})
        raise _client_error("NoSuchKey", "Missing corrected transcript")

    mock_s3.get_object.side_effect = fake_get_object

    service = RecipeLibraryService(S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1"))
    entry = service.get_recipe("26eae2cc58a0")
    assets = service.load_memory_assets(entry, expires_in_seconds=900)

    assert assets.audio_s3_key == "audio/26eae2cc58a0/dal.mp3"
    assert assets.audio_content_type == "audio/mpeg"
    assert assets.presigned_audio_url == "https://my-private-bucket.s3.ap-south-1.amazonaws.com/signed-audio"
    assert assets.audio_error is None
    assert assets.raw_transcript_text == "Original raw whisper text"
    assert assets.raw_transcript_s3_key == "transcripts/26eae2cc58a0/transcript.json"
    assert assets.corrected_transcript_text is None
    assert assets.corrected_transcript_error is None
    mock_s3.generate_presigned_url.assert_called_once_with(
        ClientMethod="get_object",
        Params={"Bucket": "my-private-bucket", "Key": "audio/26eae2cc58a0/dal.mp3"},
        ExpiresIn=900,
    )


def test_load_memory_assets_discovers_missing_audio_metadata_and_handles_missing_audio() -> None:
    """When audio_s3_key is absent in metadata, falls back to audio/<id>/ listing cleanly without crash."""
    mock_s3 = MagicMock()
    payload = _recipe_payload("rec999")
    payload["metadata"]["audio_s3_key"] = None
    mock_s3.list_objects_v2.return_value = {"IsTruncated": False, "Contents": []}
    mock_s3.get_object.side_effect = [
        _body(payload),
        _client_error("NoSuchKey"),
        _body({"corrected_text": "Corrected recipe notes"}),
    ]

    service = RecipeLibraryService(S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1"))
    entry = service.load_recipe_entry("recipes/rec999/recipe.json")
    assets = service.load_memory_assets(entry)

    assert assets.audio_s3_key is None
    assert assets.presigned_audio_url is None
    assert assets.audio_error is None
    assert assets.raw_transcript_text is None
    assert assets.corrected_transcript_text == "Corrected recipe notes"
    assert infer_recipe_id_from_key("recipes/26eae2cc58a0/recipe.json") == "26eae2cc58a0"
    assert infer_recipe_id_from_key("recipes/26eae2cc58a0.json") == "26eae2cc58a0"
