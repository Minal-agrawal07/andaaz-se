"""Mocked offline unit tests for GeminiRecipeProvider (no live API calls)."""

from __future__ import annotations

import json
from typing import Any

import pytest
import requests

from src.models import RecipeValidationError
from src.providers.gemini_recipe_provider import GeminiRecipeProvider
from src.services.ai_errors import (
    AuthenticationError,
    MissingAPIKeyError,
    QuotaExhaustedError,
    RateLimitError,
    TemporaryServiceError,
)
from src.services.recipe_service import RecipeGenerationService


class _FakeResponse:
    """Minimal mock HTTP response object matching requests.Response interface."""

    def __init__(self, status_code: int, body: Any = None, text: str = "") -> None:
        self.status_code = status_code
        self._body = body
        self.text = text

    def json(self) -> Any:
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def test_gemini_recipe_provider_generates_validated_recipe_without_leaking_key() -> None:
    """Successful mocked Gemini call validates into Recipe and passes key in header only."""
    recipe_payload = {
        "recipe_id": "rec_gemini_01",
        "recipe_title": "Dadi's Masala Chai",
        "description": "Morning spiced tea boiled until fragrant.",
        "language": "hi-IN",
        "ingredients": [
            {"name": "Water", "quantity": "1", "unit": "cup", "notes": None},
            {"name": "Ginger", "quantity": "thoda", "unit": None, "notes": "crushed"},
        ],
        "preparation_steps": [
            "Boil water with crushed ginger until aromatic.",
            "Add tea leaves and milk, then simmer.",
        ],
        "preparation_time": None,
        "cooking_time": None,
        "servings": None,
        "cuisine": "Indian",
        "category": "Beverage",
        "source_transcript": "Ek cup paani mein thoda adrak daal kar ubaalo.",
        "contributor_name": "Dadi",
    }

    captured_calls: list[dict[str, Any]] = []

    def fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float):
        captured_calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return _FakeResponse(
            200,
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": __import__("json").dumps(recipe_payload)}]
                        }
                    }
                ]
            },
        )

    provider = GeminiRecipeProvider(
        api_key="fake-gemini-key-for-unit-test",
        http_post=fake_post,
        sleep_fn=lambda _: None,
    )
    service = RecipeGenerationService(provider=provider)

    recipe = service.extract_recipe(
        recipe_id="rec_gemini_01",
        transcript_text="Ek cup paani mein thoda adrak daal kar ubaalo.",
        language="hi-IN",
        contributor_name="Dadi",
    )

    assert len(captured_calls) == 1
    call = captured_calls[0]
    assert call["url"].endswith("/gemini-3.5-flash-lite:generateContent")
    assert "fake-gemini-key-for-unit-test" not in call["url"]
    assert call["headers"]["x-goog-api-key"] == "fake-gemini-key-for-unit-test"
    assert call["json"]["generationConfig"]["responseMimeType"] == "application/json"
    assert recipe.recipe_title == "Dadi's Masala Chai"
    assert recipe.preparation_time is None
    assert recipe.cooking_time is None
    assert recipe.servings is None


def test_gemini_recipe_provider_rejects_missing_api_key() -> None:
    """Missing or whitespace-only GEMINI_API_KEY fails before making any HTTP call."""
    with pytest.raises(MissingAPIKeyError, match="GEMINI_API_KEY is missing"):
        GeminiRecipeProvider(api_key="   ")


