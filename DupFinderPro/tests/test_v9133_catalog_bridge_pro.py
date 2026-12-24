"""Comprehensive regression tests for GlassBox Photo v9.13.3 (Lightroom & darktable Bridge Pro)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.catalog_bridge import (
    export_catalog_actions,
    install_darktable_lua_bridge,
    install_lightroom_plugin,
)
import backend.lightroom_bridge as lr_mod
from backend.lightroom_bridge import LightroomCatalogIndex
from config import APP_VERSION, LIGHTROOM_PLUGIN_DIR
import web_api.server as srv_mod
from web_api.server import create_app


def _make_jpeg(path: Path, color: tuple[int, int, int] = (80, 130, 190)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), color=color).save(path, format="JPEG")
    return path


def _create_wal_lrcat_with_uncheckpointed_edit(lrcat_path: Path, photo_path: Path) -> sqlite3.Connection:
    """Creates a minimal Lightroom .lrcat in WAL mode and leaves an uncheckpointed WAL write open."""
    lrcat_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(lrcat_path), isolation_level=None)
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA wal_autocheckpoint = 0;")
    conn.executescript(
        """
        CREATE TABLE AgLibraryRootFolder (id_local INTEGER PRIMARY KEY, absolutePath TEXT);
        CREATE TABLE AgLibraryFolder (id_local INTEGER PRIMARY KEY, rootFolder INTEGER, pathFromRoot TEXT);
        CREATE TABLE AgLibraryFile (id_local INTEGER PRIMARY KEY, folder INTEGER, baseName TEXT, extension TEXT);
        CREATE TABLE Adobe_images (
            id_local INTEGER PRIMARY KEY,
            rootFile INTEGER,
            rating REAL,
            pick REAL,
            colorLabels TEXT,
            copyName TEXT
        );
        CREATE TABLE Adobe_libraryImageDevelopHistoryStep (id_local INTEGER PRIMARY KEY, image INTEGER);
        """
    )
    root_abs = str(photo_path.parent).replace("\\", "/") + "/"
    stem = photo_path.stem
    ext = photo_path.suffix.lstrip(".")

    conn.execute("BEGIN;")
    conn.execute("INSERT INTO AgLibraryRootFolder VALUES (1, ?)", (root_abs,))
    conn.execute("INSERT INTO AgLibraryFolder VALUES (10, 1, '')")
    conn.execute("INSERT INTO AgLibraryFile VALUES (100, 10, ?, ?)", (stem, ext))
    conn.execute("INSERT INTO Adobe_images VALUES (1000, 100, 0, 0, '', '')")
    conn.execute("COMMIT;")
    conn.execute("PRAGMA wal_checkpoint(FULL);")

    # Now write a 5-star rating + Pick + 2 Develop steps ONLY into .lrcat-wal (uncheckpointed!)
    conn.execute("BEGIN;")
    conn.execute("UPDATE Adobe_images SET rating = 5, pick = 1, colorLabels = 'Yellow' WHERE id_local = 1000")
    conn.execute("INSERT INTO Adobe_libraryImageDevelopHistoryStep VALUES (1, 1000)")
    conn.execute("INSERT INTO Adobe_libraryImageDevelopHistoryStep VALUES (2, 1000)")
    conn.execute("COMMIT;")
    return conn


def test_locked_lrcat_snapshot_preserves_uncheckpointed_wal_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = _make_jpeg(tmp_path / "shoot" / "DSC_9001.JPG")
    lrcat = tmp_path / "cat" / "Master.lrcat"
    live_lr_conn = _create_wal_lrcat_with_uncheckpointed_edit(lrcat, photo)
    try:
        assert Path(f"{lrcat}-wal").is_file()
        orig_read = lr_mod._read_lrcat_sqlite_readonly
        calls = []

        def _locked_on_primary(p: str):
            calls.append(p)
            if os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(str(lrcat))):
                raise sqlite3.OperationalError("database is locked")
            return orig_read(p)

        monkeypatch.setattr(lr_mod, "_read_lrcat_sqlite_readonly", _locked_on_primary)

        idx = LightroomCatalogIndex()
        stats = idx.load_catalog_readonly(str(lrcat))
        assert len(calls) == 2
        assert stats["indexed_count"] == 1
        assert stats["rated_count"] == 1
        assert stats["edited_count"] == 1

        meta = idx.lookup(str(photo))
        assert meta is not None
        assert meta["rating"] == 5
        assert meta["pick"] == 1
        assert meta["label"] == "Yellow"
        assert meta["edited"] is True
        assert meta["edit_count"] == 2
    finally:
        live_lr_conn.close()


def test_install_lightroom_plugin_idempotency_and_update(tmp_path: Path) -> None:
    modules_dir = tmp_path / "Adobe" / "Lightroom" / "Modules"

    # 1. Fresh install
    r1 = install_lightroom_plugin(plugin_dir=LIGHTROOM_PLUGIN_DIR, modules_dir=str(modules_dir))
    assert r1["ok"] is True
    assert r1["already_installed"] is False
    assert r1["updated"] is False
    assert r1["files_copied"] >= 2
    installed_dir = Path(r1["installed_path"])
    assert (installed_dir / "Info.lua").is_file()
    assert (installed_dir / "ImportRejects.lua").is_file()

    # 2. Repeat call -> byte-identical idempotent no-op
    r2 = install_lightroom_plugin(plugin_dir=LIGHTROOM_PLUGIN_DIR, modules_dir=str(modules_dir))
    assert r2["ok"] is True
    assert r2["already_installed"] is True
    assert r2["updated"] is False
    assert r2["files_copied"] == 0

    # 3. Simulate outdated installed plugin file -> atomically refreshed
    (installed_dir / "Info.lua").write_text("-- outdated old plugin\n", encoding="utf-8")
    r3 = install_lightroom_plugin(plugin_dir=LIGHTROOM_PLUGIN_DIR, modules_dir=str(modules_dir))
    assert r3["ok"] is True
    assert r3["already_installed"] is False
    assert r3["updated"] is True
    assert r3["files_copied"] >= 1
    assert f"Version: {APP_VERSION}" in (installed_dir / "Info.lua").read_text(encoding="utf-8")


def test_self_healing_darktable_luarc_updates_stale_exe_path(tmp_path: Path) -> None:
    old_dir = tmp_path / "OldUnzip_v9.12" / "darktable_plugin"
    new_dir = tmp_path / "NewApps_v9.13" / "darktable_plugin"
    old_dir.mkdir(parents=True)
    new_dir.mkdir(parents=True)
    (old_dir / "dupfinder_bridge.lua").write_text("-- bridge\n", encoding="utf-8")
    (new_dir / "dupfinder_bridge.lua").write_text("-- bridge\n", encoding="utf-8")

    luarc = tmp_path / "darktable" / "luarc"
    luarc.parent.mkdir(parents=True)
    luarc.write_text('require "contrib/official_script"\n', encoding="utf-8")

    # 1. Install from old folder
    res1 = install_darktable_lua_bridge(plugin_dir=str(old_dir), luarc_path=str(luarc))
    assert res1["ok"] is True
    assert res1["already_installed"] is False

    # 2. Re-install from SAME folder -> already_installed=True
    res2 = install_darktable_lua_bridge(plugin_dir=str(old_dir), luarc_path=str(luarc))
    assert res2["already_installed"] is True
    assert res2.get("updated_path") is False

    # 3. User moves app to new_dir -> self-heals stale package.path without duplicating require!
    res3 = install_darktable_lua_bridge(plugin_dir=str(new_dir), luarc_path=str(luarc))
    assert res3["ok"] is True
    assert res3["already_installed"] is False
    assert res3["updated_path"] is True
    assert res3["backup_path"] and Path(res3["backup_path"]).is_file()

    content = luarc.read_text(encoding="utf-8")
    assert 'require "contrib/official_script"' in content
    assert new_dir.as_posix() in content
    assert old_dir.as_posix() not in content
    assert content.count("dupfinder_bridge") == 1


def test_export_actions_ratings_5_colors_and_library_catalog_facets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.library_store import LibraryStore

    monkeypatch.setattr(srv_mod, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(srv_mod, "LAST_SESSION_FILE", str(tmp_path / "last_session.json"))
    monkeypatch.setattr(srv_mod, "CATALOG_ACTIONS_FILE", str(tmp_path / "catalog_actions.json"))

    photos_dir = tmp_path / "Archive2026"
    p1 = _make_jpeg(photos_dir / "A_cat_edited.jpg", (200, 100, 50))
    p2 = _make_jpeg(photos_dir / "B_cat_rejected.jpg", (50, 150, 200))
    p3 = _make_jpeg(photos_dir / "C_untracked.jpg", (100, 200, 80))

    # Build a 2-photo Lightroom catalog (p1 edited, p2 rejected; p3 untracked on disk!)
    lrcat = tmp_path / "Catalog" / "Test.lrcat"
    lrcat.parent.mkdir(parents=True)
    conn = sqlite3.connect(str(lrcat))
    conn.executescript(
        """
        CREATE TABLE AgLibraryRootFolder (id_local INTEGER PRIMARY KEY, absolutePath TEXT);
        CREATE TABLE AgLibraryFolder (id_local INTEGER PRIMARY KEY, rootFolder INTEGER, pathFromRoot TEXT);
        CREATE TABLE AgLibraryFile (id_local INTEGER PRIMARY KEY, folder INTEGER, baseName TEXT, extension TEXT);
        CREATE TABLE Adobe_images (id_local INTEGER PRIMARY KEY, rootFile INTEGER, rating REAL, pick REAL, colorLabels TEXT, copyName TEXT);
        CREATE TABLE Adobe_libraryImageDevelopHistoryStep (id_local INTEGER PRIMARY KEY, image INTEGER);
        """
    )
    conn.execute("INSERT INTO AgLibraryRootFolder VALUES (1, ?)", (str(photos_dir).replace("\\", "/") + "/",))
    conn.execute("INSERT INTO AgLibraryFolder VALUES (10, 1, '')")
    conn.execute("INSERT INTO AgLibraryFile VALUES (101, 10, 'A_cat_edited', 'jpg')")
    conn.execute("INSERT INTO AgLibraryFile VALUES (102, 10, 'B_cat_rejected', 'jpg')")
    conn.execute("INSERT INTO Adobe_images VALUES (1001, 101, 4, 1, 'Green', '')")
    conn.execute("INSERT INTO Adobe_images VALUES (1002, 102, 0, -1, 'Red', '')")
    conn.execute("INSERT INTO Adobe_libraryImageDevelopHistoryStep VALUES (1, 1001)")
    conn.commit()
    conn.close()

    app = create_app()
    with TestClient(app) as client:
        ctx = app.state.ctx
        ctx._library_store = LibraryStore(db_path=tmp_path / "library.db")
        store = ctx.get_library_store()
        root_rec = store.add_root(str(photos_dir))
        rid = int(root_rec["id"])
        store.upsert_items(
            [
                {"canonical_path": str(p1), "root_id": rid, "filename": p1.name, "ext": ".jpg", "media_type": "image", "mtime": 100.0, "size": p1.stat().st_size},
                {"canonical_path": str(p2), "root_id": rid, "filename": p2.name, "ext": ".jpg", "media_type": "image", "mtime": 101.0, "size": p2.stat().st_size},
                {"canonical_path": str(p3), "root_id": rid, "filename": p3.name, "ext": ".jpg", "media_type": "image", "mtime": 102.0, "size": p3.stat().st_size},
            ]
        )

        # Connect Lightroom catalog
        rc = client.post("/api/catalog/connect", json={"provider": "lightroom", "catalog_path": str(lrcat)})
        assert rc.status_code == 200
        assert rc.json()["connected"] is True

        # 1. Library facets include connected catalog breakdown
        rf = client.get("/api/library/facets")
        assert rf.status_code == 200
        cat_f = rf.json()["facets"]["catalog"]
        assert cat_f == {
            "connected": True,
            "provider": "lightroom",
            "in_catalog": 2,
            "untracked": 1,
            "catalog_edited": 1,
            "catalog_rejected": 1,
        }

        # 2. Filter Library by catalog_status
        for status_val, expected_names in (
            ("in_catalog", {"A_cat_edited.jpg", "B_cat_rejected.jpg"}),
            ("untracked", {"C_untracked.jpg"}),
            ("catalog_edited", {"A_cat_edited.jpg"}),
            ("catalog_rejected", {"B_cat_rejected.jpg"}),
        ):
            rq = client.get("/api/library/query", params={"catalog_status": status_val})
            assert rq.status_code == 200
            got_names = {it["filename"] for it in rq.json()["items"]}
            assert got_names == expected_names

        # 3. Library Mode Catalog vs. Disk Audit works even when Session ctx.folders is empty
        ctx.folders = []
        ra = client.get("/api/catalog/audit", params={"provider": "lightroom"})
        assert ra.status_code == 200
        assert ra.json()["untracked_count"] == 1
        assert ra.json()["untracked"][0]["name"] == "C_untracked.jpg"

        # 4. Export 1★–5★ ratings & Yellow/Blue/Purple color labels via POST /api/catalog/export-actions
        actions_path = tmp_path / "actions_pro.json"
        res_direct = export_catalog_actions(
            provider="darktable",
            ratings={"5": [str(p1)], "3": [str(p3)]},
            labels={"yellow": [str(p1)], "blue": [str(p2)], "purple": [str(p3)]},
            output_file=str(actions_path),
        )
        assert res_direct["counts"]["ratings"] == 2
        assert res_direct["counts"]["color_labels"] == 3
        saved = json.loads(actions_path.read_text(encoding="utf-8"))
        assert saved["ratings"]["5"] == [os.path.normpath(str(p1))]
        assert saved["ratings"]["3"] == [os.path.normpath(str(p3))]
        assert saved["labels"]["yellow"] == [os.path.normpath(str(p1))]
        assert saved["labels"]["blue"] == [os.path.normpath(str(p2))]
        assert saved["labels"]["purple"] == [os.path.normpath(str(p3))]


def test_lua_and_ui_bridge_pro_contracts() -> None:
    app_root = Path(__file__).resolve().parents[1]
    lr_lua = (app_root / "lightroom_plugin" / "DupFinderPro.lrplugin" / "ImportRejects.lua").read_text(encoding="utf-8")
    dt_lua = (app_root / "darktable_plugin" / "dupfinder_bridge.lua").read_text(encoding="utf-8")
    bridge_js = (app_root / "web_ui" / "catalog_bridge_ui.js").read_text(encoding="utf-8")
    lib_js = (app_root / "web_ui" / "library.js").read_text(encoding="utf-8")

    # Lightroom Lua supports 1-5★ ratings & all 5 color labels
    assert 'setRawMetadata("rating", star)' in lr_lua
    assert "applyRatings" in lr_lua
    assert "applyColorLabels" in lr_lua

    # darktable Lua supports 1-5★ ratings, all 5 colors, and zero leftover "DupFinder Pro" strings
    assert "chk_apply_ratings" in dt_lua
    assert 'yellow", "blue", "purple' in dt_lua
    assert "DupFinder Pro" not in dt_lua

    # Web-UI wires 1-click LR plugin installer, ratings/color export, and Library catalog facets
    assert "/api/catalog/install-lr-plugin" in bridge_js
    assert "include_ratings" in bridge_js
    assert "data-lib-catalog-status" in lib_js
