"""Typed AI provider exceptions for clean error classification and fallback handling."""

from __future__ import annotations


class AIProviderError(RuntimeError):
    """Base error raised by external AI providers."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class MissingAPIKeyError(AIProviderError):
    """Raised when a required provider API key is missing or blank."""


class AuthenticationError(AIProviderError):
    """Raised on invalid API key or permission denial (401/403); never retried."""


class RateLimitError(AIProviderError):
    """Raised on short-term rate limiting (429 RPM/TPM)."""


class QuotaExhaustedError(AIProviderError):
    """Raised when daily or plan quota (e.g. RPD) is exhausted."""


class TemporaryServiceError(AIProviderError):
    """Raised on transient upstream errors (e.g. 500/502/503/504 or timeouts)."""


class FallbackExhaustedError(AIProviderError):
    """Raised when primary and fallback providers fail or no fallback is configured."""
