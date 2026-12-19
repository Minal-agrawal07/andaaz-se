"""Streamlit entry point for Andaaz Se."""

from __future__ import annotations

import streamlit as st

from src.config import load_config
from src.logger import configure_logging, get_logger
from src.ui.cook_view import exit_cook_mode
from src.ui.home_view import (
    get_home_page_css,
    load_hero_background_data_uri,
    render_home_view,
)
from src.ui.library_view import render_library_view
from src.ui.theme import WINTER_PALETTE, apply_winter_cookbook_theme
from src.ui.upload_view import render_upload_view

_SHELL_CSS = f"""
<style>
[data-testid="stMainBlockContainer"] {{
    padding-top: 3.25rem !important;
}}

.andaaz-header-eyebrow {{
    font-family: 'DM Sans', 'Segoe UI', system-ui, sans-serif;
    font-size: 0.72rem;
    font-weight: 600;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: {WINTER_PALETTE['muted_sage']};
    margin: 0 0 0.25rem 0;
}}

.andaaz-brand-title {{
    font-family: 'Playfair Display', Georgia, 'Times New Roman', serif;
    font-size: clamp(2rem, 2.8vw, 2.55rem);
    font-weight: 700;
    line-height: 1.12;
    color: {WINTER_PALETTE['charcoal']};
    margin: 0;
}}

.andaaz-brand-tagline {{
    font-family: 'DM Sans', 'Segoe UI', system-ui, sans-serif;
    font-size: 0.98rem;
    line-height: 1.45;
    color: {WINTER_PALETTE['muted_text']};
    margin: 0.35rem 0 0 0;
}}

.andaaz-shell-rule {{
    border: 0;
    border-top: 1px solid {WINTER_PALETTE['border_warm']};
    margin: 0.9rem 0 1.45rem 0;
}}

[data-testid="stSidebar"],
[data-testid="stSidebarCollapsedControl"] {{
    display: none !important;
}}

/* Refined integrated pill navigation while keeping native st.radio interactivity (Streamlit 1.65 React Aria + BaseWeb fallback) */
[data-testid="stColumn"]:has([data-testid="stRadio"]) [data-testid="stVerticalBlock"],
[data-testid="stElementContainer"]:has([data-testid="stRadio"]) {{
    width: 100% !important;
    display: flex !important;
    justify-content: flex-end !important;
}}

[data-testid="stRadio"] {{
    width: fit-content !important;
    margin-left: auto !important;
}}

[data-testid="stRadio"] > div[role="radiogroup"] {{
    flex-wrap: nowrap !important;
    gap: 0.3rem;
    padding: 0.28rem;
    background-color: {WINTER_PALETTE['warm_beige']} !important;
    border: 1px solid {WINTER_PALETTE['border_warm']} !important;
    border-radius: 999px !important;
    width: fit-content !important;
}}

[data-testid="stRadio"] label[data-testid="stRadioOption"] > div > div:first-child,
[data-testid="stRadio"] label[data-baseweb="radio"] > div:first-child {{
    display: none !important;
}}

[data-testid="stRadio"] div[role="radiogroup"] label {{
    background-color: transparent !important;
    padding: 0.45rem 1.05rem !important;
    border-radius: 999px !important;
    border: 1px solid transparent !important;
    margin: 0 !important;
    white-space: nowrap !important;
    cursor: pointer;
    transition: background-color 0.18s ease, border-color 0.18s ease;
}}

[data-testid="stRadio"] div[role="radiogroup"] label p {{
    font-size: 0.92rem;
    font-weight: 500;
    margin: 0;
    color: {WINTER_PALETTE['charcoal']} !important;
}}

[data-testid="stRadio"] div[role="radiogroup"] label[data-selected="true"],
[data-testid="stRadio"] div[role="radiogroup"] label:has(input:checked) {{
    background-color: {WINTER_PALETTE['powder_blue']} !important;
    border-color: {WINTER_PALETTE['muted_sage']} !important;
    box-shadow: 0 2px 6px rgba(53, 59, 58, 0.08) !important;
}}

[data-testid="stRadio"] div[role="radiogroup"] label[data-selected="true"] p,
[data-testid="stRadio"] div[role="radiogroup"] label:has(input:checked) p {{
    font-weight: 600 !important;
    color: {WINTER_PALETTE['charcoal']} !important;
}}

@media (max-width: 768px) {{
    [data-testid="stColumn"]:has([data-testid="stButton"]) {{
        margin-top: 0.4rem;
    }}
}}
</style>
"""


def _navigate_home() -> None:
    """Return to the homepage from an internal application page."""
    st.session_state["m4_nav_page"] = "Home"
    st.session_state.pop("m4_selected_recipe_key", None)
    exit_cook_mode()


def _render_brand_header(*, is_home: bool = False) -> None:
    """Render the editorial winter cookbook brand title cleanly for Home vs inner pages."""
    if is_home:
        st.markdown(
            '<p class="andaaz-home-wordmark">Andaaz Se</p>',
            unsafe_allow_html=True,
        )
        return

    st.markdown(
        (
            '<p class="andaaz-header-eyebrow">Family Kitchen Archive</p>'
            '<h1 class="andaaz-brand-title">Andaaz Se</h1>'
            '<p class="andaaz-brand-tagline">Preserving family recipes, one story at a time.</p>'
        ),
        unsafe_allow_html=True,
    )


def main() -> None:
    """Initialize configuration, logging, winter theme, and render the Streamlit UI."""
    st.set_page_config(
        page_title="Andaaz Se",
        page_icon="🍲",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    apply_winter_cookbook_theme(enable_snowfall=True)
    st.markdown(_SHELL_CSS, unsafe_allow_html=True)

    st.session_state.setdefault("m4_nav_page", "Home")
    is_home = st.session_state.get("m4_nav_page", "Home") == "Home"
    if is_home:
        st.markdown(
            get_home_page_css(load_hero_background_data_uri()),
            unsafe_allow_html=True,
        )

    try:
        config = load_config(require_bucket=False, require_bedrock_model=False)
        configure_logging(config.log_level)
    except ValueError as exc:
        get_logger(__name__).error("Configuration error during startup: %s", exc)
        st.error("Andaaz Se could not finish starting right now.")
        st.info("Please check your application settings and try refreshing the page.")
        return

    logger = get_logger(__name__)
    logger.debug("Rendering Streamlit UI (region=%s, profile=%s)", config.aws_region, config.aws_profile)

    selected_page = st.session_state.get("m4_nav_page", "Home")
    if selected_page == "Home":
        _render_brand_header(is_home=True)
        render_home_view(config)
    else:
        header_col, nav_col = st.columns([3.5, 1.0], vertical_alignment="center")
        with header_col:
            _render_brand_header(is_home=False)
        with nav_col:
            st.button(
                "← Back to Home",
                key="nav_back_to_home",
                type="secondary",
                use_container_width=True,
                on_click=_navigate_home,
            )

        st.markdown('<hr class="andaaz-shell-rule" />', unsafe_allow_html=True)
        if selected_page == "My Family Recipes":
            render_library_view(config)
        else:
            render_upload_view(config)


if __name__ == "__main__":
    main()
