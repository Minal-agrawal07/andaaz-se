"""Printable A4 PDF recipe card generator using ReportLab (Milestone 6, Step 3)."""

from __future__ import annotations

import os
import re
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from PIL import Image as PILImage
from PIL import ImageOps
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    Image as RLImage,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from src.aws.s3_service import S3StorageService
from src.logger import get_logger
from src.models import (
    Recipe,
    RecipeIngredient,
    RecipeValidationError,
    normalize_photo_category,
)
from src.services.library_service import RecipeProvenance

PDF_FOOTER_TEXT = "Some recipes are measured. Some are remembered."
PDF_MIME_TYPE = "application/pdf"
_SAFE_PDF_SLUG_RE = re.compile(r"[^a-z0-9]+")

_COLOR_PRIMARY = colors.HexColor("#8B3A2B")
_COLOR_ACCENT = colors.HexColor("#C97B4B")
_COLOR_CREAM = colors.HexColor("#FAF4EE")
_COLOR_BORDER = colors.HexColor("#E2D3C5")
_COLOR_TEXT = colors.HexColor("#2E2320")
_COLOR_MUTED = colors.HexColor("#6D5B54")

_FONTS_REGISTERED = False
_FONT_REGULAR = "Helvetica"
_FONT_BOLD = "Helvetica-Bold"
_FONT_ITALIC = "Helvetica-Oblique"


def _ensure_pdf_fonts() -> tuple[str, str, str]:
    """Register a Unicode/Devanagari TrueType font when available, with Helvetica fallback."""
    global _FONTS_REGISTERED, _FONT_REGULAR, _FONT_BOLD, _FONT_ITALIC
    if _FONTS_REGISTERED:
        return _FONT_REGULAR, _FONT_BOLD, _FONT_ITALIC

    _FONTS_REGISTERED = True
    candidates = [
        (r"C:\Windows\Fonts\Nirmala.ttc", 0, 1, None),
        (r"C:\Windows\Fonts\arial.ttf", None, None, None),
        (
            "/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf",
            None,
            None,
            None,
        ),
        (
            "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
            None,
            None,
            "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
        ),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", None, None, None),
    ]
    for path_str, reg_idx, bold_idx, bold_path in candidates:
        if not os.path.isfile(path_str):
            continue
        try:
            reg_name = "AndaazSeUnicode"
            bold_name = "AndaazSeUnicode-Bold"
            if reg_idx is not None:
                pdfmetrics.registerFont(TTFont(reg_name, path_str, subfontIndex=reg_idx))
                pdfmetrics.registerFont(TTFont(bold_name, path_str, subfontIndex=bold_idx or reg_idx))
            else:
                pdfmetrics.registerFont(TTFont(reg_name, path_str))
                if bold_path and os.path.isfile(bold_path):
                    pdfmetrics.registerFont(TTFont(bold_name, bold_path))
                else:
                    bold_name = reg_name
            _FONT_REGULAR = reg_name
            _FONT_BOLD = bold_name
            _FONT_ITALIC = reg_name
            return _FONT_REGULAR, _FONT_BOLD, _FONT_ITALIC
        except Exception:  # noqa: BLE001
            continue

    return _FONT_REGULAR, _FONT_BOLD, _FONT_ITALIC


def build_pdf_filename(recipe_title: str, recipe_id: str | None = None) -> str:
    """Build a clean downloadable `.pdf` filename from the recipe title."""
    slug = _SAFE_PDF_SLUG_RE.sub("_", (recipe_title or "").strip().lower()).strip("_")
    if not slug:
        clean_id = _SAFE_PDF_SLUG_RE.sub("_", (recipe_id or "").strip().lower()).strip("_")
        slug = f"andaaz_se_recipe_{clean_id}" if clean_id else "andaaz_se_recipe"
    return f"{slug[:80]}.pdf"


