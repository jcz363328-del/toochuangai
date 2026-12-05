"""Shared waiting animation for processing previews and compact queue cards."""

from __future__ import annotations


# From Uiverse.io by xXJollyHAKERXx; scoped names and sizing adapted for Xiaoha.
WAITING_ANIMATION_CSS = """
.xiaoha-waiting-animation {
    display: grid;
    place-items: center;
    width: 180px;
    height: 180px;
    flex: 0 0 auto;
    font-size: 10px;
    pointer-events: none;
}
.xiaoha-waiting-animation--compact { width: 72px; height: 72px; font-size: 4px; }
.xiaoha-waiting-spinner {
    background-image: linear-gradient(rgb(186, 66, 255) 35%, rgb(0, 225, 255));
    width: 10em;
    height: 10em;
    animation: xiaoha-waiting-spin 1.7s linear infinite;
    text-align: center;
    border-radius: 5em;
    filter: blur(0.1em);
    box-shadow: 0 -0.5em 2em 0 rgb(186, 66, 255), 0 0.5em 2em 0 rgb(0, 225, 255);
}
.xiaoha-waiting-spinner-core {
    background-color: rgb(36, 36, 36);
    width: 100%;
    height: 100%;
    border-radius: inherit;
    filter: blur(1em);
}
@keyframes xiaoha-waiting-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) {
    .xiaoha-waiting-spinner { animation: none; }
}
"""


def build_waiting_animation_html(*, compact: bool = False) -> str:
    variant = " xiaoha-waiting-animation--compact" if compact else ""
    return (
        '<!-- From Uiverse.io by xXJollyHAKERXx -->'
        f'<div class="xiaoha-waiting-animation{variant}" aria-hidden="true">'
        '<div class="xiaoha-waiting-spinner"><div class="xiaoha-waiting-spinner-core"></div></div></div>'
    )
