"""Mocked offline unit tests for Milestone 6 Step 2: Optional Multiple-Photo Uploads."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError
from streamlit.testing.v1 import AppTest

from src.aws.s3_service import (
    DEFAULT_MAX_PHOTO_SIZE_MB,
    S3StorageService,
    build_photo_s3_key,
    validate_image_file,
)
from src.config import AppConfig
from src.models import (
    PHOTO_CATEGORIES,
    Recipe,
    RecipeIngredient,
    normalize_photo_category,
)
from src.services.library_service import (
    RecipeLibraryEntry,
    RecipeLibraryResult,
    RecipeLibraryService,
    RecipeMemoryAssets,
    RecipePhotoAsset,
    RecipeProvenance,
)
from src.ui.editor_view import (
    build_edited_recipe_dict,
    collect_photo_categories_by_key,
    prepare_staged_photos,
    remove_editor_photo,
    save_final_recipe_to_s3,
    upload_recipe_photos,
)


def _client_error(code: str, message: str = "Simulated S3 error") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, "S3Operation")


class _FakeUploadedImage:
    def __init__(self, name: str, data: bytes, mime_type: str | None = None) -> None:
        self.name = name
        self._data = data
        self.type = mime_type

    def getvalue(self) -> bytes:
        return self._data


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


def test_single_and_multiple_image_uploads_private_s3_with_content_types() -> None:
    """Single and multiple JPEG/PNG/WebP images upload privately under photos/<recipe_id>/."""
    mock_s3 = MagicMock()
    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")

    # Single upload
    one = service.upload_photo_bytes(
        data=b"\xff\xd8\xff\xe0jpeg-bytes",
        filename="Plated Paratha.JPG",
        recipe_id="rec001",
        content_type="image/jpeg",
        unique_suffix="aaa111",
    )
    assert one.s3_key == "photos/rec001/Plated_Paratha_aaa111.jpg"
    assert one.content_type == "image/jpeg"
    assert mock_s3.upload_fileobj.call_args.kwargs["ExtraArgs"] == {"ContentType": "image/jpeg"}

    # Multiple uploads via UI helper
    files = [
        _FakeUploadedImage("spices.png", b"\x89PNGdemo1", "image/png"),
        _FakeUploadedImage("packaging.webp", b"RIFFWEBPdemo2", "image/webp"),
    ]
    staged, errors = prepare_staged_photos(files)
    assert errors == []
    assert len(staged) == 2

    uploaded_cache: dict[str, Any] = {}
    keys = upload_recipe_photos(
        s3_service=service,
        recipe_id="rec001",
        staged_photos=staged,
        uploaded_cache=uploaded_cache,
    )
    assert len(keys) == 2
    assert keys[0].startswith("photos/rec001/spices_") and keys[0].endswith(".png")
    assert keys[1].startswith("photos/rec001/packaging_") and keys[1].endswith(".webp")
    mock_s3.put_bucket_acl.assert_not_called()
    mock_s3.put_object_acl.assert_not_called()


def test_no_images_selected_and_pre_upload_removal() -> None:
    """No photos selected or all removed before save succeeds cleanly with zero S3 photo uploads."""
    staged_empty, errors_empty = prepare_staged_photos([])
    assert staged_empty == []
    assert errors_empty == []

    files = [_FakeUploadedImage("dish.jpg", b"jpeg-one", "image/jpeg")]
    staged_before, _ = prepare_staged_photos(files)
    assert len(staged_before) == 1

    # Remove the photo before saving
    staged_after, errors_after = prepare_staged_photos(files, removed_ids={staged_before[0].selection_id})
    assert staged_after == []
    assert errors_after == []

    mock_s3 = MagicMock()
    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    keys = upload_recipe_photos(s3_service=service, recipe_id="rec002", staged_photos=staged_after)
    assert keys == []
    mock_s3.upload_fileobj.assert_not_called()


@pytest.mark.parametrize(
    ("filename", "size_bytes", "mime", "err_match"),
    [
        ("notes.pdf", 8, "application/pdf", "Unsupported image format"),
        ("anim.gif", 6, "image/gif", "Unsupported image format"),
        ("photo.jpg", 4, "text/plain", "Unsupported image MIME type"),
        ("photo.jpg", 4, "image/png", "does not match file extension"),
        ("empty.png", 0, "image/png", r"empty \(0 bytes\)"),
        ("huge.webp", (DEFAULT_MAX_PHOTO_SIZE_MB * 1024 * 1024) + 1, "image/webp", "exceeding the 10 MB limit"),
    ],
    ids=["pdf_ext", "gif_ext", "text_mime", "mismatched_mime", "empty_file", "oversized_webp"],
)
def test_invalid_extensions_mime_types_empty_and_oversized_images_rejected(
    filename: str,
    size_bytes: int,
    mime: str,
    err_match: str,
) -> None:
    """Unsupported extensions, invalid/mismatched MIME types, empty files, and oversized images fail cleanly."""
    with pytest.raises(ValueError, match=err_match):
        validate_image_file(filename, size_bytes, content_type=mime)

    raw = b"" if size_bytes == 0 else (b"A" * size_bytes)
    staged, errors = prepare_staged_photos([_FakeUploadedImage(filename, raw, mime)])
    assert staged == []
    assert len(errors) == 1


def test_duplicate_filenames_and_identical_photo_deduplication() -> None:
    """Different images with the same filename get unique keys; identical bytes skip redundant uploads."""
    key_a = build_photo_s3_key("rec003", "IMG_001.jpg")
    key_b = build_photo_s3_key("rec003", "IMG_001.jpg")
    assert key_a != key_b
    assert key_a.startswith("photos/rec003/IMG_001_") and key_a.endswith(".jpg")

    # Different content, same filename -> both staged and uploaded cleanly
    same_name_files = [
        _FakeUploadedImage("IMG_001.jpg", b"photo-bytes-version-1", "image/jpeg"),
        _FakeUploadedImage("IMG_001.jpg", b"photo-bytes-version-2", "image/jpeg"),
    ]
    staged_diff, errs = prepare_staged_photos(same_name_files)
    assert errs == []
    assert len(staged_diff) == 2

    mock_s3 = MagicMock()
    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    cache: dict[str, Any] = {}
    keys_first = upload_recipe_photos(
        s3_service=service,
        recipe_id="rec003",
        staged_photos=staged_diff,
        uploaded_cache=cache,
    )
    assert len(keys_first) == 2
    assert keys_first[0] != keys_first[1]
    assert mock_s3.upload_fileobj.call_count == 2

    # Saving again with same cached bytes or duplicate file bytes in same batch avoids duplicate S3 uploads
    keys_second = upload_recipe_photos(
        s3_service=service,
        recipe_id="rec003",
        staged_photos=staged_diff,
        uploaded_cache=cache,
    )
    assert keys_second == keys_first
    assert mock_s3.upload_fileobj.call_count == 2

    dup_batch, _ = prepare_staged_photos(
        [
            _FakeUploadedImage("a.png", b"identical-png-bytes", "image/png"),
            _FakeUploadedImage("b.png", b"identical-png-bytes", "image/png"),
        ]
    )
    assert len(dup_batch) == 1


def test_photo_s3_upload_error_raises_friendly_runtime_error() -> None:
    """AWS ClientError during photo upload surfaces a clear RuntimeError."""
    mock_s3 = MagicMock()
    mock_s3.upload_fileobj.side_effect = _client_error("AccessDenied", "Denied")
    service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")

    with pytest.raises(RuntimeError, match="Could not upload photo 'dish.jpg' to Amazon S3"):
        service.upload_photo_bytes(data=b"jpeg-bytes", filename="dish.jpg", recipe_id="rec004")


def test_recipe_metadata_persists_photo_keys_without_overwriting_memories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Saving final recipe records photo_s3_keys in metadata while keeping audio & transcripts intact."""
    fake_s3 = MagicMock()
    monkeypatch.setattr("src.ui.editor_view.S3StorageService.from_config", lambda cfg: fake_s3)

    edited = build_edited_recipe_dict(
        recipe_title="Dadi ka Halwa",
        description="Winter sweet dish",
        contributor_name="Dadi",
        cuisine="North Indian",
        category="Dessert",
        preparation_time="15 minutes",
        cooking_time="",
        servings="",
        ingredient_rows=[{"name": "Carrots", "quantity": "1", "unit": "kg", "notes": "grated"}],
        steps_text="Roast carrots in ghee.",
    )
    photo_keys = ["photos/rec005/dish_1111aaaa.jpg", "photos/rec005/spices_2222bbbb.png"]

    _, _, payload = save_final_recipe_to_s3(
        config=_test_config(),
        edited_data=edited,
        recipe_id="rec005",
        language="hi-IN",
        source_transcript="Gajar ko ghee mein bhuno.",
        provider_name="google-ai-studio",
        model_name="gemini-3.5-flash-lite",
        audio_s3_key="audio/rec005/halwa.wav",
        raw_transcript_s3_key="transcripts/rec005/transcript.json",
        corrected_transcript_s3_key="transcripts/rec005/corrected_transcript.json",
        photo_s3_keys=photo_keys,
    )

    assert payload["metadata"]["photo_s3_keys"] == photo_keys
    assert payload["metadata"]["audio_s3_key"] == "audio/rec005/halwa.wav"
    assert payload["metadata"]["raw_transcript_s3_key"] == "transcripts/rec005/transcript.json"
    assert payload["metadata"]["corrected_transcript_s3_key"] == "transcripts/rec005/corrected_transcript.json"


