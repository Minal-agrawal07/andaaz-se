"""Mocked offline tests for Milestone 6 Step 3: ReportLab PDF Recipe Card Export."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError
from PIL import Image as PILImage
from streamlit.testing.v1 import AppTest

from src.aws.s3_service import S3StorageService
from src.models import Recipe, RecipeIngredient, RecipeValidationError
from src.services import recipe_card_service
from src.services.library_service import (
    RecipeLibraryEntry,
    RecipeLibraryResult,
    RecipeMemoryAssets,
    RecipeProvenance,
)
from src.services.recipe_card_service import (
    PDF_FOOTER_TEXT,
    PDF_MIME_TYPE,
    build_pdf_filename,
    build_recipe_card_pdf,
    export_recipe_card_pdf,
)


def _client_error(code: str, message: str = "Simulated S3 error") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, "S3Operation")


def _make_png_bytes(color: tuple[int, int, int] = (200, 90, 50)) -> bytes:
    buf = io.BytesIO()
    PILImage.new("RGB", (64, 48), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _make_webp_bytes() -> bytes:
    buf = io.BytesIO()
    PILImage.new("RGB", (80, 60), color=(90, 150, 70)).save(buf, format="WEBP")
    return buf.getvalue()


def _sample_recipe(
    *,
    recipe_id: str = "26eae2cc58a0",
    title: str = "Homemade Aloo Paratha",
    description: str | None = "Sunday morning family classic served hot with dahi.",
    language: str = "hinglish",
    contributor_name: str | None = "Dadi",
    prep_time: str | None = None,
    cook_time: str | None = "20 minutes",
    servings: str | None = None,
    ingredients: list[RecipeIngredient] | None = None,
    steps: list[str] | None = None,
) -> Recipe:
    return Recipe(
        recipe_id=recipe_id,
        recipe_title=title,
        description=description,
        language=language,
        ingredients=ingredients
        or [
            RecipeIngredient(name="Potatoes", quantity="2", unit="pieces", notes="boiled & mashed"),
            RecipeIngredient(name="Namak", quantity="thoda sa", unit=None, notes="swaad anusaar"),
            RecipeIngredient(name="Fresh dhaniya", quantity="ek mutthi", unit=None, notes="andaaz se"),
            RecipeIngredient(name="Ghee", quantity=None, unit=None, notes=None),
        ],
        preparation_steps=steps
        or [
            "Pehle potatoes boil kar lena, phir unko mash karna.",
            "Uske baad thoda sa namak, mirchi aur ek mutthi dhaniya daal dena.",
            "Tawa garam karke dono taraf ghee lagakar golden hone tak sek lein.",
        ],
        preparation_time=prep_time,
        cooking_time=cook_time,
        servings=servings,
        cuisine="North Indian",
        category="Breakfast",
        source_transcript="Pehle potatoes boil kar lena, phir mash karna.",
        contributor_name=contributor_name,
    )


def _use_ascii_pdf_fonts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use Helvetica in stream-text assertions so ReportLab writes plain ASCII strings."""
    monkeypatch.setattr(recipe_card_service, "_FONTS_REGISTERED", True)
    monkeypatch.setattr(recipe_card_service, "_FONT_REGULAR", "Helvetica")
    monkeypatch.setattr(recipe_card_service, "_FONT_BOLD", "Helvetica-Bold")
    monkeypatch.setattr(recipe_card_service, "_FONT_ITALIC", "Helvetica-Oblique")


def test_build_pdf_filename_formats_titles_and_fallbacks() -> None:
    """PDF filenames normalize titles cleanly and handle empty or non-ASCII titles."""
    assert build_pdf_filename("Homemade Aloo Paratha", "26eae2cc58a0") == "homemade_aloo_paratha.pdf"
    assert build_pdf_filename("Dadi's Gajar Ka Halwa!", "rec01") == "dadi_s_gajar_ka_halwa.pdf"
    assert build_pdf_filename("आलू पराठा", "26eae2cc58a0") == "andaaz_se_recipe_26eae2cc58a0.pdf"
    assert PDF_MIME_TYPE == "application/pdf"


