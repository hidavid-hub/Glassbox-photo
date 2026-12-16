"""Unit, Migration, API, and Security tests for DupFinder Pro v9.5.0 Step 2:
- Virtual Collections (Manual & Smart Albums)
- Non-Destructive XMP Metadata Editor (Namespace Preservation, XXE Guard, Byte-Exact Undo)
- UI Markers & Static CSP Hygiene.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sqlite3
import sys

from fastapi.testclient import TestClient
from PIL import Image
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.commands import WriteXmpMetadataCommand
from backend.library_store import LibraryStore, sanitize_smart_query
from backend.xmp_writer import read_xmp_metadata, read_xmp_tags, write_xmp_metadata
from web_api import server as web_server

_INLINE_SCRIPT_RE = re.compile(r"<script\b(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE)
_NATIVE_DIALOG_RE = re.compile(r"\bwindow\.(?:alert|confirm|prompt)\s*\(")


class TestNonDestructiveXmpMetadataEditor:
    def test_namespace_preservation_partial_update_xxe_and_byte_exact_undo(self, tmp_path):
        img_existing = tmp_path / "alpine.jpg"
        Image.new("RGB", (64, 64), (100, 140, 180)).save(img_existing, format="JPEG")
        xmp_existing = tmp_path / "alpine.jpg.xmp"

        # Pre-existing darktable / Lightroom sidecar with custom namespaces & tags
        original_xmp = (
            '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
            '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
            ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
            '  <rdf:Description rdf:about=""\n'
            '    xmlns:darktable="http://darktable.sf.net/"\n'
            '    xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"\n'
            '    xmlns:dc="http://purl.org/dc/elements/1.1/"\n'
            '    darktable:xmp_version="5"\n'
            '    crs:Exposure2012="+0.50">\n'
            '   <dc:subject><rdf:Bag><rdf:li>landscape</rdf:li><rdf:li>alps</rdf:li></rdf:Bag></dc:subject>\n'
            '  </rdf:Description>\n'
            ' </rdf:RDF>\n'
            '</x:xmpmeta>\n'
            '<?xpacket end="w"?>'
        ).encode("utf-8")
        xmp_existing.write_bytes(original_xmp)

        # 1. Write rating, label, title, description -> preserves darktable, crs, and dc:subject tags!
        write_xmp_metadata(
            str(img_existing),
            rating=5,
            label="Green",
            title="Alpine Peak",
            description="Sunrise hike",
        )
        meta = read_xmp_metadata(str(img_existing))
        assert meta["rating"] == 5
        assert meta["label"] == "Green"
        assert meta["title"] == "Alpine Peak"
        assert meta["description"] == "Sunrise hike"

        raw_after = xmp_existing.read_text(encoding="utf-8")
        assert 'xmp_version="5"' in raw_after
        assert 'Exposure2012="+0.50"' in raw_after
        tags = read_xmp_tags(str(img_existing), use_cache=False)
        assert set(tags) >= {"landscape", "alps"}

        # 2. Partial update: change ONLY rating=4 -> title/label/description preserved!
        write_xmp_metadata(str(img_existing), rating=4)
        meta2 = read_xmp_metadata(str(img_existing))
        assert meta2["rating"] == 4
        assert meta2["label"] == "Green"
        assert meta2["title"] == "Alpine Peak"
        assert meta2["description"] == "Sunrise hike"

        # 3. XXE guard rejects DOCTYPE/ENTITY payloads with ValueError
        img_xxe = tmp_path / "evil.jpg"
        Image.new("RGB", (32, 32), (10, 10, 10)).save(img_xxe, format="JPEG")
        (tmp_path / "evil.jpg.xmp").write_text(
            '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><x:xmpmeta/>',
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            read_xmp_metadata(str(img_xxe))
        with pytest.raises(ValueError):
            write_xmp_metadata(str(img_xxe), rating=3)

        # 4a. WriteXmpMetadataCommand on existing .xmp -> undo() restores EXACT original bytes
        xmp_existing.write_bytes(original_xmp)
        cmd_edit = WriteXmpMetadataCommand([str(img_existing)], rating=5, label="Red", title="Changed")
        cmd_edit.execute()
        assert read_xmp_metadata(str(img_existing))["rating"] == 5
        cmd_edit.undo()
        assert xmp_existing.read_bytes() == original_xmp

        # 4b. WriteXmpMetadataCommand creating a brand-new .xmp -> undo() DELETES it
        img_new = tmp_path / "brand_new.jpg"
        Image.new("RGB", (32, 32), (80, 90, 100)).save(img_new, format="JPEG")
        new_xmp = tmp_path / "brand_new.jpg.xmp"
        assert not new_xmp.exists()

        cmd_new = WriteXmpMetadataCommand([str(img_new)], rating=3, label="Blue", title="Fresh")
        cmd_new.execute()
        assert new_xmp.is_file()
        assert read_xmp_metadata(str(img_new))["title"] == "Fresh"
        cmd_new.undo()
        assert not new_xmp.exists()


class TestVirtualCollectionsAndLegacyMigration:
    def test_sanitize_smart_query_strips_unknown_keys(self):
        cleaned = sanitize_smart_query(
            {
                "min_rating": 4,
                "xmp_label": "Green",
                "year": "2025",
                "raw_sql": "DROP TABLE media_items",
                "__proto__": "evil",
            }
        )
        assert "raw_sql" not in cleaned
        assert "__proto__" not in cleaned
        assert cleaned["min_rating"] == 4
        assert cleaned["xmp_label"] == "Green"
        assert cleaned["year"] == 2025

    def test_legacy_db_migration_and_manual_smart_collections(self, tmp_path):
        db_path = tmp_path / "legacy_v940_library.db"
        # Create pre-v9.5.0 library.db missing xmp_rating/xmp_label & collections tables
        with sqlite3.connect(str(db_path)) as conn:
            conn.executescript(
                """
                CREATE TABLE library_roots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT UNIQUE NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    is_protected INTEGER NOT NULL DEFAULT 0,
                    is_offline INTEGER NOT NULL DEFAULT 0,
                    item_count INTEGER NOT NULL DEFAULT 0,
                    last_synced_at REAL NOT NULL DEFAULT 0.0,
                    created_at REAL NOT NULL DEFAULT 0.0
                );
                CREATE TABLE media_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    canonical_path TEXT UNIQUE NOT NULL,
                    root_id INTEGER NOT NULL REFERENCES library_roots(id) ON DELETE CASCADE,
                    filename TEXT NOT NULL,
                    ext TEXT NOT NULL DEFAULT '',
                    media_type TEXT NOT NULL DEFAULT 'image',
                    mtime REAL NOT NULL DEFAULT 0.0,
                    size INTEGER NOT NULL DEFAULT 0,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    exif_ts REAL, year INTEGER, month INTEGER,
                    camera TEXT NOT NULL DEFAULT '', lens TEXT NOT NULL DEFAULT '',
                    focal_35mm REAL, aperture REAL, iso INTEGER,
                    lat REAL, lon REAL, place_tag TEXT NOT NULL DEFAULT '',
                    sharpness REAL, quality_score REAL,
                    exposure_status TEXT NOT NULL DEFAULT '', horizon_tilt REAL,
                    is_blink INTEGER NOT NULL DEFAULT 0, any_smile INTEGER NOT NULL DEFAULT 0,
                    any_eye_contact INTEGER NOT NULL DEFAULT 0, any_talking INTEGER NOT NULL DEFAULT 0,
                    clutter_type TEXT NOT NULL DEFAULT '',
                    xmp_tags TEXT NOT NULL DEFAULT '[]', people_names TEXT NOT NULL DEFAULT '[]',
                    ocr_text TEXT NOT NULL DEFAULT '',
                    is_offline INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL DEFAULT 0.0
                );
                """
            )

        store = LibraryStore(db_path)
        with sqlite3.connect(str(db_path)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
            assert "xmp_rating" in cols
            assert "xmp_label" in cols
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            assert {"collections", "collection_items"}.issubset(tables)

        lib_dir = tmp_path / "photos"
        lib_dir.mkdir()
        p1 = str(lib_dir / "hero.jpg")
        p2 = str(lib_dir / "draft.jpg")
        Image.new("RGB", (64, 64), (100, 120, 140)).save(p1, format="JPEG")
        Image.new("RGB", (64, 64), (140, 120, 100)).save(p2, format="JPEG")

        rid = store.add_root(str(lib_dir))["id"]
        store.upsert_items([
            {"canonical_path": p1, "root_id": rid, "filename": "hero.jpg", "size": 1000, "xmp_rating": 5, "xmp_label": "Green"},
            {"canonical_path": p2, "root_id": rid, "filename": "draft.jpg", "size": 1000, "xmp_rating": 2, "xmp_label": "Red"},
        ])

        # Manual album CRUD
        manual = store.create_collection("Portfolio Picks", kind="manual", paths=[p1])
        assert manual["item_count"] == 1
        assert store.query_items(collection_id=manual["id"])["total"] == 1

        assert store.add_collection_items(manual["id"], [p2])["added"] == 1
        assert store.query_items(collection_id=manual["id"])["total"] == 2

        assert store.remove_collection_items(manual["id"], [p2])["removed"] == 1
        assert store.query_items(collection_id=manual["id"])["total"] == 1

        renamed = store.update_collection(manual["id"], name="Best Portfolio")
        assert renamed is not None and renamed["name"] == "Best Portfolio"

        assert store.delete_collection(manual["id"]) is True
        assert os.path.isfile(p1) and os.path.isfile(p2)  # disk files untouched!

        # Smart album dynamically filters by min_rating + xmp_label
        smart = store.create_collection(
            "5-Star Greens",
            kind="smart",
            query={"min_rating": 4, "xmp_label": "Green", "raw_sql": "ignored"},
        )
        q_smart = store.query_items(collection_id=smart["id"])
        assert q_smart["total"] == 1
        assert q_smart["items"][0]["filename"] == "hero.jpg"


class TestStep2FastApiEndpointsAndUiHygiene:
    def test_collections_and_xmp_metadata_endpoints_and_undo(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        allowed_dir = tmp_path / "album"
        prot_dir = tmp_path / "protected"
        outside_dir = tmp_path / "outside"
        allowed_dir.mkdir()
        prot_dir.mkdir()
        outside_dir.mkdir()

        p_ok = str(allowed_dir / "shot.jpg")
        p_prot = str(prot_dir / "master.jpg")
        p_out = str(outside_dir / "secret.jpg")
        Image.new("RGB", (64, 64), (100, 120, 140)).save(p_ok, format="JPEG")
        Image.new("RGB", (64, 64), (120, 100, 140)).save(p_prot, format="JPEG")
        Image.new("RGB", (64, 64), (200, 40, 40)).save(p_out, format="JPEG")

        store = LibraryStore(tmp_path / "library.db")
        rid = store.add_root(str(allowed_dir))["id"]
        store.upsert_items([
            {"canonical_path": p_ok, "root_id": rid, "filename": "shot.jpg", "size": 1000},
        ])

        app = web_server.create_app()
        with TestClient(app) as client:
            ctx = client.app.state.ctx
            ctx._library_store = store
            ctx.folders = [str(allowed_dir), str(prot_dir)]
            ctx.protected_folders = [str(prot_dir)]

            # 1. Capabilities
            r_cap = client.get("/api/capabilities")
            assert r_cap.status_code == 200
            caps = r_cap.json()
            assert caps["smart_albums"] is True
            assert caps["xmp_metadata_editor"] is True

            # 2. POST /api/library/collections guards & creation
            assert client.post(
                "/api/library/collections",
                json={"name": "Bad", "kind": "manual", "paths": [p_out]},
            ).status_code == 403

            r_col = client.post(
                "/api/library/collections",
                json={"name": "Client Picks", "kind": "manual", "paths": [p_ok]},
            )
            assert r_col.status_code == 200
            col_id = r_col.json()["collection"]["id"]

            # Duplicate name -> 409
            assert client.post(
                "/api/library/collections",
                json={"name": "Client Picks", "kind": "manual"},
            ).status_code == 409

            # Smart album -> 200
            r_smart = client.post(
                "/api/library/collections",
                json={"name": "Top Rated", "kind": "smart", "query": {"min_rating": 4, "xmp_label": "Green"}},
            )
            assert r_smart.status_code == 200

            # POST /api/library/collections/{id}/items guards
            assert client.post(
                f"/api/library/collections/{col_id}/items",
                json={"paths": [p_out]},
            ).status_code == 403
            assert client.post(
                f"/api/library/collections/{col_id}/items",
                json={"paths": [p_ok]},
            ).status_code == 200

            # 3. GET/POST /api/xmp/metadata guards
            assert client.get("/api/xmp/metadata", params={"path": p_out}).status_code == 403
            assert client.post("/api/xmp/metadata", json={"paths": [p_out], "rating": 5}).status_code == 403
            assert client.post("/api/xmp/metadata", json={"paths": [p_prot], "rating": 5}).status_code == 403

            # Allowed photo -> writes .xmp, mirrors into library.db, returns can_undo=True
            r_write = client.post(
                "/api/xmp/metadata",
                json={"paths": [p_ok], "rating": 5, "label": "Green", "title": "Hero Shot"},
            )
            assert r_write.status_code == 200
            wdata = r_write.json()
            assert wdata["ok"] is True
            assert wdata["can_undo"] is True

            r_read = client.get("/api/xmp/metadata", params={"path": p_ok})
            assert r_read.status_code == 200
            assert r_read.json()["rating"] == 5
            assert r_read.json()["label"] == "Green"
            assert r_read.json()["title"] == "Hero Shot"

            # Query library by collection_id + min_rating + xmp_label
            r_q = client.get(
                "/api/library/query",
                params={"collection_id": col_id, "min_rating": 4, "xmp_label": "Green"},
            )
            assert r_q.status_code == 200
            assert r_q.json()["total"] == 1
            assert r_q.json()["items"][0]["filename"] == "shot.jpg"

            # POST /api/actions/undo cleanly undoes the newly created .xmp sidecar!
            xmp_file = Path(f"{p_ok}.xmp")
            assert xmp_file.is_file()
            r_undo = client.post("/api/actions/undo")
            assert r_undo.status_code == 200
            assert not xmp_file.exists()

    def test_step2_ui_markers_and_static_csp_hygiene(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        app = web_server.create_app()
        with TestClient(app) as client:
            r_html = client.get("/")
            assert r_html.status_code == 200
            html = r_html.text
            for marker in (
                'id="album-modal"',
                'id="xmp-editor-modal"',
                'id="btn-inspector-xmp-quick"',
                'data-ctx="add-to-album"',
                'data-ctx="edit-xmp"',
            ):
                assert marker in html, f"Missing expected Step 2 UI marker: {marker}"

        web_ui_dir = Path(PROJECT_ROOT) / "web_ui"
        for hf in sorted(web_ui_dir.glob("*.html")):
            txt = hf.read_text(encoding="utf-8")
            assert not _INLINE_SCRIPT_RE.search(txt), f"Inline <script> found in {hf.name}"
            assert "onerror=" not in txt.lower(), f"Inline onerror= found in {hf.name}"
        for jf in sorted(web_ui_dir.glob("*.js")):
            txt = jf.read_text(encoding="utf-8")
            assert "onerror=" not in txt.lower(), f"Inline onerror= found in {jf.name}"
            assert not _NATIVE_DIALOG_RE.search(txt), f"Forbidden native dialog found in {jf.name}"
