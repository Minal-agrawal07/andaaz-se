"""First-Time Cook Mode UI for Andaaz Se."""

from __future__ import annotations

import html
import re

import streamlit as st

from src.models import TRADITIONAL_APPROXIMATE_EXPRESSIONS
from src.services.library_service import RecipeLibraryEntry, RecipeMemoryAssets

COOK_MODE_RECIPE_KEY = "m4_cook_mode_recipe_key"
COOK_MODE_STEP_KEY = "m4_cook_step_idx"
COOK_MODE_COMPLETED_KEY = "m4_cook_completed"

_SORTED_EXPRESSIONS = sorted(TRADITIONAL_APPROXIMATE_EXPRESSIONS, key=len, reverse=True)
_EXPRESSION_PARTS = [
    rf"(?<![A-Za-z0-9_]){re.escape(expr)}(?![A-Za-z0-9_])"
    if expr.isascii()
    else re.escape(expr)
    for expr in _SORTED_EXPRESSIONS
]
_TRADITIONAL_HIGHLIGHT_RE = re.compile(
    "|".join(_EXPRESSION_PARTS),
    flags=re.IGNORECASE,
)

_COOK_VIEW_CSS = """
<style>
.andaaz-cook-step-card {
    background: rgba(255, 255, 255, 0.92);
    border: 1px solid #E5DDD0;
    border-left: 5px solid #D98272;
    border-radius: 16px;
    padding: 1.75rem 1.85rem;
    margin: 0.75rem 0 1.25rem 0;
    box-shadow: 0 8px 24px rgba(53, 59, 58, 0.05);
}

.andaaz-cook-step-label {
    font-family: 'DM Sans', 'Inter', sans-serif;
    font-size: 0.84rem;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: #5C6F68;
    margin: 0 0 0.65rem 0;
}

.andaaz-cook-step-text {
    font-family: 'DM Sans', 'Inter', sans-serif;
    font-size: 1.42rem;
    line-height: 1.68;
    color: #353B3A;
    margin: 0;
    font-weight: 400;
}

mark.andaaz-cook-highlight {
    background-color: #DCE8EA;
    color: #2B3332;
    padding: 0.1rem 0.42rem;
    border-radius: 6px;
    border-bottom: 2px solid #9EB6BC;
    font-weight: 600;
}

.andaaz-cook-complete-card {
    background: linear-gradient(135deg, rgba(220, 232, 234, 0.45), rgba(233, 223, 209, 0.5));
    border: 1px solid #CBD8DA;
    border-radius: 16px;
    padding: 1.75rem 1.85rem;
    margin: 0.75rem 0 1.25rem 0;
}

.andaaz-cook-complete-title {
    font-family: 'Playfair Display', 'Cormorant Garamond', Georgia, serif;
    font-size: 1.7rem;
    font-weight: 600;
    color: #353B3A;
    margin: 0 0 0.5rem 0;
}

.andaaz-cook-complete-body {
    font-family: 'DM Sans', 'Inter', sans-serif;
    font-size: 1.05rem;
    line-height: 1.6;
    color: #464D4C;
    margin: 0;
}

@media (max-width: 768px) {
    .andaaz-cook-step-card {
        padding: 1.25rem 1.15rem;
    }
    .andaaz-cook-step-text {
        font-size: 1.2rem;
        line-height: 1.6;
    }
}
</style>
"""


def enter_cook_mode(recipe_s3_key: str) -> None:
    """Initialize Cooking Mode session state starting at the first step."""
    st.session_state[COOK_MODE_RECIPE_KEY] = recipe_s3_key
    st.session_state[COOK_MODE_STEP_KEY] = 0
    st.session_state[COOK_MODE_COMPLETED_KEY] = False


def exit_cook_mode() -> None:
    """Clear Cooking Mode state while returning to recipe details or home."""
    st.session_state.pop(COOK_MODE_RECIPE_KEY, None)
    st.session_state.pop(COOK_MODE_STEP_KEY, None)
    st.session_state.pop(COOK_MODE_COMPLETED_KEY, None)


def clamp_cook_step_state(total_steps: int) -> tuple[int, bool]:
    """Ensure cook-mode step index and completion flag stay valid for a recipe."""
    if total_steps <= 0:
        st.session_state[COOK_MODE_STEP_KEY] = 0
        st.session_state[COOK_MODE_COMPLETED_KEY] = False
        return 0, False

    raw_idx = st.session_state.get(COOK_MODE_STEP_KEY, 0)
    try:
        step_idx = int(raw_idx)
    except (TypeError, ValueError):
        step_idx = 0
    step_idx = max(0, min(step_idx, total_steps - 1))
    completed = bool(st.session_state.get(COOK_MODE_COMPLETED_KEY, False))

    st.session_state[COOK_MODE_STEP_KEY] = step_idx
    st.session_state[COOK_MODE_COMPLETED_KEY] = completed
    return step_idx, completed


def step_previous(total_steps: int) -> None:
    """Move back one step or exit completion view back onto the final step."""
    step_idx, completed = clamp_cook_step_state(total_steps)
    if total_steps <= 0:
        return
    if completed:
        st.session_state[COOK_MODE_COMPLETED_KEY] = False
        st.session_state[COOK_MODE_STEP_KEY] = total_steps - 1
        return
    st.session_state[COOK_MODE_STEP_KEY] = max(0, step_idx - 1)