def test_pdf_generation_preserves_hinglish_traditional_expressions_and_missing_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Generated A4 PDF contains branding, Hinglish, traditional terms, Not specified, and footer."""
    _use_ascii_pdf_fonts(monkeypatch)
    recipe = _sample_recipe()

    pdf_bytes = build_recipe_card_pdf(recipe, compress=False)
    assert pdf_bytes.startswith(b"%PDF-1.")
    assert b"%%EOF" in pdf_bytes[-128:]

    decoded = pdf_bytes.decode("latin-1", errors="ignore")
    for expected in (
        "ANDAAZ SE",
        "Homemade Aloo Paratha",
        "Dadi",
        "North Indian",
        "Breakfast",
        "Not specified",
        "thoda sa",
        "ek mutthi",
        "swaad anusaar",
        "andaaz se",
        "Pehle potatoes boil kar lena",
        PDF_FOOTER_TEXT,
    ):
        assert expected in decoded


def test_pdf_generation_with_hindi_unicode_text() -> None:
    """Hindi Devanagari recipe builds cleanly into a valid multi-byte PDF."""
    hindi_recipe = _sample_recipe(
        recipe_id="hi_pdf_01",
        title="दादी का आलू पराठा",
        description="सर्दियों का पारंपरिक नाश्ता।",
        language="hi-IN",
        ingredients=[
            RecipeIngredient(name="आलू", quantity="2", unit="pieces", notes="उबले हुए"),
            RecipeIngredient(name="नमक", quantity="स्वादानुसार", unit=None, notes="अंदाज़ से"),
        ],
        steps=["आलू मैश करके नमक मिलाएं और पराठा सेकें।"],
    )

    pdf_bytes = build_recipe_card_pdf(hindi_recipe)
    assert pdf_bytes.startswith(b"%PDF-1.")
    assert len(pdf_bytes) > 1000
    assert b"%%EOF" in pdf_bytes[-128:]


def test_pdf_embeds_private_s3_photos_and_skips_missing_or_inaccessible_photos() -> None:
    """Private S3 photos (PNG/WebP) embed cleanly; missing/failed S3 keys skip gracefully."""
    mock_s3 = MagicMock()
    png_bytes = _make_png_bytes()
    webp_bytes = _make_webp_bytes()

    def fake_get_object(*, Bucket: str, Key: str) -> dict[str, Any]:
        if Key == "photos/rec_img/dish.png":
            return {"Body": io.BytesIO(png_bytes)}
        if Key == "photos/rec_img/spices.webp":
            return {"Body": io.BytesIO(webp_bytes)}
        if Key == "photos/rec_img/missing.jpg":
            raise _client_error("NoSuchKey", "Missing")
        raise _client_error("AccessDenied", "Denied")

    mock_s3.get_object.side_effect = fake_get_object
    s3_service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")

    entry = RecipeLibraryEntry(
        recipe=_sample_recipe(recipe_id="rec_img"),
        s3_key="recipes/rec_img/recipe.json",
        provenance=RecipeProvenance(
            provider="google-ai-studio",
            model="gemini-3.5-flash-lite",
            photo_s3_keys=(
                "photos/rec_img/dish.png",
                "photos/rec_img/missing.jpg",
                "photos/rec_img/denied.png",
                "photos/rec_img/spices.webp",
            ),
        ),
    )

    pdf_bytes, filename = export_recipe_card_pdf(entry=entry, s3_service=s3_service, compress=False)
    assert filename == "homemade_aloo_paratha.pdf"
    assert pdf_bytes.startswith(b"%PDF-1.")
    # Two valid images embedded cleanly
    assert pdf_bytes.count(b"/Subtype /Image") >= 2
    # Never makes anything public or uploads PDFs to S3
    mock_s3.put_object.assert_not_called()
    mock_s3.upload_fileobj.assert_not_called()
    mock_s3.put_bucket_acl.assert_not_called()
    mock_s3.put_object_acl.assert_not_called()


def test_pdf_renders_photo_categories_missing_labels_and_page1_balance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PDF displays optional photo categories, never assumes food, keeps metadata accurate, and fills Page 1 cleanly."""
    _use_ascii_pdf_fonts(monkeypatch)
    mock_s3 = MagicMock()
    png_bytes = _make_png_bytes()
    webp_bytes = _make_webp_bytes()

    def fake_get_object(*, Bucket: str, Key: str) -> dict[str, Any]:
        if Key == "photos/rec_layout/dish.png":
            return {"Body": io.BytesIO(png_bytes)}
        if Key == "photos/rec_layout/notes.webp":
            return {"Body": io.BytesIO(webp_bytes)}
        raise _client_error("NoSuchKey", "Missing")

    mock_s3.get_object.side_effect = fake_get_object
    s3_service = S3StorageService(mock_s3, "my-private-bucket", expected_region="ap-south-1")

    entry = RecipeLibraryEntry(
        recipe=_sample_recipe(recipe_id="rec_layout", contributor_name="Nani"),
        s3_key="recipes/rec_layout/recipe.json",
        provenance=RecipeProvenance(
            provider="google-ai-studio",
            model="gemini-3.5-flash-lite",
            photo_s3_keys=("photos/rec_layout/dish.png", "photos/rec_layout/notes.webp"),
            photo_categories={"photos/rec_layout/dish.png": "Final Dish"},
        ),
    )
    pdf_bytes, _ = export_recipe_card_pdf(entry=entry, s3_service=s3_service, compress=False)
    decoded = pdf_bytes.decode("latin-1", errors="ignore")

    assert "Shared by Nani" in decoded
    assert "Attached Photos" in decoded
    assert "Category: Final Dish" in decoded
    assert "Category: Not specified" in decoded
    assert "Kitchen Photos" not in decoded

    # Verify Page 1 contains Title, Photos, AND starts Ingredients cleanly (no excessive blank Page 1 gap)
    stream_blocks = re.findall(r"stream\r?\n(.*?)\r?\nendstream", decoded, flags=re.DOTALL)
    assert stream_blocks
    page1_stream = stream_blocks[0]
    assert "Homemade Aloo Paratha" in page1_stream
    assert "Attached Photos" in page1_stream
    assert "Ingredients" in page1_stream


