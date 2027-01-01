"""Tests for v9.30.7 — Optical Lab 2.0 Interactive Lens/Sweet-Spot Library Filter Synergy."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_optical_lab_v2_wires_interactive_sweet_spot_and_curve_filters() -> None:
    dash_js = (REPO_ROOT / "web_ui" / "dashboard.js").read_text(encoding="utf-8")
    assert 'id="btn-optlab-v2-filter-sweet"' in dash_js
    assert 'data-optlab-filter-lens="' in dash_js
    assert 'onGearFilter({ kind: "lens", value: lensName })' in dash_js
