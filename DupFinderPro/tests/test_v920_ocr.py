"""Unit, FTS5, Scanner Hybrid Search, and FastAPI tests for v9.2.0 Phase 3:
Offline OCR, SQLite FTS5 Full-Text Search & Document Deduplication.

All tests use isolated `tmp_path` SQLite DBs / HashCaches and mocked `ocr_fn` so they
run fast and deterministically without external OCR invocations.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import re
import sqlite3
import sys
import threading

from fastapi.testclient import TestClient
from PIL import Image
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend import ocr_engine
from backend.hashing_utils import HashCache
from backend.library_store import LibraryStore
from backend.ocr_engine import (
    OCR_CACHE_ALGO,
    compute_text_jaccard,
    extract_text_batch,
    extract_text_for_photo,
    filter_ocr_boxes,
    get_ocr_backend_info,
    group_similar_documents,
    release_ocr_sessions,
    tokenize_ocr_text,
)
from backend.scanner import DuplicateFinderBackend
from web_api import server as web_server

_NATIVE_DIALOG_RE = re.compile(r"\bwindow\.(?:alert|confirm|prompt)\s*\(")


def _save_jpeg(path, color=(120, 140, 160), size=(160, 120)) -> str:
    Image.new("RGB", size, color).save(path, format="JPEG")
    return str(path)


class TestOcrEngineAndNoiseFiltering:
    def test_backend_info_and_release_sessions(self):
        info = get_ocr_backend_info()
        assert isinstance(info, dict)
        assert info["engine"] in {"rapidocr", "windows_ocr", "none"}
        assert isinstance(info["available"], bool)
        # Should never raise
        release_ocr_sessions()

    def test_filter_ocr_boxes_drops_noise_and_clamps_bboxes(self):
        raw = [
            {"text": "Berlin", "conf": 0.92, "bbox": [-0.1, 0.1, 0.4, 0.2]},
            {"text": "Marathon", "conf": 0.88, "bbox": [0.8, 0.85, 0.5, 0.4]},  # exceeds 1.0 -> clamped
            {"text": "LowConf", "conf": 0.40, "bbox": [0.1, 0.1, 0.2, 0.1]},    # dropped (< 0.55)
            {"text": "A", "conf": 0.99, "bbox": [0.1, 0.1, 0.1, 0.1]},          # dropped (len < 2)
            {"text": "---", "conf": 0.95, "bbox": [0.1, 0.2, 0.2, 0.1]},        # dropped (symbol-only)
            {"text": "2025", "conf": 0.81, "bbox": [0.2, 0.5, 0.15, 0.1]},
        ]
        joined, boxes = filter_ocr_boxes(raw)
        assert joined == "Berlin Marathon 2025"
        assert len(boxes) == 3
        for b in boxes:
            bx, by, bw, bh = b["bbox"]
            assert 0.0 <= bx <= 1.0 and 0.0 <= by <= 1.0
            assert 0.0 <= bw <= 1.0 and 0.0 <= bh <= 1.0
            assert bx + bw <= 1.00001 and by + bh <= 1.00001

    def test_extract_text_for_photo_caches_under_ocr_v1(self, tmp_path, monkeypatch):
        iso_cache = HashCache(db_path=str(tmp_path / "ocr_cache.db"))
        monkeypatch.setattr(ocr_engine, "get_hash_cache", lambda: iso_cache)

        img_path = _save_jpeg(tmp_path / "bib.jpg")
        calls = {"count": 0}

        def _fake_ocr(_p: str):
            calls["count"] += 1
            return [
                {"text": "Berlin", "conf": 0.95, "bbox": [0.1, 0.1, 0.2, 0.1]},
                {"text": "Marathon", "conf": 0.93, "bbox": [0.35, 0.1, 0.25, 0.1]},
            ]

        try:
            r1 = extract_text_for_photo(img_path, use_cache=True, ocr_fn=_fake_ocr)
            assert r1["cached"] is False
            assert r1["text"] == "Berlin Marathon"
            assert r1["word_count"] == 2
            assert calls["count"] == 1

            # Second call hits ocr:v1 cache without invoking ocr_fn again
            r2 = extract_text_for_photo(img_path, use_cache=True, ocr_fn=_fake_ocr)
            assert r2["cached"] is True
            assert r2["text"] == "Berlin Marathon"
            assert calls["count"] == 1
        finally:
            iso_cache.close()

    def test_extract_text_batch_respects_cancel_event(self, tmp_path, monkeypatch):
        iso_cache = HashCache(db_path=str(tmp_path / "ocr_cancel.db"))
        monkeypatch.setattr(ocr_engine, "get_hash_cache", lambda: iso_cache)

        p1 = _save_jpeg(tmp_path / "c1.jpg")
        p2 = _save_jpeg(tmp_path / "c2.jpg")
        ev = threading.Event()
        ev.set()
        called = {"n": 0}

        def _fake_ocr(_p: str):
            called["n"] += 1
            return [{"text": "Hello", "conf": 0.95, "bbox": [0.1, 0.1, 0.2, 0.1]}]

        try:
            out = extract_text_batch([p1, p2], use_cache=True, cancel_event=ev, ocr_fn=_fake_ocr)
            assert out == {}
            assert called["n"] == 0
        finally:
            iso_cache.close()


class TestDocumentDeduplicationJaccard:
    def test_tokenize_jaccard_and_group_similar_documents(self):
        toks_a = tokenize_ocr_text("SUPERMARKET Receipt Total 42.90 EUR Milk Bread Coffee Apples")
        toks_b = tokenize_ocr_text("Supermarket Receipt Total 42.90 EUR Milk Bread Coffee Oranges")
        toks_c = tokenize_ocr_text("Electricity Utility Invoice Account 998877 Kilowatt Meter")

        assert "the" not in tokenize_ocr_text("the and for with")
        sim_ab = compute_text_jaccard(toks_a, toks_b)
        sim_ac = compute_text_jaccard(toks_a, toks_c)
        assert sim_ab >= 0.55
        assert sim_ac < 0.20

        groups = group_similar_documents(
            {
                "C:/docs/receipt_1.jpg": "SUPERMARKET Receipt Total 42.90 EUR Milk Bread Coffee Apples",
                "C:/docs/receipt_2.jpg": "Supermarket Receipt Total 42.90 EUR Milk Bread Coffee Oranges",
                "C:/docs/utility_bill.jpg": "Electricity Utility Invoice Account 998877 Kilowatt Meter",
                "C:/docs/tiny_noise.jpg": "OK 12",  # < min_tokens (4), ignored
            },
            min_jaccard=0.55,
            min_tokens=4,
        )
        assert len(groups) == 1
        grp = groups[0]
        assert grp["doc_count"] == 2
        assert set(grp["paths"]) == {"C:/docs/receipt_1.jpg", "C:/docs/receipt_2.jpg"}
        assert "supermarket" in grp["shared_terms"]
        assert "receipt" in grp["shared_terms"]


class TestLibraryStoreFts5AndMigration:
    def test_legacy_db_migration_adds_ocr_text_and_fts5_table(self, tmp_path):
        db_path = tmp_path / "legacy_library.db"
        # Create a pre-v9.2 library.db WITHOUT ocr_text column or media_ocr_fts table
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
                    exif_ts REAL,
                    year INTEGER,
                    month INTEGER,
                    camera TEXT NOT NULL DEFAULT '',
                    lens TEXT NOT NULL DEFAULT '',
                    focal_35mm REAL,
                    aperture REAL,
                    iso INTEGER,
                    lat REAL,
                    lon REAL,
                    place_tag TEXT NOT NULL DEFAULT '',
                    sharpness REAL,
                    quality_score REAL,
                    exposure_status TEXT NOT NULL DEFAULT '',
                    horizon_tilt REAL,
                    is_blink INTEGER NOT NULL DEFAULT 0,
                    any_smile INTEGER NOT NULL DEFAULT 0,
                    any_eye_contact INTEGER NOT NULL DEFAULT 0,
                    any_talking INTEGER NOT NULL DEFAULT 0,
                    clutter_type TEXT NOT NULL DEFAULT '',
                    xmp_tags TEXT NOT NULL DEFAULT '[]',
                    people_names TEXT NOT NULL DEFAULT '[]',
                    is_offline INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL DEFAULT 0.0
                );
                """
            )

        # Opening LibraryStore must migrate automatically without error
        store = LibraryStore(db_path)
        with sqlite3.connect(str(db_path)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
            assert "ocr_text" in cols
            fts_tbl = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='media_ocr_fts'"
            ).fetchone()
            assert fts_tbl is not None
        assert store.get_stats()["total_items"] == 0

    def test_fts5_prefix_diacritics_malicious_query_text_prefix_and_cleanup(self, tmp_path):
        db_path = tmp_path / "fts_library.db"
        store = LibraryStore(db_path)
        root_dir = tmp_path / "docs"
        root_dir.mkdir()
        root = store.add_root(str(root_dir), label="Docs")
        rid = root["id"]

        p1 = str(root_dir / "runner.jpg")
        p2 = str(root_dir / "cafe.jpg")
        store.upsert_items([
            {"canonical_path": p1, "root_id": rid, "filename": "runner.jpg", "size": 500},
            {"canonical_path": p2, "root_id": rid, "filename": "cafe.jpg", "size": 600},
        ])

        assert store.upsert_ocr_by_path(p1, "Berlin Marathon 2025 Finisher") is True
        assert store.upsert_ocr_by_path(p2, "Café München Espresso Rechnung") is True

        # Prefix search "mara" -> matches "Berlin Marathon 2025"
        hits_mara = store.search_ocr_fts("mara")
        assert len(hits_mara) == 1

        # Diacritic folding: "cafe munchen" -> matches "Café München"
        hits_cafe = store.search_ocr_fts("cafe munchen")
        assert len(hits_cafe) == 1

        # Malicious / punctuation FTS5 queries NEVER raise sqlite3.OperationalError
        for bad_q in ('foo "bar" : (OR) *', '""***', 'NEAR/3 (a OR b) -not', '!!!???'):
            res = store.search_ocr_fts(bad_q)
            assert isinstance(res, dict)

        # query_items(q="text:marathon") routes through FTS5
        q_res = store.query_items(q="text:marathon")
        assert q_res["total"] == 1
        assert q_res["items"][0]["filename"] == "runner.jpg"

        # delete_missing_for_root cleans up stale FTS5 rows
        deleted = store.delete_missing_for_root(rid, seen_paths={p1})
        assert deleted == 1
        assert store.search_ocr_fts("munchen") == {}
        assert len(store.search_ocr_fts("marathon")) == 1

        # remove_root cleans up remaining FTS5 rows
        assert store.remove_root(rid) is True
        assert store.search_ocr_fts("marathon") == {}


