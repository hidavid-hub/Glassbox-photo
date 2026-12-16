#!/usr/bin/env python3
"""Synthetic 100k–500k Photo Scale Benchmark & EXPLAIN QUERY PLAN Auditor for DupFinder Pro.

Creates a temporary SQLite `library.db` + float16 mmap `LibraryVectorIndex` populated with
realistic photo metadata (EXIF, GPS clusters, XMP tags/ratings, People, FTS5 OCR text,
and CLIP embeddings), then audits SQL query plans and measures real end-to-end latencies.

Usage:
    python tools/bench_library_scale.py --rows 250000
    python tools/bench_library_scale.py --rows 50000 --dim 512
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sqlite3
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

import numpy as np

# Ensure DupFinderPro root is importable when invoked from repo root or tools/
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from backend.library_store import LibraryStore  # noqa: E402


_CAMERAS = [
    "Sony A7 IV",
    "Canon EOS R5",
    "Nikon Z8",
    "Fujifilm X-T5",
    "Apple iPhone 15 Pro",
    "Leica Q3",
    "Panasonic Lumix S5 II",
]

_LENSES = [
    "FE 24-70mm f/2.8 GM II",
    "FE 85mm f/1.4 GM",
    "RF 50mm f/1.2L",
    "NIKKOR Z 70-200mm f/2.8",
    "XF 35mm f/1.4 R",
    "iPhone 15 Pro Main 24mm",
]

_CITIES = [
    ("Berlin, DE", 52.5200, 13.4050),
    ("Munich, DE", 48.1351, 11.5820),
    ("Zurich, CH", 47.3769, 8.5417),
    ("Vienna, AT", 48.2082, 16.3738),
    ("Paris, FR", 48.8566, 2.3522),
    ("London, UK", 51.5074, -0.1278),
    ("Rome, IT", 41.9028, 12.4964),
    ("Barcelona, ES", 41.3851, 2.1734),
    ("New York, US", 40.7128, -74.0060),
    ("Tokyo, JP", 35.6762, 139.6503),
    ("Sydney, AU", -33.8688, 151.2093),
    ("Reykjavik, IS", 64.1466, -21.9426),
]

_PEOPLE = ["Christian", "Emma", "Anna", "David", "Lucas", "Sophie", "Max", "Lena"]
_TAGS = [
    "dupfinder|auto|portrait",
    "dupfinder|auto|landscape",
    "dupfinder|auto|sunset",
    "dupfinder|auto|architecture",
    "dupfinder|auto|street",
    "dupfinder|auto|mountain",
    "dupfinder|auto|beach",
    "dupfinder|auto|dog",
    "dupfinder|auto|autumn",
    "dupfinder|auto|night",
]
_OCR_SNIPPETS = [
    "Berlin Marathon 2024 Startnummer 4812 Ziel",
    "Rechnung Nr 2025-8841 Foto Studio Gesamt 149.00 EUR",
    "Hotel Alpenblick Check-In 14:00 WLAN Passwort Gipfel",
    "Bahnsteig 7 ICE 694 Frankfurt Hbf Abfahrt 09:32",
    "Museum of Modern Art Exhibition Ticket Admission",
]
_LABELS = ["", "", "", "", "", "Red", "Yellow", "Green", "Blue", "Purple"]
_EXPOSURE = ["balanced", "balanced", "balanced", "balanced", "overexposed", "underexposed", "backlit"]


def _get_rss_mb() -> float:
    try:
        import psutil  # type: ignore

        return psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)
    except Exception:
        cur, _peak = tracemalloc.get_traced_memory()
        return cur / (1024 * 1024)


def populate_synthetic_library(
    store: LibraryStore,
    n_rows: int,
    vec_dim: int = 512,
    seed: int = 42,
    chunk_size: int = 10_000,
) -> dict[str, Any]:
    """Populates `store` with `n_rows` synthetic items + float16 vectors in chunks."""
    rng = random.Random(seed)  # nosec B311
    np_rng = np.random.default_rng(seed)

    t0 = time.perf_counter()
    root_a = store.add_root("C:/BenchArchive/Photos_A", label="Archive A")
    root_b = store.add_root("C:/BenchArchive/Photos_B", label="Archive B")
    root_ids = [int(root_a["id"]), int(root_b["id"])]

    now_ts = time.time()
    base_ts = now_ts - 10 * 365 * 86400  # 10-year span

    inserted = 0
    fts_rows = 0
    with store._connect() as conn:
        # Bulk-insert pragmas (still WAL-safe)
        conn.execute("PRAGMA synchronous = NORMAL;")
        for start in range(0, n_rows, chunk_size):
            end = min(n_rows, start + chunk_size)
            media_rows: list[tuple[Any, ...]] = []
            ocr_pending: list[tuple[str, str]] = []

            for i in range(start, end):
                rid = root_ids[i & 1]
                yr = 2016 + (i % 11)
                mo = (i % 12) + 1
                exif_ts = base_ts + ((yr - 2016) * 365 + (mo - 1) * 30 + (i % 28)) * 86400.0 + (i % 86400)
                cpath = f"C:/BenchArchive/Photos_{'A' if (i & 1) == 0 else 'B'}/{yr}/{mo:02d}/IMG_{i:07d}.JPG"
                cam = _CAMERAS[i % len(_CAMERAS)]
                lens = _LENSES[i % len(_LENSES)]

                has_gps = (i % 5) != 0
                if has_gps:
                    place_tag, base_lat, base_lon = _CITIES[i % len(_CITIES)]
                    lat = round(base_lat + rng.uniform(-0.18, 0.18), 6)
                    lon = round(base_lon + rng.uniform(-0.18, 0.18), 6)
                else:
                    place_tag, lat, lon = "", None, None

                sharp = round(40.0 + (i % 900) * 0.65, 2)
                qual = round(min(100.0, 25.0 + (i % 76)), 1)
                aes = round(min(100.0, 35.0 + (i % 62)), 1)
                exp = _EXPOSURE[i % len(_EXPOSURE)]
                is_blink = 1 if (i % 17 == 0) else 0
                any_smile = 1 if (i % 5 == 0) else 0
                any_eye = 1 if (i % 4 == 0) else 0
                any_talk = 1 if (i % 23 == 0) else 0
                clutter = "screenshot" if (i % 41 == 0) else ("document" if (i % 53 == 0) else "")

                tags_list = [_TAGS[i % len(_TAGS)], _TAGS[(i * 7) % len(_TAGS)]]
                people_list = [_PEOPLE[i % len(_PEOPLE)]] if (i % 3 == 0) else []
                rating = (i % 6) if (i % 4 == 0) else None
                xmp_label = _LABELS[i % len(_LABELS)]
                ocr_text = _OCR_SNIPPETS[i % len(_OCR_SNIPPETS)] if (i % 7 == 0) else ""

                media_rows.append(
                    (
                        cpath,
                        rid,
                        f"IMG_{i:07d}.JPG",
                        ".jpg",
                        "image",
                        exif_ts,
                        4_200_000 + (i % 6_000_000),
                        6000,
                        4000,
                        exif_ts,
                        yr,
                        mo,
                        cam,
                        lens,
                        float(24 + (i % 6) * 15),
                        2.8,
                        100 * (1 << (i % 5)),
                        lat,
                        lon,
                        place_tag,
                        sharp,
                        qual,
                        aes,
                        exp,
                        0.0,
                        is_blink,
                        any_smile,
                        any_eye,
                        any_talk,
                        clutter,
                        json.dumps(tags_list),
                        rating,
                        xmp_label,
                        "",
                        "",
                        json.dumps(people_list),
                        ocr_text,
                        0,
                        now_ts,
                    )
                )
                if ocr_text:
                    ocr_pending.append((cpath, ocr_text))

            conn.executemany(
                """
                INSERT INTO media_items (
                    canonical_path, root_id, filename, ext, media_type,
                    mtime, size, width, height, exif_ts, year, month,
                    camera, lens, focal_35mm, aperture, iso,
                    lat, lon, place_tag, sharpness, quality_score, aesthetic_score,
                    exposure_status, horizon_tilt, is_blink, any_smile, any_eye_contact,
                    any_talking, clutter_type, xmp_tags, xmp_rating, xmp_label,
                    xmp_title, xmp_description, people_names, ocr_text, is_offline, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                media_rows,
            )
            if ocr_pending:
                # Populate FTS5 table for the newly inserted OCR rows
                first_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0]) - len(media_rows) + 1
                fts_batch = [
                    (first_id + offset, _OCR_SNIPPETS[(start + offset) % len(_OCR_SNIPPETS)])
                    for offset in range(len(media_rows))
                    if ((start + offset) % 7 == 0)
                ]
                conn.executemany(
                    "INSERT INTO media_ocr_fts(media_id, ocr_text) VALUES (?, ?)",
                    fts_batch,
                )
                fts_rows += len(fts_batch)
            conn.commit()
            inserted += len(media_rows)
            if inserted % 50_000 == 0 or inserted == n_rows:
                conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
        conn.execute("ANALYZE;")
        conn.commit()

    db_pop_sec = time.perf_counter() - t0

    # Generate normalized float16 CLIP vector index directly in chunks to keep RAM flat
    t_vec = time.perf_counter()
    vec_idx = store.get_vector_index("clip-vit-b32")
    mat = np_rng.standard_normal((n_rows, vec_dim), dtype=np.float32)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    mat = (mat / norms).astype(np.float16, copy=False)
    media_ids = list(range(1, n_rows + 1))
    vec_idx.save(media_ids, mat)
    del mat
    vec_pop_sec = time.perf_counter() - t_vec

    db_mb = os.path.getsize(store.db_path) / (1024 * 1024)
    npy_mb = os.path.getsize(vec_idx.matrix_path) / (1024 * 1024) if vec_idx.matrix_path.is_file() else 0.0
    wal_path = Path(f"{store.db_path}-wal")
    wal_mb = os.path.getsize(wal_path) / (1024 * 1024) if wal_path.is_file() else 0.0

    return {
        "rows": inserted,
        "fts_rows": fts_rows,
        "db_pop_sec": round(db_pop_sec, 2),
        "vec_pop_sec": round(vec_pop_sec, 2),
        "db_mb": round(db_mb, 2),
        "wal_mb": round(wal_mb, 2),
        "npy_mb": round(npy_mb, 2),
    }