def test_library_presigned_photo_urls_missing_photos_and_recipes_without_photos() -> None:
    """Library generates presigned photo URLs, handles missing photos, and keeps legacy recipes working."""
    mock_s3 = MagicMock()

    recipe_with_photos = {
        "recipe_id": "rec_photos",
        "recipe_title": "Masala Chai",
        "language": "hi-IN",
        "ingredients": [{"name": "Tea leaves", "quantity": "2", "unit": "tsp"}],
        "preparation_steps": ["Boil water and add tea leaves."],
        "source_transcript": "Boil water and add tea leaves.",
        "metadata": {
            "provider": "google-ai-studio",
            "model": "gemini-3.5-flash-lite",
            "audio_s3_key": "audio/rec_photos/chai.wav",
            "photo_s3_keys": [
                "photos/rec_photos/cup_aaa11111.jpg",
                "photos/rec_photos/missing_bbb22222.png",
            ],
        },
    }
    legacy_recipe_without_photos = {
        "recipe_id": "26eae2cc58a0",
        "recipe_title": "Homemade Aloo Paratha",
        "language": "hi-IN",
        "ingredients": [{"name": "Potato", "quantity": "2", "unit": None}],
        "preparation_steps": ["Mash potatoes and cook paratha."],
        "source_transcript": "Do uble aloo lo.",
        "metadata": {
            "provider": "google-ai-studio",
            "model": "gemini-3.5-flash-lite",
            "audio_s3_key": "audio/26eae2cc58a0/clip.mp3",
        },
    }

    def fake_get_object(*, Bucket: str, Key: str) -> dict[str, Any]:
        if Key == "recipes/rec_photos/recipe.json":
            return {"Body": BytesIO(json.dumps(recipe_with_photos).encode("utf-8"))}
        if Key == "recipes/26eae2cc58a0/recipe.json":
            return {"Body": BytesIO(json.dumps(legacy_recipe_without_photos).encode("utf-8"))}
        raise _client_error("NoSuchKey", "Missing")

    def fake_head_object(*, Bucket: str, Key: str) -> dict[str, Any]:
        if "missing_bbb22222" in Key:
            raise _client_error("404", "Not Found")
        return {"ContentLength": 1234}

    mock_s3.get_object.side_effect = fake_get_object
    mock_s3.head_object.side_effect = fake_head_object
    mock_s3.generate_presigned_url.side_effect = lambda ClientMethod, Params, ExpiresIn: (
        f"https://my-private-bucket.s3.ap-south-1.amazonaws.com/signed/{Params['Key']}?ttl={ExpiresIn}"
    )

    s3_service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    lib = RecipeLibraryService(s3_service)

    entry_photos = lib.load_recipe_entry("recipes/rec_photos/recipe.json")
    assets_photos = lib.load_memory_assets(entry_photos, expires_in_seconds=900)
    assert len(assets_photos.photos) == 2
    assert assets_photos.photos[0].presigned_url is not None
    assert "signed/photos/rec_photos/cup_aaa11111.jpg?ttl=900" in assets_photos.photos[0].presigned_url
    assert assets_photos.photos[0].error is None
    assert assets_photos.photos[1].presigned_url is None
    assert "could not be found" in (assets_photos.photos[1].error or "").lower()

    entry_legacy = lib.load_recipe_entry("recipes/26eae2cc58a0/recipe.json")
    assets_legacy = lib.load_memory_assets(entry_legacy)
    assert entry_legacy.provenance.photo_s3_keys == ()
    assert assets_legacy.photos == ()
    assert assets_legacy.presigned_audio_url is not None


