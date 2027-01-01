"""Tests for v9.19.0 — Live Highlight/Shadow Clipping Overlay ("Blinkies")."""

from __future__ import annotations

from pathlib import Path


def test_clipping_blinkies_wired_across_compare_review_inspector_and_css() -> None:
    web_ui = Path(__file__).resolve().parent.parent / "web_ui"
    compare_js = (web_ui / "compare.js").read_text(encoding="utf-8")
    review_js = (web_ui / "review.js").read_text(encoding="utf-8")
    insp_js = (web_ui / "library_inspector.js").read_text(encoding="utf-8")
    html = (web_ui / "index.html").read_text(encoding="utf-8")
    css = (web_ui / "styles.css").read_text(encoding="utf-8")

    # 1. Core renderer & CompareInspector integration
    assert "export function renderClippingBlinkies(" in compare_js
    assert "toggleBlinkies(" in compare_js
    assert "_scheduleBlinkies(" in compare_js
    assert ".clipping-overlay" in compare_js
    assert 'data-clipping-role="A"' in compare_js
    assert 'data-clipping-role="B"' in compare_js

    # 2. Single-Photo Loupe (review.js) Shift+H shortcut & button
    assert "toggleBlinkies()" in review_js
    assert "#btn-review-blinkies" in review_js
    assert "e.shiftKey" in review_js

    # 3. Library Inspector toggle & canvas
    assert "renderClippingBlinkies" in insp_js
    assert "btn-lib-insp-blinkies" in insp_js
    assert "lib-insp-blinkies-canvas" in insp_js

    # 4. HTML toolbar buttons & CSS overlay/contrast styles
    assert 'id="btn-compare-blinkies"' in html
    assert 'id="btn-review-blinkies"' in html
    assert ".clipping-overlay" in css
    assert "#btn-review-blinkies.active" in css
    assert '[data-theme="light"] #btn-review-blinkies.active' in css