def _normalize_image_for_pdf(raw_bytes: bytes) -> BytesIO | None:
    """Decode JPEG/PNG/WebP bytes via Pillow and re-encode cleanly as RGB PNG for ReportLab."""
    if not raw_bytes:
        return None
    try:
        with PILImage.open(BytesIO(raw_bytes)) as img:
            oriented = ImageOps.exif_transpose(img)
            if oriented.mode not in ("RGB", "L"):
                converted = oriented.convert("RGB")
            else:
                converted = oriented
            out = BytesIO()
            converted.save(out, format="PNG")
            out.seek(0)
            return out
    except Exception:  # noqa: BLE001
        return None


def fetch_private_photo_bytes(
    *,
    photo_s3_keys: tuple[str, ...] | list[str],
    s3_service: S3StorageService | None,
) -> list[bytes]:
    """Download private recipe photos from S3, skipping any missing or unreadable files."""
    return [
        raw_bytes
        for raw_bytes, _ in fetch_private_photo_items(
            photo_s3_keys=photo_s3_keys,
            s3_service=s3_service,
        )
    ]


def fetch_private_photo_items(
    *,
    photo_s3_keys: tuple[str, ...] | list[str],
    photo_categories: dict[str, str] | None = None,
    s3_service: S3StorageService | None,
) -> list[tuple[bytes, str | None]]:
    """Download private recipe photos and attach optional user categories."""
    if not photo_s3_keys or s3_service is None:
        return []

    logger = get_logger(__name__)
    category_map = photo_categories or {}
    collected: list[tuple[bytes, str | None]] = []
    for key in photo_s3_keys:
        try:
            raw_bytes = s3_service.download_photo_bytes(key)
            collected.append((raw_bytes, normalize_photo_category(category_map.get(key))))
        except (FileNotFoundError, ValueError, RuntimeError) as exc:
            logger.warning("Skipping unavailable photo '%s' during PDF export: %s", key, exc)
    return collected


def _format_ingredient_cells(
    ingredient: RecipeIngredient,
    body_style: ParagraphStyle,
    muted_style: ParagraphStyle,
) -> list[Paragraph]:
    """Format one ingredient row while preserving exact traditional wording."""
    name_html = f"<b>{escape(ingredient.name)}</b>"
    qty_parts = [part for part in (ingredient.quantity, ingredient.unit) if part]
    qty_text = " ".join(qty_parts) if qty_parts else "Not specified"
    if ingredient.quantity_kind == "approximate":
        qty_html = f"{escape(qty_text)} <font size='8' color='#6D5B54'><i>(Andaaz)</i></font>"
    else:
        qty_html = escape(qty_text)

    notes_html = escape(ingredient.notes) if ingredient.notes else "—"
    return [
        Paragraph(name_html, body_style),
        Paragraph(qty_html, body_style),
        Paragraph(notes_html, muted_style),
    ]


def _draw_footer(canvas: Any, doc: Any) -> None:
    """Draw branding footer and page number on every page of the A4 recipe card."""
    font_regular, _, font_italic = _ensure_pdf_fonts()
    canvas.saveState()
    page_width = doc.pagesize[0]
    y_pos = 12 * mm

    canvas.setStrokeColor(_COLOR_BORDER)
    canvas.setLineWidth(0.6)
    canvas.line(doc.leftMargin, y_pos + 4.5 * mm, page_width - doc.rightMargin, y_pos + 4.5 * mm)

    canvas.setFillColor(_COLOR_MUTED)
    canvas.setFont(font_italic, 8.5)
    canvas.drawString(doc.leftMargin, y_pos, PDF_FOOTER_TEXT)
    canvas.setFont(font_regular, 8.5)
    canvas.drawRightString(page_width - doc.rightMargin, y_pos, f"Andaaz Se  •  Page {doc.page}")
    canvas.restoreState()


