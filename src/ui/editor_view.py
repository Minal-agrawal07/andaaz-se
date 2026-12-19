"""Streamlit structured recipe generation and editor UI (Milestone 3)."""

from __future__ import annotations

import hashlib
from collections.abc import MutableMapping
from dataclasses import dataclass
from typing import Any

import streamlit as st

from src.aws.s3_service import (
    DEFAULT_MAX_PHOTO_SIZE_MB,
    SUPPORTED_IMAGE_EXTENSIONS,
    AudioUploadResult,
    JsonUploadResult,
    PhotoUploadResult,
    S3StorageError,
    S3StorageService,
    build_recipe_s3_key,
    format_user_friendly_s3_error,
    validate_image_file,
)
from src.config import AppConfig
from src.logger import get_logger
from src.models import (
    PHOTO_CATEGORIES,
    Recipe,
    RecipeIngredient,
    RecipeValidationError,
    normalize_photo_category,
)
from src.providers.gemini_recipe_provider import GeminiRecipeProvider
from src.services.ai_errors import AIProviderError
from src.services.intent_service import RecipeIntentResult, RecipeIntentValidationService
from src.services.recipe_service import RecipeGenerationService, build_recipe_s3_payload
from src.services.transcription_service import (
    CorrectedTranscript,
    TranscriptionResult,
    resolve_recipe_language,
)

M3_SESSION_KEYS = (
    "m3_intent_result",
    "m3_intent_recipe_id",
    "m3_recipe_result",
    "m3_recipe_provider",
    "m3_recipe_model",
    "m3_saved_recipe_s3_result",
    "m3_saved_recipe_payload",
)
_EDITOR_KEY_PREFIX = "m3_editor_"
_CORRECTED_EDITOR_PREFIX = "corrected_text_"
_RECIPE_PROVIDER_NAME = "google-ai-studio"


