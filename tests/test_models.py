"""Offline unit tests for structured Recipe schema and validation."""

from __future__ import annotations

import pytest

from src.models import Recipe, RecipeIngredient, RecipeValidationError


def test_recipe_from_dict_and_to_dict_preserve_all_fields_and_nulls() -> None:
    """Recipe schema validates required fields, preserves nulls, and round-trips cleanly."""
    payload = {
        "recipe_id": "rec_halwa_01",
        "recipe_title": "Dadi's Gajar ka Halwa",
        "description": "Winter family dessert cooked slowly until the carrots smell nutty.",
        "language": "hi-IN",
        "ingredients": [
            {"name": "Red carrots", "quantity": 1, "unit": "kg", "notes": "grated"},
            {"name": "Ghee", "quantity": None, "unit": None, "notes": "andaaz se"},
            {"name": "Full-cream milk", "quantity": "1", "unit": "litre", "notes": ""},
        ],
        "preparation_steps": [
            "Saute grated carrots in ghee until the raw smell disappears and the color deepens.",
            "Pour in milk and simmer until reduced.",
        ],
        "preparation_time": None,
        "cooking_time": "null",
        "servings": "N/A",
        "cuisine": "North Indian",
        "category": "Dessert",
        "source_transcript": "सर्दियों में गाजर को घी में तब तक भूनो जब तक खुशबू न आ जाए।",
        "contributor_name": "Dadi Ji",
    }

    recipe = Recipe.from_dict(payload)
    serialized = recipe.to_dict()

    assert serialized["recipe_id"] == "rec_halwa_01"
    assert serialized["recipe_title"] == "Dadi's Gajar ka Halwa"
    assert serialized["language"] == "hi-IN"
    assert serialized["preparation_time"] is None
    assert serialized["cooking_time"] is None
    assert serialized["servings"] is None
    assert serialized["contributor_name"] == "Dadi Ji"
    assert serialized["ingredients"][0] == {
        "name": "Red carrots",
        "quantity": "1",
        "unit": "kg",
        "notes": "grated",
    }
    assert serialized["ingredients"][1] == {
        "name": "Ghee",
        "quantity": None,
        "unit": None,
        "notes": "andaaz se",
    }
    assert serialized["ingredients"][2]["notes"] is None


def test_recipe_ingredient_and_recipe_validation_errors() -> None:
    """Missing required fields or bad container types raise RecipeValidationError."""
    with pytest.raises(RecipeValidationError, match="must be a JSON object"):
        RecipeIngredient.from_dict("salt")

    with pytest.raises(RecipeValidationError, match="ingredients\\[0\\]\\.name"):
        RecipeIngredient.from_dict({"name": "   "})

    base = {
        "recipe_id": "rec01",
        "recipe_title": "Masala Chai",
        "language": "en-IN",
        "ingredients": [{"name": "Tea leaves"}],
        "preparation_steps": ["Boil water and tea leaves."],
        "source_transcript": "Boil water and tea leaves.",
    }

    with pytest.raises(RecipeValidationError, match="ingredients"):
        Recipe.from_dict({**base, "ingredients": []})

    with pytest.raises(RecipeValidationError, match="preparation_steps"):
        Recipe.from_dict({**base, "preparation_steps": []})

    with pytest.raises(RecipeValidationError, match="recipe_title"):
        Recipe.from_dict({**base, "recipe_title": ""})


def test_recipe_from_dict_enforces_authoritative_caller_metadata() -> None:
    """Caller-supplied recipe_id, language, and source_transcript cannot be altered by AI output."""
    ai_payload = {
        "recipe_id": "wrong-id",
        "recipe_title": "Aloo Paratha",
        "story": "Sunday breakfast favorite.",
        "language": "en-US",
        "ingredients": [{"name": "Boiled potatoes", "quantity": "2"}],
        "preparation_steps": ["Mash potatoes with spices."],
        "source_transcript": "AI tried to rewrite transcript",
    }

    recipe = Recipe.from_dict(
        ai_payload,
        recipe_id="real_id_99",
        language="hi-IN",
        source_transcript="दो उबले हुए आलू लीजिए।",
        contributor_name="Nani",
    )

    assert recipe.recipe_id == "real_id_99"
    assert recipe.language == "hi-IN"
    assert recipe.description == "Sunday breakfast favorite."
    assert recipe.source_transcript == "दो उबले हुए आलू लीजिए।"
    assert recipe.contributor_name == "Nani"
