"""Tests for v9.19.1 — Composition Guides (3x3 / Golden Ratio / Crosshair) & Focus Peaking 2.0."""

from __future__ import annotations

from pathlib import Path


def test_composition_guides_and_peaking_v2_wired() -> None:
    web_ui = Path(__file__).resolve().parent.parent / "web_ui"
    compare_js = (web_ui / "compare.js").read_text(encoding="utf-8")
    review_js = (web_ui / "review.js").read_text(encoding="utf-8")
    html = (web_ui / "index.html").read_text(encoding="utf-8")
    css = (web_ui / "styles.css").read_text(encoding="utf-8")

    assert "export const COMPOSITION_MODES" in compare_js
    assert "export function renderCompositionGrid(" in compare_js
    assert "export const PEAKING_COLOR_PALETTE" in compare_js
    assert "cycleCompositionGrid(" in compare_js
    assert "cyclePeakingColor(" in compare_js
    assert "composition-overlay" in compare_js

    assert "cycleCompositionGrid()" in review_js
    assert 'key === "g" || key === "G"' in review_js
    assert "#btn-review-grid" in review_js

    assert 'id="btn-compare-grid"' in html
    assert 'id="btn-review-grid"' in html
    assert ".composition-overlay" in css
    assert ".comp-grid-line.is-golden" in css
    assert "#btn-review-grid.active" in css
