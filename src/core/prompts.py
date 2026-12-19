"""Provider-independent prompt templates and JSON extraction helpers for recipe structuring."""

from __future__ import annotations

import json
import re
from typing import Any

from src.models import RecipeValidationError

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)

RECIPE_SYSTEM_PROMPT = """You are Andaaz Se, a careful culinary archivist helping preserve spoken family recipes from grandparents and elders.

Your task is to convert a spoken Hindi, English, or Hinglish (mixed Hindi + English) recipe transcript into a single valid JSON object.

STRICT RULES:
1. Preserve the speaker's original cooking style, traditional Indian culinary terms, and traditional approximate measurement expressions verbatim in `quantity` or `notes` (for example: "thoda sa", "ek mutthi", "swaad anusaar", "zaroorat ke hisaab se", "andaaz se", "as required", "a little", "to taste").
2. Understand Hinglish naturally (speakers switching between Hindi and English in the same sentence, such as "Pehle potatoes boil kar lena, phir unko mash karna. Uske baad thoda sa namak aur mirchi daal dena"). Do NOT translate everything into English unless explicitly requested; preserve mixed-language ingredient names and authentic family wording cleanly.
3. Distinguish approximate traditional quantities from exact numerical quantities using `measurement_type`:
   - Set `"measurement_type": "exact"` for explicit numeric amounts (for example `2`, `1/2`, `500`, `1.5` with a unit like `cup`, `g`, `kg`, `tsp`).
   - Set `"measurement_type": "approximate"` for traditional/qualitative amounts (for example `thoda sa`, `ek mutthi`, `swaad anusaar`, `zaroorat ke hisaab se`, `andaaz se`, `as required`, `a little`, `to taste`). Do NOT convert them into guessed numbers or units.
   - Set `"measurement_type": "unspecified"` when no quantity or measurement expression is stated (`quantity: null`, `unit: null`).
4. NEVER invent, guess, or estimate missing ingredient quantities, units, preparation times, cooking times, or servings.
5. If an ingredient quantity, unit, preparation_time, cooking_time, servings, cuisine, category, description, or contributor_name is not stated in the transcript, set that field to JSON null.
6. Preserve the original `source_transcript` verbatim without paraphrasing or shortening it.
7. Support transcripts in Hindi (Devanagari, Urdu script, or Roman Hinglish), English (`en-IN`), and Hinglish (`hinglish`).
8. Return ONLY valid JSON matching the exact schema requested. Do not wrap the response in markdown explanations or extra prose."""

_SCHEMA_TEMPLATE = """{
  "recipe_id": "<exact recipe_id provided>",
  "recipe_title": "<concise dish name>",
  "description": "<short story, family context, or overview from the transcript, or null>",
  "language": "<exact language code provided, e.g. hi-IN, en-IN, or hinglish>",
  "ingredients": [
    {
      "name": "<ingredient name preserving Hindi/English/Hinglish wording cleanly>",
      "quantity": "<exact spoken numeric amount OR approximate phrase like 'thoda sa'/'ek mutthi', or null if unstated>",
      "unit": "<spoken unit or null if not stated>",
      "notes": "<prep notes or traditional expression like 'swaad anusaar'/'andaaz se', or null>",
      "measurement_type": "<'exact', 'approximate', or 'unspecified'>"
    }
  ],
  "preparation_steps": [
    "<ordered step 1 preserving family cues and technique>",
    "<ordered step 2>"
  ],
  "preparation_time": "<exact prep time mentioned or null>",
  "cooking_time": "<exact cook time mentioned or null>",
  "servings": "<exact servings mentioned or null>",
  "cuisine": "<cuisine if clearly stated or inferable, else null>",
  "category": "<category such as Breakfast, Dessert, Main Course, Snack, or null>",
  "source_transcript": "<exact verbatim transcript provided>",
  "contributor_name": "<contributor name if provided, else null>",
  "family_secrets": [
    "<optional special kitchen tip, cue, or family secret spoken in the transcript, preserving exact wording; empty list [] if none>"
  ]
}"""


