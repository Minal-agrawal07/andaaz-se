"""Streamlit Recipe Library and Recipe Detail views (Milestone 4)."""

from __future__ import annotations

from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

import streamlit as st

from src.aws.s3_service import S3StorageError, S3StorageService, format_user_friendly_s3_error
from src.config import AppConfig
from src.logger import get_logger
from src.models import RecipeIngredient, RecipeValidationError
from src.services.library_service import (
    DEFAULT_PRESIGNED_TTL_SECONDS,
    RecipeDeleteResult,
    RecipeLibraryEntry,
    RecipeLibraryResult,
    RecipeLibraryService,
    RecipeMemoryAssets,
    RecipePhotoAsset,
    collect_filter_options,
    filter_recipes,
)
from src.services.recipe_card_service import PDF_MIME_TYPE, export_recipe_card_pdf
from src.ui.cook_view import (
    COOK_MODE_RECIPE_KEY,
    enter_cook_mode,
    exit_cook_mode,
    render_cook_mode_view,
)


def format_ingredient_line(ingredient: RecipeIngredient) -> str:
    """Format a structured ingredient cleanly without inventing missing quantities."""
    amount_parts = [part for part in (ingredient.quantity, ingredient.unit) if part]
    amount_text = " ".join(amount_parts)
    label = f"**{ingredient.name}**"
    if amount_text and ingredient.notes:
        return f"{label} — {amount_text} ({ingredient.notes})"
    if amount_text:
        return f"{label} — {amount_text}"
    if ingredient.notes:
        return f"{label} — _{ingredient.notes}_"
    return label


def build_recipe_card_meta(entry: RecipeLibraryEntry) -> dict[str, str]:
    """Build display-safe card metadata fields for a saved RecipeLibraryEntry."""
    recipe = entry.recipe
    desc = (recipe.description or "").strip()
    if len(desc) > 140:
        desc_preview = f"{desc[:137].rstrip()}..."
    else:
        desc_preview = desc

    return {
        "title": recipe.recipe_title,
        "contributor": recipe.contributor_name or "Not specified",
        "cuisine": recipe.cuisine or "Not specified",
        "category": recipe.category or "Not specified",
        "description_preview": desc_preview,
        "created_display": (entry.provenance.created_at_utc or "")[:10] or "Unknown date",
    }


def fetch_library_state(
    config: AppConfig,
    session_state: MutableMapping[str, Any] | None = None,
    *,
    force_refresh: bool = False,
) -> RecipeLibraryResult:
    """Load saved recipes from private S3 into session state cleanly."""
    state = st.session_state if session_state is None else session_state
    cached = state.get("m4_library_result")
    has_stale_provenance = cached is not None and any(
        not hasattr(item.provenance, "photo_categories")
        for item in getattr(cached, "entries", [])
    )
    if force_refresh or cached is None or has_stale_provenance:
        service = RecipeLibraryService.from_config(config)
        result = service.list_recipes()
        state["m4_library_result"] = result
        state.pop("m4_library_error", None)
    return state["m4_library_result"]


def load_detail_memories(
    config: AppConfig,
    entry: RecipeLibraryEntry,
    session_state: MutableMapping[str, Any] | None = None,
    *,
    refresh_audio: bool = False,
) -> RecipeMemoryAssets:
    """Retrieve presigned audio link and separate transcripts for the selected recipe."""
    state = st.session_state if session_state is None else session_state
    cache: dict[str, RecipeMemoryAssets] = state.setdefault("m4_detail_assets", {})
    cached = cache.get(entry.s3_key)
    has_stale_photos = cached is not None and any(
        not isinstance(photo, RecipePhotoAsset) or not hasattr(photo, "category")
        for photo in getattr(cached, "photos", ())
    )
    if refresh_audio or cached is None or has_stale_photos:
        service = RecipeLibraryService.from_config(config)
        cache[entry.s3_key] = service.load_memory_assets(
            entry,
            expires_in_seconds=DEFAULT_PRESIGNED_TTL_SECONDS,
        )
    return cache[entry.s3_key]


