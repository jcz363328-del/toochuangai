"""Shared waiting animation for processing previews and compact queue cards."""

from __future__ import annotations


# From Uiverse.io by gsperandio; scoped names and sizing adapted for Xiaoha.
CUBE_LOADER_CSS = """
.xiaoha-cube-loader {
    position: relative;
    width: 180px;
    height: 180px;
    flex: 0 0 auto;
    font-size: 9px;
    pointer-events: none;
}
.xiaoha-cube-loader--compact { width: 72px; height: 72px; font-size: 3.6px; }
.xiaoha-cube-loop, .xiaoha-cube-item {
    position: absolute;
    top: 50%;
    left: 50%;
    transform-style: preserve-3d;
}
.xiaoha-cube-loop {
    transform: rotateX(-35deg) rotateY(-45deg) translateZ(1.5625em);
}
.xiaoha-cube-item {
    margin: -1.5625em;
    width: 3.125em;
    height: 3.125em;
    transform-origin: 50% 50% -1.5625em;
    box-shadow: 0 0 0.125em currentColor;
    background: currentColor;
    animation: xiaoha-cube-shrink 0.6s cubic-bezier(0.45, 0.03, 0.51, 0.95) infinite alternate;
}
.xiaoha-cube-item::before, .xiaoha-cube-item::after {
    position: absolute;
    width: inherit;
    height: inherit;
    transform-origin: 0 100%;
    box-shadow: inherit;
    background: currentColor;
    content: "";
}
.xiaoha-cube-item::before { bottom: 100%; transform: rotateX(90deg); }
.xiaoha-cube-item::after { left: 100%; transform: rotateY(90deg); }
.xiaoha-cube-item:nth-child(1) { margin-top: 6.25em; color: #fe1e52; animation-delay: -1.2s; }
.xiaoha-cube-item:nth-child(1)::before { color: #ff6488; }
.xiaoha-cube-item:nth-child(1)::after { color: #ff416d; }
.xiaoha-cube-item:nth-child(2) { margin-top: 3.125em; color: #fe4252; animation-delay: -1s; }
.xiaoha-cube-item:nth-child(2)::before { color: #ff8892; }
.xiaoha-cube-item:nth-child(2)::after { color: #ff6572; }
.xiaoha-cube-item:nth-child(3) { margin-top: 0em; color: #fe6553; animation-delay: -0.8s; }
.xiaoha-cube-item:nth-child(3)::before { color: #ffa499; }
.xiaoha-cube-item:nth-child(3)::after { color: #ff8476; }
.xiaoha-cube-item:nth-child(4) { margin-top: -3.125em; color: #fe8953; animation-delay: -0.6s; }
.xiaoha-cube-item:nth-child(4)::before { color: #ffb999; }
.xiaoha-cube-item:nth-child(4)::after { color: #ffa176; }
.xiaoha-cube-item:nth-child(5) { margin-top: -6.25em; color: #feac54; animation-delay: -0.4s; }
.xiaoha-cube-item:nth-child(5)::before { color: #ffce9a; }
.xiaoha-cube-item:nth-child(5)::after { color: #ffbd77; }
.xiaoha-cube-item:nth-child(6) { margin-top: -9.375em; color: #fed054; animation-delay: -0.2s; }
.xiaoha-cube-item:nth-child(6)::before { color: #ffe49a; }
.xiaoha-cube-item:nth-child(6)::after { color: #ffda77; }
@keyframes xiaoha-cube-shrink { to { transform: scale3d(0.2, 0.2, 0.2); } }
@media (prefers-reduced-motion: reduce) {
    .xiaoha-cube-item { animation: none; }
}
"""


def build_cube_loader_html(*, compact: bool = False) -> str:
    variant = " xiaoha-cube-loader--compact" if compact else ""
    cubes = '<div class="xiaoha-cube-item"></div>' * 6
    return (
        '<!-- From Uiverse.io by gsperandio -->'
        f'<div class="xiaoha-cube-loader{variant}" aria-hidden="true">'
        f'<div class="xiaoha-cube-loop">{cubes}</div></div>'
    )
