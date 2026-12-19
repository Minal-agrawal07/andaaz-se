"""Shared REST error-classification and bounded retry helpers for Gemini providers."""

from __future__ import annotations

from typing import Any, Callable

import requests

from src.services.ai_errors import (
    AIProviderError,
    AuthenticationError,
    QuotaExhaustedError,
    RateLimitError,
    TemporaryServiceError,
)

TRANSIENT_STATUS_CODES = frozenset({500, 502, 503, 504})


def extract_error_details(response: Any) -> tuple[str, str]:
    """Safely extract `(status, message)` from a Gemini REST error response."""
    try:
        body = response.json()
    except Exception:  # noqa: BLE001
        raw_text = getattr(response, "text", "") or ""
        return "", str(raw_text)[:300]

    if not isinstance(body, dict):
        return "", str(body)[:300]

    err = body.get("error")
    if isinstance(err, dict):
        status_text = str(err.get("status", "") or "")
        message_text = str(err.get("message", "") or "")
        details = err.get("details")
        if details:
            message_text = f"{message_text} {details}".strip()
        return status_text, message_text

    return "", str(body)[:300]


def classify_http_error(status_code: int, response: Any) -> AIProviderError:
    """Map Gemini HTTP error responses to typed exceptions without leaking secrets."""
    err_status, err_message = extract_error_details(response)
    combined_lower = f"{err_status} {err_message}".lower()

    if (
        status_code in (401, 403)
        or "api_key_invalid" in combined_lower
        or "api key not valid" in combined_lower
        or "permission_denied" in combined_lower
        or "unauthenticated" in combined_lower
    ):
        return AuthenticationError(
            "Google AI Studio authentication failed. Verify GEMINI_API_KEY in your local .env or hosting Secrets.",
            status_code=status_code,
            retryable=False,
        )

    if status_code == 429 or "resource_exhausted" in combined_lower:
        daily_markers = (
            "perday",
            "per_day",
            "daily",
            "rpd",
            "quota",
            "limit: 0",
            "exceeded your current quota",
        )
        if any(marker in combined_lower for marker in daily_markers):
            return QuotaExhaustedError(
                "Gemini free-tier quota is exhausted for now. Try again later or wait for daily quota reset.",
                status_code=status_code,
                retryable=False,
            )
        return RateLimitError(
            "Gemini free-tier rate limit reached (too many requests per minute). Please wait briefly and retry.",
            status_code=status_code,
            retryable=False,
        )

    if status_code in TRANSIENT_STATUS_CODES:
        return TemporaryServiceError(
            f"Gemini service is temporarily unavailable (HTTP {status_code}).",
            status_code=status_code,
            retryable=True,
        )

    return AIProviderError(
        f"Gemini request failed (HTTP {status_code}): {err_message or 'Unknown error'}",
        status_code=status_code,
        retryable=False,
    )


def post_with_retry(
    *,
    http_post: Callable[..., Any],
    url: str,
    headers: dict[str, str],
    timeout_seconds: float,
    max_retries: int,
    initial_backoff_seconds: float,
    sleep_fn: Callable[[float], None],
    logger: Any,
    model_name: str,
    json_payload: dict[str, Any] | None = None,
    data_payload: bytes | None = None,
    success_codes: tuple[int, ...] = (200,),
) -> Any:
    """Execute a POST request with bounded exponential backoff only on transient failures."""
    last_error: TemporaryServiceError | None = None
    total_attempts = max_retries + 1

    for attempt in range(total_attempts):
        request_kwargs: dict[str, Any] = {
            "headers": headers,
            "timeout": timeout_seconds,
        }
        if json_payload is not None:
            request_kwargs["json"] = json_payload
        if data_payload is not None:
            request_kwargs["data"] = data_payload

        try:
            response = http_post(url, **request_kwargs)
        except (requests.Timeout, requests.ConnectionError, TimeoutError, ConnectionError) as exc:
            last_error = TemporaryServiceError(
                f"Temporary network/timeout error calling Gemini ({type(exc).__name__}).",
                retryable=True,
            )
            logger.warning(
                "Transient network error calling Gemini model=%s (attempt %d/%d): %s",
                model_name,
                attempt + 1,
                total_attempts,
                type(exc).__name__,
            )
        except requests.RequestException as exc:
            raise AIProviderError(
                f"Gemini HTTP client error ({type(exc).__name__}).",
                retryable=False,
            ) from exc
        else:
            if response.status_code in success_codes:
                return response

            classified = classify_http_error(response.status_code, response)
            if not classified.retryable:
                logger.warning(
                    "Non-retryable Gemini error for model=%s status=%s (%s)",
                    model_name,
                    classified.status_code,
                    type(classified).__name__,
                )
                raise classified

            last_error = classified  # type: ignore[assignment]
            logger.warning(
                "Retryable Gemini error for model=%s status=%s (attempt %d/%d)",
                model_name,
                classified.status_code,
                attempt + 1,
                total_attempts,
            )

        if attempt < max_retries:
            sleep_fn(initial_backoff_seconds * (2**attempt))

    assert last_error is not None
    raise last_error
