"""Tests for v9.30.3 — Trip Chapters × Photobook & Client Proofing Portal Synergy."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_trip_drawer_wires_photobook_and_proofing_synergy() -> None:
    map_js = (REPO_ROOT / "web_ui" / "map.js").read_text(encoding="utf-8")
    lib_js = (REPO_ROOT / "web_ui" / "library.js").read_text(encoding="utf-8")

    assert 'id="btn-map-trip-photobook"' in map_js
    assert 'id="btn-map-trip-proofing"' in map_js
    assert "_getTripHighlightPaths" in map_js
    assert "/api/proofing/sessions" in map_js
    assert "onOpenPhotobook:" in lib_js