def audit_explain_query_plans(store: LibraryStore) -> list[dict[str, Any]]:
    """Runs EXPLAIN QUERY PLAN across critical Library SQL queries to spot full-table scans."""
    queries: list[tuple[str, str, tuple[Any, ...]]] = [
        (
            "default_date_desc",
            "SELECT id FROM media_items WHERE is_offline = 0 ORDER BY COALESCE(exif_ts, mtime) DESC, id DESC LIMIT 60",
            (),
        ),
        (
            "filter_year_month",
            "SELECT id FROM media_items WHERE year = ? AND month = ? ORDER BY exif_ts DESC LIMIT 60",
            (2024, 7),
        ),
        (
            "filter_camera",
            "SELECT id FROM media_items WHERE camera = ? ORDER BY exif_ts DESC LIMIT 60",
            ("Sony A7 IV",),
        ),
        (
            "filter_gps_bbox",
            "SELECT id FROM media_items WHERE lat >= ? AND lat <= ? AND lon >= ? AND lon <= ? LIMIT 60",
            (52.3, 52.7, 13.2, 13.6),
        ),
        (
            "filter_rating_label",
            "SELECT id FROM media_items WHERE xmp_rating >= ? AND xmp_label = ? LIMIT 60",
            (4, "Green"),
        ),
        (
            "filter_aesthetic_sort",
            "SELECT id FROM media_items WHERE is_offline = 0 ORDER BY aesthetic_score DESC LIMIT 60",
            (),
        ),
        (
            "timeline_year_month",
            "SELECT year, month, COUNT(*) FROM media_items WHERE year IS NOT NULL GROUP BY year, month",
            (),
        ),
        (
            "map_clusters_sql",
            "SELECT CAST((lat + 90.0) / 5.0 AS INTEGER) AS gy, CAST((lon + 180.0) / 5.0 AS INTEGER) AS gx, COUNT(*) FROM media_items WHERE lat IS NOT NULL AND lon IS NOT NULL GROUP BY gy, gx",
            (),
        ),
        (
            "fts5_ocr_match",
            'SELECT media_id FROM media_ocr_fts WHERE media_ocr_fts MATCH \'"marathon"*\' LIMIT 100',
            (),
        ),
    ]

    results: list[dict[str, Any]] = []
    with store._connect() as conn:
        for name, sql, params in queries:
            plan_rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
            details = [str(r["detail"]) for r in plan_rows]
            uses_index = any(
                ("USING INDEX" in d)
                or ("USING COVERING INDEX" in d)
                or ("VIRTUAL TABLE INDEX" in d)
                or ("SEARCH " in d)
                for d in details
            )
            full_scan = any(
                d.startswith("SCAN media_items") and "COVERING INDEX" not in d and "USING INDEX" not in d
                for d in details
            )
            results.append(
                {
                    "name": name,
                    "uses_index": uses_index,
                    "full_table_scan": full_scan,
                    "plan": " | ".join(details),
                }
            )
    return results