def step_next(total_steps: int) -> None:
    """Advance to the next step or mark the recipe complete after the final step."""
    step_idx, completed = clamp_cook_step_state(total_steps)
    if total_steps <= 0 or completed:
        return
    if step_idx >= total_steps - 1:
        st.session_state[COOK_MODE_COMPLETED_KEY] = True
    else:
        st.session_state[COOK_MODE_STEP_KEY] = step_idx + 1


def highlight_traditional_expressions(instruction: str) -> str:
    """Highlight traditional andaaz-se phrases with HTML <mark> without altering text."""
    text = str(instruction or "")
    if not text:
        return ""

    parts: list[str] = []
    last_end = 0
    for match in _TRADITIONAL_HIGHLIGHT_RE.finditer(text):
        start, end = match.span()
        if start > last_end:
            parts.append(html.escape(text[last_end:start]))
        matched_phrase = html.escape(match.group(0))
        parts.append(f'<mark class="andaaz-cook-highlight">{matched_phrase}</mark>')
        last_end = end

    if last_end < len(text):
        parts.append(html.escape(text[last_end:]))
    return "".join(parts)


def compute_cook_progress(step_idx: int, total_steps: int, *, completed: bool) -> float:
    """Return normalized [0.0, 1.0] progress value for the cooking progress bar."""
    if total_steps <= 0:
        return 0.0
    if completed:
        return 1.0
    clamped = max(0, min(step_idx, total_steps - 1))
    return (clamped + 1) / total_steps


def render_cook_mode_view(
    entry: RecipeLibraryEntry,
    assets: RecipeMemoryAssets,
) -> None:
    """Render distraction-free step-by-step Cooking Mode for a saved recipe."""
    st.markdown(_COOK_VIEW_CSS, unsafe_allow_html=True)
    recipe = entry.recipe

    if st.button("← Back to Recipe", key=f"cook_back_{recipe.recipe_id}", use_container_width=False):
        exit_cook_mode()
        st.rerun()

    st.caption("First-Time Cook Mode")
    st.subheader(recipe.recipe_title)
    if recipe.contributor_name:
        st.caption(f"Shared by {recipe.contributor_name}")

    steps = list(recipe.preparation_steps)
    total_steps = len(steps)

    if total_steps == 0:
        st.info("No cooking steps were saved for this recipe yet. Return to the recipe page to view ingredients and notes.")
        _render_cook_mode_extras(recipe.family_secrets, assets, recipe.recipe_id)
        return

    step_idx, completed = clamp_cook_step_state(total_steps)
    progress_value = compute_cook_progress(step_idx, total_steps, completed=completed)

    if completed:
        st.progress(1.0, text=f"All {total_steps} steps completed")
        st.markdown(
            (
                '<div class="andaaz-cook-complete-card">'
                '<p class="andaaz-cook-complete-title">You did it! Dish Ready</p>'
                '<p class="andaaz-cook-complete-body">'
                f"You've finished all {total_steps} steps for {html.escape(recipe.recipe_title)}. "
                "Serve warm and enjoy with your family."
                "</p>"
                "</div>"
            ),
            unsafe_allow_html=True,
        )

        done_col1, done_col2 = st.columns(2)
        with done_col1:
            if st.button("Cook Again", key=f"cook_again_{recipe.recipe_id}", use_container_width=True):
                st.session_state[COOK_MODE_STEP_KEY] = 0
                st.session_state[COOK_MODE_COMPLETED_KEY] = False
                st.rerun()
        with done_col2:
            if st.button(
                "Back to Recipe Details",
                key=f"cook_done_back_{recipe.recipe_id}",
                type="primary",
                use_container_width=True,
            ):
                exit_cook_mode()
                st.rerun()
    else:
        step_number = step_idx + 1
        st.progress(progress_value, text=f"Step {step_number} of {total_steps}")

        highlighted_html = highlight_traditional_expressions(steps[step_idx])
        st.markdown(
            (
                '<div class="andaaz-cook-step-card">'
                f'<p class="andaaz-cook-step-label">Step {step_number} of {total_steps}</p>'
                f'<p class="andaaz-cook-step-text">{highlighted_html}</p>'
                "</div>"
            ),
            unsafe_allow_html=True,
        )

        nav_col1, nav_col2 = st.columns(2)
        with nav_col1:
            if st.button(
                "← Previous",
                key=f"cook_prev_{recipe.recipe_id}",
                disabled=(step_idx == 0),
                use_container_width=True,
            ):
                step_previous(total_steps)
                st.rerun()
        with nav_col2:
            next_label = "Finish Recipe ✓" if step_idx == total_steps - 1 else "Next →"
            if st.button(
                next_label,
                key=f"cook_next_{recipe.recipe_id}",
                type="primary",
                use_container_width=True,
            ):
                step_next(total_steps)
                st.rerun()

    _render_cook_mode_extras(recipe.family_secrets, assets, recipe.recipe_id)


def _render_cook_mode_extras(
    family_secrets: list[str],
    assets: RecipeMemoryAssets,
    recipe_id: str,
) -> None:
    """Render Family Secrets and Listen to Original Voice cleanly outside the active step."""
    has_secrets = bool(family_secrets)
    has_audio = bool(assets.presigned_audio_url)
    if not has_secrets and not has_audio:
        return

    st.divider()

    if has_secrets:
        st.markdown("### Family Secrets & Special Tips")
        with st.container(border=True):
            for tip in family_secrets:
                st.markdown(f"- {tip}")

    if has_audio:
        st.markdown("### Listen to Original Voice")
        with st.container(border=True):
            st.caption("Original full-recipe voice recording (plays the complete narration).")
            st.audio(
                assets.presigned_audio_url,
                format=assets.audio_content_type or "audio/mpeg",
            )
