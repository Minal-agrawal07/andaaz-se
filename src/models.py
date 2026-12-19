"""Structured recipe data models and schema validation for Andaaz Se."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

_NULL_LIKE_STRINGS = frozenset({"", "null", "none", "n/a"})
QuantityKind = Literal["exact", "approximate", "unspecified"]
VALID_MEASUREMENT_TYPES = frozenset({"exact", "approximate", "unspecified"})
PHOTO_CATEGORIES: tuple[str, ...] = ("Final Dish", "Ingredients", "Spices", "Other")
_PHOTO_CATEGORY_MAP: dict[str, str] = {cat.lower(): cat for cat in PHOTO_CATEGORIES}


def normalize_photo_category(value: Any, *, strict: bool = False) -> str | None:
    """Normalize an optional user-selected photo category without assuming food content."""
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned or cleaned.lower() in {"none", "null", "unlabeled", "not specified"}:
        return None
    matched = _PHOTO_CATEGORY_MAP.get(cleaned.lower())
    if matched is not None:
        return matched
    if strict:
        allowed = ", ".join(PHOTO_CATEGORIES)
        raise ValueError(f"Unsupported photo category '{cleaned}'. Allowed: {allowed}.")
    return None

TRADITIONAL_APPROXIMATE_EXPRESSIONS: tuple[str, ...] = (
    "thoda sa",
    "thoda",
    "thodi si",
    "thodi",
    "ek mutthi",
    "mutthi bhar",
    "mutthi",
    "swaad anusaar",
    "swaad anusar",
    "swad anusaar",
    "swad anusar",
    "स्वादानुसार",
    "zaroorat ke hisaab se",
    "zarurat ke hisab se",
    "zaroorat ke hisab se",
    "andaaz se",
    "andaz se",
    "अंदाज़ से",
    "अंदाज से",
    "as required",
    "as needed",
    "a little",
    "to taste",
    "by taste",
    "by intuition",
    "chutki bhar",
    "ek chutki",
    "halka sa",
    "halka",
    "pinch",
    "handful",
    "approx",
    "approximately",
    "roughly",
    "थोड़ा",
    "थोड़ा सा",
    "एक मुट्ठी",
    "ज़रूरत के हिसाब से",
)

_APPROX_RE = re.compile(
    "|".join(re.escape(expr) for expr in sorted(TRADITIONAL_APPROXIMATE_EXPRESSIONS, key=len, reverse=True)),
    re.IGNORECASE,
)
_NUMERIC_RE = re.compile(r"\d")
_WORD_NUMBER_RE = re.compile(
    r"\b(?:ek|do|teen|chaar|char|paanch|panch|aadha|adha|pauna|sawa|dedh|dhai|"
    r"one|two|three|four|five|six|seven|eight|nine|ten|half|quarter)\b",
    re.IGNORECASE,
)


def classify_quantity_kind(
    quantity: str | None,
    unit: str | None = None,
    notes: str | None = None,
) -> QuantityKind:
    """Distinguish exact numeric measurements from traditional approximate/andaaz expressions."""
    q = (quantity or "").strip()
    u = (unit or "").strip()
    n = (notes or "").strip()

    if not q and not n:
        return "unspecified"

    combined = " ".join(part for part in (q, u, n) if part)
    if _APPROX_RE.search(combined):
        return "approximate"

    if q and (_NUMERIC_RE.search(q) or _WORD_NUMBER_RE.search(q)):
        return "exact"

    return "approximate"


class RecipeValidationError(ValueError):
    """Raised when recipe input or AI-generated recipe JSON fails schema validation."""


def _clean_required_text(value: Any, field_name: str) -> str:
    """Validate and trim a required string field."""
    if not isinstance(value, str):
        raise RecipeValidationError(f"Field '{field_name}' must be a non-empty string.")
    cleaned = value.strip()
    if not cleaned:
        raise RecipeValidationError(f"Field '{field_name}' cannot be empty.")
    return cleaned


def _clean_optional_text(value: Any, field_name: str) -> str | None:
    """Normalize an optional text field, turning empty or null-like strings into None."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if not isinstance(value, str):
        raise RecipeValidationError(f"Field '{field_name}' must be a string or null.")
    cleaned = value.strip()
    if cleaned.lower() in _NULL_LIKE_STRINGS:
        return None
    return cleaned


