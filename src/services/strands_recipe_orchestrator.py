"""Lightweight AWS Strands Agents orchestrator for Andaaz Se recipe processing."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncGenerator, AsyncIterable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pydantic import BaseModel
from strands import Agent, tool
from strands.hooks import (
    AfterToolsEvent,
    BeforeModelCallEvent,
    BeforeToolCallEvent,
    HookProvider,
    HookRegistry,
)
from strands.models.model import Model
from strands.types.content import Messages, SystemContentBlock
from strands.types.streaming import StreamEvent
from strands.types.tools import ToolChoice, ToolContext, ToolSpec

from src.config import AppConfig
from src.core.prompts import extract_json_object
from src.logger import get_logger
from src.models import (
    TRADITIONAL_APPROXIMATE_EXPRESSIONS,
    Recipe,
    RecipeValidationError,
    _clean_optional_string_list,
    classify_quantity_kind,
)
from src.providers.gemini_recipe_provider import DEFAULT_GEMINI_RECIPE_MODEL, GeminiRecipeProvider
from src.services.ai_errors import AIProviderError
from src.services.intent_service import RecipeIntentResult, RecipeIntentValidationService
from src.services.recipe_service import RecipeGenerationService

DEFAULT_MAX_MODEL_CALLS = 4
DEFAULT_MAX_TOOL_CALLS = 6
_RECIPE_CTX_KEY = "_andaaz_recipe_ctx"
_T = TypeVar("_T", bound=BaseModel)

_TRADITIONAL_SCAN_RE = re.compile(
    "|".join(
        rf"(?<![A-Za-z0-9_]){re.escape(expr)}(?![A-Za-z0-9_])"
        if expr.isascii()
        else re.escape(expr)
        for expr in sorted(TRADITIONAL_APPROXIMATE_EXPRESSIONS, key=len, reverse=True)
    ),
    flags=re.IGNORECASE,
)


@dataclass
class OrchestrationContext:
    """Mutable per-run state shared across Strands tools and guardrail hooks."""

    recipe_id: str
    transcript_text: str
    language: str
    contributor_name: str | None
    intent_service: RecipeIntentValidationService
    recipe_service: RecipeGenerationService
    max_model_calls: int = DEFAULT_MAX_MODEL_CALLS
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS
    model_calls: int = 0
    tool_calls: int = 0
    intent_result: RecipeIntentResult | None = None
    recipe: Recipe | None = None
    validated_recipe: Recipe | None = None
    measurement_check: dict[str, Any] | None = None
    family_secrets_check: dict[str, Any] | None = None
    fatal_error: BaseException | None = None
    executed_tools: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class StrandsOrchestrationResult:
    """Full orchestration output including authoritative intent, recipe, and trace counts."""

    intent_result: RecipeIntentResult
    recipe: Recipe | None
    executed_tools: tuple[str, ...]
    model_calls: int
    tool_calls: int
    measurement_check: dict[str, Any] | None = None
    family_secrets_check: dict[str, Any] | None = None


def _extract_prompt_text(messages: Messages) -> str:
    """Flatten Strands message blocks into plain prompt text."""
    parts: list[str] = []
    for message in messages:
        for block in message.get("content", []):
            if "text" in block and isinstance(block["text"], str):
                parts.append(block["text"])
    return "\n".join(parts).strip()


def _system_prompt_text(
    system_prompt: str | None,
    system_prompt_content: list[SystemContentBlock] | None,
) -> str:
    """Resolve optional Strands system prompt parameters into a plain string."""
    if system_prompt_content:
        return "\n".join(
            block["text"] for block in system_prompt_content if "text" in block and isinstance(block["text"], str)
        ).strip()
    return (system_prompt or "").strip()


class GeminiProviderStrandsModel(Model):
    """Custom Strands Model adapter delegating inference to our existing Gemini provider."""

    def __init__(
        self,
        provider: Any,
        *,
        model_id: str = DEFAULT_GEMINI_RECIPE_MODEL,
        provider_label: str = "google-ai-studio",
    ) -> None:
        self._provider = provider
        self._config: dict[str, Any] = {
            "model_id": (model_id or DEFAULT_GEMINI_RECIPE_MODEL).strip(),
            "provider": provider_label,
        }
        self._logger = get_logger(__name__)

    @classmethod
    def from_config(cls, config: AppConfig) -> GeminiProviderStrandsModel:
        """Build adapter using existing AppConfig and GeminiRecipeProvider (no duplicate logic)."""
        return cls(
            GeminiRecipeProvider.from_config(config),
            model_id=config.gemini_recipe_model,
        )

    def update_config(self, **model_config: Any) -> None:
        """Update non-secret model configuration fields."""
        for key, value in model_config.items():
            if key == "api_key":
                continue
            self._config[key] = value

    def get_config(self) -> dict[str, Any]:
        """Return safe non-secret model configuration."""
        return dict(self._config)

    async def structured_output(
        self,
        output_model: type[_T],
        prompt: Messages,
        system_prompt: str | None = None,
        **kwargs: Any,
    ) -> AsyncGenerator[dict[str, _T | Any], None]:
        """Delegate structured JSON generation to the wrapped provider and validate via Pydantic."""
        user_text = _extract_prompt_text(prompt)
        sys_text = system_prompt or "Return valid structured JSON matching the requested schema."
        raw = self._provider.generate_recipe_json(system_prompt=sys_text, user_prompt=user_text)
        parsed = extract_json_object(raw)
        yield {"output": output_model.model_validate(parsed)}

    @staticmethod
    def _emit_tool_batch(
        tool_requests: list[tuple[str, dict[str, Any]]],
    ) -> list[StreamEvent]:
        """Build conformant Strands StreamEvents for one or more tool calls."""
        events: list[StreamEvent] = [{"messageStart": {"role": "assistant"}}]
        for idx, (tool_name, tool_input) in enumerate(tool_requests):
            tool_use_id = f"andaaz_tool_{uuid.uuid4().hex[:12]}"
            events.append(
                {
                    "contentBlockStart": {
                        "contentBlockIndex": idx,
                        "start": {
                            "toolUse": {
                                "name": tool_name,
                                "toolUseId": tool_use_id,
                            }
                        },
                    }
                }
            )
            events.append(
                {
                    "contentBlockDelta": {
                        "contentBlockIndex": idx,
                        "delta": {
                            "toolUse": {
                                "input": json.dumps(tool_input, ensure_ascii=False),
                            }
                        },
                    }
                }
            )
            events.append({"contentBlockStop": {"contentBlockIndex": idx}})

        events.append({"messageStop": {"stopReason": "tool_use"}})
        events.append(
            {
                "metadata": {
                    "usage": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0},
                    "metrics": {"latencyMs": 0},
                }
            }
        )
        return events

    @staticmethod
    def _emit_text_turn(text: str) -> list[StreamEvent]:
        """Build conformant Strands StreamEvents for a plain assistant text completion."""
        return [
            {"messageStart": {"role": "assistant"}},
            {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}},
            {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": text}}},
            {"contentBlockStop": {"contentBlockIndex": 0}},
            {"messageStop": {"stopReason": "end_turn"}},
            {
                "metadata": {
                    "usage": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0},
                    "metrics": {"latencyMs": 0},
                }
            },
        ]

    async def stream(
        self,
        messages: Messages,
        tool_specs: list[ToolSpec] | None = None,
        system_prompt: str | None = None,
        *,
        tool_choice: ToolChoice | None = None,
        system_prompt_content: list[SystemContentBlock] | None = None,
        invocation_state: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> AsyncIterable[StreamEvent]:
        """Coordinate tool steps within an invocation or delegate direct prompts to Gemini."""
        ctx: OrchestrationContext | None = (
            invocation_state.get(_RECIPE_CTX_KEY)
            if isinstance(invocation_state, dict)
            else None
        )

        if ctx is not None:
            if ctx.fatal_error is not None:
                for event in self._emit_text_turn("Workflow halted due to validation or provider error."):
                    yield event
                return

            if ctx.intent_result is None:
                events = self._emit_tool_batch(
                    [
                        (
                            "validate_recipe_intent",
                            {
                                "transcript_text": ctx.transcript_text,
                                "language": ctx.language,
                            },
                        )
                    ]
                )
                for event in events:
                    yield event
                return

            if not ctx.intent_result.is_recipe:
                for event in self._emit_text_turn("Stopped because transcript is not a confirmed recipe."):
                    yield event
                return

            if ctx.recipe is None:
                extract_args: dict[str, Any] = {
                    "recipe_id": ctx.recipe_id,
                    "transcript_text": ctx.transcript_text,
                    "language": ctx.language,
                }
                if ctx.contributor_name is not None:
                    extract_args["contributor_name"] = ctx.contributor_name
                for event in self._emit_tool_batch([("extract_structured_recipe", extract_args)]):
                    yield event
                return

            if ctx.measurement_check is None or ctx.family_secrets_check is None:
                pending_tools: list[tuple[str, dict[str, Any]]] = []
                if ctx.measurement_check is None:
                    pending_tools.append(("check_traditional_measurements", {}))
                if ctx.family_secrets_check is None:
                    pending_tools.append(("validate_family_secrets", {}))
                for event in self._emit_tool_batch(pending_tools):
                    yield event
                return

            for event in self._emit_text_turn(
                json.dumps({"status": "completed", "recipe_id": ctx.recipe.recipe_id})
            ):
                yield event
            return

        # Standalone direct prompt inference delegates straight to wrapped Gemini provider.
        sys_text = _system_prompt_text(system_prompt, system_prompt_content) or (
            "You are Andaaz Se's recipe structuring assistant."
        )
        user_text = _extract_prompt_text(messages)
        generated = self._provider.generate_recipe_json(system_prompt=sys_text, user_prompt=user_text)
        for event in self._emit_text_turn(generated):
            yield event


def _get_ctx(tool_context: ToolContext) -> OrchestrationContext:
    """Extract the active OrchestrationContext from Strands ToolContext."""
    state = getattr(tool_context, "invocation_state", None)
    if not isinstance(state, dict) or not isinstance(state.get(_RECIPE_CTX_KEY), OrchestrationContext):
        raise RuntimeError("Recipe orchestration context is missing from tool invocation_state.")
    return state[_RECIPE_CTX_KEY]


@tool(context=True)
def validate_recipe_intent(
    transcript_text: str,
    language: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Validate whether a family transcript describes a recipe before extraction."""
    ctx = _get_ctx(tool_context)
    ctx.executed_tools.append("validate_recipe_intent")
    try:
        result = ctx.intent_service.validate_transcript(
            transcript_text=transcript_text,
            language=language,
        )
    except (AIProviderError, RecipeValidationError, ValueError, RuntimeError) as exc:
        ctx.fatal_error = exc
        raise

    ctx.intent_result = result
    return {
        "intent": result.intent,
        "confidence": result.confidence,
        "explanation": result.explanation,
        "is_recipe": result.is_recipe,
    }