def _render_memory_preservation_section(
    config: AppConfig,
    entry: RecipeLibraryEntry,
    assets: RecipeMemoryAssets,
) -> None:
    """Render private audio playback and clearly separated raw vs corrected transcripts."""
    st.divider()
    st.subheader("Original Voice & Notes")

    st.markdown("**Original Audio Recording**")
    if assets.presigned_audio_url:
        st.caption("Listen to the original family recording below.")
        st.audio(
            assets.presigned_audio_url,
            format=assets.audio_content_type or "audio/wav",
        )
        if st.button("Reload Audio", key=f"m4_refresh_audio_{entry.recipe.recipe_id}"):
            load_detail_memories(config, entry, refresh_audio=True)
            st.rerun()
    elif assets.audio_error:
        st.warning("We couldn't load the audio recording right now.")
    else:
        st.info("No original audio file is linked to this saved recipe.")

    st.markdown("**Spoken Notes**")
    raw_col, corr_col = st.columns(2)

    with raw_col:
        st.markdown("**Original Words**")
        if assets.raw_transcript_error:
            st.warning("We couldn't load the original transcript file right now.")
            st.text_area(
                "Original Words",
                value=entry.recipe.source_transcript,
                height=180,
                disabled=True,
                key=f"m4_raw_fallback_{entry.recipe.recipe_id}",
            )
        elif assets.raw_transcript_text:
            st.text_area(
                "Original Words",
                value=assets.raw_transcript_text,
                height=180,
                disabled=True,
                label_visibility="collapsed",
                key=f"m4_raw_text_{entry.recipe.recipe_id}",
            )
        else:
            st.text_area(
                "Original Words",
                value=entry.recipe.source_transcript,
                height=180,
                disabled=True,
                label_visibility="collapsed",
                key=f"m4_raw_source_{entry.recipe.recipe_id}",
            )

    with corr_col:
        st.markdown("**Corrected Notes**")
        if assets.corrected_transcript_error:
            st.warning("We couldn't load your corrected notes right now.")
        elif assets.corrected_transcript_text:
            st.text_area(
                "Corrected Notes",
                value=assets.corrected_transcript_text,
                height=180,
                disabled=True,
                label_visibility="collapsed",
                key=f"m4_corr_text_{entry.recipe.recipe_id}",
            )
        else:
            st.info("No separate corrected notes were saved for this recipe.")


def _render_recipe_photos_section(
    config: AppConfig,
    entry: RecipeLibraryEntry,
    assets: RecipeMemoryAssets,
) -> None:
    """Display optional private recipe photos, optional categories, and confirmed photo removal."""
    if not assets.photos:
        return

    recipe_id = entry.recipe.recipe_id
    pending_key = f"m4_confirm_rm_photo_{recipe_id}"
    pending_s3_key: str | None = st.session_state.get(pending_key)

    st.markdown("### Family Recipe Photos")
    st.caption("Your family recipe photos are available here.")
    for idx in range(0, len(assets.photos), 3):
        cols = st.columns(3)
        for offset in range(3):
            if idx + offset >= len(assets.photos):
                break
            photo = assets.photos[idx + offset]
            filename = Path(photo.s3_key).name
            category_text = photo.category if photo.category else "Not specified"
            with cols[offset]:
                if photo.presigned_url:
                    st.image(photo.presigned_url, caption=filename, use_container_width=True)
                else:
                    st.warning(f"This photo (`{filename}`) isn't available right now.")
                st.caption(f"Category: {category_text}")

                if pending_s3_key == photo.s3_key:
                    st.warning(
                        f"Remove `{filename}` from this recipe? Your recipe text and voice recording will stay safe."
                    )
                    confirm_col, cancel_col = st.columns(2)
                    with confirm_col:
                        if st.button(
                            "Confirm Remove Photo",
                            key=f"m4_confirm_rm_btn_{recipe_id}_{idx}_{offset}",
                            type="primary",
                            use_container_width=True,
                        ):
                            try:
                                service = RecipeLibraryService.from_config(config)
                                service.remove_recipe_photo(entry, photo.s3_key)
                                st.session_state.pop(pending_key, None)
                                st.session_state.pop("m4_library_result", None)
                                detail_cache = st.session_state.get("m4_detail_assets")
                                if isinstance(detail_cache, dict):
                                    detail_cache.pop(entry.s3_key, None)
                                pdf_cache = st.session_state.get("m6_pdf_exports")
                                if isinstance(pdf_cache, dict):
                                    pdf_cache.pop(entry.s3_key, None)
                                st.rerun()
                            except S3StorageError as exc:
                                get_logger(__name__).warning("S3 photo removal failed for '%s' (%s): %s", photo.s3_key, type(exc).__name__, exc)
                                st.error(format_user_friendly_s3_error(exc, "Could not remove photo right now. Please try again."))
                            except (ValueError, FileNotFoundError, RuntimeError) as exc:
                                get_logger(__name__).warning("Photo removal failed for '%s': %s", photo.s3_key, exc)
                                st.error(f"Could not remove photo: {exc}")
                    with cancel_col:
                        if st.button(
                            "Cancel",
                            key=f"m4_cancel_rm_btn_{recipe_id}_{idx}_{offset}",
                            use_container_width=True,
                        ):
                            st.session_state.pop(pending_key, None)
                            st.rerun()
                else:
                    if st.button(
                        "Remove Photo",
                        key=f"m4_rm_photo_{recipe_id}_{idx}_{offset}",
                        use_container_width=True,
                    ):
                        st.session_state[pending_key] = photo.s3_key
                        st.rerun()


