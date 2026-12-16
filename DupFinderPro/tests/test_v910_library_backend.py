"""Unit, Sync Worker, Vector Index, and FastAPI tests for Phase 2a Persistent Library Mode.

All tests use isolated `tmp_path` SQLite databases and temporary image directories —
the user's real `library.db` is never touched.
"""

from __future__ import annotations

import os
import shutil
import sys
import threading
import time

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.library_store import LibraryStore, LibraryVectorIndex
from backend.library_sync import LibrarySyncWorker
from backend.xmp_writer import write_xmp_tags_atomic
from web_api import server as web_server


def _save_jpeg(path, color=(100, 140, 180), size=(160, 120), dt: str | None = None, make: str = "", model: str = "", lens: str = "") -> str:
    img = Image.new("RGB", size, color)
    if dt or make or model or lens:
        exif = img.getexif()
        if make:
            exif[271] = make
        if model:
            exif[272] = model
        if dt:
            exif[306] = dt
        exif_ifd = exif.get_ifd(0x8769)
        if dt:
            exif_ifd[36867] = dt
        if lens:
            exif_ifd[42036] = lens
        img.save(path, format="JPEG", exif=exif.tobytes())
    else:
        img.save(path, format="JPEG")
    return str(path)


class TestLibraryStoreCRUDAndFilters:
    def test_roots_crud_idempotent_and_cascade_delete(self, tmp_path):
        store = LibraryStore(tmp_path / "library.db")
        root_dir = tmp_path / "photos_a"
        root_dir.mkdir()

        r1 = store.add_root(str(root_dir), label="Vacation", is_protected=True)
        assert r1["id"] > 0
        assert r1["label"] == "Vacation"
        assert r1["is_protected"] is True

        # Idempotent re-add keeps same root_id
        r1_again = store.add_root(str(root_dir), label="Vacation Updated", is_protected=False)
        assert r1_again["id"] == r1["id"]
        assert r1_again["label"] == "Vacation Updated"
        assert r1_again["is_protected"] is False
        assert len(store.list_roots()) == 1

        # Insert a media item under this root, then delete root -> cascades media_items
        store.upsert_items([
            {"canonical_path": str(root_dir / "a.jpg"), "root_id": r1["id"], "size": 1024, "year": 2025, "month": 6},
        ])
        assert store.get_stats()["total_items"] == 1
        assert store.remove_root(r1["id"]) is True
        assert store.remove_root(r1["id"]) is False
        assert store.list_roots() == []
        assert store.get_stats()["total_items"] == 0

    def test_query_filters_sorting_pagination_timeline_facets_and_stats(self, tmp_path):
        store = LibraryStore(tmp_path / "library.db")
        root_dir = tmp_path / "archive"
        root_dir.mkdir()
        root = store.add_root(str(root_dir), label="Archive")
        rid = root["id"]

        items = [
            {
                "canonical_path": str(root_dir / "beach_sunset.jpg"),
                "root_id": rid,
                "filename": "beach_sunset.jpg",
                "mtime": 1700000100.0,
                "exif_ts": 1718450000.0,  # 2024-06
                "year": 2024,
                "month": 6,
                "size": 5_000_000,
                "camera": "Sony A7 IV",
                "lens": "FE 35mm F1.4 GM",
                "place_tag": "Mallorca, Spain",
                "people_names": ["Emma", "Liam"],
                "xmp_tags": ["dupfinder|ai|scene|beach", "dupfinder|person|Emma"],
                "sharpness": 520.0,
                "quality_score": 92.0,
                "exposure_status": "balanced",
                "is_blink": False,
                "any_smile": True,
                "any_eye_contact": True,
                "clutter_type": "",
            },
            {
                "canonical_path": str(root_dir / "mountain_blink.jpg"),
                "root_id": rid,
                "filename": "mountain_blink.jpg",
                "mtime": 1700000200.0,
                "exif_ts": 1726400000.0,  # 2024-09
                "year": 2024,
                "month": 9,
                "size": 8_000_000,
                "camera": "Canon EOS R6",
                "lens": "RF 85mm F1.2L",
                "place_tag": "Zermatt, Switzerland",
                "people_names": ["Noah"],
                "xmp_tags": ["dupfinder|ai|scene|mountain"],
                "sharpness": 310.0,
                "quality_score": 76.0,
                "exposure_status": "overexposed",
                "is_blink": True,
                "any_smile": False,
                "any_eye_contact": False,
                "clutter_type": "",
            },
            {
                "canonical_path": str(root_dir / "receipt_scan.jpg"),
                "root_id": rid,
                "filename": "receipt_scan.jpg",
                "mtime": 1700000300.0,
                "exif_ts": 1740000000.0,  # 2025-02
                "year": 2025,
                "month": 2,
                "size": 1_200_000,
                "camera": "Apple iPhone 15 Pro",
                "lens": "iPhone Main 24mm",
                "place_tag": "Berlin, Germany",
                "people_names": [],
                "xmp_tags": ["dupfinder|doc|receipt"],
                "sharpness": 680.0,
                "quality_score": 81.0,
                "exposure_status": "underexposed",
                "is_blink": False,
                "any_smile": False,
                "any_eye_contact": False,
                "clutter_type": "document",
            },
        ]
        assert store.upsert_items(items) == 3

        # Individual filters
        assert store.query_items(q="mallorca")["total"] == 1
        assert store.query_items(year=2024)["total"] == 2
        assert store.query_items(year=2024, month=6)["total"] == 1
        assert store.query_items(camera="Sony A7 IV")["total"] == 1
        assert store.query_items(lens="RF 85mm F1.2L")["total"] == 1
        assert store.query_items(place="zermatt")["total"] == 1
        assert store.query_items(person="emma")["total"] == 1
        assert store.query_items(tag="receipt")["total"] == 1
        assert store.query_items(is_blink=True)["total"] == 1
        assert store.query_items(any_smile=True)["total"] == 1
        assert store.query_items(any_eye_contact=True)["total"] == 1
        assert store.query_items(clutter_type="document")["total"] == 1
        assert store.query_items(clutter_type="any")["total"] == 1
        assert store.query_items(exposure_status="overexposed")["total"] == 1

        # Sorting
        by_date = [it["filename"] for it in store.query_items(sort="date_desc")["items"]]
        assert by_date == ["receipt_scan.jpg", "mountain_blink.jpg", "beach_sunset.jpg"]

        by_sharp = [it["filename"] for it in store.query_items(sort="sharpness_desc")["items"]]
        assert by_sharp == ["receipt_scan.jpg", "beach_sunset.jpg", "mountain_blink.jpg"]

        by_size = [it["filename"] for it in store.query_items(sort="size_desc")["items"]]
        assert by_size == ["mountain_blink.jpg", "beach_sunset.jpg", "receipt_scan.jpg"]

        # Pagination
        page1 = store.query_items(sort="size_desc", limit=2, offset=0)
        page2 = store.query_items(sort="size_desc", limit=2, offset=2)
        assert page1["total"] == 3 and len(page1["items"]) == 2
        assert page2["total"] == 3 and len(page2["items"]) == 1
        assert page2["items"][0]["filename"] == "receipt_scan.jpg"

        # Timeline
        tl_month = store.get_timeline(granularity="month")
        assert [b["label"] for b in tl_month] == ["2025-02", "2024-09", "2024-06"]
        tl_year = store.get_timeline(granularity="year")
        assert [(b["label"], b["count"]) for b in tl_year] == [("2025", 1), ("2024", 2)]

        # Facets
        facets = store.get_facets()
        assert {c["value"] for c in facets["cameras"]} == {"Sony A7 IV", "Canon EOS R6", "Apple iPhone 15 Pro"}
        assert {l["value"] for l in facets["lenses"]} == {"FE 35mm F1.4 GM", "RF 85mm F1.2L", "iPhone Main 24mm"}
        assert {p["value"] for p in facets["places"]} == {"Mallorca, Spain", "Zermatt, Switzerland", "Berlin, Germany"}
        assert {y["value"] for y in facets["years"]} == {2024, 2025}
        assert {p["value"] for p in facets["people"]} == {"Emma", "Liam", "Noah"}
        assert any("beach" in t["value"] for t in facets["tags"])
        assert facets["counts"] == {
            "total": 3,
            "online": 3,
            "offline": 0,
            "blinks": 1,
            "smiling": 1,
            "eye_contact": 1,
            "clutter": 1,
        }

        # Stats
        stats = store.get_stats()
        assert stats["roots_count"] == 1
        assert stats["total_items"] == 3
        assert stats["online_items"] == 3
        assert stats["offline_items"] == 0
        assert stats["db_size_bytes"] > 0


