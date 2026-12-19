"""Google AI Studio (Gemini) provider adapter for structured recipe generation."""

from __future__ import annotations

import time
from typing import Any, Callable

import requests

from src.config import AppConfig
from src.logger import get_logger
from src.models import RecipeValidationError
from src.providers._gemini_http import post_with_retry
from src.services.ai_errors import MissingAPIKeyError

DEFAULT_GEMINI_RECIPE_MODEL = "gemini-3.5-flash-lite"
_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

# Enforces structured JSON matching src.models.Recipe without inventing missing values.
RECIPE_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "recipe_id": {"type": "STRING"},
        "recipe_title": {"type": "STRING"},
        "description": {"type": "STRING", "nullable": True},
        "language": {"type": "STRING"},
        "ingredients": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {"type": "STRING"},
                    "quantity": {"type": "STRING", "nullable": True},
                    "unit": {"type": "STRING", "nullable": True},
                    "notes": {"type": "STRING", "nullable": True},
                    "measurement_type": {"type": "STRING", "nullable": True},
                },
                "required": ["name"],
            },
        },
        "preparation_steps": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
        },
        "preparation_time": {"type": "STRING", "nullable": True},
        "cooking_time": {"type": "STRING", "nullable": True},
        "servings": {"type": "STRING", "nullable": True},
        "cuisine": {"type": "STRING", "nullable": True},
        "category": {"type": "STRING", "nullable": True},
        "source_transcript": {"type": "STRING"},
        "contributor_name": {"type": "STRING", "nullable": True},
        "family_secrets": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "nullable": True,
        },
    },
    "required": [
        "recipe_id",
        "recipe_title",
        "language",
        "ingredients",
        "preparation_steps",
        "source_transcript",
    ],
}

INTENT_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "intent": {"type": "STRING", "enum": ["RECIPE", "NOT_RECIPE", "UNCERTAIN"]},
        "confidence": {"type": "NUMBER"},
        "explanation": {"type": "STRING"},
    },
    "required": ["intent", "confidence", "explanation"],
}


def _extract_candidate_text(response_json: Any) -> str:
    """Extract the generated text string from a Gemini generateContent JSON payload."""
    if not isinstance(response_json, dict):
        raise RecipeValidationError("Gemini API returned a non-object JSON payload.")

    candidates = response_json.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        prompt_feedback = response_json.get("promptFeedback")
        raise RecipeValidationError(
            f"Gemini API returned no recipe candidates (promptFeedback={prompt_feedback})."
        )

    first = candidates[0]
    if not isinstance(first, dict):
        raise RecipeValidationError("Gemini API candidate entry was malformed.")

    content = first.get("content")
    if not isinstance(content, dict):
        finish_reason = first.get("finishReason")
        raise RecipeValidationError(
            f"Gemini API candidate contained no content (finishReason={finish_reason})."
        )

    parts = content.get("parts")
    if not isinstance(parts, list) or not parts:
        raise RecipeValidationError("Gemini API candidate content contained no text parts.")

    text_chunks = [
        str(part["text"])
        for part in parts
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    ]
    combined = "".join(text_chunks).strip()
    if not combined:
        raise RecipeValidationError("Gemini API returned empty text in candidate parts.")
    return combined


class GeminiRecipeProvider:
    """Calls Google AI Studio (`gemini-3.5-flash-lite`) via REST without logging secrets."""

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str = DEFAULT_GEMINI_RECIPE_MODEL,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        initial_backoff_seconds: float = 1.0,
        http_post: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        clean_key = api_key.strip()
        if not clean_key:
            raise MissingAPIKeyError(
                "GEMINI_API_KEY is missing. Set it in your local .env file or host Secrets manager."
            )
        clean_model = model_name.strip()
        if not clean_model:
            raise ValueError("Gemini recipe model name cannot be empty.")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than 0.")
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative.")

        self._api_key = clean_key
        self.model_name = clean_model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.initial_backoff_seconds = initial_backoff_seconds
        self._http_post = http_post or requests.post
        self._sleep = sleep_fn or time.sleep
        self._logger = get_logger(__name__)

    @classmethod
    def from_config(cls, config: AppConfig) -> GeminiRecipeProvider:
        """Build a GeminiRecipeProvider using AppConfig (never hardcoding keys)."""
        return cls(
            api_key=config.gemini_api_key,
            model_name=config.gemini_recipe_model,
        )

    def _endpoint_url(self) -> str:
        return f"{_GEMINI_API_BASE}/{self.model_name}:generateContent"

    def _call_generate_content(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_schema: dict[str, Any],
    ) -> str:
        """Shared REST caller for structured JSON responses from Gemini generateContent."""
        response = post_with_retry(
            http_post=self._http_post,
            url=self._endpoint_url(),
            headers={
                "x-goog-api-key": self._api_key,
                "Content-Type": "application/json",
            },
            json_payload={
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "responseSchema": response_schema,
                },
            },
            timeout_seconds=self.timeout_seconds,
            max_retries=self.max_retries,
            initial_backoff_seconds=self.initial_backoff_seconds,
            sleep_fn=self._sleep,
            logger=self._logger,
            model_name=self.model_name,
        )
        try:
            data = response.json()
        except ValueError as exc:
            raise RecipeValidationError("Gemini API returned invalid JSON body.") from exc
        return _extract_candidate_text(data)

    def generate_recipe_json(self, *, system_prompt: str, user_prompt: str) -> str:
        """Send prompts to Gemini `generateContent` and return the raw structured JSON string."""
        return self._call_generate_content(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_schema=RECIPE_RESPONSE_SCHEMA,
        )

    def classify_intent_json(self, *, system_prompt: str, user_prompt: str) -> str:
        """Send intent classification prompts to Gemini `generateContent` without paid fallback."""
        return self._call_generate_content(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_schema=INTENT_RESPONSE_SCHEMA,
        )