@tool(context=True)
def extract_structured_recipe(
    recipe_id: str,
    transcript_text: str,
    language: str,
    tool_context: ToolContext,
    contributor_name: str | None = None,
) -> dict[str, Any]:
    """Extract a structured Recipe using RecipeGenerationService only after RECIPE intent passes."""
    ctx = _get_ctx(tool_context)
    if ctx.intent_result is None or not ctx.intent_result.is_recipe:
        err = ValueError("Cannot extract a recipe before intent validation confirms RECIPE.")
        ctx.fatal_error = err
        raise err

    ctx.executed_tools.append("extract_structured_recipe")
    try:
        recipe = ctx.recipe_service.extract_recipe(
            recipe_id=recipe_id,
            transcript_text=transcript_text,
            language=language,
            contributor_name=contributor_name,
        )
    except (AIProviderError, RecipeValidationError, ValueError, RuntimeError) as exc:
        ctx.fatal_error = exc
        raise

    ctx.recipe = recipe
    return {
        "recipe_id": recipe.recipe_id,
        "recipe_title": recipe.recipe_title,
        "ingredient_count": len(recipe.ingredients),
        "step_count": len(recipe.preparation_steps),
    }


@tool(context=True)
def check_traditional_measurements(tool_context: ToolContext) -> dict[str, Any]:
    """Verify traditional andaaz-se expressions are classified and preserved without invented units."""
    ctx = _get_ctx(tool_context)
    recipe = ctx.recipe
    if recipe is None:
        err = ValueError("Cannot inspect traditional measurements before recipe extraction.")
        ctx.fatal_error = err
        raise err

    ctx.executed_tools.append("check_traditional_measurements")
    counts: dict[str, int] = {"exact": 0, "approximate": 0, "unspecified": 0}
    ingredient_chunks: list[str] = []
    for ingredient in recipe.ingredients:
        kind = classify_quantity_kind(ingredient.quantity, ingredient.unit, ingredient.notes)
        counts[kind] += 1
        ingredient_chunks.extend(
            part for part in (ingredient.quantity, ingredient.unit, ingredient.notes) if part
        )

    transcript_phrases = [m.group(0) for m in _TRADITIONAL_SCAN_RE.finditer(recipe.source_transcript)]
    output_haystack = " ".join(
        [*ingredient_chunks, *recipe.preparation_steps, *recipe.family_secrets]
    ).lower()
    preserved = [
        phrase for phrase in transcript_phrases if phrase.lower() in output_haystack
    ]

    report = {
        "counts": counts,
        "transcript_traditional_phrases": transcript_phrases,
        "preserved_traditional_phrases": preserved,
    }
    ctx.measurement_check = report
    return report


