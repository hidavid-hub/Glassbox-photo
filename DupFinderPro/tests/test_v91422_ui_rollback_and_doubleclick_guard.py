"""v9.14.22: Optimistic survey-mark rollback and XMP double-click guard regression tests."""

from __future__ import annotations

from pathlib import Path

WEB_UI_DIR = Path(__file__).resolve().parent.parent / "web_ui"


def test_library_js_optimistic_rollback_and_double_click_guards() -> None:
    """library.js must roll back failed survey-mark PUTs and guard rapid XMP double-clicks."""
    src = (
        (WEB_UI_DIR / "library.js").read_text(encoding="utf-8")
        + "\n"
        + (WEB_UI_DIR / "library_stacks_ui.js").read_text(encoding="utf-8")
    )

    # Optimistic rollback on survey mark save failure
    assert "const prevWinners = [...this.winnerPaths];" in src
    assert "this.setSurveyMarks(prevWinners, prevLosers);" in src
    assert "Failed to save culling marks:" in src
    assert "Auto-cull save failed:" in src

    # Double-click / in-flight guards on quick & batch XMP mutations
    assert "if (this._batchRatingBusy) return;" in src
    assert "this._batchRatingBusy = false;" in src
    assert "this._inFlightXmpPaths" in src
    assert "this._inFlightXmpPaths.delete(path);" in src
