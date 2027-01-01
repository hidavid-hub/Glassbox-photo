"""Tests for v9.20.2 — Cross-Catalog Audit (digiKam / RawTherapee / ART) & FOSS Ecosystem."""

from __future__ import annotations

from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient

from web_api import server as srv

REPO_ROOT = Path(__file__).resolve().parents[1]


def _create_digikam_audit_db(db_path: Path, photo_root: Path) -> None:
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
        conn.execute("INSERT INTO Albums (id, albumRoot, relativePath) VALUES (10, 1, '/Trip')")
        # Tracked & present on disk
        conn.execute("INSERT INTO Images (id, album, name, status) VALUES (1, 10, 'tracked.jpg', 1)")
        # Tracked in digiKam, but missing on disk
        conn.execute("INSERT INTO Images (id, album, name, status) VALUES (2, 10, 'missing_on_disk.jpg', 1)")
        conn.execute("INSERT INTO ImageInformation (imageid, rating) VALUES (1, 4)")
        conn.execute("INSERT INTO ImageHistory (imageid, history) VALUES (1, '<history><op/></history>')")
        conn.commit()
    finally:
        conn.close()


def test_digikam_catalog_audit_counts_untracked_missing_and_rt_art_sidecars(
    tmp_path: Path,
) -> None:
    photo_root = tmp_path / "Photos"
    trip_dir = photo_root / "Trip"
    trip_dir.mkdir(parents=True)

    tracked = trip_dir / "tracked.jpg"
    untracked_rt = trip_dir / "untracked_rt.jpg"
    untracked_art = trip_dir / "untracked_art.jpg"
    tracked.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64)
    untracked_rt.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64)
    untracked_art.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64)

    # Developed RawTherapee .pp3 and ART .arp sidecars
    (trip_dir / "untracked_rt.jpg.pp3").write_text(
        "[General]\nRank=4\nColorLabel=3\n[Exposure]\nCompensation=0.75\n",
        encoding="utf-8",
    )
    (trip_dir / "untracked_art.jpg.arp").write_text(
        "[General]\nRank=5\n[Black & White]\nEnabled=true\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "digikam4.db"
    _create_digikam_audit_db(db_path, photo_root)
    db_bytes_before = db_path.read_bytes()

    app = srv.create_app()
    app.state.ctx.folders = [str(trip_dir)]
    client = TestClient(app)

    conn_resp = client.post(
        "/api/catalog/connect",
        json={"provider": "digikam", "catalog_path": str(db_path)},
    )
    assert conn_resp.status_code == 200
    assert conn_resp.json()["connected"] is True

    audit_resp = client.get("/api/catalog/audit", params={"provider": "digikam"})
    assert audit_resp.status_code == 200
    data = audit_resp.json()
    assert data["connected"] is True
    assert data["provider"] == "digikam"
    assert data["untracked_count"] == 2
    assert data["missing_count"] == 1
    assert data["sidecar_editors"]["rawtherapee"] == 1
    assert data["sidecar_editors"]["art"] == 1
    assert data["sidecar_editors"]["total"] == 2

    # Strictly read-only: digikam4.db must remain byte-for-byte unchanged
    assert db_path.read_bytes() == db_bytes_before


def test_resolve_edit_meta_detects_digikam_rawtherapee_and_art(tmp_path: Path) -> None:
    photo_root = tmp_path / "Photos"
    trip_dir = photo_root / "Trip"
    trip_dir.mkdir(parents=True)

    dk_img = trip_dir / "tracked.jpg"
    rt_img = trip_dir / "rt_master.arw"
    art_img = trip_dir / "art_master.raf"
    dk_img.write_bytes(b"img")
    rt_img.write_bytes(b"raw")
    art_img.write_bytes(b"raw")

    (trip_dir / "rt_master.arw.pp3").write_text(
        "[Exposure]\nCompensation=1.25\n", encoding="utf-8"
    )
    (trip_dir / "art_master.raf.arp").write_text(
        "[Crop]\nEnabled=true\n", encoding="utf-8"
    )

    db_path = tmp_path / "digikam4.db"
    _create_digikam_audit_db(db_path, photo_root)

    ctx = srv.AppContext(initial_folders=[str(trip_dir)])
    ctx.digikam_adapter.load_catalog_readonly(str(db_path))

    dk_meta = srv._resolve_catalog_and_xmp_edit_meta(ctx, str(dk_img))
    assert dk_meta["lr_edited"] is True
    assert dk_meta["catalog_provider"] == "digikam"
    assert dk_meta["edit_source"] == "digiKam History"

    rt_meta = srv._resolve_catalog_and_xmp_edit_meta(ctx, str(rt_img))
    assert rt_meta["xmp_edited"] is True
    assert rt_meta["edit_source"] == "RawTherapee (.pp3)"

    art_meta = srv._resolve_catalog_and_xmp_edit_meta(ctx, str(art_img))
    assert art_meta["xmp_edited"] is True
    assert art_meta["edit_source"] == "ART (.arp)"


def test_foss_ui_controls_and_xmp_naming_labels_present() -> None:
    index_html = (REPO_ROOT / "web_ui" / "index.html").read_text(encoding="utf-8")
    bridge_js = (REPO_ROOT / "web_ui" / "catalog_bridge_ui.js").read_text(encoding="utf-8")
    styles_css = (REPO_ROOT / "web_ui" / "styles.css").read_text(encoding="utf-8")

    assert 'data-catalog-provider="digikam"' in index_html
    assert 'id="rt-art-sidecar-hint"' in index_html
    assert 'id="ctx-apply-xmp-template"' in index_html
    assert 'id="ctx-xmp-template-submenu"' in index_html
    assert "darktable / digiKam / RT / ART" in index_html
    assert "Lightroom / Adobe / digiKam compat" in index_html
    assert 'if (low === "digikam") return "digikam";' in bridge_js
    assert "repeat(3, minmax(0, 1fr))" in styles_css

    utils_js = (REPO_ROOT / "web_ui" / "utils.js").read_text(encoding="utf-8")
    library_js = (REPO_ROOT / "web_ui" / "library.js").read_text(encoding="utf-8")
    dashboard_js = (REPO_ROOT / "web_ui" / "dashboard.js").read_text(encoding="utf-8")
    manual_html = (REPO_ROOT / "USER_MANUAL.html").read_text(encoding="utf-8")

    assert 'src === "digikam" ? "DK"' in utils_js
    assert '"digiKam Catalog"' in library_js
    assert 'providerRaw === "digikam"' in dashboard_js
    assert "RT/ART Edited" in dashboard_js
    assert "digikam4.db" in manual_html

    compare_js = (REPO_ROOT / "web_ui" / "compare.js").read_text(encoding="utf-8")
    assert 'label = "RT Edited"' in compare_js
    assert 'label = "ART Edited"' in compare_js
    assert 'isDigikam ? "DK Edited"' in compare_js
    assert 'devInfo.isDigikam' in library_js


def test_digikam_url_encoded_path_and_direct_xmp_sync(tmp_path: Path) -> None:
    from backend.catalog_bridge import _resolve_digikam_root_path
    from backend.xmp_writer import read_xmp_metadata

    resolved = _resolve_digikam_root_path("volumeid:?path=C:/My%20Photos", "/Summer%20Trip")
    assert "My Photos" in resolved
    assert "Summer Trip" in resolved

    photo_root = tmp_path / "My Photos"
    trip_dir = photo_root / "Trip"
    trip_dir.mkdir(parents=True)
    pick_img = trip_dir / "pick.jpg"
    rej_img = trip_dir / "rej.jpg"
    pick_img.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64)
    rej_img.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64)

    db_path = tmp_path / "digikam4.db"
    _create_digikam_audit_db(db_path, photo_root)

    app = srv.create_app()
    app.state.ctx.folders = [str(trip_dir)]
    client = TestClient(app)

    assert client.post(
        "/api/catalog/connect",
        json={"provider": "digikam", "catalog_path": str(db_path)},
    ).status_code == 200

    resp = client.post(
        "/api/catalog/export-actions",
        json={
            "provider": "digikam",
            "pick_paths": [str(pick_img)],
            "reject_paths": [str(rej_img)],
            "include_picks": True,
            "include_rejects": True,
            "include_labels": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["xmp_synced"] == 2

    pick_xmp = read_xmp_metadata(str(pick_img))
    rej_xmp = read_xmp_metadata(str(rej_img))
    assert pick_xmp["rating"] == 5
    assert pick_xmp["label"] == "Green"
    assert rej_xmp["rating"] == -1
    assert rej_xmp["label"] == "Red"


def test_bridge_security_hardening_hash_path_null_byte_ext_and_corrupt_db(
    tmp_path: Path,
) -> None:
    import pytest
    from backend.catalog_bridge import DigiKamCatalogAdapter

    # 1. Folder containing '#' must NOT truncate SQLite '?mode=ro' URI
    hash_dir = tmp_path / "#2026_Archiv"
    hash_dir.mkdir(parents=True)
    photo_root = hash_dir / "Photos"
    (photo_root / "Trip").mkdir(parents=True)
    db_path = hash_dir / "digikam4.db"
    _create_digikam_audit_db(db_path, photo_root)

    adapter = DigiKamCatalogAdapter()
    stats = adapter.load_catalog_readonly(str(db_path))
    assert stats["indexed_count"] == 2

    # 2. Null-byte & wrong extension rejected cleanly
    with pytest.raises(ValueError):
        adapter.load_catalog_readonly(f"{db_path}\x00.db")

    txt_file = tmp_path / "not_a_db.txt"
    txt_file.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError, match=r"\.db"):
        adapter.load_catalog_readonly(str(txt_file))

    # 3. Corrupt SQLite file fails cleanly without crashing
    corrupt_db = tmp_path / "corrupt.db"
    corrupt_db.write_bytes(b"NOT_A_VALID_SQLITE_FILE_HEADER" * 20)
    with pytest.raises((sqlite3.DatabaseError, ValueError)):
        adapter.load_catalog_readonly(str(corrupt_db))
