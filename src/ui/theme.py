"""Winter editorial cookbook theme, typography, and subtle snowfall CSS for Andaaz Se."""

from __future__ import annotations

from urllib.parse import quote

import streamlit as st

WINTER_PALETTE: dict[str, str] = {
    "soft_ivory": "#F8F6F0",
    "powder_blue": "#DCE8EA",
    "muted_sage": "#AABBB0",
    "warm_beige": "#E9DFD1",
    "soft_coral": "#D98272",
    "charcoal": "#353B3A",
    "card_surface": "#FFFFFF",
    "muted_text": "#5E6765",
    "border_warm": "#DDD4C6",
}

_FONT_IMPORT_URL = (
    "https://fonts.googleapis.com/css2?"
    "family=DM+Sans:ital,opsz,wght@0,9..40,400..700;1,9..40,400..600&"
    "family=Playfair+Display:ital,wght@0,500;0,600;0,700;1,400;1,600&display=swap"
)

# Layered snow particles: (left_pct, size_px, duration_s, delay_s, opacity, variant_class)
# Mixes far pixel flecks, mid pixel/diamond particles, and larger 6-pointed geometric crystal snowflakes.
_SNOWFLAKE_SPECS: tuple[tuple[int, int, int, int, str, str], ...] = (
    # Far background tiny pixel squares (slow, subtle depth)
    (6, 3, 26, -3, "0.52", "andaaz-pixel-far"),
    (19, 4, 28, -17, "0.48", "andaaz-pixel-far"),
    (31, 3, 24, -9, "0.50", "andaaz-pixel-far"),
    (46, 4, 29, -21, "0.45", "andaaz-pixel-far"),
    (58, 3, 25, -6, "0.50", "andaaz-pixel-far"),
    (74, 4, 27, -14, "0.48", "andaaz-pixel-far"),
    (89, 3, 24, -19, "0.52", "andaaz-pixel-far"),
    (95, 4, 28, -11, "0.46", "andaaz-pixel-far"),
    # Midground crisp pixel squares and white/blue flecks
    (2, 5, 17, -1, "0.78", "andaaz-pixel-ice"),
    (11, 4, 20, -12, "0.80", "andaaz-pixel-white"),
    (23, 5, 18, -5, "0.75", "andaaz-pixel-ice"),
    (37, 4, 21, -15, "0.72", "andaaz-pixel-white"),
    (51, 5, 19, -8, "0.74", "andaaz-pixel-ice"),
    (66, 4, 16, -2, "0.78", "andaaz-pixel-white"),
    (79, 5, 20, -13, "0.76", "andaaz-pixel-ice"),
    (84, 4, 17, -7, "0.82", "andaaz-pixel-white"),
    (93, 5, 19, -16, "0.78", "andaaz-pixel-ice"),
    (15, 5, 21, -4, "0.74", "andaaz-pixel-diamond"),
    (69, 5, 18, -10, "0.76", "andaaz-pixel-diamond"),
    # Foreground decorative 6-pointed snowflakes (irregular spacing across viewport)
    (4, 20, 14, -2, "0.88", "andaaz-crystal-ice"),
    (14, 15, 17, -11, "0.84", "andaaz-crystal-white"),
    (27, 18, 15, -6, "0.82", "andaaz-crystal-ice"),
    (43, 14, 19, -13, "0.78", "andaaz-crystal-white"),
    (62, 16, 16, -4, "0.80", "andaaz-crystal-ice"),
    (77, 22, 13, -9, "0.90", "andaaz-crystal-white"),
    (90, 17, 16, -14, "0.86", "andaaz-crystal-ice"),
)


