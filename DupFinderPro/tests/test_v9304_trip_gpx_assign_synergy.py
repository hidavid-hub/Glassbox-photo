"""Tests for v9.30.4 — Trip Chapters × 1-Click GPX / GPS Assignment Synergy."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_trip_drawer_wires_gpx_gps_assign_synergy() -> None:
    map_js = (REPO_ROOT / "web_ui" / "map.js").read_text(encoding="utf-8")
    lib_js = (REPO_ROOT / "web_ui" / "library.js").read_text(encoding="utf-8")
    app_js = (REPO_ROOT / "web_ui" / "app.js").read_text(encoding="utf-8")

    assert 'id="btn-map-trip-gpx"' in map_js
    assert "_getTripAllPaths" in map_js
    assert "onOpenGpsAssign:" in lib_js
    assert "onOpenGpsAssign: (paths) => geoAssignController.open(paths, null)" in app_js