class TestLibraryVectorIndex:
    def test_float16_mmap_save_search_allowed_ids_and_store_join(self, tmp_path):
        store = LibraryStore(tmp_path / "library.db")
        root_dir = tmp_path / "vec_photos"
        root_dir.mkdir()
        rid = store.add_root(str(root_dir))["id"]

        store.upsert_items([
            {"canonical_path": str(root_dir / "v1.jpg"), "root_id": rid, "size": 100},
            {"canonical_path": str(root_dir / "v2.jpg"), "root_id": rid, "size": 200},
            {"canonical_path": str(root_dir / "v3.jpg"), "root_id": rid, "size": 300},
        ])
        id_by_name = {
            it["filename"]: it["id"]
            for it in store.query_items(limit=10)["items"]
        }
        id1, id2, id3 = id_by_name["v1.jpg"], id_by_name["v2.jpg"], id_by_name["v3.jpg"]

        mat = np.array(
            [
                [1.0, 0.0, 0.0, 0.0],
                [0.0, 1.0, 0.0, 0.0],
                [0.0, 0.0, 1.0, 0.0],
            ],
            dtype=np.float32,
        )
        saved = store.vectors.save([id1, id2, id3], mat)
        assert saved == 3
        assert store.vectors.count() == 3

        # Query vector close to ID #2
        q_vec = np.array([0.05, 0.99, 0.02, 0.0], dtype=np.float32)
        hits = store.vectors.search(q_vec, top_k=10, min_sim=0.01)
        assert hits[0][0] == id2
        assert hits[0][1] > 0.95

        # allowed_ids filters out ID #2
        filtered_hits = store.vectors.search(q_vec, allowed_ids={id1, id3}, top_k=10, min_sim=0.01)
        assert all(mid != id2 for mid, _ in filtered_hits)
        assert {mid for mid, _ in filtered_hits}.issubset({id1, id3})

        # Combine vector_scores with store.query_items
        v_scores = {mid: score for mid, score in hits}
        joined = store.query_items(sort="relevance", vector_scores=v_scores)
        assert joined["total"] == len(hits)
        assert joined["items"][0]["id"] == id2
        assert joined["items"][0]["semantic_score"] == pytest.approx(hits[0][1], abs=1e-4)


