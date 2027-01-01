"""Tests for v9.21.0 — SQLite Covering Indexes & Keyset Pagination Engine (500k+ Scale)."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import time

from fastapi.testclient import TestClient

from backend.library_store import LibraryStore
from web_api import server as srv


def _seed_items(store: LibraryStore, root_id: int, count: int) -> None:
    now = 1_750_000_000.0
    rows = []
    for i in range(count):
        ts = now - i * 60.0
        rows.append(
            (
                root_id,
                f"C:/Archive/IMG_{i:06d}.ARW",
                f"IMG_{i:06d}.ARW",
                "image",
                10_000_000 + (i % 5000),
                ts,
                ts,
                2025,
                6,
                (i % 5) + 1,
                float(i % 100),
                float((i * 7) % 100),
                0,
            )
        )
    with store._connect() as conn:
        conn.executemany(
            """
            INSERT INTO media_items (
                root_id, canonical_path, filename, media_type, size,
                mtime, exif_ts, year, month, xmp_rating, sharpness,
                quality_score, is_offline
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.execute("ANALYZE")
        conn.commit()


def test_covering_indexes_exist_and_avoid_temp_btree(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    store = LibraryStore(str(db_path))
    root = store.add_root(str(tmp_path / "Archive"))
    _seed_items(store, int(root["id"]), 2500)

    expected_indexes = {
        "idx_media_root_sort_ts",
        "idx_media_rating_sort_ts",
        "idx_media_type_sort_ts",
        "idx_media_sharpness_sort",
        "idx_media_quality_sort",
        "idx_media_name_sort",
        "idx_media_size_sort",
    }
    with store._connect() as conn:
        found = {
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
        }
        assert expected_indexes.issubset(found)

        plans = [
            (
                "root_date_desc",
                "SELECT id FROM media_items WHERE root_id = ? AND is_offline = 0 ORDER BY COALESCE(exif_ts, mtime) DESC, id DESC LIMIT 100",
                (int(root["id"]),),
            ),
            (
                "sharpness_desc",
                "SELECT id FROM media_items WHERE is_offline = 0 ORDER BY COALESCE(sharpness, -1.0) DESC, id DESC LIMIT 100",
                (),
            ),
            (
                "quality_desc",
                "SELECT id FROM media_items WHERE is_offline = 0 ORDER BY COALESCE(quality_score, -1.0) DESC, id DESC LIMIT 100",
                (),
            ),
            (
                "size_desc",
                "SELECT id FROM media_items WHERE is_offline = 0 ORDER BY size DESC, id DESC LIMIT 100",
                (),
            ),
            (
                "name_asc",
                "SELECT id FROM media_items WHERE is_offline = 0 ORDER BY LOWER(filename) ASC, id ASC LIMIT 100",
                (),
            ),
        ]
        for label, sql, params in plans:
            plan_rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
            plan_text = " | ".join(str(r[-1]) for r in plan_rows)
            assert "USE TEMP B-TREE FOR ORDER BY" not in plan_text.upper(), (
                f"{label} unexpectedly used TEMP B-TREE: {plan_text}"
            )


def test_keyset_pagination_skip_count_complete_and_fast(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    store = LibraryStore(str(db_path))
    root = store.add_root(str(tmp_path / "Archive"))
    total_seeded = 1200
    _seed_items(store, int(root["id"]), total_seeded)

    # First page computes exact total
    p1 = store.query_items(root_id=int(root["id"]), sort="date_desc", limit=200)
    assert p1["total"] == total_seeded
    assert p1["total_skipped"] is False
    assert len(p1["items"]) == 200
    assert p1["next_cursor"]

    seen_ids = [int(it["id"]) for it in p1["items"]]
    cursor = p1["next_cursor"]

    # Subsequent pages with skip_count=True skip COUNT(*) and stay fast
    t0 = time.perf_counter()
    while cursor:
        nxt = store.query_items(
            root_id=int(root["id"]),
            sort="date_desc",
            limit=200,
            cursor=cursor,
            skip_count=True,
        )
        assert nxt["total"] == -1
        assert nxt["total_skipped"] is True
        seen_ids.extend(int(it["id"]) for it in nxt["items"])
        cursor = nxt["next_cursor"]
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert len(seen_ids) == total_seeded
    assert len(set(seen_ids)) == total_seeded  # Zero duplicates, zero gaps
    assert elapsed_ms < 2000.0


def test_api_library_query_supports_skip_count_with_cursor(tmp_path: Path) -> None:
    app = srv.create_app()
    store = LibraryStore(str(tmp_path / "library.db"))
    root = store.add_root(str(tmp_path / "Archive"))
    _seed_items(store, int(root["id"]), 45)
    app.state.ctx._library_store = store

    client = TestClient(app)
    r1 = client.get(
        "/api/library/query",
        params={"root_id": int(root["id"]), "limit": 20, "sort": "date_desc"},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["total"] == 45
    assert d1["total_skipped"] is False
    assert d1["next_cursor"]

    r2 = client.get(
        "/api/library/query",
        params={
            "root_id": int(root["id"]),
            "limit": 20,
            "sort": "date_desc",
            "cursor": d1["next_cursor"],
            "skip_count": "1",
        },
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["total"] is None
    assert d2["total_skipped"] is True
    assert len(d2["items"]) == 20
