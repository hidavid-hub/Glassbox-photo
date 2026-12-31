"""v9.14.20: Keyboard focus restoration, Escape propagation, and input-guard stability tests."""

from __future__ import annotations

from pathlib import Path

WEB_UI_DIR = Path(__file__).resolve().parent.parent / "web_ui"


def test_modals_capture_and_restore_previous_focus_on_close() -> None:
    """XMP Editor and SD-Card Ingest modals must restore previous focus on close and stop Escape propagation."""
    xmp_js = (WEB_UI_DIR / "xmp_editor.js").read_text(encoding="utf-8")
    assert "previousFocus:" in xmp_js
    assert "document.contains(prev)" in xmp_js
    assert "prev.focus({ preventScroll: true })" in xmp_js

    ingest_js = (WEB_UI_DIR / "ingest_modal.js").read_text(encoding="utf-8")
    assert "let previousFocus = null;" in ingest_js
    assert "document.contains(prev)" in ingest_js
    assert "e.stopPropagation();" in ingest_js


def test_review_overlay_dismisses_any_open_context_menu_before_closing() -> None:
    """Photo Review Escape handler must dismiss any visible context menu before closing the overlay."""
    review_js = (WEB_UI_DIR / "review.js").read_text(encoding="utf-8")
    assert '.context-menu:not(.hidden)' in review_js
    assert 'tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable' in review_js
