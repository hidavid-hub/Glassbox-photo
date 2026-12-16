"""Automated tests for Offline 3-2-1 Backup & Redundancy Auditor (v9.10.0)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from fastapi.testclient import TestClient

import backend.backup_auditor as backup_auditor
from backend.backup_auditor import (
    audit_backup_redundancy,
    resolve_physical_drive_id,
)
from backend.hashing_utils import HashCache
from backend.integrity_scrub import IntegrityScrubWorker
from backend.library_store import LibraryStore
from backend.library_sync import LibrarySyncWorker
from web_api.server import create_app


def _write_bytes(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_backup_auditor_redundant_offline_and_spof_detection(tmp_path: Path) -> None:
    """Verifies redundant offline copies, single-drive SPOF detection, and corrupt copy exclusion."""
    root_a = tmp_path / "drive_a"
    root_b = tmp_path / "drive_b_offline"
    root_a.mkdir()
    root_b.mkdir()

    payload_a = b"\xff\xd8\xff\xe0PHOTO_A_REDUNDANT_BYTES_11111111"
    payload_b = b"\xff\xd8\xff\xe0PHOTO_B_SPOF_WINNER_BYTES_222222"
    payload_c = b"\xff\xd8\xff\xe0PHOTO_C_CORRUPT_BACKUP_333333333"

    file_a_1 = _write_bytes(root_a / "a_redundant.jpg", payload_a)
    file_b_1 = _write_bytes(root_a / "b_winner_spof.jpg", payload_b)
    file_c_1 = _write_bytes(root_a / "c_corrupt_backup.jpg", payload_c)

    _write_bytes(root_b / "a_redundant.jpg", payload_a)
    file_c_2 = _write_bytes(root_b / "c_corrupt_backup.jpg", payload_c)

    store = LibraryStore(db_path=tmp_path / "library.db")
    store.add_root(str(root_a), label="Primary SSD", volume_serial="AAA11111")
    r_b = store.add_root(str(root_b), label="Cold Archive HDD", volume_serial="BBB22222")
    cache = HashCache(db_path=str(tmp_path / "hash_cache.db"))

    LibrarySyncWorker(store=store, hash_cache=cache).sync()
    IntegrityScrubWorker(store=store, hash_cache=cache).scrub()

    # Mark all 3 source photos as important (5-star / winner), and mark Drive B copy of C as suspected_bitrot
    norm_a = os.path.normpath(os.path.abspath(str(file_a_1)))
    norm_b = os.path.normpath(os.path.abspath(str(file_b_1)))
    norm_c1 = os.path.normpath(os.path.abspath(str(file_c_1)))
    norm_c2 = os.path.normpath(os.path.abspath(str(file_c_2)))

    with store._lock, store._connect() as conn:
        conn.execute(
            "UPDATE media_items SET xmp_rating = 5 WHERE canonical_path COLLATE NOCASE IN (?, ?, ?)",
            (norm_a, norm_b, norm_c1),
        )
        conn.execute(
            "INSERT OR REPLACE INTO survey_marks (canonical_path, mark, updated_at) VALUES (?, 'winner', ?)",
            (norm_b, time.time()),
        )
        conn.execute(
            "UPDATE media_items SET integrity_status = 'suspected_bitrot' WHERE canonical_path COLLATE NOCASE = ?",
            (norm_c2,),
        )

    # Mark Drive B offline: offline healthy copies MUST still count as redundant
    store.set_root_offline(int(r_b["id"]), True)

    res = audit_backup_redundancy(store, scope="important", include_offline=True)
    summary = res["summary"]
    assert summary["redundant_count"] == 1
    assert summary["spof_count"] == 2
    assert summary["unhashed_count"] == 0

    spof_names = {it["filename"] for it in res["spof_items"]}
    assert spof_names == {"b_winner_spof.jpg", "c_corrupt_backup.jpg"}
    assert "a_redundant.jpg" not in spof_names

    winner_entry = next(it for it in res["spof_items"] if it["filename"] == "b_winner_spof.jpg")
    assert winner_entry["is_winner"] is True
    cache.close()


def test_backup_auditor_volume_serial_distinguishes_same_drive_letter(tmp_path: Path) -> None:
    """Two roots under the same drive letter with distinct volume_serials count as 2 physical drives."""
    pid_1 = resolve_physical_drive_id(r"E:\Photos\Archive1", "AAAA1111")
    pid_2 = resolve_physical_drive_id(r"E:\Photos\Archive2", "BBBB2222")
    assert pid_1 == "vol:AAAA1111"
    assert pid_2 == "vol:BBBB2222"
    assert pid_1 != pid_2

    root_1 = tmp_path / "ext_drive_1"
    root_2 = tmp_path / "ext_drive_2"
    root_1.mkdir()
    root_2.mkdir()

    payload = b"\xff\xd8\xff\xe0SAME_LETTER_DIFF_SERIAL_9999999"
    p1 = _write_bytes(root_1 / "sunset.jpg", payload)
    _write_bytes(root_2 / "sunset.jpg", payload)

    store = LibraryStore(db_path=tmp_path / "serial_lib.db")
    store.add_root(str(root_1), label="External E (Disk 1)", volume_serial="AAAA1111")
    store.add_root(str(root_2), label="External E (Disk 2)", volume_serial="BBBB2222")
    cache = HashCache(db_path=str(tmp_path / "serial_hash.db"))

    LibrarySyncWorker(store=store, hash_cache=cache).sync()
    IntegrityScrubWorker(store=store, hash_cache=cache).scrub()

    norm_p1 = os.path.normpath(os.path.abspath(str(p1)))
    with store._lock, store._connect() as conn:
        conn.execute(
            "UPDATE media_items SET xmp_rating = 5 WHERE canonical_path COLLATE NOCASE = ?",
            (norm_p1,),
        )

    res = audit_backup_redundancy(store, scope="important")
    assert res["summary"]["redundant_count"] == 1
    assert res["summary"]["spof_count"] == 0
    assert len(res["summary"]["drives"]) == 2
    cache.close()


def test_backup_sync_endpoint_guards_copy_register_and_undo(tmp_path: Path, monkeypatch) -> None:
    """Tests 403 path-scoping, 400 same-drive guard, 403 protected folder guard, sync + register, and Undo."""
    source_dir = tmp_path / "source_drive"
    backup_dir = tmp_path / "backup_drive"
    same_drive_target = tmp_path / "same_drive_backup"
    protected_target = tmp_path / "protected_backup"
    outside_dir = tmp_path / "outside_unscoped"
    for d in (source_dir, backup_dir, same_drive_target, protected_target, outside_dir):
        d.mkdir()

    src_photo = _write_bytes(source_dir / "hero_shot.jpg", b"\xff\xd8\xff\xe0HERO_SHOT_BYTES_555555")
    src_xmp = _write_bytes(
        source_dir / "hero_shot.jpg.xmp",
        b"<x:xmpmeta><rdf:RDF><rdf:Description xmp:Rating='5'/></rdf:RDF></x:xmpmeta>",
    )
    outside_file = _write_bytes(outside_dir / "secret.jpg", b"\xff\xd8\xff\xe0OUTSIDE_SECRET")

    app = create_app()
    lib_store = LibraryStore(db_path=tmp_path / "sync_lib.db")
    lib_store.add_root(str(source_dir), label="Source Drive", volume_serial="SRC11111")
    cache = HashCache(db_path=str(tmp_path / "sync_hash.db"))
    LibrarySyncWorker(store=lib_store, hash_cache=cache).sync()
    IntegrityScrubWorker(store=lib_store, hash_cache=cache).scrub()

    norm_src = os.path.normpath(os.path.abspath(str(src_photo)))
    with lib_store._lock, lib_store._connect() as conn:
        conn.execute(
            "UPDATE media_items SET xmp_rating = 5 WHERE canonical_path COLLATE NOCASE = ?",
            (norm_src,),
        )

    monkeypatch.setattr(app.state.ctx, "get_library_store", lambda: lib_store)
    app.state.ctx.protected_folders = {os.path.normpath(str(protected_target))}

    # Simulate distinct physical volume serial for backup_dir vs same serial for same_drive_target
    backup_norm = os.path.normcase(os.path.normpath(str(backup_dir)))

    def _fake_volume_serial(path: str) -> str:
        norm = os.path.normcase(os.path.normpath(str(path or "")))
        if norm.startswith(backup_norm):
            return "DST22222"
        return "SRC11111"

    monkeypatch.setattr(backup_auditor, "get_windows_volume_serial", _fake_volume_serial)

    client = TestClient(app)

    # 1. 403 path-scoping guard for outside source path
    r_outside = client.post(
        "/api/backup/sync-to-target",
        json={
            "paths": [str(outside_file)],
            "target_dir": str(backup_dir),
            "allow_same_drive": True,
        },
    )
    assert r_outside.status_code == 403

    # 2. 403 protected folder guard on target_dir
    r_protected = client.post(
        "/api/backup/sync-to-target",
        json={
            "scope": "important",
            "target_dir": str(protected_target),
            "allow_same_drive": True,
        },
    )
    assert r_protected.status_code == 403

    # 3. 400 same-drive guard when allow_same_drive=False
    r_same = client.post(
        "/api/backup/sync-to-target",
        json={
            "scope": "important",
            "target_dir": str(same_drive_target),
            "allow_same_drive": False,
        },
    )
    assert r_same.status_code == 400

    # 4. Sync missing SPOF photo + sidecar to backup_dir and register target root
    r_sync = client.post(
        "/api/backup/sync-to-target",
        json={
            "scope": "important",
            "target_dir": str(backup_dir),
            "organize_by_date": False,
            "sync_sidecars": True,
            "register_target_root": True,
            "allow_same_drive": True,
        },
    )
    assert r_sync.status_code == 200
    assert r_sync.json()["started"] is True

    # Poll /api/backup/sync/status until finished
    status = {}
    for _ in range(60):
        status = client.get("/api/backup/sync/status").json()
        if not status.get("running"):
            break
        time.sleep(0.05)

    assert status["running"] is False
    assert status["copied_count"] == 1
    assert status["sidecars_copied_count"] >= 1
    assert status["can_undo"] is True

    # Source files must remain 100% untouched
    assert src_photo.is_file()
    assert src_xmp.is_file()

    # Copied photo + sidecar must exist in backup_dir
    copied_jpgs = list(backup_dir.rglob("hero_shot.jpg"))
    copied_xmps = list(backup_dir.rglob("hero_shot*.xmp"))
    assert len(copied_jpgs) == 1
    assert len(copied_xmps) == 1

    # Re-audit must show spof_count == 0 and redundant_count >= 1
    re_audit = client.get("/api/backup/audit?scope=important").json()
    assert re_audit["ok"] is True
    assert re_audit["summary"]["spof_count"] == 0
    assert re_audit["summary"]["redundant_count"] >= 1

    # Undo must remove the copied files cleanly while preserving source
    r_undo = client.post("/api/actions/undo")
    assert r_undo.status_code == 200
    assert src_photo.is_file()
    assert list(backup_dir.rglob("hero_shot.jpg")) == []
    cache.close()


def test_backup_export_csv_json_and_capabilities(tmp_path: Path, monkeypatch) -> None:
    """Verifies backup_auditor capability and CSV/JSON export to EXPORTS_DIR."""
    import web_api.server as srv

    root = tmp_path / "export_root"
    root.mkdir()
    photo = _write_bytes(root / "only_copy.jpg", b"\xff\xd8\xff\xe0EXPORT_SPOF_PHOTO_777777")

    exports_dir = tmp_path / "exports"
    monkeypatch.setattr(srv, "EXPORTS_DIR", str(exports_dir))

    app = create_app()
    lib_store = LibraryStore(db_path=tmp_path / "export_backup_lib.db")
    lib_store.add_root(str(root), label="SingleDrive", volume_serial="EXP11111")
    cache = HashCache(db_path=str(tmp_path / "export_backup_hash.db"))
    LibrarySyncWorker(store=lib_store, hash_cache=cache).sync()
    IntegrityScrubWorker(store=lib_store, hash_cache=cache).scrub()

    norm_photo = os.path.normpath(os.path.abspath(str(photo)))
    with lib_store._lock, lib_store._connect() as conn:
        conn.execute(
            "UPDATE media_items SET xmp_rating = 5 WHERE canonical_path COLLATE NOCASE = ?",
            (norm_photo,),
        )

    monkeypatch.setattr(app.state.ctx, "get_library_store", lambda: lib_store)

    client = TestClient(app)

    caps = client.get("/api/capabilities").json()
    assert caps["backup_auditor"] is True

    r_csv = client.post("/api/backup/export", json={"format": "csv", "scope": "important"})
    assert r_csv.status_code == 200
    csv_data = r_csv.json()
    assert csv_data["ok"] is True
    assert csv_data["format"] == "csv"
    csv_path = Path(csv_data["path"])
    assert csv_path.parent == exports_dir
    assert csv_path.is_file()
    csv_text = csv_path.read_text(encoding="utf-8")
    assert "drive_key,size,xmp_rating,is_winner,reasons,canonical_path" in csv_text
    assert "only_copy.jpg" in csv_text

    r_json = client.post("/api/backup/export", json={"format": "json", "scope": "important"})
    assert r_json.status_code == 200
    json_data = r_json.json()
    assert json_data["ok"] is True
    assert json_data["format"] == "json"
    json_path = Path(json_data["path"])
    assert json_path.parent == exports_dir
    assert json_path.is_file()
    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed["summary"]["spof_count"] == 1
    assert len(parsed["spof_items"]) == 1
    assert parsed["spof_items"][0]["filename"] == "only_copy.jpg"
    cache.close()
