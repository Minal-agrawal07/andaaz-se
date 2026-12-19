"""Provider-independent recipe intent validation service (Milestone 6, Step 1)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal, Protocol

from src.core.prompts import build_intent_validation_prompts, extract_json_object
from src.logger import get_logger
from src.models import RecipeValidationError
from src.services.ai_errors import (
    AuthenticationError,
    MissingAPIKeyError,
    QuotaExhaustedError,
    RateLimitError,
    TemporaryServiceError,
)

RecipeIntentLabel = Literal["RECIPE", "NOT_RECIPE", "UNCERTAIN"]
VALID_INTENT_LABELS = frozenset({"RECIPE", "NOT_RECIPE", "UNCERTAIN"})
MIN_TRANSCRIPT_CHARS = 12
MIN_TRANSCRIPT_WORDS = 3


class IntentClassifierProvider(Protocol):
    """Protocol that any AI provider implements to classify recipe intent."""

    def classify_intent_json(self, *, system_prompt: str, user_prompt: str) -> str:
        """Return a raw JSON string containing intent, confidence, and explanation."""


@dataclass(frozen=True)
class RecipeIntentResult:
    """Validated classification output determining whether a transcript describes a recipe."""

    intent: RecipeIntentLabel
    confidence: float
    explanation: str

    @property
    def is_recipe(self) -> bool:
        """Return True only when the transcript is classified as RECIPE."""
        return self.intent == "RECIPE"

    def to_dict(self) -> dict[str, Any]:
        """Serialize intent validation result into a JSON-friendly dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> RecipeIntentResult:
        """Validate and normalize raw intent classification JSON."""
        if not isinstance(data, dict):
            raise RecipeValidationError("Intent validation payload must be a JSON object.")

        raw_intent = str(data.get("intent", "") or "").strip().upper()
        if raw_intent not in VALID_INTENT_LABELS:
            raise RecipeValidationError(
                f"Invalid recipe intent '{raw_intent}'. Expected RECIPE, NOT_RECIPE, or UNCERTAIN."
            )

        raw_confidence = data.get("confidence")
        if isinstance(raw_confidence, bool) or raw_confidence is None:
            raise RecipeValidationError("Intent field 'confidence' must be a number between 0.0 and 1.0.")
        try:
            confidence = float(raw_confidence)
        except (TypeError, ValueError) as exc:
            raise RecipeValidationError("Intent field 'confidence' must be a valid number.") from exc

        if not (0.0 <= confidence <= 1.0):
            raise RecipeValidationError(
                f"Intent confidence {confidence} is out of bounds; expected 0.0 to 1.0."
            )

        explanation = str(data.get("explanation", "") or "").strip()
        if not explanation:
            raise RecipeValidationError("Intent field 'explanation' cannot be empty.")

        return cls(
            intent=raw_intent,  # type: ignore[arg-type]
            confidence=round(confidence, 4),
            explanation=explanation,
        )


class RecipeIntentValidationService:
    """Checks whether a transcript contains a recipe before recipe extraction runs."""

    def __init__(self, provider: IntentClassifierProvider | None = None) -> None:
        self._provider = provider
        self._logger = get_logger(__name__)

    def validate_transcript(
        self,
        *,
        transcript_text: str,
        language: str = "auto",
    ) -> RecipeIntentResult:
        """Classify transcript into RECIPE, NOT_RECIPE, or UNCERTAIN."""
        clean_text = (transcript_text or "").strip()
        words = [word for word in clean_text.split() if word]

        if not clean_text:
            return RecipeIntentResult(
                intent="UNCERTAIN",
                confidence=0.95,
                explanation=(
                    "The transcript is empty. Record, upload, or type a recipe transcript before generating."
                ),
            )

        if len(clean_text) < MIN_TRANSCRIPT_CHARS or len(words) < MIN_TRANSCRIPT_WORDS:
            return RecipeIntentResult(
                intent="UNCERTAIN",
                confidence=0.85,
                explanation=(
                    "This transcript is too short to confirm a recipe. "
                    "Please edit the transcript to include ingredients or cooking steps and retry."
                ),
            )

        if self._provider is None:
            raise RuntimeError(
                "No AI intent validation provider is configured. "
                "Connect an IntentClassifierProvider before validating transcripts."
            )

        system_prompt, user_prompt = build_intent_validation_prompts(
            transcript_text=clean_text,
            language=language,
        )

        self._logger.info(
            "Running recipe intent validation (language=%s, chars=%d)",
            (language or "auto").strip(),
            len(clean_text),
        )

        try:
            raw_response = self._provider.classify_intent_json(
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
            self._logger.exception("AI provider failed during recipe intent validation")
            raise RuntimeError(
                f"Recipe intent validation failed ({type(exc).__name__}): {exc}"
            ) from exc

        payload = extract_json_object(raw_response)
        result = RecipeIntentResult.from_dict(payload)
        self._logger.info(
            "Recipe intent classified as %s (confidence=%.2f).",
            result.intent,
            result.confidence,
        )
        return result
