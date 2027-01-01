"""Tests for v9.20.1 — digiKam (digikam4.db) Read-Only Catalog Bridge."""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from backend.catalog_bridge import DigiKamCatalogAdapter, detect_digikam_catalogs
from web_api import server as srv


def _create_synthetic_digikam_db(db_path: Path, photo_root: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            CREATE TABLE AlbumRoots (id INTEGER PRIMARY KEY, identifier TEXT, specificPath TEXT);
            CREATE TABLE Albums (id INTEGER PRIMARY KEY, albumRoot INTEGER, relativePath TEXT);
            CREATE TABLE Images (id INTEGER PRIMARY KEY, album INTEGER, name TEXT, status INTEGER);
            CREATE TABLE ImageInformation (imageid INTEGER PRIMARY KEY, rating INTEGER);
            CREATE TABLE Tags (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE ImageTags (imageid INTEGER, tagid INTEGER);
            CREATE TABLE ImageHistory (imageid INTEGER PRIMARY KEY, history TEXT);
            CREATE TABLE ImageRelations (subject INTEGER, object INTEGER, type INTEGER);
            """
        )
        root_str = str(photo_root).replace("\\", "/")
        conn.execute(
            "INSERT INTO AlbumRoots (id, identifier, specificPath) VALUES (1, ?, '/')",
            (f"volumeid:?path={root_str}",),
        )
        conn.execute("INSERT INTO Albums (id, albumRoot, relativePath) VALUES (10, 1, '/Alps')")
        conn.execute("INSERT INTO Images (id, album, name, status) VALUES (101, 10, 'DSC0001.ARW', 1)")
        conn.execute("INSERT INTO Images (id, album, name, status) VALUES (102, 10, 'DSC0002.ARW', 1)")
        conn.execute("INSERT INTO Images (id, album, name, status) VALUES (103, 10, 'DELETED.ARW', 3)")

        conn.execute("INSERT INTO ImageInformation (imageid, rating) VALUES (101, 5)")
        conn.execute("INSERT INTO ImageInformation (imageid, rating) VALUES (102, 0)")

        conn.executemany(
            "INSERT INTO Tags (id, name) VALUES (?, ?)",
            [
                (1, "Color Label Green"),
                (2, "Pick Label Accepted"),
                (3, "Pick Label Rejected"),
                (4, "Matterhorn"),
            ],
        )
        conn.executemany(
            "INSERT INTO ImageTags (imageid, tagid) VALUES (?, ?)",
            [
                (101, 1),
                (101, 2),
                (101, 4),
                (102, 3),
            ],
        )
        conn.execute("INSERT INTO ImageHistory (imageid, history) VALUES (101, '<history><filter/></history>')")
        conn.commit()
    finally:
        conn.close()


def test_digikam_adapter_reads_ratings_labels_picks_tags_and_edits_readonly(
    tmp_path: Path,
) -> None:
    photo_root = tmp_path / "Photos"
    (photo_root / "Alps").mkdir(parents=True)
    db_path = tmp_path / "digikam4.db"
    _create_synthetic_digikam_db(db_path, photo_root)
    db_bytes_before = db_path.read_bytes()

    detected = detect_digikam_catalogs(search_roots=[str(tmp_path)])
    assert len(detected) == 1
    assert detected[0]["provider"] == "digikam"

    adapter = DigiKamCatalogAdapter()
    stats = adapter.load_catalog_readonly(str(db_path))
    assert stats["indexed_count"] == 2  # status=3 deleted row ignored
    assert stats["rated_count"] == 1
    assert stats["edited_count"] == 1
    assert adapter.is_connected() is True

    m1 = adapter.lookup(str(photo_root / "Alps" / "DSC0001.ARW"))
    assert m1 is not None
    assert m1.rating == 5
    assert m1.label == "Green"
    assert m1.pick == 1
    assert m1.rejected is False
    assert m1.edited is True
    assert m1.collections == 1

    m2 = adapter.lookup(str(photo_root / "Alps" / "DSC0002.ARW"))
    assert m2 is not None
    assert m2.rejected is True
    assert m2.pick == -1

    # Strict read-only guarantee: digikam4.db bytes must remain 100% untouched
    assert db_path.read_bytes() == db_bytes_before


def test_api_catalog_connect_and_status_for_digikam(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = tmp_path / "app_cfg"
    app_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(srv, "APP_DIR", str(app_dir))
    monkeypatch.setattr(srv, "SETTINGS_FILE", str(app_dir / "settings.json"))
    monkeypatch.setattr(srv, "SESSIONS_DIR", str(app_dir / "sessions"))
    monkeypatch.setattr(srv, "LAST_SESSION_FILE", str(app_dir / "sessions" / "last_session.json"))
    monkeypatch.setattr(srv, "PROFILES_DIR", str(app_dir / "profiles"))
    monkeypatch.setattr(srv, "EXPORTS_DIR", str(app_dir / "exports"))
    monkeypatch.setattr(srv, "VAULT_DIR", str(app_dir / "vault"))
    monkeypatch.setattr(srv, "VAULT_METADATA", str(app_dir / "vault" / "metadata.json"))
    monkeypatch.setattr(srv, "LOG_FILE", str(app_dir / "app.log"))

    photo_root = tmp_path / "Photos"
    (photo_root / "Alps").mkdir(parents=True)
    db_path = tmp_path / "digikam4.db"
    _create_synthetic_digikam_db(db_path, photo_root)

    app = srv.create_app()
    with TestClient(app) as client:
        r_conn = client.post(
            "/api/catalog/connect",
            json={"provider": "digikam", "catalog_path": str(db_path)},
        )
        assert r_conn.status_code == 200, r_conn.text
        data = r_conn.json()
        assert data["provider"] == "digikam"
        assert data["connected"] is True
        assert data["indexed_count"] == 2

        r_st = client.get("/api/catalog/status?provider=digikam")
        assert r_st.status_code == 200
        assert r_st.json()["connected"] is True

        r_disc = client.delete("/api/catalog/connect?provider=digikam")
        assert r_disc.status_code == 200
        assert r_disc.json()["connected"] is False
