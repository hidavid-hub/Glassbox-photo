"""Tests for v9.29.1 — World Map Trip Chapters Drawer & Chronological Route Polyline."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_world_map_trip_chapters_and_route_polyline_wired() -> None:
    map_js = (REPO_ROOT / "web_ui" / "map.js").read_text(encoding="utf-8")
    styles_css = (REPO_ROOT / "web_ui" / "styles.css").read_text(encoding="utf-8")

    assert 'id="btn-map-trips"' in map_js
    assert 'id="lib-map-route-svg"' in map_js
    assert 'id="lib-map-trips-drawer"' in map_js
    assert "/api/library/trips" in map_js
    assert "_renderTripRouteSvg" in map_js
    assert "_fitRoutePoints" in map_js
    assert "map-route-line" in styles_css
    assert "map-trips-drawer" in styles_css