def _snowflake_svg_data_uri(*, fill_color: str, outline_color: str) -> str:
    """Build a crisp 6-pointed geometric snowflake SVG data URI."""
    arm = (
        '<line x1="12" y1="2.2" x2="12" y2="21.8" />'
        '<polyline points="9.2,5.3 12,8.1 14.8,5.3" />'
        '<polyline points="9.2,18.7 12,15.9 14.8,18.7" />'
    )
    under_layer = (
        f'<g stroke="{outline_color}" stroke-width="2.5" stroke-linecap="square" '
        'stroke-linejoin="miter" fill="none">'
        f"{arm}"
        f'<g transform="rotate(60 12 12)">{arm}</g>'
        f'<g transform="rotate(120 12 12)">{arm}</g>'
        "</g>"
    )
    top_layer = (
        f'<g stroke="{fill_color}" stroke-width="1.35" stroke-linecap="square" '
        'stroke-linejoin="miter" fill="none">'
        f"{arm}"
        f'<g transform="rotate(60 12 12)">{arm}</g>'
        f'<g transform="rotate(120 12 12)">{arm}</g>'
        "</g>"
    )
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        f"{under_layer}{top_layer}"
        "</svg>"
    )
    return f"url(\"data:image/svg+xml,{quote(svg)}\")"


def get_snowfall_html() -> str:
    """Return decorative aria-hidden HTML for layered pixel flecks and 6-point snowflakes."""
    flakes = "\n".join(
        (
            f'<span class="andaaz-flake {variant}" '
            f'style="left:{left}%;width:{size}px;height:{size}px;'
            f'animation-duration:{duration}s;animation-delay:{delay}s;opacity:{opacity};">'
            "</span>"
        )
        for left, size, duration, delay, opacity, variant in _SNOWFLAKE_SPECS
    )
    return f'<div class="andaaz-snowfall" aria-hidden="true">{flakes}</div>'


