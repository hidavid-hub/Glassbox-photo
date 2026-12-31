"""v9.14.9: UI state-sync, virtualized scroll reset, modal Escape precedence, and contrast tests."""

from __future__ import annotations

from pathlib import Path

WEB_UI_DIR = Path(__file__).resolve().parent.parent / "web_ui"


def test_library_js_virtual_scroll_reset_and_escape_precedence() -> None:
    """library.js must reset virtualized scrollTop on filter/query change and yield Escape to open menus/modals."""
    src = (WEB_UI_DIR / "library.js").read_text(encoding="utf-8")

    # 1) Filter/query change scroll reset inside queryItems()
    assert "const queryChanged = cursorQueryKey !== this._lastCursorQueryKey;" in src
    assert "if (queryChanged || this.filters.offset <= 0)" in src
    assert "scrollEl.scrollTop = 0;" in src
    assert "this._virtualGrid.startIdx = 0;" in src
    assert "this._virtualGrid.endIdx = 0;" in src

    # 2) Modal + context-menu Escape precedence in _onKeyDown()
    assert ".modal-backdrop:not(.hidden)" in src
    assert ".context-menu:not(.hidden)" in src
    assert ".lib-context-menu:not(.hidden)" in src
    assert "#photo-context-menu:not(.hidden)" in src

    # 3) RAW+JPG badge preserved across in-place card patching
    assert "lib-pill-pair" in src
    assert 'oldPills.innerHTML !== newPills.innerHTML' in src


def test_raw_jpeg_card_pill_high_contrast_in_dark_and_light_themes() -> None:
    """Photo-overlay RAW+JPG pill must use high-contrast opaque styling in both Dark and Light themes."""
    css = (WEB_UI_DIR / "styles_library.css").read_text(encoding="utf-8")

    assert ".grid-card-pill.lib-pill-pair" in css
    assert "rgba(3, 105, 161, 0.92)" in css
    assert '[data-theme="light"] .grid-card-pill.lib-pill-pair' in css
    assert "rgba(3, 105, 161, 0.94)" in css