def render_recipe_detail_view(
    config: AppConfig,
    entry: RecipeLibraryEntry,
    assets: RecipeMemoryAssets,
) -> None:
    """Render full structured recipe details along with preserved audio and transcripts."""
    recipe = entry.recipe

    top_left_col, top_right_col = st.columns([2, 1], vertical_alignment="center")
    with top_left_col:
        if st.button("← Back to My Family Recipes", use_container_width=False):
            st.session_state.pop("m4_selected_recipe_key", None)
            exit_cook_mode()
            st.rerun()
    with top_right_col:
        if st.button(
            "Start Cooking",
            key=f"m4_start_cooking_{recipe.recipe_id}",
            type="primary",
            use_container_width=True,
        ):
            enter_cook_mode(entry.s3_key)
            st.rerun()

    st.subheader(recipe.recipe_title)

    meta_col1, meta_col2, meta_col3, meta_col4 = st.columns(4)
    meta_col1.metric("Contributor", recipe.contributor_name or "Not specified")
    meta_col2.metric("Cuisine", recipe.cuisine or "Not specified")
    meta_col3.metric("Category", recipe.category or "Not specified")
    meta_col4.metric("Language", recipe.language)

    time_col1, time_col2, time_col3 = st.columns(3)
    time_col1.metric("Preparation Time", recipe.preparation_time or "Not specified")
    time_col2.metric("Cooking Time", recipe.cooking_time or "Not specified")
    time_col3.metric("Servings", recipe.servings or "Not specified")

    st.markdown("### Family Story & Description")
    if recipe.description:
        st.info(recipe.description)
    else:
        st.caption("No family story or description recorded for this recipe.")

    st.markdown("### Ingredients")
    for ingredient in recipe.ingredients:
        line = format_ingredient_line(ingredient)
        if ingredient.quantity_kind == "approximate":
            st.markdown(f"- {line} · _Approx. (Andaaz)_")
        else:
            st.markdown(f"- {line}")

    st.markdown("### Preparation Steps")
    for step_num, step_text in enumerate(recipe.preparation_steps, start=1):
        st.markdown(f"{step_num}. {step_text}")

    if recipe.family_secrets:
        st.markdown("### Family Secrets & Special Tips")
        with st.container(border=True):
            for tip in recipe.family_secrets:
                st.markdown(f"- {tip}")

    st.divider()
    export_col1, export_col2 = st.columns([1, 2])
    with export_col1:
        if st.button(
            "Export Recipe as PDF",
            key=f"m6_export_pdf_{recipe.recipe_id}",
            use_container_width=True,
        ):
            try:
                with st.spinner("Creating your printable recipe card..."):
                    s3_service = S3StorageService.from_config(config) if config.s3_bucket_name else None
                    pdf_bytes, pdf_filename = export_recipe_card_pdf(
                        entry=entry,
                        s3_service=s3_service,
                    )
                pdf_cache: dict[str, tuple[bytes, str]] = st.session_state.setdefault("m6_pdf_exports", {})
                pdf_cache[entry.s3_key] = (pdf_bytes, pdf_filename)
            except (RecipeValidationError, ValueError, RuntimeError) as exc:
                get_logger(__name__).warning("PDF export failed for '%s': %s", recipe.recipe_id, exc)
                st.error("We couldn't create the PDF right now. Please try again.")
            except Exception as exc:  # noqa: BLE001
                get_logger(__name__).exception("Unexpected PDF export error for '%s'", recipe.recipe_id)
                st.error("We couldn't create the PDF right now. Please try again.")

    cached_pdf = st.session_state.get("m6_pdf_exports", {}).get(entry.s3_key)
    with export_col2:
        if cached_pdf is not None:
            pdf_bytes, pdf_filename = cached_pdf
            st.download_button(
                label=f"Download {pdf_filename}",
                data=pdf_bytes,
                file_name=pdf_filename,
                mime=PDF_MIME_TYPE,
                type="primary",
                key=f"m6_download_pdf_{recipe.recipe_id}",
                use_container_width=True,
            )

    _render_recipe_photos_section(config, entry, assets)
    _render_memory_preservation_section(config, entry, assets)
    _render_delete_recipe_section(config, entry, assets)