def test_pdf_missing_contributor_shows_not_specified_without_inventing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing contributor, prep time, and servings all render as Not specified rather than invented defaults."""
    _use_ascii_pdf_fonts(monkeypatch)
    recipe = _sample_recipe(contributor_name=None, prep_time=None, servings=None)
    pdf_bytes = build_recipe_card_pdf(recipe, compress=False)
    decoded = pdf_bytes.decode("latin-1", errors="ignore")
    assert "Contributor: Not specified" in decoded
    assert "Family Kitchen" not in decoded


def test_pdf_handles_recipe_without_photos_and_long_multipage_recipes() -> None:
    """Recipes without photos omit image blocks cleanly, and long recipes span multiple A4 pages."""
    short_pdf = build_recipe_card_pdf(_sample_recipe(), photo_bytes_list=[], compress=False)
    assert short_pdf.startswith(b"%PDF-1.")
    assert b"/Subtype /Image" not in short_pdf

    many_ingredients = [
        RecipeIngredient(
            name=f"Family Spice {i}",
            quantity="thoda sa" if i % 2 == 0 else str(i),
            unit=None if i % 2 == 0 else "tsp",
            notes="swaad anusaar" if i % 2 == 0 else "freshly ground",
        )
        for i in range(1, 35)
    ]
    many_steps = [
        f"Step {i}: Slow cook gently on low flame while stirring carefully until aromatic and golden."
        for i in range(1, 25)
    ]
    long_recipe = _sample_recipe(
        title="Grand Festive Thali",
        ingredients=many_ingredients,
        steps=many_steps,
    )

    long_pdf = build_recipe_card_pdf(long_recipe, compress=False)
    page_markers = re.findall(rb"/Type\s*/Page\b", long_pdf)
    assert len(page_markers) >= 2


def test_pdf_rejects_invalid_recipe_data() -> None:
    """Incomplete or invalid recipe dictionaries raise RecipeValidationError."""
    with pytest.raises(RecipeValidationError):
        build_recipe_card_pdf({"recipe_id": "bad", "recipe_title": "Incomplete"})


def test_library_detail_view_export_pdf_button_creates_download_without_s3_upload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clicking Export Recipe as PDF in Detail View generates PDF in memory and shows Download button."""
    entry = RecipeLibraryEntry(
        recipe=_sample_recipe(recipe_id="26eae2cc58a0", title="Homemade Aloo Paratha"),
        s3_key="recipes/26eae2cc58a0/recipe.json",
        provenance=RecipeProvenance(provider="google-ai-studio", model="gemini-3.5-flash-lite"),
    )

    fake_lib = MagicMock()
    fake_lib.list_recipes.return_value = RecipeLibraryResult(entries=[entry], errors=[])
    fake_lib.load_memory_assets.return_value = RecipeMemoryAssets(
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
    fake_s3 = MagicMock()
    monkeypatch.setattr("src.ui.library_view.RecipeLibraryService.from_config", lambda cfg: fake_lib)
    monkeypatch.setattr("src.ui.library_view.S3StorageService.from_config", lambda cfg: fake_s3)
    monkeypatch.setenv("S3_BUCKET_NAME", "test-private-bucket")

    app_path = str(Path(__file__).resolve().parents[1] / "app.py")
    at = AppTest.from_file(app_path).run(timeout=15)
    next(b for b in at.button if b.label == "Explore Recipes").click().run(timeout=15)
    next(b for b in at.button if b.label == "Open Recipe").click().run(timeout=15)

    export_btn = next(b for b in at.button if b.label == "Export Recipe as PDF")
    export_btn.click().run(timeout=15)
    assert not at.exception

    cached = at.session_state["m6_pdf_exports"]["recipes/26eae2cc58a0/recipe.json"]
    pdf_bytes, filename = cached
    assert filename == "homemade_aloo_paratha.pdf"
    assert pdf_bytes.startswith(b"%PDF-1.")
    fake_s3.put_object.assert_not_called()
    fake_s3.upload_fileobj.assert_not_called()
