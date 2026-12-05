"""Shared waiting animation for processing previews and compact queue cards."""

from __future__ import annotations

from contextlib import contextmanager
from html import escape
from pathlib import Path

# From Uiverse.io by xXJollyHAKERXx; scoped names and sizing adapted for Xiaoha.
WAITING_ANIMATION_CSS = (Path(__file__).resolve().parents[3] / "static/css/xiaoha-waiting.css").read_text(encoding="utf-8")


def build_waiting_animation_html(*, compact: bool = False) -> str:
    variant = " xiaoha-waiting-animation--compact" if compact else ""
    return (
        '<!-- From Uiverse.io by xXJollyHAKERXx -->'
        f'<div class="xiaoha-waiting-animation{variant}" aria-hidden="true">'
        '<div class="xiaoha-waiting-spinner"><div class="xiaoha-waiting-spinner-core"></div></div></div>'
    )


@contextmanager
def waiting_status(st, message):
    """Show the shared animation for synchronous work and always clear it on exit."""
    placeholder = st.empty()
    placeholder.markdown(
        f'<style>{WAITING_ANIMATION_CSS}</style>'
        '<div class="xiaoha-inline-waiting" role="status" aria-live="polite">'
        + build_waiting_animation_html(compact=True)
        + f'<span>{escape(str(message))}</span></div>',
        unsafe_allow_html=True,
    )
    try:
        yield
    finally:
        placeholder.empty()