def _describe_deleted_item(s3_key: str) -> str:
    """Map an internal object key to a friendly, jargon-free label for the UI."""
    normalized = str(s3_key or "").strip()
    filename = normalized.rsplit("/", 1)[-1] if "/" in normalized else normalized
    if normalized.startswith("photos/"):
        return f"Recipe photo ({filename})"
    if normalized.startswith("audio/"):
        return f"Original voice recording ({filename})"
    if normalized.endswith("/corrected_transcript.json"):
        return "Edited recipe notes"
    if normalized.endswith("/transcript.json"):
        return "Original spoken notes"
    if normalized.startswith("recipes/"):
        return "Saved recipe details"
    return "Recipe file"


def _clear_recipe_caches_after_delete(recipe_s3_key: str, *, clear_selection: bool) -> None:
    """Invalidate cached library and detail session entries after deletion."""
    st.session_state.pop("m4_library_result", None)
    detail_assets = st.session_state.get("m4_detail_assets")
    if isinstance(detail_assets, dict):
        detail_assets.pop(recipe_s3_key, None)
    pdf_cache = st.session_state.get("m6_pdf_exports")
    if isinstance(pdf_cache, dict):
        pdf_cache.pop(recipe_s3_key, None)
    if clear_selection:
        st.session_state.pop("m4_selected_recipe_key", None)
        exit_cook_mode()


