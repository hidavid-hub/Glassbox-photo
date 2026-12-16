"""v9.8.1+ — darktable schema version detection (db_info preferred, no false warnings)."""

import logging
import sqlite3
from pathlib import Path

from tests.test_web_api import _build_synthetic_darktable_db


def _make_db(tmp_path: Path, name: str = "library.db") -> tuple[Path, Path]:
    photos = tmp_path / "photos"
    photos.mkdir(exist_ok=True)
    db = tmp_path / name
    _build_synthetic_darktable_db(db, str(photos), [{"id": 1, "filename": "a.ARW", "flags": 3}])
    return db, photos


def test_db_info_version_is_used_and_user_version_zero_does_not_warn(tmp_path: Path, caplog):
    from backend.catalog_bridge import DarktableCatalogAdapter

    db, _ = _make_db(tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS db_info (key TEXT PRIMARY KEY, value INTEGER)")
        conn.execute("INSERT OR REPLACE INTO db_info (key, value) VALUES ('version', 52)")
        conn.execute("PRAGMA user_version = 0")  # what real darktable catalogs look like
        conn.commit()
    finally:
        conn.close()

    with caplog.at_level(logging.WARNING, logger="backend.catalog_bridge"):
        summary = DarktableCatalogAdapter().load_catalog_readonly(str(db))
    assert summary["schema_version"] == 52
    assert not any("outside tested range" in r.getMessage() for r in caplog.records)


def test_unknown_version_does_not_warn(tmp_path: Path, caplog):
    from backend.catalog_bridge import DarktableCatalogAdapter

    db, _ = _make_db(tmp_path)  # no db_info, user_version 0
    with caplog.at_level(logging.WARNING, logger="backend.catalog_bridge"):
        summary = DarktableCatalogAdapter().load_catalog_readonly(str(db))
    assert summary["schema_version"] is None
    assert not any("outside tested range" in r.getMessage() for r in caplog.records)


def test_out_of_range_version_warns_only_once(tmp_path: Path, caplog):
    from backend.catalog_bridge import DarktableCatalogAdapter

    db, _ = _make_db(tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("PRAGMA user_version = 99")
        conn.commit()
    finally:
        conn.close()

    with caplog.at_level(logging.WARNING, logger="backend.catalog_bridge"):
        for _ in range(3):
            DarktableCatalogAdapter().load_catalog_readonly(str(db))
    warnings = [r for r in caplog.records if "outside tested range" in r.getMessage()]
    assert len(warnings) == 1
