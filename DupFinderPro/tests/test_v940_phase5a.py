"""Unit, API, DB-Hardening, and Hygiene tests for DupFinder Pro Phase 5a:
- Real World Map (Natural Earth GeoJSON + Opt-In Cached Tile Proxy)
- Culling Dropdown UI Hygiene (all 8 #chip-filter-* preserved)
- DB Hardening (LibraryStore & PeopleStore compact_and_check + auto-quarantine recovery)
- Unified POST /api/cache/compact.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import re
import sys

from fastapi.testclient import TestClient
from PIL import Image
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.face_identity import PeopleStore
from backend.library_store import LibraryStore
from web_api import server as web_server

_INLINE_SCRIPT_RE = re.compile(r"<script\b(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE)
_NATIVE_DIALOG_RE = re.compile(r"\bwindow\.(?:alert|confirm|prompt)\s*\(")


class TestDbHardeningCompactAndQuarantine:
    def test_library_and_people_store_compact_healthy_and_corrupt_recovery(self, tmp_path):
        lib_db = tmp_path / "library.db"
        ppl_db = tmp_path / "people.db"

        lib_store = LibraryStore(lib_db)
        ppl_store = PeopleStore(str(ppl_db))

        # 1. Healthy DBs
        for res in (lib_store.compact_and_check(), ppl_store.compact_and_check()):
            assert res["ok"] is True
            assert res["integrity"] == "ok"
            assert res["quarantined"] is False
            assert res["size_before"] >= 0
            assert res["size_after"] >= 0
            assert res["reclaimed_bytes"] >= 0

        # 2. Corrupt DBs (overwrite main DB & remove WAL/SHM sidecars) -> auto-quarantine & rebuild
        import gc

        gc.collect()
        garbage = b"NOT_A_VALID_SQLITE_DB" * 200
        for db_file in (lib_db, ppl_db):
            for suffix in ("-wal", "-shm"):
                sidecar = Path(f"{db_file}{suffix}")
                if sidecar.exists():
                    sidecar.unlink()
            db_file.write_bytes(garbage)

        res_lib_rec = lib_store.compact_and_check()
        assert res_lib_rec["ok"] is True
        assert res_lib_rec["integrity"] == "rebuilt"
        assert res_lib_rec["quarantined"] is True
        assert list(tmp_path.glob("library.db.corrupt.*")), "Expected quarantined library.db.corrupt.*"
        assert lib_store.list_roots() == []

        res_ppl_rec = ppl_store.compact_and_check()
        assert res_ppl_rec["ok"] is True
        assert res_ppl_rec["integrity"] == "rebuilt"
        assert res_ppl_rec["quarantined"] is True
        assert list(tmp_path.glob("people.db.corrupt.*")), "Expected quarantined people.db.corrupt.*"
        assert ppl_store.list_people() == []


class TestPhase5aMapCatalogCompactAndUi:
    def test_unified_cache_compact_and_model_catalog_world_map_pack(self, tmp_path, monkeypatch):
        ppl_db = tmp_path / "people.db"
        PeopleStore(str(ppl_db))  # ensure file exists so unified compact runs on it
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(ppl_db))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        app = web_server.create_app()
        with TestClient(app) as client:
            client.app.state.ctx._library_store = LibraryStore(tmp_path / "library.db")

            # Unified POST /api/cache/compact
            r_cmp = client.post("/api/cache/compact")
            assert r_cmp.status_code == 200
            cdata = r_cmp.json()
            assert cdata["ok"] is True
            assert "integrity" in cdata
            assert "databases" in cdata
            assert set(cdata["databases"].keys()) >= {"hash_cache", "library", "people"}
            assert isinstance(cdata["total_reclaimed_bytes"], int)
            assert cdata["total_reclaimed_bytes"] >= 0

            # Model catalog includes world-map-geojson pack
            r_cat = client.get("/api/models/catalog")
            assert r_cat.status_code == 200
            models = r_cat.json().get("models", [])
            map_pack = next((m for m in models if m.get("id") == "world-map-geojson"), None)
            assert map_pack is not None
            assert map_pack["kind"] == "map"
            assert map_pack["downloadable"] is True

    def test_map_geojson_settings_optin_cached_tile_proxy_and_library_map(self, tmp_path, monkeypatch):
        models_dir = tmp_path / "models"
        models_dir.mkdir()
        app_dir = tmp_path / "app_data"
        app_dir.mkdir()

        monkeypatch.setattr(web_server, "MODELS_DIR", str(models_dir))
        monkeypatch.setattr(web_server, "APP_DIR", str(app_dir))
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        app = web_server.create_app()
        with TestClient(app) as client:
            client.app.state.ctx._library_store = LibraryStore(tmp_path / "library.db")

            # 1. GET /api/map/geojson when absent -> installed is False
            r_gj_missing = client.get("/api/map/geojson")
            assert r_gj_missing.status_code == 200
            assert r_gj_missing.json()["installed"] is False

            # Write dummy world_countries_110m.geojson -> installed is True with features
            sample_gj = {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {"name": "Switzerland"},
                        "geometry": {"type": "Polygon", "coordinates": [[[6.0, 46.0], [10.0, 46.0], [10.0, 47.5], [6.0, 47.5], [6.0, 46.0]]]},
                    }
                ],
            }
            (models_dir / "world_countries_110m.geojson").write_text(
                json.dumps(sample_gj), encoding="utf-8"
            )
            r_gj_ok = client.get("/api/map/geojson")
            assert r_gj_ok.status_code == 200
            gj_data = r_gj_ok.json()
            assert gj_data["installed"] is True
            assert len(gj_data["features"]) == 1

            # 2. Tile proxy returns 403 while map_online_tiles is False (default opt-in guard)
            assert client.get("/api/map/tile/dark/2/1/1").status_code == 403

            # 3. POST /api/map/settings validation
            assert client.post(
                "/api/map/settings",
                json={"online_tiles": True, "tile_style": "invalid"},
            ).status_code == 400

            r_set = client.post(
                "/api/map/settings",
                json={"online_tiles": True, "tile_style": "dark"},
            )
            assert r_set.status_code == 200
            assert r_set.json()["ok"] is True

            # 4. Once enabled: out-of-range coords -> 400; uncached tile under PYTEST_CURRENT_TEST -> 503
            assert client.get("/api/map/tile/dark/2/99/99").status_code == 400
            assert client.get("/api/map/tile/dark/2/1/1").status_code == 503

            # 5. Cached PNG in APP_DIR/map_tiles/dark/2/1/1.png -> 200 image/png
            tile_file = app_dir / "map_tiles" / "dark" / "2" / "1" / "1.png"
            tile_file.parent.mkdir(parents=True, exist_ok=True)
            buf = io.BytesIO()
            Image.new("RGB", (256, 256), (22, 28, 38)).save(buf, format="PNG")
            png_bytes = buf.getvalue()
            tile_file.write_bytes(png_bytes)

            r_tile = client.get("/api/map/tile/dark/2/1/1")
            assert r_tile.status_code == 200
            assert r_tile.headers["content-type"] == "image/png"
            assert r_tile.content == png_bytes

            # 6. GET /api/library/map includes online_tiles, tile_style, offline_geojson_installed
            r_lm = client.get("/api/library/map")
            assert r_lm.status_code == 200
            lm = r_lm.json()
            assert lm["online_tiles"] is True
            assert lm["tile_style"] == "dark"
            assert lm["offline_geojson_installed"] is True

    def test_culling_dropdown_ui_markers_and_offline_csp_hygiene(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        app = web_server.create_app()
        with TestClient(app) as client:
            r_html = client.get("/")
            assert r_html.status_code == 200
            html = r_html.text
            for dom_id in (
                "culling-menu-wrap",
                "btn-culling-menu",
                "culling-dropdown",
                "chip-filter-blinks",
                "chip-filter-blurry",
                "chip-filter-smiling",
                "chip-filter-eye-contact",
                "chip-filter-talking",
                "chip-filter-exposure",
                "chip-filter-tilted",
                "chip-filter-clutter",
            ):
                assert f'id="{dom_id}"' in html, f"Missing expected DOM ID #{dom_id}"

        web_ui_dir = Path(PROJECT_ROOT) / "web_ui"

        # 100% same-origin map.js (only allowlisted ODbL copyright link permitted)
        map_text = (web_ui_dir / "map.js").read_text(encoding="utf-8").lower().replace("https://www.openstreetmap.org/copyright", "")
        assert "http://" not in map_text and "https://" not in map_text, (
            "External URL found in web_ui/map.js (must be 100% same-origin)"
        )

        # Static CSP & dialog hygiene across ALL web_ui/*.html and *.js
        for hf in sorted(web_ui_dir.glob("*.html")):
            txt = hf.read_text(encoding="utf-8")
            assert not _INLINE_SCRIPT_RE.search(txt), f"Inline <script> found in {hf.name}"
            assert "onerror=" not in txt.lower(), f"Inline onerror= found in {hf.name}"
        for jf in sorted(web_ui_dir.glob("*.js")):
            txt = jf.read_text(encoding="utf-8")
            assert "onerror=" not in txt.lower(), f"Inline onerror= found in {jf.name}"
            assert not _NATIVE_DIALOG_RE.search(txt), f"Forbidden native dialog found in {jf.name}"