def test_library_detail_view_renders_photos_and_missing_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    """Recipe detail view shows attached presigned photos and warns gracefully on missing ones."""
    entry = RecipeLibraryEntry(
        recipe=Recipe(
            recipe_id="rec_gallery",
            recipe_title="Kheer",
            description="Festive rice pudding",
            language="hi-IN",
            ingredients=[RecipeIngredient(name="Milk", quantity="1", unit="litre")],
            preparation_steps=["Simmer milk with rice."],
            preparation_time=None,
            cooking_time=None,
            servings=None,
            cuisine="Indian",
            category="Dessert",
            source_transcript="Ek litre doodh ubaalo.",
            contributor_name="Nani",
        ),
        s3_key="recipes/rec_gallery/recipe.json",
        provenance=RecipeProvenance(
            provider="google-ai-studio",
            model="gemini-3.5-flash-lite",
            photo_s3_keys=("photos/rec_gallery/kheer.jpg", "photos/rec_gallery/gone.png"),
        ),
    )

    fake_service = MagicMock()
    fake_service.list_recipes.return_value = RecipeLibraryResult(entries=[entry], errors=[])
    fake_service.load_memory_assets.return_value = RecipeMemoryAssets(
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
        photos=(
            RecipePhotoAsset(
                s3_key="photos/rec_gallery/kheer.jpg",
                presigned_url="https://example.invalid/kheer.jpg",
                content_type="image/jpeg",
                error=None,
            ),
            RecipePhotoAsset(
                s3_key="photos/rec_gallery/gone.png",
                presigned_url=None,
                content_type="image/png",
                error="Photo file could not be found in private S3.",
            ),
        ),
    )
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_service)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")

    app_path = str(Path(__file__).resolve().parents[1] / "app.py")
    at = AppTest.from_file(app_path).run(timeout=15)
    next(b for b in at.button if b.label == "Explore Recipes").click().run(timeout=15)
    next(b for b in at.button if b.label == "Open Recipe").click().run(timeout=15)
    assert not at.exception
    assert any("Family Recipe Photos" in m.value for m in at.markdown)
    assert any("gone.png" in w.value for w in at.warning)