class TestLibrarySyncWorker:
    def test_incremental_sync_xmp_delete_offline_drive_safety_and_cancel(self, tmp_path):
        store = LibraryStore(tmp_path / "library.db")
        photos_dir = tmp_path / "drive_e"
        photos_dir.mkdir()

        p1 = _save_jpeg(photos_dir / "img1.jpg", color=(200, 80, 60), dt="2025:04:10 11:00:00", make="Nikon", model="Z8", lens="NIKKOR Z 50mm f/1.2 S")
        p2 = _save_jpeg(photos_dir / "img2.jpg", color=(60, 180, 90), dt="2025:04:11 12:00:00")
        p3 = _save_jpeg(photos_dir / "img3.jpg", color=(70, 90, 210), dt="2025:04:12 13:00:00")

        # Write a sibling .xmp sidecar with tags for img1.jpg
        write_xmp_tags_atomic(p1, ["dupfinder|ai|scene|portrait", "dupfinder|trip|kyoto"])

        root = store.add_root(str(photos_dir), label="External Drive E")
        worker = LibrarySyncWorker(store=store)

        # 1. First sync indexes all 3 photos (including XMP tags on img1)
        s1 = worker.sync()
        assert s1["cancelled"] is False
        assert s1["added"] == 3
        assert s1["updated"] == 0
        assert s1["skipped"] == 0
        assert s1["removed"] == 0

        res_tag = store.query_items(tag="kyoto")
        assert res_tag["total"] == 1
        assert res_tag["items"][0]["filename"] == "img1.jpg"
        assert res_tag["items"][0]["camera"] == "Nikon Z8"
        assert res_tag["items"][0]["lens"] == "NIKKOR Z 50mm f/1.2 S"

        # 2. Second sync with no file changes skips all 3 files
        s2 = worker.sync()
        assert s2["added"] == 0
        assert s2["updated"] == 0
        assert s2["skipped"] == 3
        assert s2["removed"] == 0

        # 3. Deleting 1 image from disk and re-syncing removes only that item
        os.remove(p3)
        s3 = worker.sync()
        assert s3["removed"] == 1
        assert s3["skipped"] == 2
        assert store.get_stats()["total_items"] == 2

        # 4. Offline-drive safety: rename/unmount root folder -> marked is_offline=1, NEVER deleted
        moved_away = tmp_path / "drive_e_unmounted"
        shutil.move(str(photos_dir), str(moved_away))
        s4 = worker.sync()
        assert s4["offline_roots"] == 1
        assert s4["removed"] == 0

        stats_off = store.get_stats()
        assert stats_off["total_items"] == 2
        assert stats_off["online_items"] == 0
        assert stats_off["offline_items"] == 2

        roots_after = store.list_roots()
        assert roots_after[0]["is_offline"] is True
        assert store.query_items(include_offline=False)["total"] == 0
        assert store.query_items(include_offline=True)["total"] == 2

        # Bring drive back online
        shutil.move(str(moved_away), str(photos_dir))
        s5 = worker.sync()
        assert s5["offline_roots"] == 0
        assert store.get_stats()["online_items"] == 2

        # 5. Cancellation: pre-set cancel_event exits immediately & preserves existing items
        ev = threading.Event()
        ev.set()
        s_cancel = worker.sync(cancel_event=ev)
        assert s_cancel["cancelled"] is True
        assert store.get_stats()["total_items"] == 2