class TestHybridKeywordOcrSearch:
    def test_find_by_keywords_text_prefix_matches_cached_ocr(self, tmp_path, monkeypatch):
        from backend import scanner as scanner_mod

        iso_cache = HashCache(db_path=str(tmp_path / "scanner_ocr_cache.db"))
        monkeypatch.setattr(scanner_mod, "get_hash_cache", lambda: iso_cache)

        photos_dir = tmp_path / "race_photos"
        photos_dir.mkdir()
        p_hit = _save_jpeg(photos_dir / "bib_1042.jpg", color=(200, 120, 80))
        p_miss = _save_jpeg(photos_dir / "park_tree.jpg", color=(60, 160, 70))

        st_hit = os.stat(p_hit)
        iso_cache.set(
            p_hit,
            int(st_hit.st_size),
            int(st_hit.st_mtime_ns),
            OCR_CACHE_ALGO,
            json.dumps({"text": "Berlin Marathon 2025", "boxes": [], "engine": "custom", "word_count": 3}),
        )

        try:
            pq: queue.Queue = queue.Queue()
            cancel_ev = threading.Event()
            backend = DuplicateFinderBackend(pq, cancel_ev, scan_mode="keywords")
            res = backend.find_by_keywords("text:marathon", [str(photos_dir)])

            assert len(res) == 1
            matched_paths = [os.path.normpath(m["path"]) for m in res[0]["metas"]]
            assert matched_paths == [os.path.normpath(p_hit)]
            assert "OCR" in backend.keyword_search_info["search_sources"]
            assert backend.keyword_search_info["ocr_hits"] >= 1
        finally:
            iso_cache.close()


