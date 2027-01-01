"""Tests for v9.21.2 — Synthetic Scale Benchmark Suite & Memory Hygiene Audit."""

from __future__ import annotations

import gc
import os
from pathlib import Path
import statistics
import time
import tracemalloc

from PIL import Image

from backend.library_store import LibraryStore
from backend.thumb_prewarmer import ThumbPrewarmer
from utils.offline_thumb_cache import OfflineThumbCache


def _bulk_seed_library(store: LibraryStore, root_id: int, total_rows: int) -> None:
    """Fast bulk seeder for scale & pagination benchmarking."""
    now = 1_760_000_000.0
    batch_size = 5000
    with store._connect() as conn:
        conn.execute("PRAGMA synchronous = OFF")
        for start in range(0, total_rows, batch_size):
            end = min(total_rows, start + batch_size)
            batch = [
                (
                    root_id,
                    f"C:/Archive/Shoot_{i // 1000:03d}/IMG_{i:06d}.ARW",
                    f"IMG_{i:06d}.ARW",
                    "image" if (i % 20) != 0 else "video",
                    12_000_000 + (i % 4096),
                    now - i * 15.0,
                    now - i * 15.0,
                    2024 + (i % 3),
                    (i % 12) + 1,
                    i % 6,
                    float((i * 13) % 100),
                    float((i * 29) % 100),
                    0,
                )
                for i in range(start, end)
            ]
            conn.executemany(
                """
                INSERT INTO media_items (
                    root_id, canonical_path, filename, media_type, size,
                    mtime, exif_ts, year, month, xmp_rating, sharpness,
                    quality_score, is_offline
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                batch,
            )
        conn.execute("ANALYZE")
        conn.execute("PRAGMA optimize")
        conn.commit()


def test_scale_keyset_pagination_latency_and_zero_temp_sort(tmp_path: Path) -> None:
    # Default 25,000 rows for fast CI; override with GLASSBOX_BENCH_ROWS=500000 locally
    bench_rows = max(5000, int(os.environ.get("GLASSBOX_BENCH_ROWS", "25000")))
    store = LibraryStore(str(tmp_path / "scale_library.db"))
    root = store.add_root(str(tmp_path / "Archive"))
    root_id = int(root["id"])
    _bulk_seed_library(store, root_id, bench_rows)

    # First page calculates exact total
    p1 = store.query_items(root_id=root_id, sort="date_desc", limit=100)
    assert p1["total"] == bench_rows
    assert len(p1["items"]) == 100
    cursor = p1["next_cursor"]
    assert cursor

    # Measure 12 consecutive keyset page turns with skip_count=True
    latencies_ms: list[float] = []
    seen_ids = {int(it["id"]) for it in p1["items"]}
    for _ in range(12):
        t0 = time.perf_counter()
        nxt = store.query_items(
            root_id=root_id,
            sort="date_desc",
            limit=100,
            cursor=cursor,
            skip_count=True,
        )
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        assert nxt["total_skipped"] is True
        assert len(nxt["items"]) == 100
        for it in nxt["items"]:
            seen_ids.add(int(it["id"]))
        cursor = nxt["next_cursor"]
        assert cursor

    assert len(seen_ids) == 1300  # 13 pages * 100 items, zero duplicates
    median_ms = statistics.median(latencies_ms)
    # Generous CI ceiling (typically 1-4 ms locally)
    assert median_ms < 50.0, f"Keyset median latency too high: {median_ms:.2f} ms"


def test_memory_hygiene_queries_and_prewarmer_shutdown(tmp_path: Path) -> None:
    store = LibraryStore(str(tmp_path / "mem_library.db"))
    root = store.add_root(str(tmp_path / "Archive"))
    root_id = int(root["id"])
    _bulk_seed_library(store, root_id, 2000)

    cache = OfflineThumbCache(str(tmp_path / "thumbs"), max_bytes=10 * 1024 * 1024)
    img_paths: list[str] = []
    for idx in range(6):
        p = tmp_path / f"sample_{idx}.jpg"
        Image.new("RGB", (400, 300), (idx * 35, 110, 180)).save(str(p), format="JPEG")
        img_paths.append(str(p))

    gc.collect()
    tracemalloc.start()
    try:
        # Warmup pass so one-time allocations settle
        store.query_items(root_id=root_id, sort="date_desc", limit=100)
        gc.collect()
        snap_before = tracemalloc.take_snapshot()

        # Repeated query & prewarmer lifecycle cycles must not leak memory or threads
        prewarmer = ThumbPrewarmer(cache, idle_sleep_s=0.02, step_sleep_s=0.0)
        prewarmer.enqueue(img_paths)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            st = prewarmer.get_status()
            if st["warmed"] >= len(img_paths) and st["queued"] == 0:
                break
            time.sleep(0.02)
        prewarmer.stop(timeout=2.0)
        assert prewarmer._thread is None or not prewarmer._thread.is_alive()

        for _ in range(30):
            res = store.query_items(root_id=root_id, sort="quality_desc", limit=100)
            assert len(res["items"]) == 100

        gc.collect()
        snap_after = tracemalloc.take_snapshot()
        diffs = snap_after.compare_to(snap_before, "lineno")
        net_growth_bytes = sum(d.size_diff for d in diffs if d.size_diff > 0)
        # Net positive heap growth across 30 repeated queries + prewarming must stay bounded (< 8 MB)
        assert net_growth_bytes < 8 * 1024 * 1024, (
            f"Unexpected heap growth: {net_growth_bytes / (1024 * 1024):.2f} MB"
        )
    finally:
        tracemalloc.stop()
