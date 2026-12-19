"""Full-viewport winter editorial homepage view for Andaaz Se."""

from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path

import streamlit as st

from src.config import AppConfig
from src.ui.theme import WINTER_PALETTE

_DEFAULT_HERO_IMAGE_PATH = Path(__file__).resolve().parent / "assets" / "winter_kitchen_hero.jpg"


@lru_cache(maxsize=2)
def _encode_image_data_uri(image_path_str: str) -> str | None:
    """Read a local image once and encode it as a CSS data URI."""
    path = Path(image_path_str)
    if not path.is_file():
        return None
    suffix = path.suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def load_hero_background_data_uri(image_path: Path | None = None) -> str | None:
    """Return a cached data URI for the homepage kitchen illustration."""
    target = _DEFAULT_HERO_IMAGE_PATH if image_path is None else image_path
    return _encode_image_data_uri(str(target))


def _navigate_to(page_name: str, *, selected_recipe_key: str | None = None) -> None:
    """Update navigation state inside a button callback before Streamlit reruns."""
    st.session_state["m4_nav_page"] = page_name
    if selected_recipe_key is not None:
        st.session_state["m4_selected_recipe_key"] = selected_recipe_key
    elif page_name == "My Family Recipes":
        st.session_state.pop("m4_selected_recipe_key", None)