def _clean_optional_string_list(value: Any, field_name: str) -> list[str]:
    """Normalize an optional list of strings while preserving original phrasing."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise RecipeValidationError(f"Field '{field_name}' must be a list of strings or null.")
    cleaned_items: list[str] = []
    for idx, item in enumerate(value):
        if item is None:
            continue
        if not isinstance(item, str):
            raise RecipeValidationError(f"Field '{field_name}[{idx}]' must be a string.")
        text = item.strip()
        if text.lower() in _NULL_LIKE_STRINGS:
            continue
        cleaned_items.append(text)
    return cleaned_items


@dataclass(frozen=True)
class RecipeIngredient:
    """Single ingredient entry preserving family-style quantities and cooking notes."""

    name: str
    quantity: str | None = None
    unit: str | None = None
    notes: str | None = None
    measurement_type: str | None = None

    @property
    def quantity_kind(self) -> QuantityKind:
        """Return 'exact', 'approximate', or 'unspecified' for this ingredient."""
        if self.measurement_type in VALID_MEASUREMENT_TYPES:
            return self.measurement_type  # type: ignore[return-value]
        return classify_quantity_kind(self.quantity, self.unit, self.notes)

    @classmethod
    def from_dict(cls, data: Any, *, index: int = 0) -> RecipeIngredient:
        """Validate and build a RecipeIngredient from a dictionary."""
        if not isinstance(data, dict):
            raise RecipeValidationError(f"Ingredient at index {index} must be a JSON object.")

        name = _clean_required_text(data.get("name"), f"ingredients[{index}].name")
        quantity = _clean_optional_text(data.get("quantity"), f"ingredients[{index}].quantity")
        unit = _clean_optional_text(data.get("unit"), f"ingredients[{index}].unit")
        notes = _clean_optional_text(data.get("notes"), f"ingredients[{index}].notes")
        raw_mtype = _clean_optional_text(
            data.get("measurement_type"),
            f"ingredients[{index}].measurement_type",
        )
        measurement_type: str | None = None
        if raw_mtype is not None:
            lowered = raw_mtype.lower()
            if lowered in VALID_MEASUREMENT_TYPES:
                measurement_type = lowered
        return cls(
            name=name,
            quantity=quantity,
            unit=unit,
            notes=notes,
            measurement_type=measurement_type,
        )

    def to_dict(self, *, include_measurement_type: bool = False) -> dict[str, Any]:
        """Serialize ingredient into a JSON-friendly dictionary."""
        payload: dict[str, Any] = {
            "name": self.name,
            "quantity": self.quantity,
            "unit": self.unit,
            "notes": self.notes,
        }
        if include_measurement_type or self.measurement_type is not None:
            payload["measurement_type"] = self.quantity_kind
        return payload


@dataclass(frozen=True)
class Recipe:
    """Structured digital family recipe extracted from a spoken transcript."""

    recipe_id: str
    recipe_title: str
    description: str | None
    language: str
    ingredients: list[RecipeIngredient]
    preparation_steps: list[str]
    preparation_time: str | None
    cooking_time: str | None
    servings: str | None
    cuisine: str | None
    category: str | None
    source_transcript: str
    contributor_name: str | None = None
    family_secrets: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(
        cls,
        data: Any,
        *,
        recipe_id: str | None = None,
        language: str | None = None,
        source_transcript: str | None = None,
        contributor_name: str | None = None,
    ) -> Recipe:
        """Validate raw recipe JSON and build a Recipe object.

        Authoritative caller values (`recipe_id`, `language`, `source_transcript`,
        and explicit `contributor_name`) take precedence so an AI provider cannot
        alter tracking IDs or overwrite the original transcript.
        """
        if not isinstance(data, dict):
            raise RecipeValidationError("Recipe payload must be a JSON object.")

        resolved_id = _clean_required_text(
            recipe_id if recipe_id is not None else data.get("recipe_id"),
            "recipe_id",
        )
        recipe_title = _clean_required_text(data.get("recipe_title"), "recipe_title")

        raw_description = data.get("description")
        if raw_description is None:
            raw_description = data.get("story")
        description = _clean_optional_text(raw_description, "description")

        resolved_language = _clean_required_text(
            language if language is not None else data.get("language"),
            "language",
        )

        raw_ingredients = data.get("ingredients")
        if not isinstance(raw_ingredients, list) or not raw_ingredients:
            raise RecipeValidationError("Field 'ingredients' must be a non-empty list.")
        ingredients = [
            RecipeIngredient.from_dict(item, index=idx)
            for idx, item in enumerate(raw_ingredients)
        ]

        raw_steps = data.get("preparation_steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            raise RecipeValidationError("Field 'preparation_steps' must be a non-empty list.")
        preparation_steps: list[str] = []
        for idx, step in enumerate(raw_steps):
            preparation_steps.append(_clean_required_text(step, f"preparation_steps[{idx}]"))

        preparation_time = _clean_optional_text(data.get("preparation_time"), "preparation_time")
        cooking_time = _clean_optional_text(data.get("cooking_time"), "cooking_time")
        servings = _clean_optional_text(data.get("servings"), "servings")
        cuisine = _clean_optional_text(data.get("cuisine"), "cuisine")
        category = _clean_optional_text(data.get("category"), "category")

        resolved_transcript = _clean_required_text(
            source_transcript if source_transcript is not None else data.get("source_transcript"),
            "source_transcript",
        )

        raw_contributor = (
            contributor_name if contributor_name is not None else data.get("contributor_name")
        )
        resolved_contributor = _clean_optional_text(raw_contributor, "contributor_name")
        family_secrets = _clean_optional_string_list(data.get("family_secrets"), "family_secrets")

        return cls(
            recipe_id=resolved_id,
            recipe_title=recipe_title,
            description=description,
            language=resolved_language,
            ingredients=ingredients,
            preparation_steps=preparation_steps,
            preparation_time=preparation_time,
            cooking_time=cooking_time,
            servings=servings,
            cuisine=cuisine,
            category=category,
            source_transcript=resolved_transcript,
            contributor_name=resolved_contributor,
            family_secrets=family_secrets,
        )

    def to_dict(self, *, include_measurement_types: bool = False) -> dict[str, Any]:
        """Serialize the full recipe into a JSON-friendly dictionary."""
        return {
            "recipe_id": self.recipe_id,
            "recipe_title": self.recipe_title,
            "description": self.description,
            "language": self.language,
            "ingredients": [
                item.to_dict(include_measurement_type=include_measurement_types)
                for item in self.ingredients
            ],
            "preparation_steps": list(self.preparation_steps),
            "preparation_time": self.preparation_time,
            "cooking_time": self.cooking_time,
            "servings": self.servings,
            "cuisine": self.cuisine,
            "category": self.category,
            "source_transcript": self.source_transcript,
            "contributor_name": self.contributor_name,
            "family_secrets": list(self.family_secrets),
        }
