"""Tests for v9.19.2 — 60-FPS GPU Zoom Performance & Dark/Light UI Contrast Audit."""

from __future__ import annotations

from pathlib import Path


def test_gpu_composited_zoom_and_overlay_contrast_tokens() -> None:
    web_ui = Path(__file__).resolve().parent.parent / "web_ui"
    compare_js = (web_ui / "compare.js").read_text(encoding="utf-8")
    styles_css = (web_ui / "styles.css").read_text(encoding="utf-8")
    tokens_css = (web_ui / "styles_tokens.css").read_text(encoding="utf-8")

    # 1. GPU-composited 60-FPS pan/zoom transform (zero canvas redraw during pan/zoom)
    assert "translate3d(${this.panX}px, ${this.panY}px, 0) scale(${this.zoom})" in compare_js
    assert "will-change: transform;" in styles_css

    # 2. Dark & Light contrast tokens for Blinkies, Composition Guides & Studio-Gray Light Mode
    assert '[data-theme="light"] #btn-review-blinkies.active' in styles_css
    assert '[data-theme="light"] #btn-compare-blinkies.active' in styles_css
    assert '[data-theme="light"] #btn-lib-insp-blinkies.active' in styles_css
    assert '[data-theme="light"] #btn-review-grid.active' in styles_css
    assert '[data-theme="light"] #btn-compare-grid.active' in styles_css
    # Light theme was intentionally darkened to #cfd6e0 for comfortable daytime contrast (v9.25.2+)
    assert "--bg-app: #cfd6e0;" in tokens_css
    assert "--bg-surface: #dfe5ee;" in tokens_css
    assert "--border: #aeb8c7;" in tokens_css