def get_home_page_css(bg_data_uri: str | None) -> str:
    """Return Home-only CSS for the full-viewport kitchen backdrop and frosted overlays."""
    if bg_data_uri:
        backdrop_layers = (
            "linear-gradient(180deg, "
            "rgba(248, 246, 240, 0.56) 0%, "
            "rgba(248, 246, 240, 0.14) 18%, "
            "rgba(248, 246, 240, 0.04) 68%, "
            "rgba(248, 246, 240, 0.88) 92%, "
            f"{WINTER_PALETTE['soft_ivory']} 100%), "
            "linear-gradient(96deg, "
            "rgba(248, 246, 240, 0.66) 0%, "
            "rgba(248, 246, 240, 0.34) 38%, "
            "rgba(220, 232, 234, 0.08) 68%, "
            "rgba(248, 246, 240, 0.02) 100%), "
            f'url("{bg_data_uri}")'
        )
    else:
        backdrop_layers = (
            f"linear-gradient(135deg, {WINTER_PALETTE['powder_blue']} 0%, "
            f"{WINTER_PALETTE['soft_ivory']} 65%, {WINTER_PALETTE['warm_beige']} 100%)"
        )

    return f"""
<style>
/* Transparent Streamlit top chrome so the kitchen illustration fills the top edge cleanly */
[data-testid="stHeader"] {{
    background: transparent !important;
}}

[data-testid="stMain"] {{
    position: relative !important;
    background-color: {WINTER_PALETTE['soft_ivory']} !important;
}}

[data-testid="stMain"]::before {{
    content: "";
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    height: 100vh;
    min-height: 680px;
    background-image: {backdrop_layers};
    background-size: cover;
    background-position: 64% center;
    background-repeat: no-repeat;
    z-index: 0;
    pointer-events: none;
}}

[data-testid="stMainBlockContainer"] {{
    position: relative;
    z-index: 1;
    max-width: 1180px !important;
    padding-top: 1.15rem !important;
    padding-bottom: 3.5rem !important;
}}

/* Sleek brand wordmark directly over the background */
.andaaz-home-wordmark {{
    font-family: 'Playfair Display', Georgia, 'Times New Roman', serif;
    font-size: clamp(1.6rem, 2.3vw, 2.0rem);
    font-weight: 700;
    line-height: 1.1;
    color: {WINTER_PALETTE['charcoal']};
    margin: 0;
    padding: 0.36rem 1.05rem;
    display: inline-block;
    background: rgba(248, 246, 240, 0.58);
    backdrop-filter: blur(12px);
    -webkit-backdrop-filter: blur(12px);
    border: 1px solid rgba(255, 255, 255, 0.68);
    border-radius: 999px;
    text-shadow: 0 1px 10px rgba(255, 255, 255, 0.85);
    box-shadow: 0 4px 16px rgba(53, 59, 58, 0.08);
}}

/* Frosted-glass navigation bar on Homepage only */
[data-testid="stRadio"] > div[role="radiogroup"] {{
    background-color: rgba(248, 246, 240, 0.58) !important;
    backdrop-filter: blur(14px);
    -webkit-backdrop-filter: blur(14px);
    border: 1px solid rgba(255, 255, 255, 0.68) !important;
    box-shadow: 0 6px 22px rgba(53, 59, 58, 0.10);
}}

[data-testid="stRadio"] div[role="radiogroup"] label[data-selected="true"],
[data-testid="stRadio"] div[role="radiogroup"] label:has(input:checked) {{
    background-color: rgba(220, 232, 234, 0.88) !important;
    border-color: rgba(170, 187, 176, 0.9) !important;
}}

/* Hero frosted editorial overlay placed on the left so the sunlit snowy window & kitchen stay unobstructed */
[data-testid="stColumn"]:has(.andaaz-hero-marker) {{
    background: rgba(248, 246, 240, 0.72);
    backdrop-filter: blur(14px);
    -webkit-backdrop-filter: blur(14px);
    border: 1px solid rgba(255, 255, 255, 0.78);
    border-radius: 24px;
    padding: 2.15rem 2.25rem 2rem 2.25rem !important;
    box-shadow: 0 20px 50px rgba(53, 59, 58, 0.12);
    margin-top: clamp(2.4rem, 7vh, 5.2rem);
}}

.andaaz-hero-kicker {{
    font-family: 'DM Sans', 'Segoe UI', system-ui, sans-serif;
    font-size: 0.76rem;
    font-weight: 700;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: #546662;
    margin: 0 0 0.75rem 0;
}}

.andaaz-hero-heading {{
    font-family: 'Playfair Display', Georgia, 'Times New Roman', serif !important;
    font-size: clamp(2.45rem, 4.1vw, 3.55rem) !important;
    font-weight: 700 !important;
    line-height: 1.08 !important;
    color: {WINTER_PALETTE['charcoal']} !important;
    margin: 0 0 0.95rem 0 !important;
    text-shadow: 0 2px 14px rgba(255, 255, 255, 0.75);
}}

.andaaz-hero-heading em {{
    font-style: italic;
    font-weight: 600;
    color: #465754;
}}

.andaaz-hero-heading [data-testid="stHeaderActionElements"],
.andaaz-hero-heading a,
.andaaz-recent-title [data-testid="stHeaderActionElements"],
.andaaz-recent-title a {{
    display: none !important;
}}

.andaaz-hero-subcopy {{
    font-family: 'DM Sans', 'Segoe UI', system-ui, sans-serif;
    font-size: 1.06rem;
    line-height: 1.6;
    color: #3D4544;
    margin: 0 0 1.45rem 0;
}}

.andaaz-hero-scroll-stage {{
    min-height: clamp(7rem, 16vh, 14rem);
    display: flex;
    align-items: flex-end;
    justify-content: center;
    padding-bottom: 1.4rem;
}}

.andaaz-scroll-pill {{
    display: inline-flex;
    align-items: center;
    gap: 0.45rem;
    padding: 0.48rem 1.05rem;
    background: rgba(248, 246, 240, 0.76);
    backdrop-filter: blur(10px);
    -webkit-backdrop-filter: blur(10px);
    border: 1px solid rgba(221, 212, 198, 0.9);
    border-radius: 999px;
    font-size: 0.84rem;
    font-weight: 500;
    color: {WINTER_PALETTE['charcoal']};
    box-shadow: 0 6px 18px rgba(53, 59, 58, 0.08);
}}

.andaaz-recent-header-eyebrow {{
    font-family: 'DM Sans', 'Segoe UI', system-ui, sans-serif;
    font-size: 0.74rem;
    font-weight: 700;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: {WINTER_PALETTE['muted_sage']};
    margin: 0 0 0.25rem 0;
}}

.andaaz-recent-title {{
    font-family: 'Playfair Display', Georgia, 'Times New Roman', serif !important;
    font-size: clamp(1.75rem, 2.5vw, 2.2rem) !important;
    font-weight: 700 !important;
    color: {WINTER_PALETTE['charcoal']} !important;
    margin: 0 0 0.3rem 0 !important;
}}

.andaaz-recent-subtitle {{
    font-size: 0.96rem;
    color: {WINTER_PALETTE['muted_text']};
    margin: 0 0 1.25rem 0;
}}

@media (max-width: 900px) {{
    [data-testid="stMain"]::before {{
        background-position: 70% center;
    }}
    [data-testid="stColumn"]:has(.andaaz-hero-marker) {{
        margin-top: 1.5rem;
        padding: 1.5rem 1.35rem !important;
    }}
    .andaaz-hero-scroll-stage {{
        min-height: 2.5rem;
    }}
}}
</style>
"""


def render_home_view(config: AppConfig) -> None:
    """Render the full-viewport winter kitchen hero with Preserve and Explore CTAs."""
    _ = config
    hero_col, _ = st.columns([1.05, 1.15])
    with hero_col:
        st.markdown(
            (
                '<span class="andaaz-hero-marker"></span>'
                '<p class="andaaz-hero-kicker">A Little Taste of Home</p>'
                '<div class="andaaz-hero-heading" role="heading" aria-level="1">'
                "Every recipe has a <em>story.</em>"
                "</div>"
                '<p class="andaaz-hero-subcopy">'
                "Some flavours are never written down. Preserve your family's spoken "
                "recipes, secret measurements, and kitchen memories in one warm cookbook."
                "</p>"
            ),
            unsafe_allow_html=True,
        )
        cta_left, cta_right = st.columns(2)
        with cta_left:
            st.button(
                "Preserve a Recipe",
                key="home_cta_preserve",
                type="primary",
                use_container_width=True,
                on_click=_navigate_to,
                args=("Add / Record Recipe",),
            )
        with cta_right:
            st.button(
                "Explore Recipes",
                key="home_cta_explore",
                type="secondary",
                use_container_width=True,
                on_click=_navigate_to,
                args=("My Family Recipes",),
            )
