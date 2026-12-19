"""Mocked offline tests for AWS Strands Agents recipe orchestration."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, AsyncIterable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from strands import Agent
from strands.models.model import Model
from strands.types.content import Messages, SystemContentBlock
from strands.types.streaming import StreamEvent
from strands.types.tools import ToolChoice, ToolSpec

from src.aws.s3_service import AudioUploadResult
from src.config import AppConfig
from src.models import RecipeValidationError
from src.providers.gemini_recipe_provider import GeminiRecipeProvider
from src.services.ai_errors import (
    AuthenticationError,
    FallbackExhaustedError,
    QuotaExhaustedError,
    RateLimitError,
)
from src.services.intent_service import RecipeIntentValidationService
from src.services.recipe_service import RecipeGenerationService
from src.services.strands_recipe_orchestrator import (
    DEFAULT_MAX_MODEL_CALLS,
    GeminiProviderStrandsModel,
    StrandsRecipeOrchestrator,
)
from src.services.transcription_service import (
    FallbackTranscriptionService,
    TranscriptionResult,
)
from src.ui.editor_view import validate_and_extract_recipe

_APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")


def _fake_http_response(status_code: int, body: dict[str, Any]) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = body
    resp.text = json.dumps(body)
    return resp


def _candidate_json_response(payload: dict[str, Any]) -> MagicMock:
    return _fake_http_response(
        200,
        {
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": json.dumps(payload, ensure_ascii=False)}],
                    }
                }
            ]
        },
    )


def _sample_recipe_payload(
    *,
    recipe_id: str = "str001",
    language: str = "hinglish",
    transcript: str = "Pehle potatoes boil kar lena, ek mutthi dhaniya, thoda sa haldi, swaad anusaar namak andaaz se.",
    family_secrets: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "recipe_id": recipe_id,
        "recipe_title": "Dadi ke Andaaz Se Aloo",
        "description": "Ghar ki paramparik aloo sabzi.",
        "language": language,
        "ingredients": [
            {"name": "Potatoes", "quantity": None, "unit": None, "notes": "boil and mash"},
            {"name": "Dhaniya", "quantity": "ek mutthi", "unit": None, "notes": None},
            {"name": "Haldi", "quantity": "thoda sa", "unit": None, "notes": "andaaz se"},
            {"name": "Namak", "quantity": "swaad anusaar", "unit": None, "notes": None},
        ],
        "preparation_steps": [
            "Pehle potatoes boil kar lena aur thoda sa mash karna.",
            "Ek mutthi dhaniya aur swaad anusaar namak andaaz se milakar pakao.",
        ],
        "preparation_time": None,
        "cooking_time": None,
        "servings": None,
        "cuisine": "Indian",
        "category": "Main Course",
        "source_transcript": transcript,
        "contributor_name": "Dadi",
        "family_secrets": family_secrets
        if family_secrets is not None
        else ["Masale ko dheemi aanch par jab tak khushboo aaye tab tak bhuno."],
    }


def _build_services(http_post: Any) -> tuple[RecipeIntentValidationService, RecipeGenerationService, GeminiRecipeProvider]:
    provider = GeminiRecipeProvider(
        api_key="test-fake-key-never-real",
        model_name="gemini-3.5-flash-lite",
        max_retries=0,
        http_post=http_post,
        sleep_fn=lambda _: None,
    )
    return (
        RecipeIntentValidationService(provider=provider),
        RecipeGenerationService(provider=provider),
        provider,
    )


def test_strands_orchestrator_recipe_workflow_success_hindi_and_hinglish() -> None:
    """Valid Hinglish/Hindi recipe runs all 4 Strands tools and preserves traditional expressions & family secrets."""
    transcript = (
        "Pehle potatoes boil kar lena, phir thoda sa haldi, ek mutthi dhaniya aur "
        "swaad anusaar namak andaaz se daal dena."
    )
    responses = [
        _candidate_json_response(
            {"intent": "RECIPE", "confidence": 0.96, "explanation": "Clear cooking narration."}
        ),
        _candidate_json_response(
            _sample_recipe_payload(
                recipe_id="str001",
                language="hinglish",
                transcript=transcript,
                family_secrets=["Don't add potatoes until masala smells cooked."],
            )
        ),
    ]
    call_idx = {"count": 0}

    def fake_post(url: str, **kwargs: Any) -> MagicMock:
        assert kwargs["headers"]["x-goog-api-key"] == "test-fake-key-never-real"
        resp = responses[call_idx["count"]]
        call_idx["count"] += 1
        return resp

    intent_svc, recipe_svc, _ = _build_services(fake_post)
    orchestrator = StrandsRecipeOrchestrator.from_services(
        intent_service=intent_svc,
        recipe_service=recipe_svc,
    )

    result = orchestrator.run_workflow(
        recipe_id="str001",
        transcript_text=transcript,
        language="hinglish",
        contributor_name="Dadi",
    )

    assert call_idx["count"] == 2
    assert result.intent_result.is_recipe is True
    assert result.executed_tools == (
        "validate_recipe_intent",
        "extract_structured_recipe",
        "check_traditional_measurements",
        "validate_family_secrets",
    )
    assert result.model_calls <= DEFAULT_MAX_MODEL_CALLS
    assert result.tool_calls == 4

    recipe = result.recipe
    assert recipe is not None
    assert recipe.source_transcript == transcript
    assert recipe.ingredients[1].quantity == "ek mutthi"
    assert recipe.ingredients[1].quantity_kind == "approximate"
    assert recipe.ingredients[2].quantity == "thoda sa"
    assert recipe.ingredients[2].notes == "andaaz se"
    assert recipe.ingredients[3].quantity == "swaad anusaar"
    assert recipe.family_secrets == ["Don't add potatoes until masala smells cooked."]
    # Family secrets stay separate from ingredients and preparation steps.
    assert all("masala smells cooked" not in step for step in recipe.preparation_steps)
    assert result.measurement_check is not None
    assert result.measurement_check["counts"]["approximate"] >= 3


@pytest.mark.parametrize(
    ("intent_label", "transcript"),
    [
        ("NOT_RECIPE", "Kal shaam hum sab bazaar gaye aur traffic mein phans gaye."),
        ("UNCERTAIN", "Thoda namak le lena bas..."),
    ],
)
def test_strands_orchestrator_stops_before_extraction_for_not_recipe_and_uncertain(
    intent_label: str,
    transcript: str,
) -> None:
    """Authoritative Python guardrails stop NOT_RECIPE and UNCERTAIN without calling extraction."""
    fake_post = MagicMock(
        return_value=_candidate_json_response(
            {"intent": intent_label, "confidence": 0.9, "explanation": "Not enough recipe structure."}
        )
    )
    intent_svc, _real_recipe_svc, _ = _build_services(fake_post)
    mock_recipe_service = MagicMock(spec=RecipeGenerationService)
    mock_recipe_service._provider = None

    orchestrator = StrandsRecipeOrchestrator.from_services(
        intent_service=intent_svc,
        recipe_service=mock_recipe_service,
    )
    result = orchestrator.run_workflow(
        recipe_id="stop001",
        transcript_text=transcript,
        language="hinglish",
    )

    assert result.intent_result.intent == intent_label
    assert result.recipe is None
    assert result.executed_tools == ("validate_recipe_intent",)
    mock_recipe_service.extract_recipe.assert_not_called()
    assert fake_post.call_count == 1


def test_strands_orchestrator_rejects_invalid_recipe_output() -> None:
    """Invalid recipe JSON raises RecipeValidationError instead of creating an incomplete recipe."""
    responses = [
        _candidate_json_response(
            {"intent": "RECIPE", "confidence": 0.95, "explanation": "Valid recipe."}
        ),
        _candidate_json_response(
            {
                "recipe_id": "bad001",
                "recipe_title": "",
                "language": "en-IN",
                "ingredients": [],
                "preparation_steps": [],
                "source_transcript": "Boil water and add tea leaves.",
            }
        ),
    ]
    idx = {"i": 0}

    def fake_post(url: str, **kwargs: Any) -> MagicMock:
        resp = responses[idx["i"]]
        idx["i"] += 1
        return resp

    intent_svc, recipe_svc, _ = _build_services(fake_post)
    orchestrator = StrandsRecipeOrchestrator.from_services(
        intent_service=intent_svc,
        recipe_service=recipe_svc,
    )

    with pytest.raises(RecipeValidationError):
        orchestrator.run_workflow(
            recipe_id="bad001",
            transcript_text="Boil water and add tea leaves and sugar.",
            language="en-IN",
        )


@pytest.mark.parametrize(
    ("status_code", "error_payload", "expected_exc"),
    [
        (401, {"error": {"status": "UNAUTHENTICATED", "message": "API key not valid."}}, AuthenticationError),
        (429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Rate limit RPM exceeded."}}, RateLimitError),
        (429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Daily quota per_day exceeded."}}, QuotaExhaustedError),
    ],
)
def test_strands_orchestrator_preserves_typed_gemini_auth_and_quota_errors(
    status_code: int,
    error_payload: dict[str, Any],
    expected_exc: type[Exception],
) -> None:
    """Authentication, RPM rate-limit, and RPD quota errors propagate faithfully without retry loops."""
    fake_post = MagicMock(return_value=_fake_http_response(status_code, error_payload))
    intent_svc, recipe_svc, _ = _build_services(fake_post)
    orchestrator = StrandsRecipeOrchestrator.from_services(
        intent_service=intent_svc,
        recipe_service=recipe_svc,
    )

    with pytest.raises(expected_exc):
        orchestrator.run_workflow(
            recipe_id="err001",
            transcript_text="Do cup paani ubalo aur adrak chai patti daalo.",
            language="hinglish",
        )
    assert fake_post.call_count == 1


def test_strands_orchestrator_bounds_unbounded_agent_loops() -> None:
    """A runaway looping Model implementation is stopped deterministically at max_model_calls."""

    class _LoopingModel(Model):
        def __init__(self) -> None:
            self.calls = 0

        def update_config(self, **model_config: Any) -> None:
            return None

        def get_config(self) -> dict[str, Any]:
            return {"model_id": "loop-mock"}

        async def structured_output(
            self,
            output_model: type[Any],
            prompt: Messages,
            system_prompt: str | None = None,
            **kwargs: Any,
        ) -> AsyncGenerator[dict[str, Any], None]:
            yield {}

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
            self.calls += 1
            for event in GeminiProviderStrandsModel._emit_tool_batch(
                [
                    (
                        "validate_recipe_intent",
                        {
                            "transcript_text": "Boil potatoes and add thoda sa namak.",
                            "language": "hinglish",
                        },
                    )
                ]
            ):
                yield event

    fake_post = MagicMock(
        return_value=_candidate_json_response(
            {"intent": "RECIPE", "confidence": 0.9, "explanation": "Valid recipe."}
        )
    )
    intent_svc, recipe_svc, _ = _build_services(fake_post)
    loop_model = _LoopingModel()
    orchestrator = StrandsRecipeOrchestrator.from_services(
        intent_service=intent_svc,
        recipe_service=recipe_svc,
        model=loop_model,
        max_model_calls=2,
        max_tool_calls=6,
    )

    with pytest.raises(RuntimeError, match="max_model_calls"):
        orchestrator.run_workflow(
            recipe_id="loop001",
            transcript_text="Boil potatoes and add thoda sa namak.",
            language="hinglish",
        )
    assert loop_model.calls == 2


def test_strands_custom_model_hides_api_key_and_delegates_to_gemini_provider() -> None:
    """GeminiProviderStrandsModel wraps GeminiRecipeProvider cleanly without exposing secrets."""
    fake_post = MagicMock(
        return_value=_candidate_json_response(
            _sample_recipe_payload(recipe_id="m001", language="en-IN", transcript="Boil rice.")
        )
    )
    provider = GeminiRecipeProvider(
        api_key="super-secret-key-xyz",
        model_name="gemini-3.5-flash-lite",
        max_retries=0,
        http_post=fake_post,
        sleep_fn=lambda _: None,
    )
    adapter = GeminiProviderStrandsModel(provider, model_id="gemini-3.5-flash-lite")

    cfg = adapter.get_config()
    assert cfg["model_id"] == "gemini-3.5-flash-lite"
    assert "super-secret-key-xyz" not in json.dumps(cfg)

    adapter.update_config(api_key="ignored", temperature=0.2)
    assert "api_key" not in adapter.get_config()

    agent = Agent(model=adapter, callback_handler=None)
    result = agent("Structure this recipe")
    assert "Dadi ke Andaaz Se Aloo" in str(result)
    assert fake_post.call_count == 1


def test_streamlit_synchronous_editor_flow_and_safe_strands_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Streamlit synchronous execution works and unexpected Strands failures fall back safely."""
    from streamlit.testing.v1 import AppTest

    transcript_text = (
        "Pehle potatoes boil kar lena, phir unko mash karna, thoda sa namak andaaz se daal dena."
    )
    responses = [
        _candidate_json_response(
            {"intent": "RECIPE", "confidence": 0.94, "explanation": "Valid Hinglish recipe."}
        ),
        _candidate_json_response(
            _sample_recipe_payload(
                recipe_id="st001",
                language="hinglish",
                transcript=transcript_text,
                family_secrets=["Let potatoes cool slightly before mashing."],
            )
        ),
    ]
    call_idx = {"i": 0}

    def fake_post(url: str, **kwargs: Any) -> MagicMock:
        resp = responses[call_idx["i"]]
        call_idx["i"] += 1
        return resp

    monkeypatch.setenv("GEMINI_API_KEY", "test-fake-key-streamlit")
    monkeypatch.setattr("src.providers.gemini_recipe_provider.requests.post", fake_post)
    monkeypatch.setattr("src.providers._gemini_http.requests.post", fake_post, raising=False)

    at = AppTest.from_file(_APP_PATH)
    at.session_state["m4_nav_page"] = "Add / Record Recipe"
    at.session_state["m1_upload_result"] = AudioUploadResult(
        recipe_id="st001",
        bucket="test-bucket",
        s3_key="audio/st001/dadi.wav",
        s3_uri="s3://test-bucket/audio/st001/dadi.wav",
        original_filename="dadi.wav",
        content_type="audio/wav",
        size_bytes=2048,
    )
    at.session_state["m1_presigned_url"] = "https://example.invalid/dadi.wav"
    at.session_state["m1_selected_language"] = "hinglish"
    at.session_state["m2_transcript_result"] = TranscriptionResult(
        recipe_id="st001",
        text=transcript_text,
        selected_language_code="hinglish",
        whisper_language="hinglish",
        detected_language="hinglish",
        language_probability=0.95,
        duration_seconds=12.0,
        model_size="base",
        device="cpu",
        compute_type="int8",
        audio_s3_key="audio/st001/dadi.wav",
        audio_s3_uri="s3://test-bucket/audio/st001/dadi.wav",
        created_at_utc="2026-12-19T00:00:00+00:00",
        segments=[],
    )
    at.run(timeout=15)

    next(b for b in at.button if b.label == "Generate Recipe").click().run(timeout=15)

    assert not at.exception
    assert at.session_state["m3_recipe_result"].recipe_title == "Dadi ke Andaaz Se Aloo"
    assert at.session_state["m3_recipe_result"].family_secrets == [
        "Let potatoes cool slightly before mashing."
    ]
    # Ensure no developer jargon leaks into user-facing UI text.
    all_ui_text = " ".join(
        [*(m.value for m in at.markdown), *(s.value for s in at.success), *(c.value for c in at.caption)]
    ).lower()
    for hidden_term in ("strands", "gemini", "bedrock", "aws", "s3"):
        assert hidden_term not in all_ui_text

    # Also verify safe fallback if Strands orchestrator encounters an unexpected internal error.
    call_idx["i"] = 0
    intent_svc, recipe_svc, _ = _build_services(fake_post)
    monkeypatch.setattr(
        "src.services.strands_recipe_orchestrator.StrandsRecipeOrchestrator.validate_and_extract",
        MagicMock(side_effect=RuntimeError("unexpected strands boom")),
    )
    intent_res, fallback_recipe = validate_and_extract_recipe(
        intent_service=intent_svc,
        recipe_service=recipe_svc,
        recipe_id="st001",
        transcript_text=transcript_text,
        language="hinglish",
    )
    assert intent_res.is_recipe is True
    assert fallback_recipe is not None
    assert fallback_recipe.recipe_title == "Dadi ke Andaaz Se Aloo"