def _empty_to_none(value: Any) -> str | None:
    """Convert empty UI strings to None so missing details are never invented."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def clear_recipe_editor_state(session_state: MutableMapping[str, Any] | None = None) -> None:
    """Remove Milestone 3 recipe generation and editor keys from session state."""
    state = st.session_state if session_state is None else session_state
    for key in M3_SESSION_KEYS:
        state.pop(key, None)
    for key in list(state.keys()):
        if isinstance(key, str) and key.startswith(_EDITOR_KEY_PREFIX):
            state.pop(key, None)


def ingredients_to_rows(ingredients: list[RecipeIngredient]) -> list[dict[str, str]]:
    """Convert RecipeIngredient instances into editable table rows."""
    return [
        {
            "name": ingredient.name,
            "quantity": ingredient.quantity or "",
            "unit": ingredient.unit or "",
            "notes": ingredient.notes or "",
            "type": ingredient.quantity_kind,
        }
        for ingredient in ingredients
    ]


def rows_to_ingredients(rows: Any) -> list[dict[str, str | None]]:
    """Normalize data_editor rows into Recipe.from_dict ingredient dictionaries."""
    if rows is None:
        return []
    if hasattr(rows, "to_dict"):
        records = rows.to_dict(orient="records")
    else:
        records = list(rows)

    normalized: list[dict[str, str | None]] = []
    for row in records:
        if not isinstance(row, dict):
            continue
        name = _empty_to_none(row.get("name"))
        quantity = _empty_to_none(row.get("quantity"))
        unit = _empty_to_none(row.get("unit"))
        notes = _empty_to_none(row.get("notes"))
        if name is None and quantity is None and unit is None and notes is None:
            continue
        normalized.append(
            {
                "name": name or "",
                "quantity": quantity,
                "unit": unit,
                "notes": notes,
            }
        )
    return normalized


def steps_to_text(steps: list[str]) -> str:
    """Format preparation steps as one step per line for editing."""
    return "\n".join(step.strip() for step in steps if step and step.strip())


def text_to_steps(text: str) -> list[str]:
    """Parse newline-delimited editor text into non-empty preparation steps."""
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def resolve_recipe_input_transcript(
    recipe_id: str,
    session_state: MutableMapping[str, Any] | None = None,
) -> tuple[str, str]:
    """Pick the best available transcript, preferring the saved/edited corrected transcript."""
    state = st.session_state if session_state is None else session_state
    corrected: CorrectedTranscript | None = state.get("m2_corrected_result")
    raw_transcript: TranscriptionResult | None = state.get("m2_transcript_result")
    editor_text = str(state.get(f"{_CORRECTED_EDITOR_PREFIX}{recipe_id}", "") or "").strip()

    if corrected is not None and corrected.corrected_text.strip():
        if editor_text and editor_text != corrected.corrected_text.strip():
            return editor_text, "Edited Transcript (Unsaved draft)"
        return corrected.corrected_text.strip(), "Corrected Transcript (Saved in S3)"

    if editor_text and raw_transcript is not None and editor_text != raw_transcript.text.strip():
        return editor_text, "Edited Transcript (Unsaved draft)"

    if raw_transcript is not None and raw_transcript.text.strip():
        return raw_transcript.text.strip(), "Original Raw Transcript"

    if editor_text:
        return editor_text, "Edited Transcript"

    return "", "Unavailable"


def build_recipe_service_from_config(config: AppConfig) -> tuple[RecipeGenerationService, str, str]:
    """Construct the Gemini-backed RecipeGenerationService from AppConfig."""
    provider = GeminiRecipeProvider.from_config(config)
    service = RecipeGenerationService(provider=provider)
    return service, _RECIPE_PROVIDER_NAME, config.gemini_recipe_model


def build_intent_service_from_config(config: AppConfig) -> RecipeIntentValidationService:
    """Construct the provider-independent RecipeIntentValidationService from AppConfig."""
    provider = GeminiRecipeProvider.from_config(config)
    return RecipeIntentValidationService(provider=provider)


def validate_and_extract_recipe(
    *,
    intent_service: RecipeIntentValidationService,
    recipe_service: RecipeGenerationService,
    recipe_id: str,
    transcript_text: str,
    language: str,
    contributor_name: str | None = None,
) -> tuple[RecipeIntentResult, Recipe | None]:
    """Run intent validation first; extract a structured recipe only when intent is RECIPE."""
    try:
        from src.services.strands_recipe_orchestrator import StrandsRecipeOrchestrator

        orchestrator = StrandsRecipeOrchestrator.from_services(
            intent_service=intent_service,
            recipe_service=recipe_service,
        )
        return orchestrator.validate_and_extract(
            recipe_id=recipe_id,
            transcript_text=transcript_text,
            language=language,
            contributor_name=contributor_name,
        )
    except (AIProviderError, RecipeValidationError, ValueError):
        raise
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, RuntimeError) and (
            getattr(intent_service, "_provider", None) is None
            or getattr(recipe_service, "_provider", None) is None
            or "failed (" in str(exc)
        ):
            raise
        get_logger(__name__).warning(
            "Strands orchestrator fell back to direct recipe workflow for recipe_id=%s: %s",
            recipe_id,
            exc,
        )

    intent_result = intent_service.validate_transcript(
        transcript_text=transcript_text,
        language=language,
    )
    if not intent_result.is_recipe:
        return intent_result, None

    recipe = recipe_service.extract_recipe(
        recipe_id=recipe_id,
        transcript_text=transcript_text,
        language=language,
        contributor_name=contributor_name,
    )
    return intent_result, recipe


def populate_editor_session_state(
    recipe: Recipe,
    session_state: MutableMapping[str, Any] | None = None,
) -> None:
    """Store generated Recipe fields under per-recipe session state keys."""
    state = st.session_state if session_state is None else session_state
    prefix = f"{_EDITOR_KEY_PREFIX}{recipe.recipe_id}_"
    for key in list(state.keys()):
        if isinstance(key, str) and key.startswith(f"{prefix}secret_"):
            state.pop(key, None)

    state[f"{prefix}title"] = recipe.recipe_title
    state[f"{prefix}description"] = recipe.description or ""
    state[f"{prefix}contributor"] = recipe.contributor_name or ""
    state[f"{prefix}cuisine"] = recipe.cuisine or ""
    state[f"{prefix}category"] = recipe.category or ""
    state[f"{prefix}prep_time"] = recipe.preparation_time or ""
    state[f"{prefix}cook_time"] = recipe.cooking_time or ""
    state[f"{prefix}servings"] = recipe.servings or ""
    state[f"{prefix}steps"] = steps_to_text(recipe.preparation_steps)
    state[f"{prefix}ingredients"] = ingredients_to_rows(recipe.ingredients)

    secret_ids: list[str] = []
    for idx, tip in enumerate(recipe.family_secrets):
        tip_id = f"tip_{idx}"
        secret_ids.append(tip_id)
        state[f"{prefix}secret_text_{tip_id}"] = tip
    state[f"{prefix}secret_ids"] = secret_ids
    state[f"{prefix}secret_counter"] = len(secret_ids)


def add_family_secret(
    recipe_id: str,
    tip_text: str,
    session_state: MutableMapping[str, Any] | None = None,
) -> bool:
    """Append a separate family secret or special tip without altering its wording."""
    cleaned = (tip_text or "").strip()
    if not cleaned:
        return False

    state = st.session_state if session_state is None else session_state
    prefix = f"{_EDITOR_KEY_PREFIX}{recipe_id}_"
    secret_ids: list[str] = list(state.get(f"{prefix}secret_ids", []))
    counter = int(state.get(f"{prefix}secret_counter", len(secret_ids)))
    tip_id = f"tip_{counter}"
    secret_ids.append(tip_id)
    state[f"{prefix}secret_ids"] = secret_ids
    state[f"{prefix}secret_text_{tip_id}"] = cleaned
    state[f"{prefix}secret_counter"] = counter + 1
    return True


def remove_family_secret(
    recipe_id: str,
    tip_id: str,
    session_state: MutableMapping[str, Any] | None = None,
) -> None:
    """Remove a single tip from the editor without affecting other tips, steps, or ingredients."""
    state = st.session_state if session_state is None else session_state
    prefix = f"{_EDITOR_KEY_PREFIX}{recipe_id}_"
    secret_ids: list[str] = list(state.get(f"{prefix}secret_ids", []))
    state[f"{prefix}secret_ids"] = [item for item in secret_ids if item != tip_id]
    state.pop(f"{prefix}secret_text_{tip_id}", None)


def collect_family_secrets(
    recipe_id: str,
    session_state: MutableMapping[str, Any] | None = None,
) -> list[str]:
    """Read current family secrets in order while skipping blank entries."""
    state = st.session_state if session_state is None else session_state
    prefix = f"{_EDITOR_KEY_PREFIX}{recipe_id}_"
    secret_ids: list[str] = list(state.get(f"{prefix}secret_ids", []))
    collected: list[str] = []
    for tip_id in secret_ids:
        raw = state.get(f"{prefix}secret_text_{tip_id}", "")
        cleaned = str(raw or "").strip()
        if cleaned:
            collected.append(cleaned)
    return collected


def build_edited_recipe_dict(
    *,
    recipe_title: str,
    description: str,
    contributor_name: str,
    cuisine: str,
    category: str,
    preparation_time: str,
    cooking_time: str,
    servings: str,
    ingredient_rows: Any,
    steps_text: str,
    family_secrets: list[str] | None = None,
) -> dict[str, Any]:
    """Assemble an edited recipe dictionary with empty optional values kept as None."""
    return {
        "recipe_title": recipe_title.strip(),
        "description": _empty_to_none(description),
        "contributor_name": _empty_to_none(contributor_name),
        "cuisine": _empty_to_none(cuisine),
        "category": _empty_to_none(category),
        "preparation_time": _empty_to_none(preparation_time),
        "cooking_time": _empty_to_none(cooking_time),
        "servings": _empty_to_none(servings),
        "ingredients": rows_to_ingredients(ingredient_rows),
        "preparation_steps": text_to_steps(steps_text),
        "family_secrets": [tip.strip() for tip in (family_secrets or []) if tip and tip.strip()],
    }


def save_final_recipe_to_s3(
    *,
    config: AppConfig,
    edited_data: dict[str, Any],
    recipe_id: str,
    language: str,
    source_transcript: str,
    provider_name: str,
    model_name: str,
    audio_s3_key: str | None = None,
    raw_transcript_s3_key: str | None = None,
    corrected_transcript_s3_key: str | None = None,
    photo_s3_keys: list[str] | tuple[str, ...] | None = None,
    photo_categories: dict[str, str | None] | None = None,
) -> tuple[Recipe, JsonUploadResult, dict[str, Any]]:
    """Validate edited recipe fields and store finalized JSON at recipes/<recipe_id>/recipe.json."""
    validated_recipe = Recipe.from_dict(
        edited_data,
        recipe_id=recipe_id,
        language=language,
        source_transcript=source_transcript,
        contributor_name=_empty_to_none(edited_data.get("contributor_name")),
    )
    recipe_key = build_recipe_s3_key(recipe_id)
    payload = build_recipe_s3_payload(
        validated_recipe,
        provider=provider_name,
        model=model_name,
        audio_s3_key=audio_s3_key,
        raw_transcript_s3_key=raw_transcript_s3_key,
        corrected_transcript_s3_key=corrected_transcript_s3_key,
        photo_s3_keys=photo_s3_keys,
        photo_categories=photo_categories,
    )
    s3_service = S3StorageService.from_config(config)
    json_upload = s3_service.upload_json_object(
        recipe_id=recipe_id,
        s3_key=recipe_key,
        payload=payload,
    )
    return validated_recipe, json_upload, payload


@dataclass(frozen=True)
class StagedPhoto:
    """Validated recipe photo ready for preview or private S3 upload."""

    filename: str
    data: bytes
    content_type: str | None
    sha256: str
    selection_id: str
    category: str | None = None


def prepare_staged_photos(
    uploaded_files: list[Any] | None,
    removed_ids: set[str] | None = None,
    *,
    categories: dict[str, str | None] | None = None,
    max_size_mb: int = DEFAULT_MAX_PHOTO_SIZE_MB,
) -> tuple[list[StagedPhoto], list[str]]:
    """Validate, deduplicate, and filter staged photo uploads prior to S3 upload."""
    if not uploaded_files:
        return [], []

    removed = removed_ids or set()
    category_lookup = categories or {}
    staged: list[StagedPhoto] = []
    errors: list[str] = []
    seen_hashes: set[str] = set()

    for uploaded in uploaded_files:
        filename = str(getattr(uploaded, "name", "") or "").strip()
        raw_bytes = uploaded.getvalue()
        content_type = getattr(uploaded, "type", None)
        digest = hashlib.sha256(raw_bytes).hexdigest()
        selection_id = f"{filename}:{digest[:12]}"

        if selection_id in removed:
            continue

        try:
            validate_image_file(
                filename,
                len(raw_bytes),
                content_type=content_type,
                max_size_mb=max_size_mb,
            )
        except ValueError as exc:
            errors.append(str(exc))
            continue

        if digest in seen_hashes:
            continue
        seen_hashes.add(digest)

        staged.append(
            StagedPhoto(
                filename=filename,
                data=raw_bytes,
                content_type=content_type,
                sha256=digest,
                selection_id=selection_id,
                category=normalize_photo_category(category_lookup.get(selection_id)),
            )
        )

    return staged, errors


def collect_photo_categories_by_key(
    staged_photos: list[StagedPhoto],
    uploaded_cache: MutableMapping[str, PhotoUploadResult],
    category_overrides: dict[str, str | None] | None = None,
) -> dict[str, str]:
    """Map uploaded photo S3 keys to their optional normalized user category."""
    categories: dict[str, str] = {}
    overrides = category_overrides or {}
    for photo in staged_photos:
        uploaded = uploaded_cache.get(photo.sha256)
        if uploaded is None:
            continue
        raw_category = overrides.get(photo.selection_id, photo.category)
        normalized = normalize_photo_category(raw_category)
        if normalized is not None:
            categories[uploaded.s3_key] = normalized
    return categories


def remove_editor_photo(
    *,
    photo: StagedPhoto,
    recipe_id: str,
    config: AppConfig,
    removed_ids: set[str],
    uploaded_cache: MutableMapping[str, PhotoUploadResult],
    session_state: MutableMapping[str, Any] | None = None,
) -> None:
    """Remove a staged or already-uploaded photo after explicit confirmation without touching other S3 objects."""
    state = st.session_state if session_state is None else session_state
    cached = uploaded_cache.get(photo.sha256)
    expected_prefix = f"photos/{recipe_id.strip()}/"
    if cached is not None:
        if not cached.s3_key.startswith(expected_prefix):
            raise ValueError(
                "Refused to delete S3 object outside this recipe's photos/ prefix."
            )
        s3_service = S3StorageService.from_config(config)
        saved_payload = state.get("m3_saved_recipe_payload")
        if isinstance(saved_payload, dict) and isinstance(saved_payload.get("metadata"), dict):
            meta = dict(saved_payload["metadata"])
            existing_keys = [
                str(k) for k in meta.get("photo_s3_keys", []) if str(k) != cached.s3_key
            ]
            raw_cats = meta.get("photo_categories")
            if not isinstance(raw_cats, dict):
                raw_cats = meta.get("photo_labels") or {}
            existing_categories = {
                str(k): str(v)
                for k, v in raw_cats.items()
                if str(k) != cached.s3_key and str(k) in existing_keys
            }
            meta["photo_s3_keys"] = existing_keys
            meta.pop("photo_labels", None)
            if existing_categories:
                meta["photo_categories"] = existing_categories
            else:
                meta.pop("photo_categories", None)
            updated_payload = dict(saved_payload)
            updated_payload["metadata"] = meta
            s3_service.upload_json_object(
                recipe_id=recipe_id,
                s3_key=build_recipe_s3_key(recipe_id),
                payload=updated_payload,
            )
            state["m3_saved_recipe_payload"] = updated_payload
            state.pop("m4_library_result", None)
            state.pop("m4_detail_assets", None)
            state.pop("m6_pdf_exports", None)

        s3_service.delete_object(cached.s3_key)
        uploaded_cache.pop(photo.sha256, None)

    removed_ids.add(photo.selection_id)


def upload_recipe_photos_with_tracking(
    *,
    s3_service: S3StorageService,
    recipe_id: str,
    staged_photos: list[StagedPhoto],
    uploaded_cache: MutableMapping[str, PhotoUploadResult] | None = None,
) -> tuple[list[str], list[tuple[str, PhotoUploadResult]]]:
    """Upload staged photos to S3 once per hash, returning all keys plus newly uploaded pairs."""
    photo_keys: list[str] = []
    newly_uploaded: list[tuple[str, PhotoUploadResult]] = []
    for photo in staged_photos:
        if uploaded_cache is not None and photo.sha256 in uploaded_cache:
            photo_keys.append(uploaded_cache[photo.sha256].s3_key)
            continue

        uploaded_res = s3_service.upload_photo_bytes(
            data=photo.data,
            filename=photo.filename,
            recipe_id=recipe_id,
            content_type=photo.content_type,
        )
        if uploaded_cache is not None:
            uploaded_cache[photo.sha256] = uploaded_res
        photo_keys.append(uploaded_res.s3_key)
        newly_uploaded.append((photo.sha256, uploaded_res))
    return photo_keys, newly_uploaded


def upload_recipe_photos(
    *,
    s3_service: S3StorageService,
    recipe_id: str,
    staged_photos: list[StagedPhoto],
    uploaded_cache: MutableMapping[str, PhotoUploadResult] | None = None,
) -> list[str]:
    """Upload staged photos privately to S3 once per content hash and return S3 keys."""
    photo_keys, _ = upload_recipe_photos_with_tracking(
        s3_service=s3_service,
        recipe_id=recipe_id,
        staged_photos=staged_photos,
        uploaded_cache=uploaded_cache,
    )
    return photo_keys


def cleanup_orphaned_photos(
    *,
    s3_service: S3StorageService,
    newly_uploaded: list[tuple[str, PhotoUploadResult]],
    recipe_id: str,
    protected_keys: set[str] | tuple[str, ...] = (),
    uploaded_cache: MutableMapping[str, PhotoUploadResult] | None = None,
) -> tuple[list[str], list[str]]:
    """Safely delete only photos uploaded during a failed save without touching existing photos."""
    logger = get_logger(__name__)
    expected_prefix = f"photos/{recipe_id.strip()}/"
    protected = {str(k).strip() for k in protected_keys if str(k).strip()}
    deleted_keys: list[str] = []
    failed_keys: list[str] = []

    for sha_digest, upload_res in newly_uploaded:
        key = upload_res.s3_key
        if not key.startswith(expected_prefix) or key in protected:
            logger.warning("Skipping cleanup for protected or out-of-scope key '%s'.", key)
            continue
        try:
            s3_service.delete_object(key)
            deleted_keys.append(key)
            if uploaded_cache is not None:
                uploaded_cache.pop(sha_digest, None)
        except Exception as cleanup_exc:  # noqa: BLE001
            logger.warning("Failed to clean up orphaned photo '%s': %s", key, cleanup_exc)
            failed_keys.append(key)

    return deleted_keys, failed_keys


def save_recipe_with_photos_to_s3(
    *,
    config: AppConfig,
    edited_data: dict[str, Any],
    recipe_id: str,
    language: str,
    source_transcript: str,
    provider_name: str,
    model_name: str,
    staged_photos: list[StagedPhoto],
    uploaded_cache: MutableMapping[str, PhotoUploadResult] | None = None,
    selected_categories: dict[str, str | None] | None = None,
    existing_saved_payload: dict[str, Any] | None = None,
    audio_s3_key: str | None = None,
    raw_transcript_s3_key: str | None = None,
    corrected_transcript_s3_key: str | None = None,
) -> tuple[Recipe, JsonUploadResult, dict[str, Any]]:
    """Upload staged photos and save recipe JSON, rolling back newly uploaded photos on failure."""
    protected_keys: set[str] = set()
    if isinstance(existing_saved_payload, dict) and isinstance(existing_saved_payload.get("metadata"), dict):
        for existing_key in existing_saved_payload["metadata"].get("photo_s3_keys", []):
            if str(existing_key).strip():
                protected_keys.add(str(existing_key).strip())
    if uploaded_cache is not None:
        for cached_res in uploaded_cache.values():
            protected_keys.add(cached_res.s3_key)

    photo_keys: list[str] = []
    photo_categories: dict[str, str] = {}
    newly_uploaded: list[tuple[str, PhotoUploadResult]] = []
    s3_service: S3StorageService | None = None

    if staged_photos:
        s3_service = S3StorageService.from_config(config)
        photo_keys, newly_uploaded = upload_recipe_photos_with_tracking(
            s3_service=s3_service,
            recipe_id=recipe_id,
            staged_photos=staged_photos,
            uploaded_cache=uploaded_cache,
        )
        if uploaded_cache is not None:
            photo_categories = collect_photo_categories_by_key(
                staged_photos,
                uploaded_cache,
                category_overrides=selected_categories,
            )

    try:
        return save_final_recipe_to_s3(
            config=config,
            edited_data=edited_data,
            recipe_id=recipe_id,
            language=language,
            source_transcript=source_transcript,
            provider_name=provider_name,
            model_name=model_name,
            audio_s3_key=audio_s3_key,
            raw_transcript_s3_key=raw_transcript_s3_key,
            corrected_transcript_s3_key=corrected_transcript_s3_key,
            photo_s3_keys=photo_keys,
            photo_categories=photo_categories,
        )
    except Exception:
        if s3_service is not None and newly_uploaded:
            cleanup_orphaned_photos(
                s3_service=s3_service,
                newly_uploaded=newly_uploaded,
                recipe_id=recipe_id,
                protected_keys=protected_keys,
                uploaded_cache=uploaded_cache,
            )
        raise


def _run_recipe_generation(
    *,
    config: AppConfig,
    recipe_id: str,
    language: str,
    transcript_text: str,
    contributor_name: str | None,
) -> None:
    """Validate recipe intent first, then extract and load structured fields if RECIPE."""
    logger = get_logger(__name__)
    try:
        with st.spinner("Preparing your recipe..."):
            intent_service = build_intent_service_from_config(config)
            recipe_service, provider_name, model_name = build_recipe_service_from_config(config)
            intent_result, recipe = validate_and_extract_recipe(
                intent_service=intent_service,
                recipe_service=recipe_service,
                recipe_id=recipe_id,
                transcript_text=transcript_text,
                language=language,
                contributor_name=contributor_name,
            )

        st.session_state["m3_intent_result"] = intent_result
        st.session_state["m3_intent_recipe_id"] = recipe_id
        st.session_state.pop("m3_saved_recipe_s3_result", None)
        st.session_state.pop("m3_saved_recipe_payload", None)

        if recipe is None:
            st.session_state.pop("m3_recipe_result", None)
            return

        st.session_state["m3_recipe_result"] = recipe
        st.session_state["m3_recipe_provider"] = provider_name
        st.session_state["m3_recipe_model"] = model_name
        populate_editor_session_state(recipe)
    except (AIProviderError, RecipeValidationError, ValueError) as exc:
        logger.warning("Recipe validation/generation failed: %s", exc)
        st.error(str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unexpected error during recipe validation/generation")
        st.error("We couldn't prepare your recipe right now. Please try again.")


def render_recipe_editor_view(config: AppConfig) -> None:
    """Render Step 4 UI: structured recipe generation, editing, and saving."""
    transcript: TranscriptionResult | None = st.session_state.get("m2_transcript_result")
    if transcript is None:
        return

    recipe_id = transcript.recipe_id
    input_text, source_label = resolve_recipe_input_transcript(recipe_id)
    if not input_text:
        return

    st.divider()
    st.subheader("4. Create & Edit Recipe")
    st.caption(
        "Turns your spoken transcript into a structured family recipe. "
        "Anything not mentioned stays blank until you fill it in."
    )

    if source_label == "Original Raw Transcript":
        st.info(
            "Tip: If you edited your notes above, click **Save Corrected Transcript** first so your edits are saved too."
        )

    contributor_input_key = f"{_EDITOR_KEY_PREFIX}{recipe_id}_gen_contributor"
    contributor_default = st.text_input(
        "Family Contributor Name (Optional)",
        key=contributor_input_key,
        placeholder="e.g., Dadi, Nani, Maa",
        help="Add who shared this recipe so the family knows whose version it is.",
    )

    if st.button("Generate Recipe", type="primary", use_container_width=True):
        resolved_lang = resolve_recipe_language(
            transcript.selected_language_code,
            transcript.detected_language,
        )
        _run_recipe_generation(
            config=config,
            recipe_id=recipe_id,
            language=resolved_lang,
            transcript_text=input_text,
            contributor_name=_empty_to_none(contributor_default),
        )

    intent_result: RecipeIntentResult | None = st.session_state.get("m3_intent_result")
    intent_recipe_id = st.session_state.get("m3_intent_recipe_id")
    if intent_result is not None and intent_recipe_id == recipe_id:
        if intent_result.intent == "NOT_RECIPE":
            st.error(
                f"This recording doesn't sound like a recipe yet: {intent_result.explanation} "
                "Your recording and transcript are still saved if you'd like to try again."
            )
        elif intent_result.intent == "UNCERTAIN":
            st.warning(
                f"Need a little more recipe detail: {intent_result.explanation} "
                "Try editing the transcript above and clicking **Generate Recipe** again."
            )

    generated: Recipe | None = st.session_state.get("m3_recipe_result")
    if generated is None or generated.recipe_id != recipe_id:
        return

    prefix = f"{_EDITOR_KEY_PREFIX}{recipe_id}_"
    if f"{prefix}title" not in st.session_state:
        populate_editor_session_state(generated)

    st.success("Your recipe is ready! Review and edit any details below before saving.")

    col_left, col_right = st.columns(2)
    with col_left:
        recipe_title = st.text_input("Recipe Title *", key=f"{prefix}title")
        cuisine = st.text_input("Cuisine (Optional)", key=f"{prefix}cuisine", placeholder="e.g., North Indian")
        prep_time = st.text_input(
            "Preparation Time (Optional)",
            key=f"{prefix}prep_time",
            placeholder="Leave blank if not mentioned",
        )
        servings = st.text_input(
            "Servings (Optional)",
            key=f"{prefix}servings",
            placeholder="Leave blank if not mentioned",
        )

    with col_right:
        contributor = st.text_input("Contributor Name (Optional)", key=f"{prefix}contributor")
        category = st.text_input(
            "Category (Optional)",
            key=f"{prefix}category",
            placeholder="e.g., Breakfast, Dessert, Main Course",
        )
        cook_time = st.text_input(
            "Cooking Time (Optional)",
            key=f"{prefix}cook_time",
            placeholder="Leave blank if not mentioned",
        )
        st.text_input("Language", value=generated.language, disabled=True)

    description = st.text_area(
        "Description / Family Story (Optional)",
        key=f"{prefix}description",
        height=100,
    )

    st.markdown(
        "**Ingredients** *(traditional amounts like `thoda sa`, `ek mutthi`, `swaad anusaar`, and "
        "`andaaz se` are kept just as spoken)*"
    )
    edited_ingredients = st.data_editor(
        st.session_state[f"{prefix}ingredients"],
        key=f"{prefix}ingredients_table",
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "name": st.column_config.TextColumn("Ingredient Name *", required=True),
            "quantity": st.column_config.TextColumn("Quantity"),
            "unit": st.column_config.TextColumn("Unit"),
            "notes": st.column_config.TextColumn("Notes (e.g., andaaz se, swaad anusaar, chopped)"),
            "type": st.column_config.TextColumn("Measurement Type", disabled=True),
        },
    )

    steps_text = st.text_area(
        "Preparation Steps * (one step per line)",
        key=f"{prefix}steps",
        height=200,
    )

    with st.expander("View Original Spoken Transcript"):
        st.text_area(
            "Original Spoken Transcript",
            value=generated.source_transcript,
            height=120,
            disabled=True,
        )

    st.divider()
    st.markdown("### Family Secrets & Special Tips (Optional)")
    st.caption(
        "Preserve special cues like when the masala smells cooked or how soft the dough should feel. "
        "These stay separate from ingredients and cooking steps."
    )
    st.session_state.setdefault(f"{prefix}secret_ids", [])
    st.session_state.setdefault(f"{prefix}secret_counter", 0)
    secret_ids: list[str] = list(st.session_state[f"{prefix}secret_ids"])

    for idx, tip_id in enumerate(secret_ids, start=1):
        tip_col, rm_col = st.columns([5, 1], vertical_alignment="bottom")
        with tip_col:
            st.text_input(
                f"Tip {idx}",
                key=f"{prefix}secret_text_{tip_id}",
                placeholder="e.g., Don't add the potatoes until the masala smells cooked.",
            )
        with rm_col:
            st.button(
                "Remove",
                key=f"{prefix}rm_secret_{tip_id}",
                use_container_width=True,
                on_click=remove_family_secret,
                args=(recipe_id, tip_id),
            )

    new_tip_key = f"{prefix}new_secret_input"
    clear_tip_flag = f"{prefix}clear_new_secret"
    if st.session_state.pop(clear_tip_flag, False):
        st.session_state[new_tip_key] = ""

    add_col1, add_col2 = st.columns([4, 1], vertical_alignment="bottom")
    with add_col1:
        new_tip_value = st.text_input(
            "Add a family secret or special tip",
            key=new_tip_key,
            placeholder="e.g., The dough should feel soft, not sticky.",
        )
    with add_col2:
        if st.button("Add Tip", key=f"{prefix}add_secret_btn", use_container_width=True):
            if add_family_secret(recipe_id, new_tip_value):
                st.session_state[clear_tip_flag] = True
                st.rerun()
            else:
                st.warning("Write a short tip before clicking Add Tip.")

    st.divider()
    st.markdown("### Add Family Recipe Photos (Optional)")
    st.caption(
        "Optionally attach photos (JPEG, PNG, or WebP) and pick an optional category "
        "(Final Dish, Ingredients, Spices, or Other)."
    )
    accepted_image_types = [ext.lstrip(".") for ext in SUPPORTED_IMAGE_EXTENSIONS]
    uploaded_photos = st.file_uploader(
        "Upload family recipe photos",
        type=accepted_image_types,
        accept_multiple_files=True,
        key=f"{prefix}photo_uploader",
        help="You can add photos now or save the recipe without any.",
    )
    removed_ids: set[str] = st.session_state.setdefault(f"{prefix}removed_photo_ids", set())
    uploaded_cache: dict[str, PhotoUploadResult] = st.session_state.setdefault(
        f"{prefix}uploaded_photos_cache",
        {},
    )
    staged_photos, photo_errors = prepare_staged_photos(uploaded_photos, removed_ids=removed_ids)

    for err in photo_errors:
        st.error(err)

    selected_categories: dict[str, str | None] = {}
    pending_rm_key = f"{prefix}pending_remove_photo"
    pending_remove_id: str | None = st.session_state.get(pending_rm_key)

    if staged_photos:
        st.caption(f"Ready to attach {len(staged_photos)} photo(s):")
        for idx in range(0, len(staged_photos), 3):
            cols = st.columns(3)
            for offset in range(3):
                if idx + offset >= len(staged_photos):
                    break
                photo = staged_photos[idx + offset]
                with cols[offset]:
                    st.image(
                        photo.data,
                        caption=f"{photo.filename} ({len(photo.data) / 1024:.1f} KB)",
                        use_container_width=True,
                    )
                    chosen_category = st.selectbox(
                        "Photo category (optional)",
                        options=("", *PHOTO_CATEGORIES),
                        format_func=lambda v: v or "None (Optional)",
                        key=f"{prefix}photo_cat_{photo.selection_id}",
                    )
                    selected_categories[photo.selection_id] = normalize_photo_category(chosen_category)

                    if pending_remove_id == photo.selection_id:
                        st.warning(f"Confirm removal of `{photo.filename}` from this recipe?")
                        c_col1, c_col2 = st.columns(2)
                        with c_col1:
                            if st.button(
                                "Confirm Remove",
                                key=f"{prefix}confirm_rm_{photo.selection_id}",
                                type="primary",
                                use_container_width=True,
                            ):
                                try:
                                    remove_editor_photo(
                                        photo=photo,
                                        recipe_id=recipe_id,
                                        config=config,
                                        removed_ids=removed_ids,
                                        uploaded_cache=uploaded_cache,
                                    )
                                    st.session_state.pop(pending_rm_key, None)
                                    st.rerun()
                                except (ValueError, RuntimeError) as exc:
                                    st.error(f"Could not remove photo: {exc}")
                        with c_col2:
                            if st.button(
                                "Cancel",
                                key=f"{prefix}cancel_rm_{photo.selection_id}",
                                use_container_width=True,
                            ):
                                st.session_state.pop(pending_rm_key, None)
                                st.rerun()
                    elif st.button("Remove", key=f"{prefix}rm_photo_{photo.selection_id}", use_container_width=True):
                        st.session_state[pending_rm_key] = photo.selection_id
                        st.rerun()

    if removed_ids and uploaded_photos:
        if st.button("Restore Removed Photos", key=f"{prefix}restore_photos"):
            removed_ids.clear()
            st.session_state.pop(pending_rm_key, None)
            st.rerun()

    if st.button("Save Family Recipe", type="primary", use_container_width=True):
        if photo_errors:
            st.error("Please fix or remove invalid/oversized image files before saving.")
            return

        upload_result: AudioUploadResult | None = st.session_state.get("m1_upload_result")
        raw_s3: JsonUploadResult | None = st.session_state.get("m2_transcript_s3_result")
        corrected_s3: JsonUploadResult | None = st.session_state.get("m2_corrected_s3_result")
        provider_name = str(st.session_state.get("m3_recipe_provider", _RECIPE_PROVIDER_NAME))
        model_name = str(st.session_state.get("m3_recipe_model", config.gemini_recipe_model))

        edited_data = build_edited_recipe_dict(
            recipe_title=recipe_title,
            description=description,
            contributor_name=contributor,
            cuisine=cuisine,
            category=category,
            preparation_time=prep_time,
            cooking_time=cook_time,
            servings=servings,
            ingredient_rows=edited_ingredients,
            steps_text=steps_text,
            family_secrets=collect_family_secrets(recipe_id),
        )
        try:
            saved_recipe, saved_upload, saved_payload = save_recipe_with_photos_to_s3(
                config=config,
                edited_data=edited_data,
                recipe_id=recipe_id,
                language=generated.language,
                source_transcript=generated.source_transcript,
                provider_name=provider_name,
                model_name=model_name,
                staged_photos=staged_photos,
                uploaded_cache=uploaded_cache,
                selected_categories=selected_categories,
                existing_saved_payload=st.session_state.get("m3_saved_recipe_payload"),
                audio_s3_key=upload_result.s3_key if upload_result else transcript.audio_s3_key,
                raw_transcript_s3_key=raw_s3.s3_key if raw_s3 else None,
                corrected_transcript_s3_key=corrected_s3.s3_key if corrected_s3 else None,
            )
            st.session_state["m3_recipe_result"] = saved_recipe
            st.session_state["m3_saved_recipe_s3_result"] = saved_upload
            st.session_state["m3_saved_recipe_payload"] = saved_payload
            st.session_state.pop("m4_library_result", None)
        except (RecipeValidationError, ValueError) as exc:
            get_logger(__name__).warning("Recipe validation error during save: %s", exc)
            st.error(str(exc))
        except S3StorageError as exc:
            get_logger(__name__).warning("Storage error saving finalized recipe (%s, code=%s): %s", type(exc).__name__, exc.code, exc)
            st.error(format_user_friendly_s3_error(exc, "We couldn't save your family recipe right now. Please try again."))
        except RuntimeError as exc:
            get_logger(__name__).warning("Could not save finalized recipe: %s", exc)
            st.error("We couldn't save your family recipe right now. Please try again.")
        except Exception as exc:  # noqa: BLE001
            get_logger(__name__).exception("Unexpected error saving recipe JSON")
            st.error("We couldn't save your family recipe right now. Please try again.")

    saved_s3_result: JsonUploadResult | None = st.session_state.get("m3_saved_recipe_s3_result")
    saved_payload: dict[str, Any] | None = st.session_state.get("m3_saved_recipe_payload")
    if saved_s3_result is not None and saved_payload is not None:
        st.success("Your family recipe has been saved! You can view it anytime in My Family Recipes.")
