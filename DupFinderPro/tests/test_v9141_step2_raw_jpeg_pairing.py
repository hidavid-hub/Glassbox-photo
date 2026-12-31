"""Tests for GlassBox Photo v9.14.1 (Schritt 2) — RAW + JPEG Pairing & Synced Actions."""

from __future__ import annotations

import os
from pathlib import Path
from fastapi.testclient import TestClient
import pytest

from backend.library_store import LibraryStore
from backend.raw_jpeg_pairing import (
    collapse_raw_jpeg_pairs,
    expand_paths_with_pairs,
    find_paired_jpeg_on_disk,
    find_paired_raw_on_disk,
)
from backend.xmp_writer import read_xmp_metadata
from config import APP_VERSION, WEB_UI_DIR
import web_api.server as web_server


def test_raw_jpeg_pairing_helpers_and_collapse(tmp_path: Path):
    """Matching RAW+JPEG in the same folder collapse to 1 card; unpaired files stay intact."""
    shoot = tmp_path / "shoot"
    shoot.mkdir()
    raw1 = shoot / "DSC0001.ARW"
    jpg1 = shoot / "DSC0001.JPG"
    raw_only = shoot / "DSC0002.NEF"
    jpg_only = shoot / "DSC0003.jpg"
    for p, data in ((raw1, b"raw-data-12345"), (jpg1, b"jpg-data"), (raw_only, b"nef-only"), (jpg_only, b"jpg-only")):
        p.write_bytes(data)

    assert find_paired_jpeg_on_disk(str(raw1)) is not None
    assert os.path.normcase(find_paired_jpeg_on_disk(str(raw1)) or "") == os.path.normcase(str(jpg1))
    assert find_paired_raw_on_disk(str(jpg1)) is not None
    assert os.path.normcase(find_paired_raw_on_disk(str(jpg1)) or "") == os.path.normcase(str(raw1))
    assert find_paired_jpeg_on_disk(str(raw_only)) is None
    assert find_paired_raw_on_disk(str(jpg_only)) is None

    expanded = expand_paths_with_pairs([str(raw1), str(jpg_only)], enabled=True)
    assert len(expanded) == 3
    assert os.path.normcase(expanded[1]) == os.path.normcase(str(jpg1))

    items = [
        {"path": str(raw1), "filename": raw1.name, "ext": ".arw", "size": 14},
        {"path": str(jpg1), "filename": jpg1.name, "ext": ".jpg", "size": 8},
        {"path": str(raw_only), "filename": raw_only.name, "ext": ".nef", "size": 8},
        {"path": str(jpg_only), "filename": jpg_only.name, "ext": ".jpg", "size": 8},
    ]
    collapsed, paired_count = collapse_raw_jpeg_pairs(items, check_disk_fallback=True)
    assert paired_count == 1
    assert len(collapsed) == 3
    first = collapsed[0]
    assert first["filename"] == "DSC0001.ARW"
    assert first["is_raw_jpeg_pair"] is True
    assert first["paired_filename"].upper() == "DSC0001.JPG"
    assert first["paired_size"] == 8
    assert collapsed[1]["filename"] == "DSC0002.NEF"
    assert not collapsed[1].get("is_raw_jpeg_pair")
    assert collapsed[2]["filename"] == "DSC0003.jpg"


