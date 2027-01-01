"""Tests for v9.29.2 — Offline HTML Travel Story Exporter, Privacy Export UI Tab & Show-in-Folder Fix."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from backend.trip_chapters import export_trip_story_html

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_export_trip_story_html_self_contained_and_safe(tmp_path: Path) -> None:
    p1 = tmp_path / "zermatt_01.jpg"
    p2 = tmp_path / "gornergrat_02.jpg"
    Image.new("RGB", (640, 480), (40, 110, 190)).save(p1, format="JPEG", quality=85)
    Image.new("RGB", (640, 480), (210, 130, 50)).save(p2, format="JPEG", quality=85)

    trip = {
        "trip_id": "trip_2026-07-10_1",
        "title": "Zürich → Zermatt <script>alert(1)</script>",
        "day_count": 2,
        "distance_km": 163.4,
        "places": ["Zürich", "Zermatt", "Gornergrat"],
        "people": ["Anna", "David"],
        "route_points": [
            {"lat": 47.3769, "lon": 8.5417, "day": 1},
            {"lat": 46.0207, "lon": 7.7491, "day": 1},
            {"lat": 45.9830, "lon": 7.7840, "day": 2},
        ],
        "chapters": [
            {
                "day_number": 1,
                "title": "Day 1 · Zürich → Zermatt · 2 photos",
                "people": ["Anna"],
                "highlights": [{"path": str(p1), "filename": "zermatt_01.jpg", "place": "Zermatt"}],
            },
            {
                "day_number": 2,
                "title": "Day 2 · Gornergrat · 1 photo",
                "people": ["David"],
                "highlights": [{"path": str(p2), "filename": "gornergrat_02.jpg", "place": "Gornergrat"}],
            },
        ],
    }

    out_html = tmp_path / "travel_story.html"
    res = export_trip_story_html(trip, out_html, max_dim=480)
    assert res["photo_count"] == 2
    assert out_html.is_file()
    txt = out_html.read_text(encoding="utf-8")
    assert "data:image/jpeg;base64," in txt
    assert "<svg " in txt and "route-svg" in txt
    assert "163.4 km" in txt
    assert "<script>alert(1)</script>" not in txt
    assert str(tmp_path) not in txt


def test_privacy_export_ui_tab_and_windows_explorer_fix() -> None:
    index_html = (REPO_ROOT / "web_ui" / "index.html").read_text(encoding="utf-8")
    gallery_js = (REPO_ROOT / "web_ui" / "gallery_export_ui.js").read_text(encoding="utf-8")
    map_js = (REPO_ROOT / "web_ui" / "map.js").read_text(encoding="utf-8")
    helpers_py = (REPO_ROOT / "utils" / "helpers.py").read_text(encoding="utf-8")

    assert 'data-layout="privacy_web"' in index_html
    assert 'id="chk-privacy-watermark"' in index_html
    assert 'id="btn-run-print-dpi-check"' in index_html
    assert "/api/export/privacy-batch" in gallery_js
    assert "/api/export/print-check" in gallery_js
    assert 'id="btn-map-trip-export"' in map_js
    assert "/api/library/trips/export-story" in map_js
    # Windows Explorer fix: separate "/select," argument so paths with spaces never fall back to Documents
    assert '["explorer", "/select,", norm]' in helpers_py