def get_winter_cookbook_css(*, enable_snowfall: bool = True) -> str:
    """Build the light Pinterest-inspired winter editorial cookbook CSS stylesheet."""
    snowfall_css = ""
    if enable_snowfall:
        ice_crystal_uri = _snowflake_svg_data_uri(
            fill_color="#A8C5D8",
            outline_color="#6A92AE",
        )
        white_crystal_uri = _snowflake_svg_data_uri(
            fill_color="#FFFFFF",
            outline_color="#7AA2BD",
        )
        snowfall_css = f"""
.andaaz-snowfall {{
    position: fixed;
    inset: 0;
    pointer-events: none;
    overflow: hidden;
    z-index: 9999;
}}

.andaaz-flake {{
    position: absolute;
    top: -26px;
    border-radius: 0;
    animation-name: andaaz-snow-fall-a;
    animation-timing-function: linear;
    animation-iteration-count: infinite;
    will-change: transform;
}}

/* Distant tiny square pixel snow */
.andaaz-pixel-far {{
    background-color: #A8C5D8;
    box-shadow: 0 0 0 0.5px rgba(106, 146, 174, 0.35);
    animation-name: andaaz-snow-fall-b;
}}

/* Midground square pixel flecks */
.andaaz-pixel-ice {{
    background-color: #A8C5D8;
    box-shadow: 0 0 0 1px rgba(102, 142, 170, 0.45);
}}

.andaaz-pixel-white {{
    background-color: #FFFFFF;
    box-shadow: 0 0 0 1px rgba(122, 162, 189, 0.65), 0 1px 2px rgba(53, 59, 58, 0.14);
    animation-name: andaaz-snow-fall-b;
}}

.andaaz-pixel-diamond {{
    background-color: #C7DCE9;
    box-shadow: 0 0 0 1px rgba(106, 146, 174, 0.52);
    animation-name: andaaz-snow-crystal-a;
}}

/* Foreground 6-pointed geometric snowflakes */
.andaaz-crystal-ice {{
    background-image: {ice_crystal_uri};
    background-size: contain;
    background-repeat: no-repeat;
    filter: drop-shadow(0 1px 2px rgba(53, 59, 58, 0.14));
    animation-name: andaaz-snow-crystal-a;
}}

.andaaz-crystal-white {{
    background-image: {white_crystal_uri};
    background-size: contain;
    background-repeat: no-repeat;
    filter: drop-shadow(0 1px 3px rgba(53, 59, 58, 0.18));
    animation-name: andaaz-snow-crystal-b;
}}

@keyframes andaaz-snow-fall-a {{
    0% {{
        transform: translate3d(0, -28px, 0);
    }}
    50% {{
        transform: translate3d(16px, 52vh, 0);
    }}
    100% {{
        transform: translate3d(-10px, 106vh, 0);
    }}
}}

@keyframes andaaz-snow-fall-b {{
    0% {{
        transform: translate3d(0, -28px, 0);
    }}
    50% {{
        transform: translate3d(-14px, 50vh, 0);
    }}
    100% {{
        transform: translate3d(12px, 106vh, 0);
    }}
}}

@keyframes andaaz-snow-crystal-a {{
    0% {{
        transform: translate3d(0, -30px, 0) rotate(0deg);
    }}
    50% {{
        transform: translate3d(20px, 52vh, 0) rotate(110deg);
    }}
    100% {{
        transform: translate3d(-12px, 106vh, 0) rotate(220deg);
    }}
}}

@keyframes andaaz-snow-crystal-b {{
    0% {{
        transform: translate3d(0, -30px, 0) rotate(15deg);
    }}
    50% {{
        transform: translate3d(-18px, 50vh, 0) rotate(-95deg);
    }}
    100% {{
        transform: translate3d(14px, 106vh, 0) rotate(-205deg);
    }}
}}

@media (prefers-reduced-motion: reduce) {{
    .andaaz-snowfall,
    .andaaz-flake {{
        display: none !important;
        animation: none !important;
    }}
}}
"""

    return f"""
<style>
@import url('{_FONT_IMPORT_URL}');

:root {{
    --andaaz-ivory: {WINTER_PALETTE['soft_ivory']};
    --andaaz-powder-blue: {WINTER_PALETTE['powder_blue']};
    --andaaz-sage: {WINTER_PALETTE['muted_sage']};
    --andaaz-beige: {WINTER_PALETTE['warm_beige']};
    --andaaz-coral: {WINTER_PALETTE['soft_coral']};
    --andaaz-charcoal: {WINTER_PALETTE['charcoal']};
    --andaaz-surface: {WINTER_PALETTE['card_surface']};
    --andaaz-muted-text: {WINTER_PALETTE['muted_text']};
    --andaaz-border: {WINTER_PALETTE['border_warm']};
}}

.stApp {{
    background-color: var(--andaaz-ivory);
    color: var(--andaaz-charcoal);
    font-family: 'DM Sans', 'Segoe UI', system-ui, -apple-system, sans-serif;
}}

.stApp p,
.stApp li,
.stApp label,
.stApp input,
.stApp textarea,
.stApp select {{
    font-family: 'DM Sans', 'Segoe UI', system-ui, -apple-system, sans-serif;
    color: var(--andaaz-charcoal);
}}

[data-testid="stMainBlockContainer"] {{
    max-width: 1140px;
    padding-top: 1.75rem;
    padding-bottom: 3rem;
}}

.stApp h1,
.stApp h2,
.stApp h3,
.stApp h4,
[data-testid="stHeadingWithActionElements"] h1,
[data-testid="stHeadingWithActionElements"] h2,
[data-testid="stHeadingWithActionElements"] h3,
[data-testid="stHeadingWithActionElements"] h4 {{
    font-family: 'Playfair Display', Georgia, 'Times New Roman', serif !important;
    color: var(--andaaz-charcoal);
    letter-spacing: -0.01em;
}}

[data-testid="stSidebar"] {{
    background-color: #F2EEE6;
    border-right: 1px solid var(--andaaz-border);
}}

/* Navigation radio styled cleanly like editorial tabs without changing widget semantics */
[data-testid="stRadio"] > div[role="radiogroup"] {{
    gap: 0.5rem;
    padding: 0.35rem;
    background-color: var(--andaaz-beige);
    border: 1px solid var(--andaaz-border);
    border-radius: 999px;
    width: fit-content;
}}

[data-testid="stRadio"] label[data-baseweb="radio"] {{
    background-color: transparent;
    padding: 0.35rem 1rem;
    border-radius: 999px;
    margin: 0;
    transition: background-color 0.18s ease;
}}

[data-testid="stRadio"] label[data-baseweb="radio"]:has(input:checked) {{
    background-color: var(--andaaz-surface);
    box-shadow: 0 1px 4px rgba(53, 59, 58, 0.08);
}}

/* Editorial cards and containers */
[data-testid="stVerticalBlockBorderWrapper"] {{
    background-color: var(--andaaz-surface);
    border: 1px solid var(--andaaz-border) !important;
    border-radius: 14px !important;
    box-shadow: 0 4px 16px rgba(53, 59, 58, 0.04);
}}

/* Primary & secondary buttons */
.stButton > button[kind="primary"],
.stDownloadButton > button[kind="primary"],
.stApp [data-testid="stBaseButton-primary"] {{
    background-color: var(--andaaz-coral) !important;
    border: 1px solid #C97161 !important;
    color: #FFFFFF !important;
    border-radius: 10px;
    font-weight: 600;
    transition: background-color 0.18s ease, transform 0.12s ease;
}}

.stButton > button[kind="primary"] p,
.stDownloadButton > button[kind="primary"] p,
.stButton > button[kind="primary"] span,
.stDownloadButton > button[kind="primary"] span,
.stApp [data-testid="stBaseButton-primary"] p,
.stApp [data-testid="stBaseButton-primary"] span {{
    color: #FFFFFF !important;
}}

.stButton > button[kind="primary"]:hover,
.stDownloadButton > button[kind="primary"]:hover,
.stApp [data-testid="stBaseButton-primary"]:hover {{
    background-color: #C97161 !important;
    border-color: #BA6556 !important;
    color: #FFFFFF !important;
}}

.stButton > button[kind="secondary"] {{
    background-color: var(--andaaz-surface);
    border: 1px solid var(--andaaz-border);
    color: var(--andaaz-charcoal);
    border-radius: 10px;
}}

.stButton > button[kind="secondary"]:hover {{
    background-color: var(--andaaz-powder-blue);
    border-color: var(--andaaz-sage);
}}

/* Soft winter tints for metrics and status callouts */
[data-testid="stMetric"] {{
    background-color: var(--andaaz-surface);
    border: 1px solid var(--andaaz-border);
    border-radius: 12px;
    padding: 0.7rem 0.9rem;
}}

[data-testid="stTabs"] [role="tablist"] {{
    gap: 0.4rem;
    border-bottom: 1px solid var(--andaaz-border);
}}

[data-testid="stTabs"] button[role="tab"] {{
    border-radius: 8px 8px 0 0;
    color: var(--andaaz-muted-text);
    font-weight: 500;
}}

[data-testid="stTabs"] button[role="tab"][aria-selected="true"] {{
    color: var(--andaaz-charcoal);
    border-bottom-color: var(--andaaz-coral);
}}

[data-testid="stExpander"] {{
    background-color: var(--andaaz-surface);
    border: 1px solid var(--andaaz-border);
    border-radius: 12px;
}}

hr {{
    border-color: var(--andaaz-border) !important;
}}
{snowfall_css}
</style>
"""


def apply_winter_cookbook_theme(*, enable_snowfall: bool = True) -> None:
    """Inject the winter editorial cookbook CSS and optional subtle snowfall."""
    st.markdown(get_winter_cookbook_css(enable_snowfall=enable_snowfall), unsafe_allow_html=True)
    if enable_snowfall:
        st.markdown(get_snowfall_html(), unsafe_allow_html=True)