def test_photo_category_labels_normalization_and_metadata_persistence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Optional photo labels normalize cleanly, omit missing labels, and never assume food."""
    assert PHOTO_CATEGORIES == ("Final Dish", "Ingredients", "Spices", "Other")
    assert normalize_photo_category("final dish") == "Final Dish"
    assert normalize_photo_category("Spices") == "Spices"
    assert normalize_photo_category("none") is None
    assert normalize_photo_category(None) is None
    assert normalize_photo_category("unknown", strict=False) is None
    with pytest.raises(ValueError, match="Unsupported photo category"):
        normalize_photo_category("unknown", strict=True)

    fake_files = [
        _FakeUploadedImage("dish.jpg", b"jpeg-one", "image/jpeg"),
        _FakeUploadedImage("jar.png", b"\x89PNGtwo", "image/png"),
    ]
    staged_initial, errs = prepare_staged_photos(fake_files)
    assert errs == []
    categories = {
        staged_initial[0].selection_id: "Ingredients",
        staged_initial[1].selection_id: None,
    }
    staged, _ = prepare_staged_photos(fake_files, categories=categories)
    assert staged[0].category == "Ingredients"
    assert staged[1].category is None

    mock_s3 = MagicMock()
    s3_service = S3StorageService(mock_s3, "test-private-bucket", expected_region="ap-south-1")
    uploaded_cache: dict[str, Any] = {}
    photo_keys = upload_recipe_photos(
        s3_service=s3_service,
        recipe_id="rec_cat",
        staged_photos=staged,
        uploaded_cache=uploaded_cache,
    )
    photo_categories = collect_photo_categories_by_key(staged, uploaded_cache)
    assert photo_categories == {photo_keys[0]: "Ingredients"}

    monkeypatch.setattr("src.ui.editor_view.S3StorageService.from_config", lambda cfg: s3_service)
    edited = build_edited_recipe_dict(
        recipe_title="Jeera Rice",
        description="",
        contributor_name="Maa",
        cuisine="Indian",
        category="Main",
        preparation_time="",
        cooking_time="15 minutes",
        servings="",
        ingredient_rows=[{"name": "Jeera", "quantity": "1", "unit": "tsp", "notes": None}],
        steps_text="Temper cumin in ghee.",
    )
    _, _, payload = save_final_recipe_to_s3(
        config=_test_config(),
        edited_data=edited,
        recipe_id="rec_cat",
        language="hinglish",
        source_transcript="Ghee mein jeera daalo",
        provider_name="google-ai-studio",
        model_name="gemini-3.5-flash-lite",
        photo_s3_keys=photo_keys,
        photo_categories=photo_categories,
    )
    assert payload["metadata"]["photo_s3_keys"] == photo_keys
    assert payload["metadata"]["photo_categories"] == {photo_keys[0]: "Ingredients"}


def test_remove_recipe_photo_requires_recipe_ownership_and_preserves_other_s3_objects() -> None:
    """Removing a recipe photo deletes only that photo and keeps audio, transcripts, and other photos intact."""
    recipe_json = {
        "recipe_id": "rec_rm1",
        "recipe_title": "Kadhi Pakora",
        "language": "hi-IN",
        "ingredients": [{"name": "Besan", "quantity": "1", "unit": "cup"}],
        "preparation_steps": ["Whisk besan with curd."],
        "source_transcript": "Ek cup besan lo.",
        "metadata": {
            "provider": "google-ai-studio",
            "model": "gemini-3.5-flash-lite",
            "audio_s3_key": "audio/rec_rm1/kadhi.wav",
            "raw_transcript_s3_key": "transcripts/rec_rm1/transcript.json",
            "photo_s3_keys": [
                "photos/rec_rm1/wrong_aaa.jpg",
                "photos/rec_rm1/dish_bbb.png",
            ],
            "photo_categories": {
                "photos/rec_rm1/wrong_aaa.jpg": "Other",
                "photos/rec_rm1/dish_bbb.png": "Final Dish",
            },
        },
    }
    mock_s3 = MagicMock()
    mock_s3.get_object.side_effect = lambda **kwargs: {
        "Body": BytesIO(json.dumps(recipe_json).encode("utf-8"))
    }

    s3_service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    lib = RecipeLibraryService(s3_service)
    entry = lib.load_recipe_entry("recipes/rec_rm1/recipe.json")

    # Unrelated S3 object or wrong recipe prefix must be rejected without touching S3
    with pytest.raises(ValueError, match="does not belong to this recipe"):
        lib.remove_recipe_photo(entry, "audio/rec_rm1/kadhi.wav")
    with pytest.raises(ValueError, match="does not belong to this recipe"):
        lib.remove_recipe_photo(entry, "photos/other_recipe/img.jpg")
    mock_s3.delete_object.assert_not_called()
    mock_s3.put_object.assert_not_called()

    updated = lib.remove_recipe_photo(entry, "photos/rec_rm1/wrong_aaa.jpg")
    assert updated.provenance.photo_s3_keys == ("photos/rec_rm1/dish_bbb.png",)
    assert updated.provenance.photo_categories == {"photos/rec_rm1/dish_bbb.png": "Final Dish"}
    mock_s3.delete_object.assert_called_once_with(
        Bucket="my-private-bucket",
        Key="photos/rec_rm1/wrong_aaa.jpg",
    )
    saved_body = json.loads(mock_s3.put_object.call_args.kwargs["Body"].decode("utf-8"))
    assert saved_body["metadata"]["audio_s3_key"] == "audio/rec_rm1/kadhi.wav"
    assert saved_body["metadata"]["raw_transcript_s3_key"] == "transcripts/rec_rm1/transcript.json"
    assert saved_body["metadata"]["photo_s3_keys"] == ["photos/rec_rm1/dish_bbb.png"]
    assert saved_body["metadata"]["photo_categories"] == {"photos/rec_rm1/dish_bbb.png": "Final Dish"}


def test_editor_photo_removal_helper_updates_saved_payload_and_deletes_only_selected_photo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Confirming removal in editor removes staged/uploaded photo cleanly without touching unrelated keys."""
    mock_s3 = MagicMock()
    monkeypatch.setattr("src.ui.editor_view.S3StorageService.from_config", lambda cfg: S3StorageService(mock_s3, "test-private-bucket"))

    staged, _ = prepare_staged_photos([_FakeUploadedImage("spices.jpg", b"jpeg-spices", "image/jpeg")])
    photo = staged[0]
    uploaded_cache = {
        photo.sha256: MagicMock(s3_key="photos/rec_ed/spices_111.jpg"),
    }
    removed_ids: set[str] = set()
    state: dict[str, Any] = {
        "m3_saved_recipe_payload": {
            "recipe_id": "rec_ed",
            "metadata": {
                "audio_s3_key": "audio/rec_ed/voice.wav",
                "photo_s3_keys": ["photos/rec_ed/spices_111.jpg"],
                "photo_categories": {"photos/rec_ed/spices_111.jpg": "Spices"},
            },
        }
    }

    remove_editor_photo(
        photo=photo,
        recipe_id="rec_ed",
        config=_test_config(),
        removed_ids=removed_ids,
        uploaded_cache=uploaded_cache,
        session_state=state,
    )
    assert photo.selection_id in removed_ids
    assert photo.sha256 not in uploaded_cache
    assert state["m3_saved_recipe_payload"]["metadata"]["photo_s3_keys"] == []
    assert "photo_categories" not in state["m3_saved_recipe_payload"]["metadata"]
    assert state["m3_saved_recipe_payload"]["metadata"]["audio_s3_key"] == "audio/rec_ed/voice.wav"
    mock_s3.delete_object.assert_called_once_with(
        Bucket="test-private-bucket",
        Key="photos/rec_ed/spices_111.jpg",
    )