def _build_photo_cell(
    flow_image: RLImage,
    label: str | None,
    caption_style: ParagraphStyle,
    cell_width: float,
) -> Table:
    """Pair a scaled photo with its category caption in a compact non-splitting cell."""
    category_text = f"Category: {escape(label)}" if label else "Category: Not specified"
    cell_table = Table(
        [
            [flow_image],
            [Paragraph(category_text, caption_style)],
        ],
        colWidths=[cell_width],
    )
    cell_table.setStyle(
        TableStyle(
            [
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, 0), 2),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 2),
                ("TOPPADDING", (0, 1), (-1, 1), 1),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return cell_table


def build_recipe_card_pdf(
    recipe: Recipe | dict[str, Any],
    *,
    provenance: RecipeProvenance | None = None,
    photo_bytes_list: list[bytes | tuple[bytes, str | None]] | None = None,
    photo_categories: dict[str, str] | None = None,
    s3_service: S3StorageService | None = None,
    compress: bool = True,
) -> bytes:
    """Render a polished printable A4 PDF document in memory for a saved family recipe."""
    validated = recipe if isinstance(recipe, Recipe) else Recipe.from_dict(recipe)
    if not validated.recipe_title.strip() or not validated.ingredients or not validated.preparation_steps:
        raise RecipeValidationError("Recipe is incomplete and cannot be exported to PDF.")

    font_regular, font_bold, font_italic = _ensure_pdf_fonts()
    styles = getSampleStyleSheet()

    eyebrow_style = ParagraphStyle(
        "AndaazEyebrow",
        parent=styles["Normal"],
        fontName=font_bold,
        fontSize=8.5,
        leading=11,
        textColor=_COLOR_PRIMARY,
        spaceAfter=2,
    )
    title_style = ParagraphStyle(
        "AndaazTitle",
        parent=styles["Title"],
        fontName=font_bold,
        fontSize=19,
        leading=23,
        textColor=_COLOR_TEXT,
        alignment=0,
        spaceAfter=3,
    )
    subtitle_style = ParagraphStyle(
        "AndaazSubtitle",
        parent=styles["Normal"],
        fontName=font_italic,
        fontSize=9.5,
        leading=13,
        textColor=_COLOR_MUTED,
        spaceAfter=5,
    )
    section_style = ParagraphStyle(
        "AndaazSection",
        parent=styles["Heading2"],
        fontName=font_bold,
        fontSize=12,
        leading=15,
        textColor=_COLOR_PRIMARY,
        spaceBefore=7,
        spaceAfter=4,
        keepWithNext=True,
    )
    body_style = ParagraphStyle(
        "AndaazBody",
        parent=styles["Normal"],
        fontName=font_regular,
        fontSize=9.5,
        leading=13.5,
        textColor=_COLOR_TEXT,
    )
    muted_style = ParagraphStyle(
        "AndaazMuted",
        parent=body_style,
        textColor=_COLOR_MUTED,
    )
    photo_caption_style = ParagraphStyle(
        "AndaazPhotoCaption",
        parent=muted_style,
        fontSize=8.5,
        leading=11,
        alignment=1,
    )
    meta_label_style = ParagraphStyle(
        "AndaazMetaLabel",
        parent=body_style,
        fontName=font_bold,
        fontSize=8,
        leading=10,
        textColor=_COLOR_MUTED,
    )
    meta_value_style = ParagraphStyle(
        "AndaazMetaValue",
        parent=body_style,
        fontName=font_regular,
        fontSize=9.5,
        leading=12.5,
        textColor=_COLOR_TEXT,
    )
    step_style = ParagraphStyle(
        "AndaazStep",
        parent=body_style,
        leftIndent=14,
        firstLineIndent=-14,
        spaceAfter=4.5,
    )

    buffer = BytesIO()
    margin_x = 14 * mm
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=margin_x,
        rightMargin=margin_x,
        topMargin=13 * mm,
        bottomMargin=18 * mm,
        title=f"{validated.recipe_title} — Andaaz Se",
        author=validated.contributor_name or "Andaaz Se",
        pageCompression=1 if compress else 0,
    )
    usable_width = A4[0] - (2 * margin_x)

    contributor_subtitle = (
        f"Shared by {escape(validated.contributor_name)}"
        if validated.contributor_name
        else "Contributor: Not specified"
    )
    story: list[Any] = [
        Paragraph("ANDAAZ SE  •  FAMILY RECIPE ARCHIVE", eyebrow_style),
        Paragraph(escape(validated.recipe_title), title_style),
        Paragraph(
            f"{contributor_subtitle}  •  Language: {escape(validated.language)}",
            subtitle_style,
        ),
        HRFlowable(width="100%", thickness=1.2, color=_COLOR_ACCENT, spaceBefore=1, spaceAfter=6),
    ]

    meta_rows = [
        [
            Paragraph("<b>CONTRIBUTOR</b>", meta_label_style),
            Paragraph("<b>CUISINE</b>", meta_label_style),
            Paragraph("<b>CATEGORY</b>", meta_label_style),
        ],
        [
            Paragraph(escape(validated.contributor_name or "Not specified"), meta_value_style),
            Paragraph(escape(validated.cuisine or "Not specified"), meta_value_style),
            Paragraph(escape(validated.category or "Not specified"), meta_value_style),
        ],
        [
            Paragraph("<b>PREP TIME</b>", meta_label_style),
            Paragraph("<b>COOK TIME</b>", meta_label_style),
            Paragraph("<b>SERVINGS</b>", meta_label_style),
        ],
        [
            Paragraph(escape(validated.preparation_time or "Not specified"), meta_value_style),
            Paragraph(escape(validated.cooking_time or "Not specified"), meta_value_style),
            Paragraph(escape(validated.servings or "Not specified"), meta_value_style),
        ],
    ]
    meta_table = Table(meta_rows, colWidths=[usable_width / 3.0] * 3)
    meta_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _COLOR_CREAM),
                ("BOX", (0, 0), (-1, -1), 0.75, _COLOR_BORDER),
                ("INNERGRID", (0, 0), (-1, -1), 0.4, _COLOR_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(KeepTogether([meta_table, Spacer(1, 5)]))

    if validated.description:
        story.append(Paragraph("Family Story & Notes", section_style))
        story_box = Table([[Paragraph(escape(validated.description), body_style)]], colWidths=[usable_width])
        story_box.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), _COLOR_CREAM),
                    ("LINEBEFORE", (0, 0), (0, -1), 3, _COLOR_ACCENT),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LEFTPADDING", (0, 0), (-1, -1), 9),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                ]
            )
        )
        story.append(KeepTogether([story_box, Spacer(1, 4)]))

    resolved_categories = (
        dict(provenance.photo_categories)
        if provenance and provenance.photo_categories
        else {}
    )
    if photo_categories:
        resolved_categories.update(photo_categories)

    if photo_bytes_list is not None:
        raw_photo_items: list[tuple[bytes, str | None]] = []
        for item in photo_bytes_list:
            if isinstance(item, tuple):
                raw_photo_items.append((item[0], normalize_photo_category(item[1])))
            else:
                raw_photo_items.append((item, None))
    else:
        raw_photo_items = fetch_private_photo_items(
            photo_s3_keys=(provenance.photo_s3_keys if provenance else ()),
            photo_categories=resolved_categories,
            s3_service=s3_service,
        )

    photo_cells: list[Table] = []
    cell_width = (usable_width - 10) / 2.0 if len(raw_photo_items) > 1 else min(usable_width * 0.65, 110 * mm)
    max_h = 38 * mm if len(raw_photo_items) > 1 else 46 * mm

    for raw_photo, photo_label in raw_photo_items:
        normalized_stream = _normalize_image_for_pdf(raw_photo)
        if normalized_stream is None:
            continue
        with PILImage.open(normalized_stream) as dims_img:
            img_w, img_h = dims_img.size
        normalized_stream.seek(0)
        if img_w <= 0 or img_h <= 0:
            continue
        scale = min(cell_width / img_w, max_h / img_h)
        flow_img = RLImage(normalized_stream, width=img_w * scale, height=img_h * scale)
        photo_cells.append(_build_photo_cell(flow_img, photo_label, photo_caption_style, cell_width))

    if photo_cells:
        story.append(Paragraph("Attached Photos", section_style))
        if len(photo_cells) == 1:
            single_table = Table([[photo_cells[0]]], colWidths=[usable_width])
            single_table.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER")]))
            story.append(KeepTogether([single_table, Spacer(1, 4)]))
        else:
            for idx in range(0, len(photo_cells), 2):
                pair = photo_cells[idx : idx + 2]
                row = [pair[0], pair[1] if len(pair) > 1 else ""]
                row_table = Table([row], colWidths=[usable_width / 2.0, usable_width / 2.0])
                row_table.setStyle(
                    TableStyle(
                        [
                            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("TOPPADDING", (0, 0), (-1, -1), 2),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                        ]
                    )
                )
                story.append(KeepTogether([row_table]))
            story.append(Spacer(1, 4))

    story.append(Paragraph("Ingredients", section_style))
    ing_header = [
        Paragraph("<b>Ingredient</b>", meta_label_style),
        Paragraph("<b>Quantity / Andaaz</b>", meta_label_style),
        Paragraph("<b>Notes</b>", meta_label_style),
    ]
    ing_rows: list[list[Any]] = [ing_header]
    for ingredient in validated.ingredients:
        ing_rows.append(_format_ingredient_cells(ingredient, body_style, muted_style))

    ing_table = Table(
        ing_rows,
        colWidths=[usable_width * 0.34, usable_width * 0.33, usable_width * 0.33],
        repeatRows=1,
        splitByRow=1,
    )
    ing_styles: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), _COLOR_CREAM),
        ("LINEBELOW", (0, 0), (-1, 0), 1.0, _COLOR_PRIMARY),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, _COLOR_BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]
    for row_idx in range(len(ing_rows)):
        ing_styles.append(("NOSPLIT", (0, row_idx), (-1, row_idx)))
    ing_table.setStyle(TableStyle(ing_styles))
    story.append(ing_table)
    story.append(Spacer(1, 6))

    story.append(Paragraph("Preparation Steps", section_style))
    for step_num, step_text in enumerate(validated.preparation_steps, start=1):
        step_para = Paragraph(f"<b>{step_num}.</b> {escape(step_text)}", step_style)
        story.append(KeepTogether([step_para]))

    if validated.family_secrets:
        story.append(Spacer(1, 4))
        story.append(Paragraph("Family Secrets & Special Tips", section_style))
        for tip_text in validated.family_secrets:
            tip_box = Table(
                [[Paragraph(f"•  {escape(tip_text)}", body_style)]],
                colWidths=[usable_width],
            )
            tip_box.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, -1), _COLOR_CREAM),
                        ("LINEBEFORE", (0, 0), (0, -1), 2.5, _COLOR_ACCENT),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                        ("LEFTPADDING", (0, 0), (-1, -1), 8),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ]
                )
            )
            story.append(KeepTogether([tip_box, Spacer(1, 3)]))

    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    return buffer.getvalue()


def export_recipe_card_pdf(
    *,
    entry: Any,
    s3_service: S3StorageService | None = None,
    compress: bool = True,
) -> tuple[bytes, str]:
    """Generate in-memory PDF bytes and download filename for a RecipeLibraryEntry."""
    pdf_bytes = build_recipe_card_pdf(
        entry.recipe,
        provenance=entry.provenance,
        s3_service=s3_service,
        compress=compress,
    )
    filename = build_pdf_filename(entry.recipe.recipe_title, entry.recipe.recipe_id)
    return pdf_bytes, filename
