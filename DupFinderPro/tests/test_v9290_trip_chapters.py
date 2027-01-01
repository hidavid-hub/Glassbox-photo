"""Tests for v9.29.0 — Spatio-Temporal Trip & Day-Chapter Clustering Engine."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from backend.library_store import LibraryStore
from backend.trip_chapters import cluster_trips_and_days, detect_library_trips, haversine_km


def _ts(y: int, m: int, d: int, hh: int = 10) -> float:
    return datetime(y, m, d, hh, 0, 0, tzinfo=timezone.utc).timestamp()


def test_haversine_and_spatio_temporal_trip_day_clustering() -> None:
    # Zürich (47.3769, 8.5417) -> Zermatt (46.0207, 7.7491) is ~163 km
    dist = haversine_km(47.3769, 8.5417, 46.0207, 7.7491)
    assert 155.0 < dist < 170.0

    records = [
        # Trip 1: Swiss Alps (2 days, 4 photos)
        {"canonical_path": "a1.jpg", "filename": "a1.jpg", "exif_ts": _ts(2026, 7, 10, 9), "lat": 47.3769, "lon": 8.5417, "place_tag": "Zürich", "people_names": '["Anna"]', "aesthetic_score": 70.0, "xmp_rating": 4},
        {"canonical_path": "a2.jpg", "filename": "a2.jpg", "exif_ts": _ts(2026, 7, 10, 15), "lat": 46.0207, "lon": 7.7491, "place_tag": "Zermatt", "people_names": '["Anna", "David"]', "aesthetic_score": 88.0, "survey_mark": "winner"},
        {"canonical_path": "a3.jpg", "filename": "a3.jpg", "exif_ts": _ts(2026, 7, 11, 11), "lat": 45.9830, "lon": 7.7840, "place_tag": "Gornergrat", "people_names": '["David"]', "aesthetic_score": 92.0, "xmp_rating": 5},
        {"canonical_path": "a4.jpg", "filename": "a4.jpg", "exif_ts": _ts(2026, 7, 11, 14), "lat": 45.9830, "lon": 7.7840, "place_tag": "Gornergrat", "people_names": '[]', "aesthetic_score": 50.0, "xmp_rating": -1},
        # Trip 2: 20 days later (1 day, 3 photos)
        {"canonical_path": "b1.jpg", "filename": "b1.jpg", "exif_ts": _ts(2026, 8, 1, 10), "lat": 46.9480, "lon": 7.4474, "place_tag": "Bern", "people_names": '["Lena"]', "aesthetic_score": 80.0},
        {"canonical_path": "b2.jpg", "filename": "b2.jpg", "exif_ts": _ts(2026, 8, 1, 11), "lat": 46.9480, "lon": 7.4474, "place_tag": "Bern", "people_names": '[]', "aesthetic_score": 75.0},
        {"canonical_path": "b3.jpg", "filename": "b3.jpg", "exif_ts": _ts(2026, 8, 1, 12), "lat": 46.9480, "lon": 7.4474, "place_tag": "Bern", "people_names": '[]', "aesthetic_score": 85.0},
    ]

    trips = cluster_trips_and_days(records, gap_hours=36.0, min_photos_per_trip=3, max_highlights_per_day=2)
    assert len(trips) == 2
    # Most recent trip first
    assert trips[0]["start_date"] == "2026-08-01"
    assert trips[0]["places"] == ["Bern"]

    alps = trips[1]
    assert alps["day_count"] == 2
    assert alps["photo_count"] == 4
    assert alps["places"] == ["Zürich", "Zermatt", "Gornergrat"]
    assert set(alps["people"]) == {"Anna", "David"}
    assert alps["distance_km"] > 155.0
    assert len(alps["route_points"]) == 4

    day1 = alps["chapters"][0]
    assert "Zürich → Zermatt" in day1["title"]
    # Winner (a2.jpg) must rank first in Day 1 highlights
    assert day1["highlights"][0]["path"] == "a2.jpg"
    assert day1["highlights"][0]["is_winner"] is True


def test_detect_library_trips_sqlite_integration(tmp_path: Path) -> None:
    store = LibraryStore(str(tmp_path / "library.db"))
    root_dir = tmp_path / "Trips"
    root_dir.mkdir()
    root_id = int(store.add_root(str(root_dir))["id"])

    store.upsert_items(
        [
            {
                "canonical_path": str(root_dir / f"p{i}.jpg"),
                "root_id": root_id,
                "filename": f"p{i}.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "exif_ts": _ts(2026, 9, 5, 9 + i),
                "year": 2026,
                "month": 9,
                "lat": 47.05 + i * 0.02,
                "lon": 8.30 + i * 0.02,
                "place_tag": "Luzern",
                "people_names": '["Anna"]',
                "aesthetic_score": 70.0 + i * 5.0,
            }
            for i in range(4)
        ]
    )

    res = detect_library_trips(store, year=2026, min_photos_per_trip=3)
    assert res["trip_count"] == 1
    assert res["total_photos_scanned"] == 4
    assert res["trips"][0]["places"] == ["Luzern"]
    assert res["trips"][0]["people"] == ["Anna"]
