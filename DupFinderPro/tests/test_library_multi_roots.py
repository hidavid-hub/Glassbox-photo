"""Tests for Multi-Folder (`root_ids`) Library filtering across query, timeline, facets & map."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.library_store import LibraryStore
import web_api.server as web_server


def test_library_multi_root_ids_store_and_api(tmp_path, monkeypatch):
    r1 = tmp_path / "folder_a"
    r2 = tmp_path / "folder_b"
    r3 = tmp_path / "folder_c"
    for d in (r1, r2, r3):
        d.mkdir()

    lib_db = tmp_path / "library.db"
    store = LibraryStore(lib_db)
    id1 = store.add_root(str(r1))["id"]
    id2 = store.add_root(str(r2))["id"]
    id3 = store.add_root(str(r3))["id"]

    store.upsert_items(
        [
            {
                "canonical_path": str(r1 / "a.jpg"),
                "root_id": id1,
                "filename": "a.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "size": 1000,
                "year": 2024,
                "month": 5,
                "camera": "Nikon Z8",
                "lat": 47.37,
                "lon": 8.54,
            },
            {
                "canonical_path": str(r2 / "b.jpg"),
                "root_id": id2,
                "filename": "b.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "size": 2000,
                "year": 2025,
                "month": 6,
                "camera": "Sony A7IV",
                "lat": 46.20,
                "lon": 6.14,
            },
            {
                "canonical_path": str(r3 / "c.jpg"),
                "root_id": id3,
                "filename": "c.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "size": 3000,
                "year": 2026,
                "month": 7,
                "camera": "Canon R5",
                "lat": 48.85,
                "lon": 2.35,
            },
        ]
    )

    # 1. Direct LibraryStore multi-root queries
    q_res = store.query_items(root_ids=[id1, id2])
    assert q_res["total"] == 2
    names = {it["filename"] for it in q_res["items"]}
    assert names == {"a.jpg", "b.jpg"}

    tl = store.get_timeline(granularity="year", root_ids=[id1, id2])
    assert {b["year"] for b in tl} == {2024, 2025}

    facets = store.get_facets(root_ids=[id1, id2])
    cam_names = {c["value"] for c in facets["cameras"]}
    assert cam_names == {"Nikon Z8", "Sony A7IV"}

    m_data = store.get_map_clusters(zoom=2.0, root_ids=[id1, id2])
    assert m_data["total_geotagged"] == 2

    # 2. FastAPI endpoints with comma-separated root_ids
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    app = web_server.create_app()
    app.state.ctx._library_store = store

    with TestClient(app) as client:
        r_q = client.get(f"/api/library/query?root_ids={id1},{id3}")
        assert r_q.status_code == 200
        assert r_q.json()["total"] == 2
        assert {it["filename"] for it in r_q.json()["items"]} == {"a.jpg", "c.jpg"}

        r_tl = client.get(f"/api/library/timeline?granularity=year&root_ids={id1},{id3}")
        assert r_tl.status_code == 200
        assert {b["year"] for b in r_tl.json()["buckets"]} == {2024, 2026}

        r_f = client.get(f"/api/library/facets?root_ids={id1},{id3}")
        assert r_f.status_code == 200
        assert {c["value"] for c in r_f.json()["facets"]["cameras"]} == {"Nikon Z8", "Canon R5"}

        r_m = client.get(f"/api/library/map?zoom=2.0&root_ids={id1},{id3}")
        assert r_m.status_code == 200
        assert r_m.json()["total_geotagged"] == 2