def benchmark_queries(store: LibraryStore, vec_dim: int = 512) -> list[dict[str, Any]]:
    """Measures real execution latency (ms) for key LibraryStore & VectorIndex operations."""
    np_rng = np.random.default_rng(123)
    q_vec = np_rng.standard_normal(vec_dim, dtype=np.float32)
    q_vec /= float(np.linalg.norm(q_vec))
    vec_idx = store.get_vector_index("clip-vit-b32")

    cases: list[tuple[str, Any]] = [
        ("query_default_page1", lambda: store.query_items(sort="date_desc", limit=60)),
        ("query_year_month", lambda: store.query_items(year=2024, month=7, limit=60)),
        ("query_camera", lambda: store.query_items(camera="Sony A7 IV", limit=60)),
        ("query_min_rating_4", lambda: store.query_items(min_rating=4, limit=60)),
        ("query_gps_berlin", lambda: store.query_items(lat_min=52.3, lat_max=52.7, lon_min=13.2, lon_max=13.6, limit=60)),
        ("query_fts5_ocr", lambda: store.query_items(q="text:marathon", limit=60)),
        ("query_aesthetic_top60", lambda: store.query_items(sort="aesthetic_desc", limit=60)),
        ("timeline_months", lambda: store.get_timeline(granularity="month")),
        ("facets_full", lambda: store.get_facets()),
        ("map_clusters_z4", lambda: store.get_map_clusters(zoom=4.0)),
        ("vector_search_top200", lambda: vec_idx.search(q_vec, top_k=200)),
    ]

    out: list[dict[str, Any]] = []
    for name, fn in cases:
        t0 = time.perf_counter()
        res = fn()
        cold_ms = (time.perf_counter() - t0) * 1000.0

        t1 = time.perf_counter()
        res = fn()
        warm_ms = (time.perf_counter() - t1) * 1000.0

        count = 0
        if isinstance(res, dict):
            if "total" in res:
                count = int(res["total"])
            elif "clusters" in res:
                count = len(res["clusters"])
            elif "cameras" in res:
                count = len(res["cameras"])
        elif isinstance(res, list):
            count = len(res)

        out.append(
            {
                "name": name,
                "cold_ms": round(cold_ms, 2),
                "warm_ms": round(warm_ms, 2),
                "count": count,
            }
        )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="DupFinder Pro Synthetic 250k Scale Benchmark")
    parser.add_argument("--rows", type=int, default=250_000, help="Number of synthetic photos to generate (default: 250000)")
    parser.add_argument("--dim", type=int, default=512, help="Embedding vector dimension (default: 512)")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    parser.add_argument("--keep-db", action="store_true", help="Keep temporary benchmark directory on disk")
    args = parser.parse_args()

    tracemalloc.start()
    tmp_dir = tempfile.mkdtemp(prefix="dupfinder_bench_")
    try:
        db_path = Path(tmp_dir) / "library.db"
        store = LibraryStore(db_path=db_path)

        print(f"=== DupFinder Pro Scale Benchmark ({args.rows:,} photos, {args.dim}-D float16) ===")
        pop = populate_synthetic_library(store, n_rows=args.rows, vec_dim=args.dim, seed=args.seed)
        print(
            f"Populated {pop['rows']:,} rows ({pop['fts_rows']:,} FTS5 OCR) in {pop['db_pop_sec']}s "
            f"| Vectors in {pop['vec_pop_sec']}s"
        )
        print(
            f"Disk footprint: library.db={pop['db_mb']} MB, wal={pop['wal_mb']} MB, "
            f"vectors.npy={pop['npy_mb']} MB | RSS={_get_rss_mb():.1f} MB\n"
        )

        print("--- EXPLAIN QUERY PLAN Audit ---")
        plans = audit_explain_query_plans(store)
        full_scan_count = 0
        for p in plans:
            flag = "WARN FULL-SCAN" if p["full_table_scan"] else "OK INDEX"
            if p["full_table_scan"]:
                full_scan_count += 1
            print(f"  [{flag:<14}] {p['name']:<24} -> {p['plan']}")

        print("\n--- Query Latencies ---")
        timings = benchmark_queries(store, vec_dim=args.dim)
        for t in timings:
            print(
                f"  {t['name']:<24} cold={t['cold_ms']:>8.2f} ms | "
                f"warm={t['warm_ms']:>8.2f} ms | count={t['count']:,}"
            )

        print(f"\nFinal RSS: {_get_rss_mb():.1f} MB | Full-table scans flagged: {full_scan_count}")
        return 0
    finally:
        if args.keep_db:
            print(f"Kept temporary benchmark files in: {tmp_dir}")
        else:
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