@tool(context=True)
def validate_family_secrets(tool_context: ToolContext) -> dict[str, Any]:
    """Validate optional family_secrets remain separate from ingredients and preparation steps."""
    ctx = _get_ctx(tool_context)
    recipe = ctx.recipe
    if recipe is None:
        err = ValueError("Cannot validate family secrets before recipe extraction.")
        ctx.fatal_error = err
        raise err

    ctx.executed_tools.append("validate_family_secrets")
    try:
        cleaned_secrets = _clean_optional_string_list(recipe.family_secrets, "family_secrets")
        payload = recipe.to_dict(include_measurement_types=False)
        payload["family_secrets"] = cleaned_secrets
        validated = Recipe.from_dict(
            payload,
            recipe_id=recipe.recipe_id,
            language=recipe.language,
            source_transcript=recipe.source_transcript,
            contributor_name=recipe.contributor_name,
        )
    except (RecipeValidationError, ValueError) as exc:
        ctx.fatal_error = exc
        raise

    ctx.validated_recipe = recipe if cleaned_secrets == recipe.family_secrets else validated
    report = {
        "family_secrets_count": len(validated.family_secrets),
        "separate_from_ingredients_and_steps": True,
    }
    ctx.family_secrets_check = report
    return report


class RecipeWorkflowGuardHook(HookProvider):
    """Authoritative Python guardrails preventing unbounded loops and invalid extraction calls."""

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        """Subscribe to Strands model/tool lifecycle events."""
        registry.add_callback(BeforeModelCallEvent, self._on_before_model)
        registry.add_callback(BeforeToolCallEvent, self._on_before_tool)
        registry.add_callback(AfterToolsEvent, self._on_after_tools)

    @staticmethod
    def _extract_ctx(invocation_state: dict[str, Any] | None) -> OrchestrationContext | None:
        if not isinstance(invocation_state, dict):
            return None
        ctx = invocation_state.get(_RECIPE_CTX_KEY)
        return ctx if isinstance(ctx, OrchestrationContext) else None

    def _on_before_model(self, event: BeforeModelCallEvent) -> None:
        ctx = self._extract_ctx(event.invocation_state)
        if ctx is None:
            return
        ctx.model_calls += 1
        if ctx.model_calls > ctx.max_model_calls:
            if ctx.fatal_error is None:
                ctx.fatal_error = RuntimeError(
                    f"Recipe agent stopped after exceeding max_model_calls ({ctx.max_model_calls})."
                )
            event.cancel = "Recipe orchestration reached the safety model call limit."

    def _on_before_tool(self, event: BeforeToolCallEvent) -> None:
        ctx = self._extract_ctx(event.invocation_state)
        if ctx is None:
            return
        ctx.tool_calls += 1
        if ctx.tool_calls > ctx.max_tool_calls:
            if ctx.fatal_error is None:
                ctx.fatal_error = RuntimeError(
                    f"Recipe agent stopped after exceeding max_tool_calls ({ctx.max_tool_calls})."
                )
            event.cancel_tool = "Recipe orchestration reached the safety tool call limit."
            return

        tool_name = str(event.tool_use.get("name", "") or "")
        if tool_name == "extract_structured_recipe":
            if ctx.intent_result is None or not ctx.intent_result.is_recipe:
                event.cancel_tool = (
                    "Authoritative guardrail blocked recipe extraction without confirmed RECIPE intent."
                )

    def _on_after_tools(self, event: AfterToolsEvent) -> None:
        ctx = self._extract_ctx(event.invocation_state)
        if ctx is None:
            return

        if ctx.fatal_error is not None:
            event.end_turn = "Halted due to provider or validation error."
            return

        if ctx.intent_result is not None and not ctx.intent_result.is_recipe:
            event.end_turn = json.dumps(
                {
                    "status": "stopped",
                    "intent": ctx.intent_result.intent,
                    "confidence": ctx.intent_result.confidence,
                }
            )
            return

        if (
            ctx.validated_recipe is not None
            and ctx.measurement_check is not None
            and ctx.family_secrets_check is not None
        ):
            event.end_turn = json.dumps(
                {
                    "status": "completed",
                    "recipe_id": ctx.validated_recipe.recipe_id,
                }
            )


