"""Automated tests for Automatic "Then & Now" Time Travel (v9.6.0 Step 1)."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from backend.library_store import LibraryStore
from web_api.server import create_app


def _seed_time_travel_store(db_path: Path) -> LibraryStore:
    store = LibraryStore(db_path=db_path)
    r = store.add_root("C:/TimeTravelPhotos", label="Archive")
    rid = int(r["id"])
    now = time.time()

    store.upsert_items(
        [
            # 2020: Blink vs Sharp Smiling Eye-Contact (should pick 2020_good)
            {
                "canonical_path": "C:/TimeTravelPhotos/2020_blink.jpg",
                "root_id": rid,
                "filename": "2020_blink.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "mtime": now - 5 * 365 * 86400,
                "size": 1000,
                "year": 2020,
                "month": 6,
                "sharpness": 500.0,
                "quality_score": 90.0,
                "is_blink": True,
                "any_smile": True,
                "any_eye_contact": True,
                "people_names": ["Emma"],
                "lat": 52.5163,
                "lon": 13.3777,
                "place_tag": "Berlin, DE",
            },
            {
                "canonical_path": "C:/TimeTravelPhotos/2020_good.jpg",
                "root_id": rid,
                "filename": "2020_good.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "mtime": now - 5 * 365 * 86400 + 10,
                "size": 1000,
                "year": 2020,
                "month": 6,
                "sharpness": 310.0,
                "quality_score": 82.0,
                "is_blink": False,
                "any_smile": True,
                "any_eye_contact": True,
                "people_names": ["Emma"],
                "lat": 52.5164,
                "lon": 13.3778,
                "place_tag": "Berlin, DE",
            },
            # 2024 Winter at same Berlin spot (~25m away)
            {
                "canonical_path": "C:/TimeTravelPhotos/2024_winter.jpg",
                "root_id": rid,
                "filename": "2024_winter.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "mtime": now - 365 * 86400,
                "size": 1200,
                "year": 2024,
                "month": 1,
                "sharpness": 420.0,
                "quality_score": 88.0,
                "is_blink": False,
                "any_smile": True,
                "any_eye_contact": True,
                "people_names": ["Emma"],
                "lat": 52.5165,
                "lon": 13.3779,
                "place_tag": "Berlin, DE",
            },
            # 2024 Summer far away (~500 km away in Munich - must NOT match 150m Berlin radius)
            {
                "canonical_path": "C:/TimeTravelPhotos/2024_munich.jpg",
                "root_id": rid,
                "filename": "2024_munich.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "mtime": now - 200 * 86400,
                "size": 1200,
                "year": 2024,
                "month": 7,
                "sharpness": 390.0,
                "quality_score": 85.0,
                "people_names": ["Christian"],
                "lat": 48.1351,
                "lon": 11.5820,
                "place_tag": "Munich, DE",
            },
        ]
    )
    return store


def test_person_yearly_evolution_picks_best_non_blink_portrait_per_year(tmp_path: Path) -> None:
    store = _seed_time_travel_store(tmp_path / "library.db")
    res = store.get_person_yearly_evolution(person_name="Emma")

    assert res["person_name"] == "Emma"
    assert res["total_photos"] == 3
    assert [y["year"] for y in res["years"]] == [2020, 2024]
    assert len(res["items"]) == 2
    # In 2020, 2020_good.jpg beats sharper 2020_blink.jpg because eyes are open!
    assert res["items"][0]["filename"] == "2020_good.jpg"
    assert res["items"][0]["evolution_year"] == 2020
    assert res["items"][0]["year_photo_count"] == 2
    assert res["items"][1]["filename"] == "2024_winter.jpg"
    assert res["items"][1]["evolution_year"] == 2024


def test_location_time_travel_groups_by_year_and_season_within_radius(tmp_path: Path) -> None:
    store = _seed_time_travel_store(tmp_path / "library.db")
    res = store.get_location_time_travel(lat=52.5163, lon=13.3777, radius_m=150.0)

    assert res["total_photos"] == 3  # Munich photo excluded cleanly
    labels = [b["label"] for b in res["buckets"]]
    assert labels == ["2020 · Summer", "2024 · Winter"]
    assert len(res["items"]) == 2
    assert res["items"][0]["filename"] == "2020_good.jpg"
    assert res["items"][1]["filename"] == "2024_winter.jpg"


def test_time_travel_api_endpoints_and_capabilities(tmp_path: Path, monkeypatch) -> None:
    store = _seed_time_travel_store(tmp_path / "library_api.db")
    app = create_app()
    monkeypatch.setattr(app.state.ctx, "get_library_store", lambda: store)

    client = TestClient(app)
    caps = client.get("/api/capabilities").json()
    assert caps["time_travel"] is True

    r_person = client.get("/api/library/time-travel/person/Emma")
    assert r_person.status_code == 200
    dp = r_person.json()
    assert dp["ok"] is True
    assert len(dp["items"]) == 2
    assert dp["items"][0]["filename"] == "2020_good.jpg"

    r_loc = client.get("/api/library/time-travel/location?lat=52.5163&lon=13.3777&radius_m=150")
    assert r_loc.status_code == 200
    dl = r_loc.json()
    assert dl["ok"] is True
    assert dl["total_photos"] == 3
    assert [b["label"] for b in dl["buckets"]] == ["2020 · Summer", "2024 · Winter"]