def _render_delete_recipe_section(
    config: AppConfig,
    entry: RecipeLibraryEntry,
    assets: RecipeMemoryAssets,
) -> None:
    """Render a subtle two-step confirmation flow to delete a single recipe."""
    recipe = entry.recipe
    confirm_key = f"m4_confirm_del_recipe_{recipe.recipe_id}"
    partial_error_key = f"m4_del_recipe_error_{recipe.recipe_id}"

    st.divider()
    action_col, _ = st.columns([1, 3])
    with action_col:
        if st.button(
            "Delete Recipe",
            key=f"m4_del_recipe_{recipe.recipe_id}",
            type="secondary",
            use_container_width=True,
        ):
            st.session_state[confirm_key] = True
            st.session_state.pop(partial_error_key, None)

    partial_result: RecipeDeleteResult | None = st.session_state.get(partial_error_key)
    if partial_result is not None and not partial_result.succeeded:
        removed_labels = [_describe_deleted_item(k) for k in partial_result.deleted_keys]
        remaining_labels = [_describe_deleted_item(k) for k in partial_result.remaining_keys]
        lines = [
            f"We couldn't finish deleting **{recipe.recipe_title}**, so your recipe is still listed here."
        ]
        if removed_labels:
            lines.append("Removed: " + ", ".join(removed_labels) + ".")
        if remaining_labels:
            lines.append("Still remaining: " + ", ".join(remaining_labels) + ".")
        lines.append("Please try deleting again in a moment.")
        st.error("\n\n".join(lines))

    if not st.session_state.get(confirm_key):
        return

    with st.container(border=True):
        st.warning(f"Permanently delete **{recipe.recipe_title}**?")
        st.caption(
            "This will permanently remove this recipe, its original voice recording, "
            "spoken notes, and any attached photos. Other recipes will not be affected, "
            "and this action cannot be undone."
        )
        yes_col, cancel_col, _ = st.columns([1.4, 1, 2])
        with yes_col:
            confirm_clicked = st.button(
                "Yes, Delete Permanently",
                key=f"m4_yes_del_recipe_{recipe.recipe_id}",
                type="primary",
                use_container_width=True,
            )
        with cancel_col:
            cancel_clicked = st.button(
                "Cancel",
                key=f"m4_cancel_del_recipe_{recipe.recipe_id}",
                use_container_width=True,
            )

    if cancel_clicked:
        st.session_state.pop(confirm_key, None)
        st.session_state.pop(partial_error_key, None)
        st.rerun()

    if not confirm_clicked:
        return

    try:
        with st.spinner(f"Deleting {recipe.recipe_title}..."):
            service = RecipeLibraryService.from_config(config)
            result = service.delete_recipe(entry, assets=assets)
    except ValueError as exc:
        get_logger(__name__).warning(
            "Blocked unsafe delete request for recipe '%s': %s",
            recipe.recipe_id,
            exc,
        )
        st.error("We couldn't verify this recipe safely, so nothing was deleted.")
        return
    except S3StorageError as exc:
        get_logger(__name__).warning(
            "S3 error deleting recipe '%s' (%s, code=%s): %s",
            recipe.recipe_id,
            type(exc).__name__,
            exc.code,
            exc,
        )
        st.error(format_user_friendly_s3_error(exc, "We couldn't delete this recipe right now. Please try again."))
        return
    except Exception as exc:  # noqa: BLE001
        get_logger(__name__).warning("Unexpected error deleting recipe '%s': %s", recipe.recipe_id, exc)
        st.error("We couldn't delete this recipe right now. Please try again.")
        return

    if result.succeeded:
        st.session_state.pop(confirm_key, None)
        st.session_state.pop(partial_error_key, None)
        _clear_recipe_caches_after_delete(entry.s3_key, clear_selection=True)
        st.session_state["m4_library_notice"] = (
            f"Deleted '{recipe.recipe_title}' from My Family Recipes."
        )
        st.rerun()

    # Partial failure: keep detail open if recipe metadata still remains, otherwise return cleanly.
    recipe_still_exists = entry.s3_key in result.remaining_keys
    _clear_recipe_caches_after_delete(entry.s3_key, clear_selection=not recipe_still_exists)
    if recipe_still_exists:
        st.session_state[partial_error_key] = result
        st.session_state.pop(confirm_key, None)
    else:
        st.session_state.pop(confirm_key, None)
        st.session_state.pop(partial_error_key, None)
        removed_labels = [_describe_deleted_item(k) for k in result.deleted_keys]
        remaining_labels = [_describe_deleted_item(k) for k in result.remaining_keys]
        st.session_state["m4_library_partial_notice"] = (
            f"Removed '{recipe.recipe_title}' from the recipe list, though some files could not be deleted "
            f"(removed: {', '.join(removed_labels) or 'none'}; still remaining: {', '.join(remaining_labels)})."
        )
    st.rerun()


def _render_recipe_cards(filtered_entries: list[RecipeLibraryEntry]) -> None:
    """Render clickable recipe cards in a responsive two-column grid."""
    for idx in range(0, len(filtered_entries), 2):
        cols = st.columns(2)
        for col_offset in range(2):
            if idx + col_offset >= len(filtered_entries):
                break
            entry = filtered_entries[idx + col_offset]
            meta = build_recipe_card_meta(entry)
            with cols[col_offset]:
                with st.container(border=True):
                    st.markdown(f"#### {meta['title']}")
                    st.caption(
                        f"**Contributor:** {meta['contributor']}  \n"
                        f"**Cuisine:** {meta['cuisine']} · **Category:** {meta['category']}"
                    )
                    if meta["description_preview"]:
                        st.write(meta["description_preview"])
                    if st.button(
                        "Open Recipe",
                        key=f"m4_open_{entry.recipe.recipe_id}_{entry.s3_key}",
                        use_container_width=True,
                        type="primary",
                    ):
                        st.session_state["m4_selected_recipe_key"] = entry.s3_key
                        st.rerun()


