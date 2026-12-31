"""v9.14.6: SQLite WAL concurrency, busy_timeout & crash-recovery tests."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from backend.face_identity import PeopleStore
from backend.hashing_utils import HashCache
from backend.library_store import LibraryStore
from utils.offline_thumb_cache import OfflineThumbCache


def test_sqlite_stores_wal_pragmas_and_checkpoint(tmp_path: Path) -> None:
    """LibraryStore, PeopleStore, and HashCache must enforce WAL, busy_timeout>=10s, and autocheckpoint."""
    lib_store = LibraryStore(tmp_path / "library.db")
    with lib_store._connect() as conn:
        assert str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) >= 10000
        assert int(conn.execute("PRAGMA wal_autocheckpoint").fetchone()[0]) == 1000
    assert len(lib_store.checkpoint_wal("TRUNCATE")) == 3

    people_store = PeopleStore(str(tmp_path / "people.db"))
    with people_store._connect() as conn:
        assert str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) >= 10000
        assert int(conn.execute("PRAGMA wal_autocheckpoint").fetchone()[0]) == 1000
    assert len(people_store.checkpoint_wal("TRUNCATE")) == 3

    hash_cache = HashCache(str(tmp_path / "hash_cache.db"))
    try:
        assert hash_cache.enabled is True
        assert hash_cache._conn is not None
        assert str(hash_cache._conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        assert int(hash_cache._conn.execute("PRAGMA busy_timeout").fetchone()[0]) >= 10000
        assert int(hash_cache._conn.execute("PRAGMA wal_autocheckpoint").fetchone()[0]) == 1000
        assert len(hash_cache.checkpoint_wal("TRUNCATE")) == 3
    finally:
        hash_cache.close()


def test_corrupt_sqlite_dbs_auto_quarantine_and_recover(tmp_path: Path) -> None:
    """Corrupt library.db, people.db, and hash_cache.db + bogus WAL sidecars must recover cleanly on init."""
    # 1) LibraryStore
    lib_db = tmp_path / "library.db"
    lib_db.write_bytes(b"NOT A VALID SQLITE DATABASE" * 32)
    Path(f"{lib_db}-wal").write_bytes(b"corrupt wal bytes")
    Path(f"{lib_db}-shm").write_bytes(b"corrupt shm bytes")

    lib_store = LibraryStore(lib_db)
    quarantined_lib = list(tmp_path.glob("library.db.corrupt.*"))
    assert len(quarantined_lib) == 1
    root = lib_store.add_root(str(tmp_path / "photos"))
    assert root["id"] > 0

    # 2) PeopleStore
    people_db = tmp_path / "people.db"
    people_db.write_bytes(b"BROKEN PEOPLE DB" * 32)
    Path(f"{people_db}-wal").write_bytes(b"corrupt wal")
    Path(f"{people_db}-shm").write_bytes(b"corrupt shm")

    people_store = PeopleStore(str(people_db))
    quarantined_people = list(tmp_path.glob("people.db.corrupt.*"))
    assert len(quarantined_people) == 1
    assert people_store.list_people() == []

    # 3) HashCache
    hash_db = tmp_path / "hash_cache.db"
    hash_db.write_bytes(b"CORRUPT HASH CACHE" * 32)
    Path(f"{hash_db}-wal").write_bytes(b"corrupt wal")
    Path(f"{hash_db}-shm").write_bytes(b"corrupt shm")

    hash_cache = HashCache(str(hash_db))
    try:
        quarantined_hash = list(tmp_path.glob("hash_cache.db.corrupt.*"))
        assert len(quarantined_hash) == 1
        assert hash_cache.enabled is True
        hash_cache.set("demo.jpg", 123, 456, "xxh64", "deadbeef")
        assert hash_cache.get("demo.jpg", 123, 456, "xxh64") == "deadbeef"
    finally:
        hash_cache.close()


def test_multithreaded_sqlite_and_thumb_cache_soak(tmp_path: Path) -> None:
    """Concurrent readers and writers across all 3 SQLite stores + OfflineThumbCache must not raise."""
    lib_store = LibraryStore(tmp_path / "library.db")
    photo_root = tmp_path / "photos"
    photo_root.mkdir()
    root = lib_store.add_root(str(photo_root))
    root_id = int(root["id"])

    people_store = PeopleStore(str(tmp_path / "people.db"))
    hash_cache = HashCache(str(tmp_path / "hash_cache.db"))
    thumb_cache = OfflineThumbCache(str(tmp_path / "thumb_cache"), max_bytes=16 * 1024 * 1024)

    errors: list[Exception] = []
    err_lock = threading.Lock()

    def _record(exc: Exception) -> None:
        with err_lock:
            errors.append(exc)

    def _library_worker(worker_id: int) -> None:
        try:
            for idx in range(15):
                fpath = str(photo_root / f"w{worker_id}_img_{idx:03d}.jpg")
                lib_store.upsert_items(
                    [
                        {
                            "root_id": root_id,
                            "path": fpath,
                            "canonical_path": fpath,
                            "filename": os.path.basename(fpath),
                            "ext": ".jpg",
                            "media_type": "image",
                            "mtime": 1700000000.0 + idx,
                            "size": 1000 + idx,
                            "width": 100,
                            "height": 100,
                        }
                    ]
                )
                lib_store.set_survey_mark(fpath, "winner" if idx % 2 == 0 else "loser")
                res = lib_store.query_items(limit=20, offset=0)
                assert res["total"] >= 1
        except Exception as exc:  # pragma: no cover - assertion target
            _record(exc)

    def _people_worker(worker_id: int) -> None:
        try:
            rng = np.random.default_rng(100 + worker_id)
            target_pid: str | None = None
            for idx in range(10):
                vec = rng.normal(size=512).astype(np.float32)
                fpath = str(photo_root / f"face_{worker_id}_{idx}.jpg")
                res = people_store.assign_face(
                    file_path=fpath,
                    face_index=0,
                    target_person_id=target_pid,
                    new_person_name=None if target_pid else f"Person_{worker_id}",
                    bbox=[10, 10, 80, 80],
                    embedding=vec,
                    conf=0.95,
                    eye_sharpness=120.0,
                )
                assert res is not None and res.get("person") is not None
                if target_pid is None:
                    target_pid = str(res["person"]["person_id"])
                people = people_store.list_people()
                assert len(people) >= 1
        except Exception as exc:  # pragma: no cover - assertion target
            _record(exc)

    def _hash_and_thumb_worker(worker_id: int) -> None:
        try:
            img = Image.new("RGB", (64, 64), (worker_id * 40 % 255, 120, 200))
            for idx in range(15):
                fpath = str(photo_root / f"h{worker_id}_{idx}.jpg")
                val = f"{worker_id:02x}{idx:04x}"
                hash_cache.set(fpath, 1024 + idx, 999999 + idx, "xxh64", val)
                got = hash_cache.get(fpath, 1024 + idx, 999999 + idx, "xxh64")
                assert got == val
                thumb_cache.put_from_pil(fpath, img, src_mtime_ns=999999 + idx)
                raw = thumb_cache.get_bytes(fpath)
                assert raw is not None and len(raw) > 10
            stats = thumb_cache.get_stats()
            assert stats["file_count"] >= 1
        except Exception as exc:  # pragma: no cover - assertion target
            _record(exc)

    threads = [
        threading.Thread(target=_library_worker, args=(0,)),
        threading.Thread(target=_library_worker, args=(1,)),
        threading.Thread(target=_people_worker, args=(0,)),
        threading.Thread(target=_people_worker, args=(1,)),
        threading.Thread(target=_hash_and_thumb_worker, args=(0,)),
        threading.Thread(target=_hash_and_thumb_worker, args=(1,)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30.0)
        assert not t.is_alive(), "Worker thread hung under concurrent SQLite load"

    try:
        assert errors == [], f"Concurrency errors occurred: {errors}"
        assert lib_store.query_items(limit=100, offset=0)["total"] == 30
        assert len(people_store.list_people()) == 2
        assert lib_store.checkpoint_wal("TRUNCATE")[0] == 0
        assert people_store.checkpoint_wal("TRUNCATE")[0] == 0
        assert hash_cache.checkpoint_wal("TRUNCATE")[0] == 0
    finally:
        hash_cache.close()