class TestLibraryApiAndPathScope:
    def test_library_endpoints_and_path_scope_without_session_scan(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
        monkeypatch.setattr(web_server, "PROFILES_DIR", str(tmp_path / "profiles"))
        monkeypatch.setattr(web_server, "VAULT_DIR", str(tmp_path / "vault"))
        monkeypatch.setattr(web_server, "EXPORTS_DIR", str(tmp_path / "exports"))

        lib_dir = tmp_path / "my_library"
        outside_dir = tmp_path / "outside_secret"
        lib_dir.mkdir()
        outside_dir.mkdir()

        p1 = _save_jpeg(lib_dir / "lib_a.jpg", color=(180, 120, 60), dt="2025:05:01 10:00:00", make="Sony", model="ILCE-7M4", lens="FE 50mm F1.4 GM")
        p2 = _save_jpeg(lib_dir / "lib_b.jpg", color=(60, 120, 180), dt="2025:05:02 10:00:00")
        p_out = _save_jpeg(outside_dir / "secret.jpg", color=(220, 30, 30))

        app = web_server.create_app()
        with TestClient(app) as client:
            ctx = client.app.state.ctx
            ctx._library_store = LibraryStore(tmp_path / "library.db")
            # Ensure Session scan folders are empty!
            assert ctx.folders == []

            # 1. Capabilities flag
            r_cap = client.get("/api/capabilities")
            assert r_cap.status_code == 200
            assert r_cap.json()["library_mode"] is True

            # 2. POST /api/library/roots validation
            r_bad = client.post("/api/library/roots", json={"path": str(tmp_path / "does_not_exist")})
            assert r_bad.status_code == 400

            r_add = client.post("/api/library/roots", json={"path": str(lib_dir), "label": "My Library"})
            assert r_add.status_code == 200
            root_id = r_add.json()["root"]["id"]

            # 3. POST /api/library/sync -> poll GET /api/library/sync/status
            r_sync = client.post("/api/library/sync", json={"root_id": root_id})
            assert r_sync.status_code == 200
            assert r_sync.json()["started"] is True

            deadline = time.monotonic() + 15.0
            finished = False
            while time.monotonic() < deadline:
                st = client.get("/api/library/sync/status").json()
                if not st.get("running"):
                    finished = True
                    break
                time.sleep(0.05)
            assert finished is True

            # 4. Query, Timeline, Facets
            r_q = client.get("/api/library/query")
            assert r_q.status_code == 200
            q_data = r_q.json()
            assert q_data["ok"] is True
            assert q_data["total"] == 2
            assert isinstance(q_data["took_ms"], (int, float))

            r_tl = client.get("/api/library/timeline", params={"granularity": "month"})
            assert r_tl.status_code == 200
            assert r_tl.json()["buckets"][0]["label"] == "2025-05"
            assert r_tl.json()["buckets"][0]["count"] == 2

            r_fac = client.get("/api/library/facets")
            assert r_fac.status_code == 200
            assert r_fac.json()["facets"]["counts"]["total"] == 2
            assert any(c["value"] == "Sony ILCE-7M4" for c in r_fac.json()["facets"]["cameras"])

            # 5. Path-scope authorization: indexed library photo allowed WITHOUT a session scan; outside -> 403
            r_tile_ok = client.get("/api/survey/tile", params={"path": p1, "size": 240})
            assert r_tile_ok.status_code == 200
            assert r_tile_ok.headers["content-type"] == "image/jpeg"

            r_tile_403 = client.get("/api/survey/tile", params={"path": p_out, "size": 240})
            assert r_tile_403.status_code == 403

            # 6. DELETE /api/library/roots/{root_id} removes from index, leaves files untouched on disk
            r_del = client.delete(f"/api/library/roots/{root_id}")
            assert r_del.status_code == 200
            assert r_del.json()["removed"] is True
            assert client.get("/api/library/query").json()["total"] == 0
            assert os.path.isfile(p1) and os.path.isfile(p2)

    def test_hybrid_clip_semantic_query_fallback_and_sql_filter_combo(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        lib_dir = tmp_path / "hybrid_lib"
        lib_dir.mkdir()
        p_sun_sony = _save_jpeg(lib_dir / "sunset_beach.jpg", color=(230, 140, 60))
        p_sun_canon = _save_jpeg(lib_dir / "golden_sunset.jpg", color=(220, 120, 50))
        p_snow = _save_jpeg(lib_dir / "winter_snow.jpg", color=(235, 240, 245))

        store = LibraryStore(tmp_path / "library.db")
        rid = store.add_root(str(lib_dir), label="Hybrid")["id"]
        store.upsert_items([
            {
                "canonical_path": p_sun_sony,
                "root_id": rid,
                "filename": "sunset_beach.jpg",
                "camera": "Sony A7 IV",
                "year": 2025,
                "size": 1000,
            },
            {
                "canonical_path": p_sun_canon,
                "root_id": rid,
                "filename": "golden_sunset.jpg",
                "camera": "Canon EOS R6",
                "year": 2025,
                "size": 1000,
            },
            {
                "canonical_path": p_snow,
                "root_id": rid,
                "filename": "winter_snow.jpg",
                "camera": "Sony A7 IV",
                "year": 2024,
                "size": 1000,
            },
        ])
        id_by_name = {it["filename"]: it["id"] for it in store.query_items(limit=10)["items"]}

        app = web_server.create_app()
        with TestClient(app) as client:
            client.app.state.ctx._library_store = store

            # 1. Empty vector index -> graceful SQL fallback with semantic_used is False
            r_fb = client.get("/api/library/query", params={"q": "sunset", "semantic": "true"})
            assert r_fb.status_code == 200
            fb_data = r_fb.json()
            assert fb_data["ok"] is True
            assert fb_data["semantic_used"] is False
            assert fb_data["total"] == 2

            # 2. Populate vector index & mock ClipTextEncoder -> hybrid semantic + SQL filter
            mat = np.array(
                [
                    [1.0, 0.0, 0.0, 0.0],  # sunset_beach.jpg (Sony)
                    [0.95, 0.1, 0.0, 0.0],  # golden_sunset.jpg (Canon)
                    [0.0, 0.0, 1.0, 0.0],  # winter_snow.jpg (Sony, orthogonal)
                ],
                dtype=np.float32,
            )
            store.vectors.save(
                [
                    id_by_name["sunset_beach.jpg"],
                    id_by_name["golden_sunset.jpg"],
                    id_by_name["winter_snow.jpg"],
                ],
                mat,
            )

            class _FakeClipEncoder:
                def is_ready(self) -> bool:
                    return True

                def encode_query(self, _text: str) -> np.ndarray:
                    return np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)

                def close(self) -> None:
                    pass

            monkeypatch.setattr(web_server, "ClipTextEncoder", _FakeClipEncoder)

            # Semantic + SQL camera filter ("Sony A7 IV") excludes Canon sunset & orthogonal snow
            r_sem = client.get(
                "/api/library/query",
                params={"q": "sunset", "semantic": "true", "camera": "Sony A7 IV"},
            )
            assert r_sem.status_code == 200
            sem_data = r_sem.json()
            assert sem_data["ok"] is True
            assert sem_data["semantic_used"] is True
            assert sem_data["total"] == 1
            assert sem_data["items"][0]["filename"] == "sunset_beach.jpg"
            assert sem_data["items"][0]["semantic_score"] > 0.95

    def test_phase2b_library_ui_markers_and_library_js_hygiene(self, tmp_path, monkeypatch):
        from pathlib import Path
        import re
        from config import APP_VERSION

        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        app = web_server.create_app()
        with TestClient(app) as client:
            r_html = client.get("/")
            assert r_html.status_code == 200
            html = r_html.text
            assert f"v{APP_VERSION}" in html
            assert "9.0.0" not in html
            for dom_id in (
                "workspace-switcher",
                "btn-ws-session",
                "btn-ws-library",
                "library-workspace",
                "lib-timeline-wrap",
                "lib-facets-sidebar",
                "lib-grid",
            ):
                assert f'id="{dom_id}"' in html, f"Missing expected Phase 2b DOM ID #{dom_id}"

        lib_js = Path(PROJECT_ROOT) / "web_ui" / "library.js"
        assert lib_js.is_file(), "web_ui/library.js missing"
        text = lib_js.read_text(encoding="utf-8")
        assert "onerror=" not in text.lower(), "Inline onerror= found in web_ui/library.js"
        assert not re.search(r"\bwindow\.(?:alert|confirm|prompt)\s*\(", text), (
            "Forbidden native browser dialog found in web_ui/library.js"
        )