class StrandsRecipeOrchestrator:
    """Coordinates intent validation, extraction, measurement checks, and family secrets via Strands."""

    def __init__(
        self,
        *,
        intent_service: RecipeIntentValidationService,
        recipe_service: RecipeGenerationService,
        model: Model | None = None,
        max_model_calls: int = DEFAULT_MAX_MODEL_CALLS,
        max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
    ) -> None:
        if max_model_calls < 1:
            raise ValueError("max_model_calls must be at least 1.")
        if max_tool_calls < 1:
            raise ValueError("max_tool_calls must be at least 1.")

        self._intent_service = intent_service
        self._recipe_service = recipe_service
        self._max_model_calls = max_model_calls
        self._max_tool_calls = max_tool_calls
        self._logger = get_logger(__name__)

        resolved_model = model
        if resolved_model is None:
            provider = getattr(recipe_service, "_provider", None) or getattr(intent_service, "_provider", None)
            model_id = (
                str(getattr(provider, "model_name", DEFAULT_GEMINI_RECIPE_MODEL) or DEFAULT_GEMINI_RECIPE_MODEL)
                if provider is not None
                else DEFAULT_GEMINI_RECIPE_MODEL
            )
            resolved_model = GeminiProviderStrandsModel(provider, model_id=model_id)
        self._model = resolved_model

    @classmethod
    def from_services(
        cls,
        *,
        intent_service: RecipeIntentValidationService,
        recipe_service: RecipeGenerationService,
        model: Model | None = None,
        max_model_calls: int = DEFAULT_MAX_MODEL_CALLS,
        max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
    ) -> StrandsRecipeOrchestrator:
        """Build an orchestrator around already-constructed Andaaz Se services."""
        return cls(
            intent_service=intent_service,
            recipe_service=recipe_service,
            model=model,
            max_model_calls=max_model_calls,
            max_tool_calls=max_tool_calls,
        )

    def run_workflow(
        self,
        *,
        recipe_id: str,
        transcript_text: str,
        language: str,
        contributor_name: str | None = None,
    ) -> StrandsOrchestrationResult:
        """Run bounded synchronous Strands Agent orchestration and enforce Python validation."""
        clean_recipe_id = (recipe_id or "").strip()
        if not clean_recipe_id:
            raise ValueError("recipe_id cannot be empty.")

        clean_language = (language or "auto").strip() or "auto"
        raw_transcript = transcript_text if isinstance(transcript_text, str) else str(transcript_text or "")

        ctx = OrchestrationContext(
            recipe_id=clean_recipe_id,
            transcript_text=raw_transcript,
            language=clean_language,
            contributor_name=contributor_name,
            intent_service=self._intent_service,
            recipe_service=self._recipe_service,
            max_model_calls=self._max_model_calls,
            max_tool_calls=self._max_tool_calls,
        )

        agent = Agent(
            name="AndaazSeRecipeOrchestrator",
            model=self._model,
            tools=[
                validate_recipe_intent,
                extract_structured_recipe,
                check_traditional_measurements,
                validate_family_secrets,
            ],
            hooks=[RecipeWorkflowGuardHook()],
            callback_handler=None,
            system_prompt=(
                "Coordinate recipe intent validation, recipe extraction, traditional measurement "
                "preservation, and family secrets verification using the registered tools."
            ),
        )

        self._logger.info(
            "Starting Strands recipe orchestration (recipe_id=%s, language=%s)",
            clean_recipe_id,
            clean_language,
        )
        agent(
            f"Validate and structure family recipe '{clean_recipe_id}' ({clean_language}).",
            invocation_state={_RECIPE_CTX_KEY: ctx},
        )

        if ctx.fatal_error is not None:
            raise ctx.fatal_error

        if ctx.intent_result is None:
            raise RuntimeError("Strands recipe agent finished without running recipe intent validation.")

        if not ctx.intent_result.is_recipe:
            return StrandsOrchestrationResult(
                intent_result=ctx.intent_result,
                recipe=None,
                executed_tools=tuple(ctx.executed_tools),
                model_calls=ctx.model_calls,
                tool_calls=ctx.tool_calls,
            )

        final_recipe = ctx.validated_recipe or ctx.recipe
        if final_recipe is None:
            raise RuntimeError("Strands recipe agent confirmed RECIPE intent but did not return a Recipe.")

        Recipe.from_dict(
            final_recipe.to_dict(),
            recipe_id=clean_recipe_id,
            language=clean_language,
            source_transcript=raw_transcript,
            contributor_name=contributor_name,
        )

        return StrandsOrchestrationResult(
            intent_result=ctx.intent_result,
            recipe=final_recipe,
            executed_tools=tuple(ctx.executed_tools),
            model_calls=ctx.model_calls,
            tool_calls=ctx.tool_calls,
            measurement_check=ctx.measurement_check,
            family_secrets_check=ctx.family_secrets_check,
        )

    def validate_and_extract(
        self,
        *,
        recipe_id: str,
        transcript_text: str,
        language: str,
        contributor_name: str | None = None,
    ) -> tuple[RecipeIntentResult, Recipe | None]:
        """Return `(intent_result, recipe)` compatible with existing UI callers."""
        result = self.run_workflow(
            recipe_id=recipe_id,
            transcript_text=transcript_text,
            language=language,
            contributor_name=contributor_name,
        )
        return result.intent_result, result.recipe