def test_raw_jpeg_pairing_api_query_xmp_vault_batch_rename_and_undo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """End-to-end API: Library query collapse, synced XMP, synced Batch Rename + Undo, synced Vault + Undo."""
    shoot = tmp_path / "sony_shoot"
    shoot.mkdir()
    raw_p = shoot / "DSC0100.ARW"
    jpg_p = shoot / "DSC0100.JPG"
    solo_p = shoot / "DSC0101.JPG"
    raw_p.write_bytes(b"SONY-RAW-PAYLOAD")
    jpg_p.write_bytes(b"SONY-JPG-PAYLOAD")
    solo_p.write_bytes(b"SOLO-JPG-PAYLOAD")

    store = LibraryStore(db_path=tmp_path / "library.db")
    rid = store.add_root(str(shoot))["id"]
    store.upsert_items(
        [
            {"root_id": rid, "canonical_path": str(raw_p), "filename": raw_p.name, "ext": ".arw", "media_type": "image", "size": 16, "mtime": 1700000100.0},
            {"root_id": rid, "canonical_path": str(jpg_p), "filename": jpg_p.name, "ext": ".jpg", "media_type": "image", "size": 16, "mtime": 1700000100.0},
            {"root_id": rid, "canonical_path": str(solo_p), "filename": solo_p.name, "ext": ".jpg", "media_type": "image", "size": 16, "mtime": 1700000200.0},
        ]
    )

    import backend.commands as commands_mod

    vault_dir = tmp_path / "vault"
    vault_dir.mkdir(exist_ok=True)
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    monkeypatch.setattr(web_server, "VAULT_DIR", str(vault_dir))
    monkeypatch.setattr(commands_mod, "VAULT_DIR", str(vault_dir))
    monkeypatch.setattr(web_server.AppContext, "get_library_store", lambda self: store)

    app = web_server.create_app(initial_folders=[str(shoot)])
    with TestClient(app) as client:
        # 1. Default pair_raw_jpeg=False returns all 3 items
        q_off = client.get("/api/library/query").json()
        assert len(q_off["items"]) == 3
        assert q_off["pair_raw_jpeg"] is False

        # 2. Enable pair_raw_jpeg via PATCH /api/settings -> collapses to 2 cards (1 pair + 1 solo)
        s_res = client.patch("/api/settings", json={"pair_raw_jpeg": True})
        assert s_res.status_code == 200
        assert s_res.json()["pair_raw_jpeg"] is True

        q_on = client.get("/api/library/query").json()
        assert q_on["pair_raw_jpeg"] is True
        assert q_on["paired_count"] == 1
        assert len(q_on["items"]) == 2
        paired_item = next(it for it in q_on["items"] if it["filename"] == "DSC0100.ARW")
        assert paired_item["is_raw_jpeg_pair"] is True

        # 3. Synced XMP rating writes to BOTH .ARW and .JPG sidecars
        xmp_res = client.post("/api/xmp/metadata", json={"paths": [str(raw_p)], "rating": 5, "label": "Green"})
        assert xmp_res.status_code == 200
        assert read_xmp_metadata(str(raw_p))["rating"] == 5
        assert read_xmp_metadata(str(jpg_p))["rating"] == 5
        assert read_xmp_metadata(str(jpg_p))["label"] == "Green"

        # 4. Synced Batch Rename renames BOTH DSC0100.ARW and DSC0100.JPG, and Undo restores both
        br_prev = client.post(
            "/api/actions/batch-rename/preview",
            json={"paths": [str(raw_p)], "template": "Alps_{seq:03d}", "start_seq": 1},
        )
        assert br_prev.status_code == 200
        prev_entries = br_prev.json()["items"]
        assert len(prev_entries) == 2
        assert {os.path.basename(e["dst"]).lower() for e in prev_entries} == {"alps_001.arw", "alps_001.jpg"}

        br_app = client.post(
            "/api/actions/batch-rename/apply",
            json={"paths": [str(raw_p)], "template": "Alps_{seq:03d}", "start_seq": 1},
        )
        assert br_app.status_code == 200
        assert (shoot / "Alps_001.ARW").is_file()
        assert (shoot / "Alps_001.JPG").is_file()
        assert not raw_p.exists() and not jpg_p.exists()

        u_ren = client.post("/api/actions/undo")
        assert u_ren.status_code == 200
        assert raw_p.is_file() and jpg_p.is_file()

        # 5. Synced Vault moves BOTH DSC0100.ARW and DSC0100.JPG, and Undo restores both
        v_res = client.post("/api/actions/process", json={"paths": [str(raw_p)], "mode": "vault"})
        assert v_res.status_code == 200
        assert not raw_p.exists() and not jpg_p.exists()

        u_vault = client.post("/api/actions/undo")
        assert u_vault.status_code == 200
        assert raw_p.is_file() and jpg_p.is_file()


def test_v9141_raw_jpeg_pairing_ui_contracts():
    """Verifies RAW+JPG toggle, card pill, Inspector row, and build_exe hidden import."""
    ui_dir = Path(WEB_UI_DIR)
    assert tuple(int(p) for p in APP_VERSION.split(".")[:3]) >= (9, 14, 1)

    index_html = (ui_dir / "index.html").read_text(encoding="utf-8")
    assert 'id="btn-lib-pair-raw-jpeg"' in index_html

    library_js = (
        (ui_dir / "library.js").read_text(encoding="utf-8")
        + "\n"
        + (ui_dir / "library_inspector.js").read_text(encoding="utf-8")
    )
    assert "setPairRawJpeg" in library_js
    assert "lib-pill-pair" in library_js
    assert "lib-insp-pair-row" in library_js

    build_py = (Path(WEB_UI_DIR).parent / "build_exe.py").read_text(encoding="utf-8")
    assert '"backend.raw_jpeg_pairing"' in build_py