def test_existing_transcription_fallback_remains_unchanged() -> None:
    """Primary transcription failure still falls back to Faster-Whisper without interference."""
    primary = MagicMock()
    primary.transcribe_audio_bytes.side_effect = QuotaExhaustedError("Quota exhausted", status_code=429)
    expected = TranscriptionResult(
        recipe_id="fb001",
        text="Thoda sa namak daalo.",
        selected_language_code="hi-IN",
        whisper_language="hi",
        detected_language="hi",
        language_probability=0.98,
        duration_seconds=4.5,
        model_size="base",
        device="cpu",
        compute_type="int8",
        audio_s3_key="audio/fb001/test.wav",
        audio_s3_uri="s3://bucket/audio/fb001/test.wav",
        created_at_utc="2026-12-19T00:00:00+00:00",
        segments=[],
    )
    fallback = MagicMock()
    fallback.transcribe_audio_bytes.return_value = expected

    service = FallbackTranscriptionService(primary=primary, fallback=fallback)
    out = service.transcribe_audio_bytes(
        audio_bytes=b"RIFFdata",
        filename="test.wav",
        language_code="hi-IN",
        recipe_id="fb001",
        audio_s3_key="audio/fb001/test.wav",
        audio_s3_uri="s3://bucket/audio/fb001/test.wav",
    )
    assert out == expected
    fallback.transcribe_audio_bytes.assert_called_once()

    # If both fail, FallbackExhaustedError still preserves audio key context.
    fallback.transcribe_audio_bytes.side_effect = RuntimeError("Whisper unavailable")
    with pytest.raises(FallbackExhaustedError, match="audio/fb001/test.wav"):
        service.transcribe_audio_bytes(
            audio_bytes=b"RIFFdata",
            filename="test.wav",
            language_code="hi-IN",
            recipe_id="fb001",
            audio_s3_key="audio/fb001/test.wav",
            audio_s3_uri="s3://bucket/audio/fb001/test.wav",
        )