def build_recipe_extraction_prompts(
    *,
    recipe_id: str,
    transcript_text: str,
    language: str,
    contributor_name: str | None = None,
) -> tuple[str, str]:
    """Build `(system_prompt, user_prompt)` for any AI recipe-structuring provider."""
    clean_id = recipe_id.strip()
    if not clean_id:
        raise RecipeValidationError("recipe_id cannot be empty.")

    clean_transcript = transcript_text.strip()
    if not clean_transcript:
        raise RecipeValidationError("source_transcript cannot be empty.")

    clean_language = language.strip()
    if not clean_language:
        raise RecipeValidationError("language cannot be empty.")

    clean_contributor = contributor_name.strip() if contributor_name and contributor_name.strip() else None
    contributor_line = clean_contributor if clean_contributor is not None else "null"

    user_prompt = (
        "Extract a structured recipe JSON object from the spoken transcript below.\n\n"
        f"Metadata:\n"
        f"- recipe_id: {clean_id}\n"
        f"- language: {clean_language}\n"
        f"- contributor_name: {contributor_line}\n\n"
        f"Required JSON schema:\n{_SCHEMA_TEMPLATE}\n\n"
        f"Verbatim source_transcript:\n\"\"\"\n{clean_transcript}\n\"\"\"\n\n"
        "Return valid JSON only."
    )
    return RECIPE_SYSTEM_PROMPT, user_prompt


def extract_json_object(raw_response: str) -> dict[str, Any]:
    """Parse a JSON object from raw AI provider text, stripping accidental code fences."""
    if not isinstance(raw_response, str) or not raw_response.strip():
        raise RecipeValidationError("AI provider returned an empty response instead of JSON.")

    candidate = raw_response.strip()
    fence_match = _CODE_FENCE_RE.match(candidate)
    if fence_match:
        candidate = fence_match.group(1).strip()

    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise RecipeValidationError("AI provider response did not contain a valid JSON object.")
        try:
            parsed = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError as exc:
            raise RecipeValidationError(f"Could not parse AI provider response as JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise RecipeValidationError("AI provider JSON response must be a JSON object at the top level.")

    return parsed


INTENT_SYSTEM_PROMPT = """You are Andaaz Se, a thoughtful culinary archivist checking whether a spoken transcript contains a family recipe before structured recipe extraction.

Classify the transcript into exactly ONE of these labels:
- "RECIPE": Contains a recipe, ingredients, cooking instructions, preparation steps, or meaningful recipe-related culinary narration.
- "NOT_RECIPE": Unrelated conversation, song lyrics, jokes, greetings only, news, or general speech with no cooking/recipe content.
- "UNCERTAIN": Very short, incomplete, noisy, or ambiguous transcript where there is not enough information to confirm whether it is a recipe.

CRITICAL RULES:
1. NEVER classify natural family storytelling or cooking narration as NOT_RECIPE just because it uses Hinglish, Hindi, English, informal phrasing, spoken pauses, or traditional Indian expressions such as "thoda sa", "ek mutthi", "swaad anusaar", "zaroorat ke hisaab se", or "andaaz se".
2. Return ONLY a valid JSON object matching:
{
  "intent": "RECIPE" | "NOT_RECIPE" | "UNCERTAIN",
  "confidence": <number between 0.0 and 1.0>,
  "explanation": "<short, friendly 1-sentence reason>"
}"""


def build_intent_validation_prompts(
    *,
    transcript_text: str,
    language: str,
) -> tuple[str, str]:
    """Build `(system_prompt, user_prompt)` for provider-independent recipe intent classification."""
    clean_transcript = transcript_text.strip()
    if not clean_transcript:
        raise RecipeValidationError("source_transcript cannot be empty.")

    clean_language = (language or "").strip() or "auto"
    user_prompt = (
        "Classify whether the following spoken transcript is a recipe.\n\n"
        f"- detected_or_selected_language: {clean_language}\n\n"
        f"Transcript:\n\"\"\"\n{clean_transcript}\n\"\"\"\n\n"
        "Return valid JSON only."
    )
    return INTENT_SYSTEM_PROMPT, user_prompt