@pytest.mark.parametrize(
    ("status_code", "error_body"),
    [
        (401, {"error": {"status": "UNAUTHENTICATED", "message": "Invalid credentials"}}),
        (403, {"error": {"status": "PERMISSION_DENIED", "message": "Permission denied"}}),
        (
            400,
            {
                "error": {
                    "code": 400,
                    "status": "INVALID_ARGUMENT",
                    "message": "API key not valid. Please pass a valid API key.",
                    "details": [{"reason": "API_KEY_INVALID"}],
                }
            },
        ),
    ],
)
def test_gemini_recipe_provider_does_not_retry_invalid_api_key(
    status_code: int,
    error_body: dict[str, Any],
) -> None:
    """Invalid API key or permission errors fail on first attempt with zero retries."""
    attempts = 0
    sleeps: list[float] = []

    def fake_post(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        return _FakeResponse(status_code, error_body)

    provider = GeminiRecipeProvider(
        api_key="bad-key",
        max_retries=2,
        http_post=fake_post,
        sleep_fn=sleeps.append,
    )

    with pytest.raises(AuthenticationError, match="authentication failed"):
        provider.generate_recipe_json(system_prompt="sys", user_prompt="usr")

    assert attempts == 1
    assert sleeps == []


def test_gemini_recipe_provider_distinguishes_rate_limit_from_daily_quota() -> None:
    """HTTP 429 RPM rate limits and daily RPD quota exhaustion raise distinct exceptions."""
    rpm_attempts = 0

    def rpm_post(*args, **kwargs):
        nonlocal rpm_attempts
        rpm_attempts += 1
        return _FakeResponse(
            429,
            {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Rate limit: too many requests per minute."}},
        )

    rpm_provider = GeminiRecipeProvider(api_key="test-key", http_post=rpm_post, sleep_fn=lambda _: None)
    with pytest.raises(RateLimitError, match="rate limit reached"):
        rpm_provider.generate_recipe_json(system_prompt="sys", user_prompt="usr")
    assert rpm_attempts == 1

    rpd_attempts = 0

    def rpd_post(*args, **kwargs):
        nonlocal rpd_attempts
        rpd_attempts += 1
        return _FakeResponse(
            429,
            {
                "error": {
                    "status": "RESOURCE_EXHAUSTED",
                    "message": "You exceeded your current quota, GenerateRequestsPerDayPerProjectPerModel limit reached.",
                }
            },
        )

    rpd_provider = GeminiRecipeProvider(api_key="test-key", http_post=rpd_post, sleep_fn=lambda _: None)
    with pytest.raises(QuotaExhaustedError, match="quota is exhausted"):
        rpd_provider.generate_recipe_json(system_prompt="sys", user_prompt="usr")
    assert rpd_attempts == 1


def test_gemini_recipe_provider_retries_temporary_503_with_exponential_backoff() -> None:
    """Temporary 503 errors retry with bounded exponential backoff and recover if upstream recovers."""
    attempts = 0
    sleeps: list[float] = []

    def flaky_post(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return _FakeResponse(503, {"error": {"status": "UNAVAILABLE", "message": "Model overloaded"}})
        return _FakeResponse(
            200,
            {"candidates": [{"content": {"parts": [{"text": json.dumps({"ok": True})}]}}]},
        )

    provider = GeminiRecipeProvider(
        api_key="test-key",
        max_retries=2,
        initial_backoff_seconds=1.0,
        http_post=flaky_post,
        sleep_fn=sleeps.append,
    )

    result = provider.generate_recipe_json(system_prompt="sys", user_prompt="usr")
    assert json.loads(result) == {"ok": True}
    assert attempts == 3
    assert sleeps == [1.0, 2.0]


def test_gemini_recipe_provider_raises_temporary_error_after_exhausting_retries() -> None:
    """Repeated timeouts or 503 responses raise TemporaryServiceError after max_retries."""
    attempts = 0
    sleeps: list[float] = []

    def timeout_post(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        raise requests.Timeout("Timed out")

    provider = GeminiRecipeProvider(
        api_key="test-key",
        max_retries=2,
        initial_backoff_seconds=0.5,
        http_post=timeout_post,
        sleep_fn=sleeps.append,
    )

    with pytest.raises(TemporaryServiceError, match="Temporary network/timeout error"):
        provider.generate_recipe_json(system_prompt="sys", user_prompt="usr")

    assert attempts == 3
    assert sleeps == [0.5, 1.0]


def test_gemini_recipe_provider_rejects_invalid_or_empty_json_responses() -> None:
    """Malformed HTTP JSON body or invalid recipe JSON inside parts raises RecipeValidationError."""
    bad_body_provider = GeminiRecipeProvider(
        api_key="test-key",
        http_post=lambda *a, **k: _FakeResponse(200, ValueError("not json"), text="<html>oops</html>"),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(RecipeValidationError, match="invalid JSON body"):
        bad_body_provider.generate_recipe_json(system_prompt="sys", user_prompt="usr")

    bad_recipe_provider = GeminiRecipeProvider(
        api_key="test-key",
        http_post=lambda *a, **k: _FakeResponse(
            200, {"candidates": [{"content": {"parts": [{"text": "{not: valid json}"}]}}]}
        ),
        sleep_fn=lambda _: None,
    )
    service = RecipeGenerationService(provider=bad_recipe_provider)
    with pytest.raises(RecipeValidationError, match="Could not parse AI provider response as JSON"):
        service.extract_recipe(
            recipe_id="rec_bad_json",
            transcript_text="Boil water.",
            language="en-IN",
        )

    unclosed_provider = GeminiRecipeProvider(
        api_key="test-key",
        http_post=lambda *a, **k: _FakeResponse(
            200, {"candidates": [{"content": {"parts": [{"text": "{not valid json"}]}}]}
        ),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(RecipeValidationError, match="did not contain a valid JSON object"):
        RecipeGenerationService(provider=unclosed_provider).extract_recipe(
            recipe_id="rec_unclosed_json",
            transcript_text="Boil water.",
            language="en-IN",
        )
