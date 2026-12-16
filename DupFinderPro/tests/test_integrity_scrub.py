"""Automated tests for Silent Bit-Rot & Archive Integrity Scrubbing (v9.6.0 Step 1)."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from backend.hashing_utils import HashCache
from backend.integrity_scrub import IntegrityScrubWorker
from backend.library_store import LibraryStore
from backend.library_sync import LibrarySyncWorker
from web_api.server import create_app


def _write_bytes(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def test_integrity_scrub_detects_bitrot_zero_byte_unreadable_and_offline(tmp_path: Path) -> None:
    """Detects silent bit-rot (modified bytes with restored mtime/size), zero-byte, unreadable, and skips offline."""
    root_online = tmp_path / "online_archive"
    root_online.mkdir()
    root_offline = tmp_path / "offline_archive"
    root_offline.mkdir()

    p_ok = _write_bytes(root_online / "01_ok.jpg", b"\xff\xd8\xff\xe0GOOD_DATA_1234567890")
    p_rot = _write_bytes(root_online / "02_bitrot.jpg", b"\xff\xd8\xff\xe0ORIG_BYTES_987654321")
    p_mod = _write_bytes(root_online / "03_edited.jpg", b"\xff\xd8\xff\xe0EDIT_BEFORE_11111111")
    p_zero = _write_bytes(root_online / "04_zero.jpg", b"")
    p_gone = _write_bytes(root_online / "05_missing.jpg", b"\xff\xd8\xff\xe0WILL_BE_DELETED_SOON")
    _write_bytes(root_offline / "06_offline.jpg", b"\xff\xd8\xff\xe0OFFLINE_DRIVE_PHOTO")

    store = LibraryStore(db_path=tmp_path / "library.db")
    r_on = store.add_root(str(root_online), label="Online")
    r_off = store.add_root(str(root_offline), label="Offline")
    cache = HashCache(db_path=str(tmp_path / "hash_cache.db"))

    # Sync both roots, then mark second root offline
    LibrarySyncWorker(store=store, hash_cache=cache).sync()
    store.set_root_offline(int(r_off["id"]), True)

    worker = IntegrityScrubWorker(store=store, hash_cache=cache)

    # First pass establishes baselines on all online files
    first = worker.scrub()
    assert first["cancelled"] is False
    assert first["total"] == 5  # Offline file MUST be skipped!
    assert first["baselined"] == 4
    assert first["zero_byte"] == 1
    assert first["suspected_bitrot"] == 0

    # Simulate SILENT BIT-ROT: flip 1 byte in p_rot while preserving exact size AND mtime_ns!
    orig_stat = os.stat(p_rot)
    rot_bytes = bytearray(p_rot.read_bytes())
    rot_bytes[-1] ^= 0xFF
    p_rot.write_bytes(bytes(rot_bytes))
    os.utime(p_rot, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))

    # Simulate legitimate edit (size & mtime changed)
    p_mod.write_bytes(b"\xff\xd8\xff\xe0EDIT_AFTER_LONGER_CONTENT_999999")

    # Simulate unreadable / vanished file
    p_gone.unlink()

    # Second scrub must catch suspected_bitrot, unreadable, zero_byte, modified, and ok
    second = worker.scrub()
    assert second["ok"] == 1
    assert second["suspected_bitrot"] == 1
    assert second["unreadable"] == 1
    assert second["zero_byte"] == 1
    assert second["modified"] == 1

    summary = store.get_integrity_summary(root_id=int(r_on["id"]))
    assert summary["suspected_bitrot"] == 1
    assert summary["unreadable"] == 1
    assert summary["zero_byte"] == 1
    assert summary["ok"] == 1
    assert summary["modified"] == 1
    issue_statuses = {os.path.basename(it["path"]): it["status"] for it in summary["issues"]}
    assert issue_statuses["02_bitrot.jpg"] == "suspected_bitrot"
    assert issue_statuses["05_missing.jpg"] == "unreadable"
    assert issue_statuses["04_zero.jpg"] == "zero_byte"
    cache.close()


def test_integrity_scrub_respects_cancel_event(tmp_path: Path) -> None:
    root = tmp_path / "cancel_root"
    root.mkdir()
    for i in range(6):
        _write_bytes(root / f"img_{i:02d}.jpg", f"payload_{i}".encode("utf-8") * 50)

    store = LibraryStore(db_path=tmp_path / "library.db")
    store.add_root(str(root), label="CancelRoot")
    cache = HashCache(db_path=str(tmp_path / "hash_cache.db"))
    LibrarySyncWorker(store=store, hash_cache=cache).sync()

    cancel = threading.Event()
    cancel.set()
    res = IntegrityScrubWorker(store=store, hash_cache=cache).scrub(cancel_event=cancel)
    assert res["cancelled"] is True
    assert res["processed"] == 0
    cache.close()


def test_integrity_api_endpoints_and_jobs_status(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "api_scrub_root"
    root.mkdir()
    _write_bytes(root / "photo_a.jpg", b"\xff\xd8\xff\xe0PHOTO_A_VALID_BYTES")

    app = create_app()
    lib_store = LibraryStore(db_path=tmp_path / "api_lib.db")
    lib_store.add_root(str(root), label="ApiRoot")
    LibrarySyncWorker(store=lib_store).sync()
    monkeypatch.setattr(app.state.ctx, "get_library_store", lambda: lib_store)

    client = TestClient(app)
    caps = client.get("/api/capabilities").json()
    assert caps["integrity_scrub"] is True

    start = client.post("/api/integrity/scrub", json={"only_unscrubbed": True})
    assert start.status_code == 200
    assert start.json()["started"] is True

    # Poll until finished (takes < 0.2s for 1 file)
    status_data = {}
    for _ in range(40):
        status_data = client.get("/api/integrity/status").json()
        if not status_data.get("running"):
            break
        time.sleep(0.05)

    assert status_data["ok"] == 1
    assert status_data["suspected_bitrot"] == 0
    jobs = client.get("/api/jobs/status").json()
    assert jobs["ok"] is True
    assert isinstance(jobs["jobs"], list)

    cancel_resp = client.post("/api/integrity/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["cancelling"] is True


def test_integrity_export_writes_csv_and_json_to_exports_dir(tmp_path: Path, monkeypatch) -> None:
    import json as _json
    import web_api.server as srv

    root = tmp_path / "export_scrub_root"
    root.mkdir()
    _write_bytes(root / "photo_ok.jpg", b"\xff\xd8\xff\xe0PHOTO_OK_BYTES")
    _write_bytes(root / "empty_bad.jpg", b"")

    exports_dir = tmp_path / "exports"
    monkeypatch.setattr(srv, "EXPORTS_DIR", str(exports_dir))

    app = create_app()
    lib_store = LibraryStore(db_path=tmp_path / "export_lib.db")
    lib_store.add_root(str(root), label="ExportRoot")
    LibrarySyncWorker(store=lib_store).sync()
    monkeypatch.setattr(app.state.ctx, "get_library_store", lambda: lib_store)

    client = TestClient(app)
    client.post("/api/integrity/scrub", json={"only_unscrubbed": False})
    for _ in range(40):
        st = client.get("/api/integrity/status").json()
        if not st.get("running"):
            break
        time.sleep(0.05)

    r_csv = client.post("/api/integrity/export", json={"format": "csv"})
    assert r_csv.status_code == 200
    csv_data = r_csv.json()
    assert csv_data["ok"] is True
    assert csv_data["format"] == "csv"
    csv_path = Path(csv_data["path"])
    assert csv_path.parent == exports_dir
    assert csv_path.is_file()
    csv_text = csv_path.read_text(encoding="utf-8")
    assert "status,filename,size,path" in csv_text
    assert "zero_byte" in csv_text

    r_json = client.post("/api/integrity/export", json={"format": "json"})
    assert r_json.status_code == 200
    json_data = r_json.json()
    assert json_data["ok"] is True
    assert json_data["format"] == "json"
    json_path = Path(json_data["path"])
    assert json_path.parent == exports_dir
    assert json_path.is_file()
    parsed = _json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed["zero_byte"] == 1
    assert parsed["ok"] == 1