class TestOcrFastApiAndUiHygiene:
    def test_ocr_api_endpoints_fts5_mirror_doc_dups_and_ui_markers(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
        monkeypatch.setattr(web_server, "PROFILES_DIR", str(tmp_path / "profiles"))
        monkeypatch.setattr(web_server, "VAULT_DIR", str(tmp_path / "vault"))
        monkeypatch.setattr(web_server, "EXPORTS_DIR", str(tmp_path / "exports"))

        lib_dir = tmp_path / "receipts"
        outside_dir = tmp_path / "outside"
        lib_dir.mkdir()
        outside_dir.mkdir()

        p_rec1 = _save_jpeg(lib_dir / "receipt_a.jpg", color=(235, 235, 230))
        p_rec2 = _save_jpeg(lib_dir / "receipt_b.jpg", color=(230, 230, 225))
        p_other = _save_jpeg(lib_dir / "invoice_x.jpg", color=(220, 225, 235))
        p_out = _save_jpeg(outside_dir / "secret.jpg", color=(200, 40, 40))

        store = LibraryStore(tmp_path / "library.db")
        rid = store.add_root(str(lib_dir), label="Receipts")["id"]
        store.upsert_items([
            {"canonical_path": p_rec1, "root_id": rid, "filename": "receipt_a.jpg", "size": os.path.getsize(p_rec1)},
            {"canonical_path": p_rec2, "root_id": rid, "filename": "receipt_b.jpg", "size": os.path.getsize(p_rec2)},
            {"canonical_path": p_other, "root_id": rid, "filename": "invoice_x.jpg", "size": os.path.getsize(p_other)},
        ])

        app = web_server.create_app()
        with TestClient(app) as client:
            client.app.state.ctx._library_store = store

            # 1. Capabilities & /api/ocr/status
            r_cap = client.get("/api/capabilities")
            assert r_cap.status_code == 200
            caps = r_cap.json()
            assert caps["ocr_engine"] is True
            assert caps["ocr_fts5"] is True

            r_stat = client.get("/api/ocr/status")
            assert r_stat.status_code == 200
            st_data = r_stat.json()
            assert st_data["ok"] is True
            assert "available" in st_data and "engine" in st_data

            # 2. POST /api/ocr/extract rejects out-of-scope path with 403
            r_403 = client.post("/api/ocr/extract", json={"path": p_out})
            assert r_403.status_code == 403

            # 3. POST /api/ocr/extract mirrors into LibraryStore FTS5 -> searchable via /api/library/query?q=text:...
            monkeypatch.setattr(
                web_server,
                "extract_text_for_photo",
                lambda p, use_cache=True: {
                    "path": p,
                    "text": "Berlin Marathon Receipt 2025",
                    "boxes": [{"text": "Berlin", "conf": 0.95, "bbox": [0.1, 0.1, 0.2, 0.1]}],
                    "word_count": 4,
                    "engine": "custom",
                    "cached": False,
                },
            )
            r_ext = client.post("/api/ocr/extract", json={"path": p_rec1})
            assert r_ext.status_code == 200
            assert r_ext.json()["text"] == "Berlin Marathon Receipt 2025"

            r_q = client.get("/api/library/query", params={"q": "text:marathon"})
            assert r_q.status_code == 200
            assert r_q.json()["total"] == 1
            assert r_q.json()["items"][0]["filename"] == "receipt_a.jpg"

            # 4. POST /api/ocr/document-dups groups 2 similar receipts
            monkeypatch.setattr(
                web_server,
                "extract_text_batch",
                lambda paths, use_cache=True: {
                    p_rec1: {"text": "REWE Market Receipt Total 19.95 EUR Milk Bread Cheese Butter"},
                    p_rec2: {"text": "REWE Market Receipt Total 19.95 EUR Milk Bread Cheese Yogurt"},
                    p_other: {"text": "Deutsche Bahn ICE Ticket Munich Hamburg Platform 12"},
                },
            )
            r_dups = client.post(
                "/api/ocr/document-dups",
                json={"paths": [p_rec1, p_rec2, p_other], "min_jaccard": 0.55},
            )
            assert r_dups.status_code == 200
            d_data = r_dups.json()
            assert d_data["ok"] is True
            assert d_data["matched_docs"] == 2
            assert len(d_data["sets"]) == 1

            # 5. UI markers in GET /
            from config import APP_VERSION

            r_html = client.get("/")
            assert r_html.status_code == 200
            html = r_html.text
            assert f"v{APP_VERSION}" in html
            assert "9.1.0" not in html
            for marker in (
                'id="inspector-ocr-panel"',
                'id="btn-inspector-ocr"',
                'id="btn-lib-ocr-scan"',
                'id="ocr-doc-modal"',
                'data-ctx="extract-ocr"',
            ):
                assert marker in html, f"Missing expected v9.2.0 UI marker: {marker}"

        # 6. Static hygiene across all web_ui/*
        web_ui_dir = Path(PROJECT_ROOT) / "web_ui"
        files = [*sorted(web_ui_dir.glob("*.html")), *sorted(web_ui_dir.glob("*.js"))]
        onerror_hits = [p.name for p in files if "onerror=" in p.read_text(encoding="utf-8").lower()]
        dialog_hits = [p.name for p in files if _NATIVE_DIALOG_RE.search(p.read_text(encoding="utf-8"))]
        assert onerror_hits == [], f"Inline onerror= found: {onerror_hits}"
        assert dialog_hits == [], f"Forbidden native dialog found: {dialog_hits}"
