"""v9.14.21: Layout, overflow, min-width:0, and scrollbar-gutter stability regression tests."""

from __future__ import annotations

from pathlib import Path

WEB_UI_DIR = Path(__file__).resolve().parent.parent / "web_ui"


def test_library_grid_and_cards_prevent_horizontal_overflow_and_scroll_jitter() -> None:
    """Library grid scroll container and flex cards must enforce overflow-x:hidden, scrollbar-gutter, and min-width:0."""
    css = (WEB_UI_DIR / "styles_library.css").read_text(encoding="utf-8")

    assert "overflow-x: hidden;" in css
    assert "overscroll-behavior: contain;" in css
    assert "scrollbar-gutter: stable;" in css

    # Verify .lib-card and .lib-card-footer carry min-width: 0 for ellipsis truncation
    card_idx = css.index(".lib-card {")
    card_block = css[card_idx : card_idx + 260]
    assert "min-width: 0;" in card_block

    footer_idx = css.index(".lib-card-footer {")
    footer_block = css[footer_idx : footer_idx + 200]
    assert "min-width: 0;" in footer_block
