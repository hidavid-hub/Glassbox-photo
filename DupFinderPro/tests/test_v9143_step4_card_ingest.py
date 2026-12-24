"""Tests for GlassBox Photo v9.14.3 (Schritt 4) — Read-Only SD-Card Ingest with xxHash64 Deduplication."""

from __future__ import annotations

import io
from pathlib import Path
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.card_ingest import (
    compute_file_xxhash64,
    resolve_ingest_dest_dir,
    sanitize_event_name,
)
from backend.library_store import LibraryStore
from config import APP_VERSION, WEB_UI_DIR
import web_api.server as web_server


def _make_exif_jpeg(path: Path, color: tuple[int, int, int] = (50, 130, 210)) -> bytes:
    img = Image.new("RGB", (320, 240), color)
    exif = img.getexif()
    exif[0x9003] = "2026:07:19 14:22:05"
    exif[0x0110] = "ILCE-7M4"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90, exif=exif.tobytes())
    raw = buf.getvalue()
    path.write_bytes(raw)
    return raw


def test_ingest_path_sanitization_and_date_patterns(tmp_path: Path):
    """sanitize_event_name and resolve_ingest_dest_dir reject traversal and clean dangling separators."""
    assert sanitize_event_name("  Alps: Hike/2026?  ") == "Alps_ Hike_2026"
    assert sanitize_event_name("...") == ""

    ts = 1784463725.0  # 2026-07-19
    dest_root = str(tmp_path / "Archive")
    d_with_event = resolve_ingest_dest_dir(dest_root, ts, event_name="Dolomites")
    assert "Dolomites" in d_with_event
    assert "2026" in d_with_event

    d_no_event = resolve_ingest_dest_dir(dest_root, ts, event_name="")
    assert not d_no_event.endswith("_")


def test_card_ingest_api_readonly_source_dedup_and_auto_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """End-to-end SD-card ingest copies read-only, auto-indexes EXIF + xxHash64, and skips duplicates on 2nd run."""
    sd_root = tmp_path / "SD_CARD"
    dcim = sd_root / "DCIM" / "100MSDCF"
    dcim.mkdir(parents=True)
    # Non-DCIM junk file on SD card should be ignored when DCIM exists
    (sd_root / "README_CARD.jpg").write_bytes(b"ignore-me")

    jpg1 = dcim / "DSC0001.JPG"
    raw1 = dcim / "DSC0001.ARW"
    vid1 = dcim / "C0001.MP4"
    _make_exif_jpeg(jpg1, (30, 150, 220))
    raw1.write_bytes(b"SONY-ARW-BYTES-1234567890")
    vid1.write_bytes(b"MP4-VIDEO-BYTES-ABCDEF")

    src_hashes_before = {
        jpg1.name: compute_file_xxhash64(str(jpg1)),
        raw1.name: compute_file_xxhash64(str(raw1)),
        vid1.name: compute_file_xxhash64(str(vid1)),
    }

    dest_root = tmp_path / "SSD_Archive"
    dest_root.mkdir()

    store = LibraryStore(db_path=tmp_path / "library.db")
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    monkeypatch.setattr(web_server.AppContext, "get_library_store", lambda self: store)

    app = web_server.create_app()
    with TestClient(app) as client:
        # 1. Drives endpoint returns valid list
        r_drv = client.get("/api/ingest/drives")
        assert r_drv.status_code == 200
        assert r_drv.json()["ok"] is True

        # 2. Reject nested source/dest
        r_bad = client.post(
            "/api/ingest/preview",
            json={"source_dir": str(sd_root), "dest_root": str(dcim)},
        )
        assert r_bad.status_code == 400

        # 3. Preview finds 3 new files inside DCIM (1 RAW, 1 JPEG, 1 Video)
        r_prev = client.post(
            "/api/ingest/preview",
            json={
                "source_dir": str(sd_root),
                "dest_root": str(dest_root),
                "event_name": "Summer_Alps",
                "include_videos": True,
                "skip_duplicates": True,
            },
        )
        assert r_prev.status_code == 200
        prev = r_prev.json()
        assert prev["total_files"] == 3
        assert prev["new_files"] == 3
        assert prev["duplicate_files"] == 0
        assert prev["raw_count"] == 1
        assert prev["jpeg_count"] == 1
        assert prev["video_count"] == 1

        # 4. Run ingest synchronously -> copies all 3 & auto-indexes into library.db with xxHash64
        r_run = client.post(
            "/api/ingest/run",
            json={
                "source_dir": str(sd_root),
                "dest_root": str(dest_root),
                "event_name": "Summer_Alps",
                "include_videos": True,
                "skip_duplicates": True,
                "auto_index": True,
                "sync": True,
            },
        )
        assert r_run.status_code == 200
        res = r_run.json()["result"]
        assert res["imported_count"] == 3
        assert res["skipped_duplicates"] == 0
        assert res["indexed_count"] == 3
        assert res["root_id"] is not None

        # Verify source SD card remained 100% untouched (read-only!)
        assert jpg1.is_file() and raw1.is_file() and vid1.is_file()
        assert compute_file_xxhash64(str(jpg1)) == src_hashes_before[jpg1.name]
        assert compute_file_xxhash64(str(raw1)) == src_hashes_before[raw1.name]

        # Verify xxHash64 baseline & EXIF immediately present in library.db
        assert store.find_path_by_xxhash(src_hashes_before[jpg1.name]) is not None
        assert store.find_path_by_xxhash(src_hashes_before[raw1.name]) is not None
        q = store.query_items(q="DSC0001.JPG")
        assert q["total"] == 1
        assert q["items"][0]["width"] == 320
        assert q["items"][0]["year"] == 2026

        # 5. Re-running ingest skips all 3 files immediately via xxHash64 duplicate detection
        r_run2 = client.post(
            "/api/ingest/run",
            json={
                "source_dir": str(sd_root),
                "dest_root": str(dest_root),
                "event_name": "Summer_Alps",
                "include_videos": True,
                "skip_duplicates": True,
                "auto_index": True,
                "sync": True,
            },
        )
        assert r_run2.status_code == 200
        res2 = r_run2.json()["result"]
        assert res2["imported_count"] == 0
        assert res2["skipped_duplicates"] == 3


def test_v9143_card_ingest_ui_and_build_contracts():
    """Verifies Import Card button, modal IDs, ingest_modal.js, and build_exe entries."""
    ui_dir = Path(WEB_UI_DIR)
    assert tuple(int(p) for p in APP_VERSION.split(".")[:3]) >= (9, 14, 3)

    index_html = (ui_dir / "index.html").read_text(encoding="utf-8")
    for req_id in (
        "btn-lib-import-card",
        "card-ingest-modal",
        "input-ingest-source",
        "input-ingest-dest",
        "input-ingest-event",
        "select-ingest-pattern",
        "btn-ingest-preview",
        "btn-ingest-start",
        "btn-ingest-cancel",
        "btn-ingest-open-shoot",
    ):
        assert f'id="{req_id}"' in index_html

    assert (ui_dir / "ingest_modal.js").is_file()
    build_py = (Path(WEB_UI_DIR).parent / "build_exe.py").read_text(encoding="utf-8")
    assert '"backend.card_ingest"' in build_py
    assert '"ingest_modal.js"' in build_py