def test_library_detail_view_displays_photo_categories_and_explicit_removal_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Detail view renders photo category below each image and requires explicit confirmation before deleting."""
    entry = RecipeLibraryEntry(
        recipe=Recipe(
            recipe_id="rec_ui_rm",
            recipe_title="Poha",
            description="Quick breakfast flattened rice",
            language="hinglish",
            ingredients=[RecipeIngredient(name="Poha", quantity="2", unit="cups")],
            preparation_steps=["Rinse poha and temper with mustard seeds."],
            preparation_time=None,
            cooking_time="10 minutes",
            servings=None,
            cuisine="Indian",
            category="Breakfast",
            source_transcript="Do cup poha lo.",
            contributor_name="Maa",
        ),
        s3_key="recipes/rec_ui_rm/recipe.json",
        provenance=RecipeProvenance(
            provider="google-ai-studio",
            model="gemini-3.5-flash-lite",
            photo_s3_keys=("photos/rec_ui_rm/bowl.jpg", "photos/rec_ui_rm/notes.png"),
            photo_categories={"photos/rec_ui_rm/bowl.jpg": "Final Dish"},
        ),
    )

    fake_service = MagicMock()
    fake_service.list_recipes.return_value = RecipeLibraryResult(entries=[entry], errors=[])
    fake_service.load_memory_assets.return_value = RecipeMemoryAssets(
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
        photos=(
            RecipePhotoAsset(
                s3_key="photos/rec_ui_rm/bowl.jpg",
                presigned_url="https://example.invalid/bowl.jpg",
                content_type="image/jpeg",
                error=None,
                category="Final Dish",
            ),
            RecipePhotoAsset(
                s3_key="photos/rec_ui_rm/notes.png",
                presigned_url="https://example.invalid/notes.png",
                content_type="image/png",
                error=None,
                category=None,
            ),
        ),
    )
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_service)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")

    app_path = str(Path(__file__).resolve().parents[1] / "app.py")
    at = AppTest.from_file(app_path).run(timeout=15)
    next(b for b in at.button if b.label == "Explore Recipes").click().run(timeout=15)
    next(b for b in at.button if b.label == "Open Recipe").click().run(timeout=15)

    assert not at.exception
    captions = [c.value for c in at.caption]
    assert any("Category: Final Dish" in c for c in captions)
    assert any("Category: Not specified" in c for c in captions)

    # Clicking Remove Photo asks for confirmation first without deleting yet
    rm_buttons = [b for b in at.button if b.label == "Remove Photo"]
    assert len(rm_buttons) == 2
    rm_buttons[0].click().run(timeout=15)
    fake_service.remove_recipe_photo.assert_not_called()
    assert any("Remove `bowl.jpg` from this recipe?" in w.value for w in at.warning)

    # Clicking Cancel aborts safely
    next(b for b in at.button if b.label == "Cancel").click().run(timeout=15)
    fake_service.remove_recipe_photo.assert_not_called()

    # Clicking Remove Photo -> Confirm Remove Photo triggers removal for that single photo
    next(b for b in at.button if b.label == "Remove Photo").click().run(timeout=15)
    next(b for b in at.button if b.label == "Confirm Remove Photo").click().run(timeout=15)
    assert not at.exception
    fake_service.remove_recipe_photo.assert_called_once_with(entry, "photos/rec_ui_rm/bowl.jpg")


def test_recipe_photo_asset_exposes_category_from_metadata_and_heals_stale_cache() -> None:
    """Regression: RecipePhotoAsset.category loads from S3 photo_categories/photo_labels and refreshes stale cache."""
    from types import SimpleNamespace
    from src.ui.library_view import load_detail_memories

    mock_s3 = MagicMock()
    recipe_with_cats = {
        "recipe_id": "rec_reg",
        "recipe_title": "Chai",
        "language": "hinglish",
        "ingredients": [{"name": "Chai patti", "quantity": "2", "unit": "tsp"}],
        "preparation_steps": ["Boil water and brew tea."],
        "source_transcript": "Do chammach chai patti.",
        "metadata": {
            "provider": "google-ai-studio",
            "model": "gemini-3.5-flash-lite",
            "photo_s3_keys": [
                "photos/rec_reg/cup.jpg",
                "photos/rec_reg/legacy.jpg",
            ],
            "photo_labels": {"photos/rec_reg/cup.jpg": "Final Dish"},
        },
    }
    mock_s3.get_object.side_effect = lambda **kw: {
        "Body": BytesIO(json.dumps(recipe_with_cats).encode("utf-8"))
    }
    mock_s3.list_objects_v2.return_value = {"IsTruncated": False, "Contents": []}
    mock_s3.head_object.return_value = {"ContentLength": 512}
    mock_s3.generate_presigned_url.side_effect = lambda ClientMethod, Params, ExpiresIn: f"https://signed/{Params['Key']}"

    s3_service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")
    lib = RecipeLibraryService(s3_service)
    entry = lib.load_recipe_entry("recipes/rec_reg/recipe.json")
    assets = lib.load_memory_assets(entry)

    assert assets.photos[0].category == "Final Dish"
    assert assets.photos[1].category is None

    # Stale cached object missing .category refreshes via load_detail_memories cleanly
    stale_assets = SimpleNamespace(
        photos=(SimpleNamespace(s3_key="photos/rec_reg/cup.jpg", presigned_url="old", content_type="image/jpeg", error=None),)
    )
    fake_state: dict[str, Any] = {"m4_detail_assets": {entry.s3_key: stale_assets}}
    orig_from_config = RecipeLibraryService.from_config
    try:
        RecipeLibraryService.from_config = classmethod(lambda cls, cfg: lib)  # type: ignore[assignment]
        refreshed = load_detail_memories(_test_config(), entry, session_state=fake_state)
    finally:
        RecipeLibraryService.from_config = orig_from_config  # type: ignore[method-assign]

    assert isinstance(refreshed.photos[0], RecipePhotoAsset)
    assert refreshed.photos[0].category == "Final Dish"
    assert refreshed.photos[1].category is None


def test_save_recipe_with_photos_cleans_up_only_new_orphaned_photos_on_json_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If recipe JSON save fails after uploading new photos, only newly uploaded photos are deleted."""
    from src.aws.s3_service import PhotoUploadResult, S3TemporaryServiceError
    from src.ui.editor_view import save_recipe_with_photos_to_s3

    mock_s3 = MagicMock()
    mock_s3.put_object.side_effect = _client_error("ServiceUnavailable", "Try again")
    s3_service = S3StorageService(mock_s3, "test-private-bucket", expected_region="ap-south-1")
    monkeypatch.setattr("src.ui.editor_view.S3StorageService.from_config", lambda cfg: s3_service)

    existing_photo, new_photo = prepare_staged_photos(
        [
            _FakeUploadedImage("existing.jpg", b"existing-photo-bytes", "image/jpeg"),
            _FakeUploadedImage("new_dish.png", b"new-dish-bytes", "image/png"),
        ]
    )[0]

    uploaded_cache = {
        existing_photo.sha256: PhotoUploadResult(
            recipe_id="rec_orphan",
            bucket="test-private-bucket",
            s3_key="photos/rec_orphan/existing_1111aaaa.jpg",
            s3_uri="s3://test-private-bucket/photos/rec_orphan/existing_1111aaaa.jpg",
            original_filename="existing.jpg",
            content_type="image/jpeg",
            size_bytes=len(existing_photo.data),
        )
    }
    existing_saved_payload = {
        "recipe_id": "rec_orphan",
        "metadata": {
            "photo_s3_keys": ["photos/rec_orphan/existing_1111aaaa.jpg"],
            "audio_s3_key": "audio/rec_orphan/voice.wav",
        },
    }
    edited = build_edited_recipe_dict(
        recipe_title="Dadi ka Poha",
        description="Light breakfast",
        contributor_name="Dadi",
        cuisine="Indian",
        category="Breakfast",
        preparation_time="10 minutes",
        cooking_time="10 minutes",
        servings="2",
        ingredient_rows=[{"name": "Poha", "quantity": "2", "unit": "cups", "notes": None}],
        steps_text="Wash poha and saute with mustard seeds.",
    )

    with pytest.raises(S3TemporaryServiceError):
        save_recipe_with_photos_to_s3(
            config=_test_config(),
            edited_data=edited,
            recipe_id="rec_orphan",
            language="hinglish",
            source_transcript="Do cup poha lo.",
            provider_name="google-ai-studio",
            model_name="gemini-3.5-flash-lite",
            staged_photos=[existing_photo, new_photo],
            uploaded_cache=uploaded_cache,
            selected_categories={new_photo.selection_id: "Final Dish"},
            existing_saved_payload=existing_saved_payload,
            audio_s3_key="audio/rec_orphan/voice.wav",
        )

    # Only the newly uploaded photo was uploaded & deleted; pre-existing photo stays untouched
    assert mock_s3.upload_fileobj.call_count == 1
    mock_s3.delete_object.assert_called_once()
    deleted_key = mock_s3.delete_object.call_args.kwargs["Key"]
    assert deleted_key.startswith("photos/rec_orphan/new_dish_")
    assert deleted_key != "photos/rec_orphan/existing_1111aaaa.jpg"
    # Newly uploaded photo evicted from cache so next retry re-uploads cleanly, existing remains cached
    assert new_photo.sha256 not in uploaded_cache
    assert existing_photo.sha256 in uploaded_cache


