"""Provider-independent AI recipe-generation service with safe fallback handling."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Protocol

from src.core.prompts import build_recipe_extraction_prompts, extract_json_object
from src.logger import get_logger
from src.models import Recipe, RecipeValidationError, normalize_photo_category
from src.services.ai_errors import (
    AuthenticationError,
    FallbackExhaustedError,
    MissingAPIKeyError,
    QuotaExhaustedError,
    RateLimitError,
    TemporaryServiceError,
)


class RecipeLLMProvider(Protocol):
    """Protocol that any future AI model provider (Gemini, Bedrock, etc.) implements."""

    def generate_recipe_json(self, *, system_prompt: str, user_prompt: str) -> str:
        """Generate a raw JSON string representing a structured Recipe."""


class RecipeGenerationService:
    """Orchestrates prompt construction, provider invocation, fallback, and schema validation."""

    def __init__(
        self,
        provider: RecipeLLMProvider | None = None,
        *,
        fallback_provider: RecipeLLMProvider | None = None,
    ) -> None:
        self._provider = provider
        self._fallback_provider = fallback_provider
        self._logger = get_logger(__name__)

    def parse_recipe_response(
        self,
        raw_response: str,
        *,
        recipe_id: str,
        language: str,
        source_transcript: str,
        contributor_name: str | None = None,
    ) -> Recipe:
        """Parse and validate raw JSON output from any provider into a Recipe."""
        payload = extract_json_object(raw_response)
        return Recipe.from_dict(
            payload,
            recipe_id=recipe_id,
            language=language,
            source_transcript=source_transcript,
            contributor_name=contributor_name,
        )

    def _invoke_single_provider(
        self,
        provider: RecipeLLMProvider,
        *,
        system_prompt: str,
        user_prompt: str,
        recipe_id: str,
    ) -> str:
        """Invoke one provider and map unexpected failures cleanly."""
        try:
            return provider.generate_recipe_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            )
        except (
            RecipeValidationError,
            MissingAPIKeyError,
            AuthenticationError,
            QuotaExhaustedError,
            RateLimitError,
            TemporaryServiceError,
        ):
            raise
        except Exception as exc:  # noqa: BLE001
            self._logger.exception("AI provider failed during recipe extraction for recipe_id=%s", recipe_id)
            raise RuntimeError(
                f"Recipe generation provider failed ({type(exc).__name__}): {exc}"
            ) from exc

    def extract_recipe(
        self,
        *,
        recipe_id: str,
        transcript_text: str,
        language: str,
        contributor_name: str | None = None,
    ) -> Recipe:
        """Generate and validate a structured Recipe, preserving transcript if fallback is unavailable."""
        system_prompt, user_prompt = build_recipe_extraction_prompts(
            recipe_id=recipe_id,
            transcript_text=transcript_text,
            language=language,
            contributor_name=contributor_name,
        )

        if self._provider is None:
            raise RuntimeError(
                "No AI recipe provider is configured yet. "
                "Connect a RecipeLLMProvider implementation before calling extract_recipe()."
            )

        self._logger.info(
            "Extracting structured recipe for recipe_id=%s language=%s (chars=%d)",
            recipe_id.strip(),
            language.strip(),
            len(transcript_text.strip()),
        )

        try:
            raw_response = self._invoke_single_provider(
                self._provider,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                recipe_id=recipe_id,
            )
        except (QuotaExhaustedError, RateLimitError, TemporaryServiceError) as primary_exc:
            if self._fallback_provider is None:
                self._logger.warning(
                    "Primary recipe provider unavailable (%s) and no fallback configured; transcript preserved.",
                    type(primary_exc).__name__,
                )
                raise FallbackExhaustedError(
                    f"{primary_exc} No fallback recipe provider is configured, so your transcript has been preserved safely.",
                    status_code=primary_exc.status_code,
                ) from primary_exc

            self._logger.warning(
                "Primary recipe provider failed (%s); switching to explicitly configured fallback provider.",
                type(primary_exc).__name__,
            )
            raw_response = self._invoke_single_provider(
                self._fallback_provider,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                recipe_id=recipe_id,
            )

        recipe = self.parse_recipe_response(
            raw_response,
            recipe_id=recipe_id,
            language=language,
            source_transcript=transcript_text,
            contributor_name=contributor_name,
        )
        self._logger.info(
            "Structured recipe '%s' validated (%d ingredients, %d steps).",
            recipe.recipe_title,
            len(recipe.ingredients),
            len(recipe.preparation_steps),
        )
        return recipe


def build_recipe_s3_payload(
    recipe: Recipe,
    *,
    provider: str,
    model: str,
    created_at_utc: str | None = None,
    audio_s3_key: str | None = None,
    raw_transcript_s3_key: str | None = None,
    corrected_transcript_s3_key: str | None = None,
    photo_s3_keys: list[str] | tuple[str, ...] | None = None,
    photo_categories: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Build the finalized S3 recipe JSON payload with provenance metadata."""
    clean_provider = str(provider).strip()
    clean_model = str(model).strip()
    if not clean_provider or not clean_model:
        raise ValueError("provider and model metadata are required.")

    timestamp = (
        created_at_utc.strip()
        if created_at_utc and created_at_utc.strip()
        else datetime.now(timezone.utc).isoformat()
    )
    clean_photo_keys = list(
        dict.fromkeys(str(key).strip() for key in (photo_s3_keys or []) if str(key).strip())
    )
    clean_key_set = set(clean_photo_keys)
    clean_photo_categories: dict[str, str] = {}
    if isinstance(photo_categories, dict):
        for raw_key, raw_category in photo_categories.items():
            key_str = str(raw_key).strip()
            normalized = normalize_photo_category(raw_category)
            if key_str in clean_key_set and normalized is not None:
                clean_photo_categories[key_str] = normalized

    payload = recipe.to_dict(include_measurement_types=True)
    metadata: dict[str, Any] = {
        "provider": clean_provider,
        "model": clean_model,
        "created_at_utc": timestamp,
        "audio_s3_key": audio_s3_key,
        "raw_transcript_s3_key": raw_transcript_s3_key,
        "corrected_transcript_s3_key": corrected_transcript_s3_key,
        "photo_s3_keys": clean_photo_keys,
    }
    if clean_photo_categories:
        metadata["photo_categories"] = clean_photo_categories
    payload["metadata"] = metadata
    return payload