def render_library_view(config: AppConfig) -> None:
    """Render the Milestone 4 Recipe Library browser and selected Recipe Detail page."""
    header_col, refresh_col = st.columns([4, 1])
    with header_col:
        st.header("My Family Recipes")
        st.caption("Browse your family's recipes, stories, photos, and original voice recordings.")
    with refresh_col:
        refresh_clicked = st.button("Refresh", use_container_width=True, key="m4_refresh_library")

    if not st.session_state.get("m4_selected_recipe_key"):
        library_notice = st.session_state.pop("m4_library_notice", None)
        if library_notice:
            st.success(library_notice)
        partial_notice = st.session_state.pop("m4_library_partial_notice", None)
        if partial_notice:
            st.warning(partial_notice)

    if not config.s3_bucket_name:
        st.warning("Recipe storage is not set up yet. Please finish configuring your storage settings to browse saved recipes.")
        return

    try:
        with st.spinner("Loading your family recipes..."):
            library_result = fetch_library_state(config, force_refresh=refresh_clicked)
    except S3StorageError as exc:
        get_logger(__name__).warning("S3 error loading recipe library (%s, code=%s): %s", type(exc).__name__, exc.code, exc)
        st.error(format_user_friendly_s3_error(exc, "We couldn't load your recipes right now. Please try again."))
        return
    except Exception as exc:  # noqa: BLE001
        get_logger(__name__).warning("Failed to load recipe library from S3: %s", exc)
        st.error("We couldn't load your recipes right now. Please try again.")
        return

    selected_key: str | None = st.session_state.get("m4_selected_recipe_key")
    if selected_key:
        selected_entry = next(
            (item for item in library_result.entries if item.s3_key == selected_key),
            None,
        )
        if selected_entry is not None:
            try:
                with st.spinner("Opening recipe..."):
                    assets = load_detail_memories(config, selected_entry)
            except S3StorageError as exc:
                get_logger(__name__).warning("S3 error loading memory assets for '%s' (%s): %s", selected_key, type(exc).__name__, exc)
                st.error(format_user_friendly_s3_error(exc, "We couldn't open this recipe right now. Please try again."))
                return
            except Exception as exc:  # noqa: BLE001
                get_logger(__name__).warning("Failed to load memory assets for '%s': %s", selected_key, exc)
                st.error("We couldn't open this recipe right now. Please try again.")
                return
            if st.session_state.get(COOK_MODE_RECIPE_KEY) == selected_entry.s3_key:
                render_cook_mode_view(selected_entry, assets)
            else:
                render_recipe_detail_view(config, selected_entry, assets)
            return
        st.session_state.pop("m4_selected_recipe_key", None)
        exit_cook_mode()

    if library_result.errors:
        with st.expander(f"Some recipes couldn't be opened ({len(library_result.errors)})"):
            for err in library_result.errors:
                st.warning(f"{err.recipe_id or 'Saved item'}: {err.reason}")

    if not library_result.entries:
        st.info(
            "No saved family recipes found yet. "
            "Switch to **Add / Record Recipe** to record a recipe and save it for your family."
        )
        return

    cuisines, categories = collect_filter_options(library_result.entries)
    search_col, cuisine_col, category_col = st.columns([2, 1, 1])
    with search_col:
        search_query = st.text_input(
            "Search by title or contributor",
            placeholder="e.g., Khichdi, Aloo Paratha, Dadi...",
            key="m4_search_query",
        )
    with cuisine_col:
        selected_cuisine = st.selectbox("Cuisine", options=cuisines, key="m4_filter_cuisine")
    with category_col:
        selected_category = st.selectbox("Category", options=categories, key="m4_filter_category")

    filtered = filter_recipes(
        library_result.entries,
        search_query=search_query,
        cuisine=selected_cuisine,
        category=selected_category,
    )

    st.caption(f"Showing {len(filtered)} of {len(library_result.entries)} saved recipe(s).")
    if not filtered:
        st.info("No saved recipes match your current search or filter criteria.")
        return

    _render_recipe_cards(filtered)