def test_save_recipe_with_photos_cleanup_failure_logs_without_hiding_original_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cleanup failure when deleting orphaned photos is handled safely and preserves the save error."""
    from src.aws.s3_service import S3AccessDeniedError
    from src.ui.editor_view import save_recipe_with_photos_to_s3

    mock_s3 = MagicMock()
    mock_s3.put_object.side_effect = _client_error("AccessDenied", "Recipe write denied")
    mock_s3.delete_object.side_effect = _client_error("ServiceUnavailable", "Delete failed too")
    s3_service = S3StorageService(mock_s3, "test-private-bucket", expected_region="ap-south-1")
    monkeypatch.setattr("src.ui.editor_view.S3StorageService.from_config", lambda cfg: s3_service)

    staged, _ = prepare_staged_photos(
        [_FakeUploadedImage("spices.webp", b"webp-spice-bytes", "image/webp")]
    )
    uploaded_cache: dict[str, Any] = {}
    edited = build_edited_recipe_dict(
        recipe_title="Spice Mix",
        description="",
        contributor_name="",
        cuisine="",
        category="",
        preparation_time="",
        cooking_time="",
        servings="",
        ingredient_rows=[{"name": "Jeera", "quantity": "2", "unit": "tsp", "notes": None}],
        steps_text="Dry roast and grind.",
    )

    with pytest.raises(S3AccessDeniedError):
        save_recipe_with_photos_to_s3(
            config=_test_config(),
            edited_data=edited,
            recipe_id="rec_cleanup_err",
            language="en-IN",
            source_transcript="Roast jeera.",
            provider_name="google-ai-studio",
            model_name="gemini-3.5-flash-lite",
            staged_photos=staged,
            uploaded_cache=uploaded_cache,
        )

    mock_s3.delete_object.assert_called_once()


def test_save_recipe_with_photos_succeeds_and_keeps_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Successful photo upload + recipe JSON save keeps uploaded photos and updates recipe metadata."""
    from src.ui.editor_view import save_recipe_with_photos_to_s3

    mock_s3 = MagicMock()
    s3_service = S3StorageService(mock_s3, "test-private-bucket", expected_region="ap-south-1")
    monkeypatch.setattr("src.ui.editor_view.S3StorageService.from_config", lambda cfg: s3_service)

    staged, _ = prepare_staged_photos(
        [_FakeUploadedImage("halwa.jpg", b"jpeg-halwa-bytes", "image/jpeg")]
    )
    uploaded_cache: dict[str, Any] = {}
    edited = build_edited_recipe_dict(
        recipe_title="Gajar Halwa",
        description="Sweet winter dessert.",
        contributor_name="Dadi",
        cuisine="North Indian",
        category="Dessert",
        preparation_time="15 minutes",
        cooking_time="40 minutes",
        servings="4",
        ingredient_rows=[{"name": "Carrots", "quantity": "1", "unit": "kg", "notes": None}],
        steps_text="Simmer carrots in milk and ghee.",
    )

    saved_recipe, saved_upload, payload = save_recipe_with_photos_to_s3(
        config=_test_config(),
        edited_data=edited,
        recipe_id="rec_ok_photo",
        language="hinglish",
        source_transcript="Gajar ko doodh mein pakao.",
        provider_name="google-ai-studio",
        model_name="gemini-3.5-flash-lite",
        staged_photos=staged,
        uploaded_cache=uploaded_cache,
        selected_categories={staged[0].selection_id: "Final Dish"},
    )

    assert saved_recipe.recipe_title == "Gajar Halwa"
    assert saved_upload.s3_key == "recipes/rec_ok_photo/recipe.json"
    assert len(payload["metadata"]["photo_s3_keys"]) == 1
    photo_key = payload["metadata"]["photo_s3_keys"][0]
    assert payload["metadata"]["photo_categories"] == {photo_key: "Final Dish"}
    mock_s3.delete_object.assert_not_called()
