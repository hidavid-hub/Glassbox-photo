"""Persistent Local Media Library Store & Memory-Mapped CLIP Vector Index (v9.x Phase 2a).

Design invariants:
- Strictly read-only on user media files and external catalogs.
- SQLite stores only compact metadata + SQL indexes (no preview BLOBs).
- CLIP vectors live in a compact `float16` NumPy matrix (`library_clip.npy`, mmap on read).
- WAL mode (`PRAGMA journal_mode=WAL`) is configured ONLY in `_init_db()`, never in `_connect()`.
- Offline drives are marked `is_offline = 1` and never deleted.
"""

from __future__ import annotations

import base64
from collections import Counter
from contextlib import contextmanager
import copy
import json
import logging
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Optional, Sequence
import uuid

import numpy as np

from config import APP_DIR

logger = logging.getLogger(__name__)

_XMP_FIELD_UNSET: Any = object()

SMART_QUERY_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "q",
        "semantic",
        "root_id",
        "root_ids",
        "year",
        "month",
        "date_from",
        "date_to",
        "camera",
        "lens",
        "place",
        "person",
        "tag",
        "is_blink",
        "any_smile",
        "any_eye_contact",
        "clutter_type",
        "exposure_status",
        "media_type",
        "min_rating",
        "xmp_label",
        "edited_only",
        "survey_mark",
        "catalog_status",
        "lat_min",
        "lat_max",
        "lon_min",
        "lon_max",
        "sort",
    }
)


def sanitize_smart_query(query: Any) -> dict[str, Any]:
    """Whitelists smart-album query keys and coerces scalar types (zero raw SQL)."""
    if not isinstance(query, dict):
        return {}
    clean: dict[str, Any] = {}
    int_keys = {"root_id", "year", "month", "min_rating"}
    float_keys = {"date_from", "date_to", "lat_min", "lat_max", "lon_min", "lon_max"}
    bool_keys = {"is_blink", "any_smile", "any_eye_contact", "edited_only", "semantic"}
    for k, v in query.items():
        if k not in SMART_QUERY_ALLOWED_KEYS or v is None:
            continue
        try:
            if k == "root_ids":
                raw_list = v if isinstance(v, (list, tuple)) else [x.strip() for x in str(v).split(",") if x.strip()]
                ids: list[int] = []
                for item in raw_list:
                    iv = int(item)
                    if iv not in ids:
                        ids.append(iv)
                if ids:
                    clean[k] = ids
            elif k in int_keys:
                clean[k] = int(v)
            elif k in float_keys:
                fv = float(v)
                if math.isfinite(fv):
                    clean[k] = fv
            elif k in bool_keys:
                if isinstance(v, bool):
                    clean[k] = v
                elif isinstance(v, str):
                    clean[k] = v.strip().lower() in ("1", "true", "yes")
                else:
                    clean[k] = bool(v)
            elif k == "survey_mark":
                sm = str(v).strip().lower()
                if sm == "reject":
                    sm = "loser"
                if sm in ("winner", "loser", "unmarked"):
                    clean[k] = sm
            else:
                s = str(v).strip()[:200]
                if s:
                    clean[k] = s
        except (ValueError, TypeError):
            continue
    return clean


def _canonical_path(path: str) -> str:
    return os.path.normpath(os.path.abspath(str(path).strip()))


def _l2_normalize_rows(mat: np.ndarray) -> np.ndarray:
    arr = np.asarray(mat, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[np.newaxis, :]
    if arr.size == 0:
        return arr
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    safe_norms = np.where(norms > 1e-12, norms, 1.0)
    return (arr / safe_norms).astype(np.float32)


class LibraryVectorIndex:
    """Compact float16 NumPy vector store with atomic writes, model isolation, and mmap-backed cosine search."""

    def __init__(self, matrix_path: Path, ids_path: Path, model_id: str = "clip-vit-b32") -> None:
        self.matrix_path = Path(matrix_path)
        self.ids_path = Path(ids_path)
        self.model_id = str(model_id or "clip-vit-b32")
        self._lock = threading.Lock()

    @staticmethod
    def _parse_ids_payload(raw_data: Any) -> list[int]:
        """Reads both v9.4.0 dict sidecars (`{"model_id", "dim", "media_ids"}`) and legacy plain `list[int]`."""
        if isinstance(raw_data, dict):
            mids = raw_data.get("media_ids")
            return [int(x) for x in mids] if isinstance(mids, list) else []
        if isinstance(raw_data, list):
            return [int(x) for x in raw_data]
        return []

    def save(self, media_ids: list[int], matrix: np.ndarray) -> int:
        """Atomically persists L2-normalized float16 matrix `(N, D)` and parallel `media_id` sidecar."""
        ids_clean = [int(mid) for mid in media_ids]
        mat_arr = np.asarray(matrix, dtype=np.float32)
        if len(ids_clean) == 0 or mat_arr.size == 0:
            ids_clean = []
            mat_f16 = np.zeros((0, 0), dtype=np.float16)
            dim = 0
        else:
            if mat_arr.ndim != 2 or mat_arr.shape[0] != len(ids_clean):
                raise ValueError(
                    f"Vector matrix shape {mat_arr.shape} does not match media_ids length {len(ids_clean)}"
                )
            mat_f16 = _l2_normalize_rows(mat_arr).astype(np.float16)
            dim = int(mat_f16.shape[1])

        sidecar_payload = {
            "model_id": self.model_id,
            "dim": dim,
            "media_ids": ids_clean,
        }

        with self._lock:
            self.matrix_path.parent.mkdir(parents=True, exist_ok=True)
            self.ids_path.parent.mkdir(parents=True, exist_ok=True)

            nonce = uuid.uuid4().hex[:8]
            tmp_mat = self.matrix_path.parent / f"{self.matrix_path.name}.{nonce}.tmp"
            tmp_ids = self.ids_path.parent / f"{self.ids_path.name}.{nonce}.tmp"
            try:
                with open(tmp_mat, "wb") as fh:
                    np.save(fh, mat_f16, allow_pickle=False)
                with open(tmp_ids, "w", encoding="utf-8") as fh:
                    json.dump(sidecar_payload, fh, separators=(",", ":"))
                os.replace(tmp_mat, self.matrix_path)
                os.replace(tmp_ids, self.ids_path)
            finally:
                for p in (tmp_mat, tmp_ids):
                    if p.exists():
                        try:
                            p.unlink()
                        except OSError:
                            pass
        return len(ids_clean)

    def count(self) -> int:
        with self._lock:
            if not self.ids_path.is_file() or not self.matrix_path.is_file():
                return 0
            try:
                data = json.loads(self.ids_path.read_text(encoding="utf-8"))
                return len(self._parse_ids_payload(data))
            except Exception:
                return 0

    def load_all(self) -> tuple[list[int], np.ndarray]:
        """Loads all `(media_ids, float16_mmap_matrix)` strictly with `allow_pickle=False`."""
        with self._lock:
            if not self.matrix_path.is_file() or not self.ids_path.is_file():
                return [], np.zeros((0, 0), dtype=np.float16)
            try:
                raw_sidecar = json.loads(self.ids_path.read_text(encoding="utf-8"))
                ids_raw = self._parse_ids_payload(raw_sidecar)
                if not ids_raw:
                    return [], np.zeros((0, 0), dtype=np.float16)
                mat = np.load(self.matrix_path, mmap_mode="r", allow_pickle=False)
                if mat.ndim != 2 or mat.shape[0] == 0:
                    return [], np.zeros((0, 0), dtype=np.float16)
                n = min(len(ids_raw), int(mat.shape[0]))
                return ids_raw[:n], mat[:n]
            except Exception as e:
                logger.debug("LibraryVectorIndex load_all fallback: %s", e)
                return [], np.zeros((0, 0), dtype=np.float16)

    def search(
        self,
        query_vec: np.ndarray,
        allowed_ids: Optional[set[int]] = None,
        top_k: int = 200,
        min_sim: float = 0.18,
    ) -> list[tuple[int, float]]:
        """Memory-mapped cosine similarity search returning sorted `[(media_id, score), ...]`."""
        q = np.asarray(query_vec, dtype=np.float32).ravel()
        q_norm = float(np.linalg.norm(q))
        if q.size == 0 or q_norm < 1e-12 or not math.isfinite(q_norm):
            return []
        q = (q / q_norm).astype(np.float32)

        with self._lock:
            if not self.matrix_path.is_file() or not self.ids_path.is_file():
                return []
            try:
                raw_sidecar = json.loads(self.ids_path.read_text(encoding="utf-8"))
                ids_raw = self._parse_ids_payload(raw_sidecar)
                if not ids_raw:
                    return []
                mat = np.load(self.matrix_path, mmap_mode="r", allow_pickle=False)
                if mat.ndim != 2 or mat.shape[0] == 0 or mat.shape[1] != q.shape[0]:
                    return []
                n = min(len(ids_raw), int(mat.shape[0]))
                if n == 0:
                    return []

                # Compute cosine similarities in chunks to bound peak RAM on huge libraries
                scores_parts: list[np.ndarray] = []
                chunk = 8192
                for start in range(0, n, chunk):
                    sub = np.asarray(mat[start : min(n, start + chunk)], dtype=np.float32)
                    scores_parts.append(sub @ q)
                scores = np.concatenate(scores_parts, axis=0)
            except Exception as e:
                logger.debug("LibraryVectorIndex search fallback: %s", e)
                return []

        eff_top_k = max(1, int(top_k))
        eff_min_sim = float(min_sim)
        valid_mask = np.isfinite(scores) & (scores >= eff_min_sim)
        cand_idx = np.flatnonzero(valid_mask)
        if cand_idx.size == 0:
            return []

        if allowed_ids is not None:
            filtered = [int(i) for i in cand_idx if int(ids_raw[int(i)]) in allowed_ids]
            if not filtered:
                return []
            cand_idx = np.asarray(filtered, dtype=np.int64)

        cand_scores = scores[cand_idx]
        if cand_idx.size > eff_top_k:
            # O(N) partial selection — avoids O(N log N) full sort on 100k+ libraries
            top_local = np.argpartition(-cand_scores, eff_top_k - 1)[:eff_top_k]
            order = top_local[np.argsort(-cand_scores[top_local], kind="stable")]
        else:
            order = np.argsort(-cand_scores, kind="stable")

        return [
            (int(ids_raw[int(cand_idx[int(o)])]), round(float(cand_scores[int(o)]), 4))
            for o in order
        ]


class LibraryStore:
    """Thread-safe SQLite metadata store + vector index for DupFinder Pro Library Mode."""

    def __init__(self, db_path: Optional[str | Path] = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else (Path(APP_DIR) / "library.db")
        self.vectors = LibraryVectorIndex(
            matrix_path=self.db_path.parent / "library_clip.npy",
            ids_path=self.db_path.parent / "library_clip_ids.json",
            model_id="clip-vit-b32",
        )
        self._vector_indices: dict[str, LibraryVectorIndex] = {"clip-vit-b32": self.vectors}
        self._lock = threading.RLock()
        self._facets_cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
        self._facets_cache_ttl: float = 15.0
        self._init_db()

    def invalidate_facets_cache(self) -> None:
        """Clears the in-memory `get_facets()` TTL cache (thread-safe)."""
        with self._lock:
            self._facets_cache.clear()

    def update_people_names(self, path_to_names: dict[str, list[str]]) -> int:
        """Batch-updates media_items.people_names for canonical paths and invalidates caches."""
        if not path_to_names:
            return 0
        now = time.time()
        rows: list[tuple[str, float, str]] = []
        for raw_p, names in path_to_names.items():
            if not isinstance(raw_p, str) or not raw_p.strip():
                continue
            canon = _canonical_path(raw_p)
            dedup: list[str] = []
            seen: set[str] = set()
            for n in names or []:
                s = str(n or "").strip()
                if s and s.lower() not in seen:
                    seen.add(s.lower())
                    dedup.append(s)
            rows.append((json.dumps(dedup), now, canon))
        if not rows:
            return 0
        updated = 0
        with self._lock, self._connection() as conn:
            cur = conn.executemany(
                "UPDATE media_items SET people_names = ?, updated_at = ? WHERE canonical_path = ? COLLATE NOCASE",
                rows,
            )
            updated = int(cur.rowcount or 0)
        if updated > 0:
            self.invalidate_facets_cache()
        return updated

    def get_vector_index(self, model_id: str = "clip-vit-b32") -> LibraryVectorIndex:
        """Returns a model-isolated `LibraryVectorIndex` (default `"clip-vit-b32"` -> `self.vectors`)."""
        clean_id = str(model_id or "clip-vit-b32").strip().lower()
        if not clean_id or clean_id == "clip-vit-b32":
            return self.vectors
        safe_key = re.sub(r"[^a-z0-9_-]+", "_", clean_id).strip("_") or "custom"
        with self._lock:
            existing = self._vector_indices.get(safe_key)
            if existing is None:
                existing = LibraryVectorIndex(
                    matrix_path=self.db_path.parent / f"library_vec_{safe_key}.npy",
                    ids_path=self.db_path.parent / f"library_vec_{safe_key}_ids.json",
                    model_id=clean_id,
                )
                self._vector_indices[safe_key] = existing
            return existing

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=10000")
            conn.execute("PRAGMA synchronous=NORMAL")
            for pragma_sql in (
                "PRAGMA cache_size=-65536",
                "PRAGMA mmap_size=268435456",
                "PRAGMA temp_store=MEMORY",
            ):
                try:
                    conn.execute(pragma_sql)
                except sqlite3.Error:
                    pass
        except Exception:
            try:
                conn.close()
            except sqlite3.Error:
                pass
            raise
        return conn

    @contextmanager
    def _connection(self):
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _quarantine_corrupt_db(self) -> None:
        db_str = str(self.db_path)
        if not db_str or db_str == ":memory:":
            return
        ts = int(time.time())
        corrupt_path = f"{db_str}.corrupt.{ts}"
        try:
            if os.path.isfile(db_str):
                os.replace(db_str, corrupt_path)
                logger.warning(
                    "Corrupt library DB moved to %s; initializing fresh library index.",
                    corrupt_path,
                )
        except OSError as move_err:
            logger.warning("Failed to rename corrupt library DB %s: %s", db_str, move_err)
        for suffix in ("-wal", "-shm"):
            sidecar = f"{db_str}{suffix}"
            try:
                if os.path.isfile(sidecar):
                    os.remove(sidecar)
            except OSError:
                pass

    def _init_schema(self, conn: sqlite3.Connection) -> None:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=1000")
        conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS library_roots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT UNIQUE NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    is_protected INTEGER NOT NULL DEFAULT 0,
                    is_offline INTEGER NOT NULL DEFAULT 0,
                    item_count INTEGER NOT NULL DEFAULT 0,
                    last_synced_at REAL NOT NULL DEFAULT 0.0,
                    created_at REAL NOT NULL DEFAULT 0.0
                );
                CREATE TABLE IF NOT EXISTS media_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    canonical_path TEXT UNIQUE NOT NULL,
                    root_id INTEGER NOT NULL REFERENCES library_roots(id) ON DELETE CASCADE,
                    filename TEXT NOT NULL,
                    ext TEXT NOT NULL DEFAULT '',
                    media_type TEXT NOT NULL DEFAULT 'image',
                    mtime REAL NOT NULL DEFAULT 0.0,
                    size INTEGER NOT NULL DEFAULT 0,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    exif_ts REAL,
                    year INTEGER,
                    month INTEGER,
                    camera TEXT NOT NULL DEFAULT '',
                    lens TEXT NOT NULL DEFAULT '',
                    focal_35mm REAL,
                    aperture REAL,
                    exposure_time_sec REAL,
                    iso INTEGER,
                    lat REAL,
                    lon REAL,
                    place_tag TEXT NOT NULL DEFAULT '',
                    sharpness REAL,
                    quality_score REAL,
                    aesthetic_score REAL,
                    exposure_status TEXT NOT NULL DEFAULT '',
                    horizon_tilt REAL,
                    is_blink INTEGER NOT NULL DEFAULT 0,
                    any_smile INTEGER NOT NULL DEFAULT 0,
                    any_eye_contact INTEGER NOT NULL DEFAULT 0,
                    any_talking INTEGER NOT NULL DEFAULT 0,
                    clutter_type TEXT NOT NULL DEFAULT '',
                    xmp_tags TEXT NOT NULL DEFAULT '[]',
                    xmp_rating INTEGER,
                    xmp_label TEXT NOT NULL DEFAULT '',
                    xmp_title TEXT NOT NULL DEFAULT '',
                    xmp_description TEXT NOT NULL DEFAULT '',
                    xmp_mtime REAL NOT NULL DEFAULT 0.0,
                    people_names TEXT NOT NULL DEFAULT '[]',
                    ocr_text TEXT NOT NULL DEFAULT '',
                    is_offline INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL DEFAULT 0.0
                );
                CREATE INDEX IF NOT EXISTS idx_media_root_offline ON media_items(root_id, is_offline);
                CREATE INDEX IF NOT EXISTS idx_media_exif_ts ON media_items(exif_ts);
                CREATE INDEX IF NOT EXISTS idx_media_year_month ON media_items(year, month);
                CREATE INDEX IF NOT EXISTS idx_media_offline_ym_size ON media_items(is_offline, year, month, size);
                CREATE INDEX IF NOT EXISTS idx_media_camera ON media_items(camera);
                CREATE INDEX IF NOT EXISTS idx_media_lens ON media_items(lens);
                CREATE INDEX IF NOT EXISTS idx_media_place ON media_items(place_tag);
                CREATE INDEX IF NOT EXISTS idx_media_gps ON media_items(lat, lon);
                CREATE INDEX IF NOT EXISTS idx_media_culling ON media_items(is_blink, any_smile, any_eye_contact, clutter_type, exposure_status);
                CREATE VIRTUAL TABLE IF NOT EXISTS media_ocr_fts USING fts5(
                    media_id UNINDEXED,
                    ocr_text,
                    tokenize='unicode61 remove_diacritics 2'
                );
                CREATE TABLE IF NOT EXISTS video_frames (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    media_id INTEGER NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
                    timestamp_sec REAL NOT NULL,
                    model_id TEXT NOT NULL DEFAULT 'clip-vit-b32',
                    dim INTEGER NOT NULL DEFAULT 512,
                    embedding BLOB NOT NULL,
                    updated_at REAL NOT NULL DEFAULT 0.0
                );
                CREATE INDEX IF NOT EXISTS idx_video_frames_media ON video_frames(media_id);
                CREATE TABLE IF NOT EXISTS collections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL CHECK (kind IN ('manual', 'smart')),
                    query_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL DEFAULT 0.0,
                    updated_at REAL NOT NULL DEFAULT 0.0
                );
                CREATE TABLE IF NOT EXISTS collection_items (
                    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
                    canonical_path TEXT NOT NULL,
                    added_at REAL NOT NULL DEFAULT 0.0,
                    PRIMARY KEY (collection_id, canonical_path)
                );
                CREATE INDEX IF NOT EXISTS idx_collection_items_path ON collection_items(canonical_path);
                CREATE TABLE IF NOT EXISTS survey_marks (
                    canonical_path TEXT PRIMARY KEY,
                    mark TEXT NOT NULL CHECK (mark IN ('winner', 'loser')),
                    updated_at REAL NOT NULL DEFAULT 0.0
                );
                CREATE INDEX IF NOT EXISTS idx_survey_marks_mark ON survey_marks(mark, canonical_path COLLATE NOCASE);
                CREATE INDEX IF NOT EXISTS idx_survey_marks_path_nocase ON survey_marks(canonical_path COLLATE NOCASE);
                CREATE TABLE IF NOT EXISTS stack_exclusions (
                    canonical_path TEXT PRIMARY KEY COLLATE NOCASE,
                    created_at REAL NOT NULL
                );
                """
        )
        # Safe schema migration for existing library.db instances created before v9.2.0 / v9.4.0 / v9.5.0
        cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
        if "ocr_text" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN ocr_text TEXT NOT NULL DEFAULT ''")
        if "xmp_rating" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN xmp_rating INTEGER")
        if "xmp_label" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN xmp_label TEXT NOT NULL DEFAULT ''")
        if "xmp_title" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN xmp_title TEXT NOT NULL DEFAULT ''")
        if "xmp_description" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN xmp_description TEXT NOT NULL DEFAULT ''")
        if "aesthetic_score" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN aesthetic_score REAL")
        # v9.6.0 Integrity Scrubbing & Bit-Rot Watch columns
        if "last_scrubbed_at" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN last_scrubbed_at REAL")
        if "integrity_status" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN integrity_status TEXT NOT NULL DEFAULT ''")
        if "xxhash" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN xxhash TEXT NOT NULL DEFAULT ''")
        if "xxhash_size" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN xxhash_size INTEGER")
        if "xxhash_mtime_ns" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN xxhash_mtime_ns INTEGER")
        if "taste_score" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN taste_score REAL")
        if "exposure_time_sec" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN exposure_time_sec REAL")
        if "has_develop_edits" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN has_develop_edits INTEGER NOT NULL DEFAULT 0")
        if "xmp_mtime" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN xmp_mtime REAL NOT NULL DEFAULT 0.0")
        # Create indexes on migrated v9.5.0 / v9.6.0 columns after ALTER TABLE guarantees their existence
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_rating_label ON media_items(xmp_rating, xmp_label)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_aesthetic ON media_items(is_offline, aesthetic_score DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_taste ON media_items(is_offline, taste_score DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_offline_sort_ts ON media_items(is_offline, COALESCE(exif_ts, mtime) DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_integrity ON media_items(is_offline, integrity_status, last_scrubbed_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_xxhash ON media_items(xxhash) WHERE xxhash != ''"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_edited ON media_items(is_offline, has_develop_edits) WHERE has_develop_edits = 1"
        )
        # v9.21.0: Composite covering indexes for 500k+ archives & zero-temp-sort keyset pagination
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_root_sort_ts ON media_items(root_id, is_offline, COALESCE(exif_ts, mtime) DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_rating_sort_ts ON media_items(is_offline, xmp_rating, COALESCE(exif_ts, mtime) DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_type_sort_ts ON media_items(is_offline, media_type, COALESCE(exif_ts, mtime) DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_sharpness_sort ON media_items(is_offline, COALESCE(sharpness, -1.0) DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_quality_sort ON media_items(is_offline, COALESCE(quality_score, -1.0) DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_name_sort ON media_items(is_offline, LOWER(filename) ASC, id ASC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_size_sort ON media_items(is_offline, size DESC, id DESC)"
        )
        # Drop duplicate index (superseded by idx_media_offline_sort_ts) and add 500k+ covering/partial indexes
        conn.execute("DROP INDEX IF EXISTS idx_media_offline_exif")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_canonical_nocase ON media_items(canonical_path COLLATE NOCASE)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_updated_at ON media_items(updated_at DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_offline_camera_rating_ts ON media_items(is_offline, camera, xmp_rating, COALESCE(exif_ts, mtime) DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_offline_lens_ts ON media_items(is_offline, lens, COALESCE(exif_ts, mtime) DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_offline_place_ts ON media_items(is_offline, place_tag)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_offline_culling ON media_items(is_offline, is_blink, any_smile, any_eye_contact, clutter_type, has_develop_edits)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_people_nonempty ON media_items(is_offline, people_names) WHERE people_names != '[]' AND people_names != ''"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_tags_nonempty ON media_items(is_offline, xmp_tags) WHERE xmp_tags != '[]' AND xmp_tags != ''"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_xxhash_backup ON media_items(xxhash, root_id, integrity_status) WHERE xxhash != ''"
        )
        try:
            conn.execute("PRAGMA optimize")
        except sqlite3.Error:
            pass
        root_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(library_roots)").fetchall()}
        if "volume_serial" not in root_cols:
            conn.execute("ALTER TABLE library_roots ADD COLUMN volume_serial TEXT NOT NULL DEFAULT ''")
        vf_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(video_frames)").fetchall()}
        if "model_id" not in vf_cols:
            conn.execute("ALTER TABLE video_frames ADD COLUMN model_id TEXT NOT NULL DEFAULT 'clip-vit-b32'")
        if "dim" not in vf_cols:
            conn.execute("ALTER TABLE video_frames ADD COLUMN dim INTEGER NOT NULL DEFAULT 512")

    def _init_db(self) -> None:
        with self._lock:
            conn: Optional[sqlite3.Connection] = None
            try:
                conn = self._connect()
                check_row = conn.execute("PRAGMA quick_check").fetchone()
                integrity = (
                    str(check_row[0]).strip().lower()
                    if check_row and check_row[0] is not None
                    else ""
                )
                if integrity != "ok":
                    raise sqlite3.DatabaseError(
                        f"PRAGMA quick_check returned '{integrity or 'unknown'}'"
                    )
                with conn:
                    self._init_schema(conn)
            except sqlite3.DatabaseError as db_err:
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass
                    conn = None
                logger.warning(
                    "Library DB integrity check failed (%s); quarantining and rebuilding schema.",
                    db_err,
                )
                self._quarantine_corrupt_db()
                fresh = self._connect()
                try:
                    with fresh:
                        self._init_schema(fresh)
                finally:
                    fresh.close()
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass

    @staticmethod
    def _row_to_root(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "path": str(row["path"]),
            "label": str(row["label"]),
            "is_protected": bool(row["is_protected"]),
            "is_offline": bool(row["is_offline"]),
            "item_count": int(row["item_count"]),
            "last_synced_at": float(row["last_synced_at"]),
            "created_at": float(row["created_at"]),
            "volume_serial": str(row["volume_serial"] or "") if "volume_serial" in row.keys() else "",
        }

    @staticmethod
    def _parse_json_list(raw: Any) -> list[str]:
        if isinstance(raw, list):
            return [str(x) for x in raw if x is not None and str(x).strip()]
        if isinstance(raw, str) and raw.startswith("["):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [str(x) for x in parsed if x is not None and str(x).strip()]
            except ValueError:
                pass
        return []

    @classmethod
    def _row_to_item(
        cls,
        row: sqlite3.Row,
        vector_scores: Optional[dict[int, float]] = None,
        video_timestamps: Optional[dict[int, float]] = None,
    ) -> dict[str, Any]:
        mid = int(row["id"])
        item: dict[str, Any] = {
            "id": mid,
            "path": str(row["canonical_path"]),
            "canonical_path": str(row["canonical_path"]),
            "root_id": int(row["root_id"]),
            "filename": str(row["filename"]),
            "ext": str(row["ext"]),
            "media_type": str(row["media_type"]),
            "mtime": float(row["mtime"]),
            "size": int(row["size"]),
            "width": int(row["width"]),
            "height": int(row["height"]),
            "exif_ts": float(row["exif_ts"]) if row["exif_ts"] is not None else None,
            "year": int(row["year"]) if row["year"] is not None else None,
            "month": int(row["month"]) if row["month"] is not None else None,
            "camera": str(row["camera"]),
            "lens": str(row["lens"]),
            "focal_35mm": float(row["focal_35mm"]) if row["focal_35mm"] is not None else None,
            "aperture": float(row["aperture"]) if row["aperture"] is not None else None,
            "exposure_time_sec": (
                float(row["exposure_time_sec"])
                if "exposure_time_sec" in row.keys() and row["exposure_time_sec"] is not None
                else None
            ),
            "iso": int(row["iso"]) if row["iso"] is not None else None,
            "lat": float(row["lat"]) if row["lat"] is not None else None,
            "lon": float(row["lon"]) if row["lon"] is not None else None,
            "place_tag": str(row["place_tag"]),
            "sharpness": float(row["sharpness"]) if row["sharpness"] is not None else None,
            "quality_score": float(row["quality_score"]) if row["quality_score"] is not None else None,
            "aesthetic_score": float(row["aesthetic_score"]) if row["aesthetic_score"] is not None else None,
            "taste_score": float(row["taste_score"]) if row["taste_score"] is not None else None,
            "exposure_status": str(row["exposure_status"]),
            "horizon_tilt": float(row["horizon_tilt"]) if row["horizon_tilt"] is not None else None,
            "is_blink": bool(row["is_blink"]),
            "any_smile": bool(row["any_smile"]),
            "any_eye_contact": bool(row["any_eye_contact"]),
            "any_talking": bool(row["any_talking"]),
            "clutter_type": str(row["clutter_type"]),
            "xmp_tags": cls._parse_json_list(row["xmp_tags"]),
            "xmp_rating": int(row["xmp_rating"]) if row["xmp_rating"] is not None else None,
            "xmp_label": str(row["xmp_label"] or ""),
            "xmp_title": str(row["xmp_title"] or ""),
            "xmp_description": str(row["xmp_description"] or ""),
            "xmp_mtime": float(row["xmp_mtime"] or 0.0) if "xmp_mtime" in row.keys() else 0.0,
            "people_names": cls._parse_json_list(row["people_names"]),
            "ocr_text": str(row["ocr_text"] or ""),
            "has_develop_edits": bool(row["has_develop_edits"]) if "has_develop_edits" in row.keys() else False,
            "is_offline": bool(row["is_offline"]),
            "updated_at": float(row["updated_at"]),
        }
        if vector_scores is not None:
            item["semantic_score"] = float(vector_scores.get(mid, 0.0))
        if video_timestamps is not None and mid in video_timestamps:
            item["matched_timestamp_sec"] = float(video_timestamps[mid])
        return item

    # -- Roots Management ---------------------------------------------------

    def add_root(
        self,
        path: str,
        label: str = "",
        is_protected: bool = False,
        volume_serial: str = "",
    ) -> dict[str, Any]:
        canon = _canonical_path(path)
        clean_label = (label or os.path.basename(canon) or canon).strip()[:120]
        clean_serial = str(volume_serial or "").strip().upper()[:64]
        now = time.time()
        prot = 1 if is_protected else 0
        with self._lock, self._connection() as conn:
            conn.execute(
                """
                INSERT INTO library_roots (
                    path, label, is_protected, is_offline, item_count, last_synced_at, created_at, volume_serial
                )
                VALUES (?, ?, ?, 0, 0, 0.0, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    label = CASE WHEN excluded.label != '' THEN excluded.label ELSE library_roots.label END,
                    is_protected = excluded.is_protected,
                    volume_serial = CASE
                        WHEN excluded.volume_serial != '' THEN excluded.volume_serial
                        ELSE library_roots.volume_serial
                    END
                """,
                (canon, clean_label, prot, now, clean_serial),
            )
            row = conn.execute(
                "SELECT * FROM library_roots WHERE path = ?",
                (canon,),
            ).fetchone()
            self.invalidate_facets_cache()
            return self._row_to_root(row)

    def remove_root(self, root_id: int) -> bool:
        with self._lock, self._connection() as conn:
            mids = [
                int(r["id"])
                for r in conn.execute(
                    "SELECT id FROM media_items WHERE root_id = ?",
                    (int(root_id),),
                ).fetchall()
            ]
            for start in range(0, len(mids), 400):
                chunk = mids[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                conn.execute(
                    f"DELETE FROM media_ocr_fts WHERE media_id IN ({placeholders})",  # nosec B608 - strictly '?' placeholders
                    chunk,
                )
                conn.execute(
                    f"DELETE FROM video_frames WHERE media_id IN ({placeholders})",  # nosec B608 - strictly '?' placeholders
                    chunk,
                )
            cur = conn.execute("DELETE FROM library_roots WHERE id = ?", (int(root_id),))
            if cur.rowcount > 0:
                self.invalidate_facets_cache()
            return cur.rowcount > 0

    def list_roots(self) -> list[dict[str, Any]]:
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM library_roots ORDER BY created_at ASC, id ASC"
            ).fetchall()
            return [self._row_to_root(r) for r in rows]

    def get_root_paths(self) -> list[str]:
        with self._lock, self._connection() as conn:
            rows = conn.execute("SELECT path FROM library_roots").fetchall()
            return [str(r["path"]) for r in rows if r["path"]]

    def set_root_offline(self, root_id: int, is_offline: bool) -> int:
        flag = 1 if is_offline else 0
        with self._lock, self._connection() as conn:
            conn.execute(
                "UPDATE library_roots SET is_offline = ? WHERE id = ?",
                (flag, int(root_id)),
            )
            cur = conn.execute(
                "UPDATE media_items SET is_offline = ? WHERE root_id = ?",
                (flag, int(root_id)),
            )
            self.invalidate_facets_cache()
            return int(cur.rowcount)

    def update_root_sync_meta(self, root_id: int, item_count: int, synced_at: float) -> None:
        with self._lock, self._connection() as conn:
            conn.execute(
                "UPDATE library_roots SET item_count = ?, last_synced_at = ? WHERE id = ?",
                (int(item_count), float(synced_at), int(root_id)),
            )
            self.invalidate_facets_cache()

    def update_root_volume_serial(self, root_id: int, volume_serial: str) -> None:
        clean_serial = str(volume_serial or "").strip().upper()[:64]
        if not clean_serial:
            return
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        "UPDATE library_roots SET volume_serial = ? WHERE id = ?",
                        (clean_serial, int(root_id)),
                    )
            finally:
                conn.close()

    def register_backup_target_items(
        self,
        target_dir: str,
        copied_items: list[dict[str, Any]],
        volume_serial: str = "",
    ) -> int:
        """Registers a backup target root and lightweight media_items rows with xxHash baselines."""
        if not target_dir or not copied_items:
            return 0
        canon_target = _canonical_path(target_dir)
        clean_serial = str(volume_serial or "").strip().upper()[:64]
        now = time.time()

        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    existing_root = conn.execute(
                        "SELECT id, volume_serial FROM library_roots WHERE path = ?",
                        (canon_target,),
                    ).fetchone()
                    if existing_root is not None:
                        root_id = int(existing_root["id"])
                        if clean_serial:
                            conn.execute(
                                "UPDATE library_roots SET is_offline = 0, volume_serial = ? WHERE id = ?",
                                (clean_serial, root_id),
                            )
                        else:
                            conn.execute(
                                "UPDATE library_roots SET is_offline = 0 WHERE id = ?",
                                (root_id,),
                            )
                    else:
                        clean_label = (os.path.basename(canon_target) or canon_target).strip()[:120]
                        cur = conn.execute(
                            """
                            INSERT INTO library_roots (
                                path, label, is_protected, is_offline, item_count, last_synced_at, created_at, volume_serial
                            ) VALUES (?, ?, 0, 0, 0, ?, ?, ?)
                            """,
                            (canon_target, clean_label, now, now, clean_serial),
                        )
                        root_id = int(cur.lastrowid or 0)

                    params: list[tuple[Any, ...]] = []
                    for it in copied_items:
                        raw_dest = str(
                            it.get("canonical_path")
                            or it.get("dest_path")
                            or it.get("path")
                            or ""
                        ).strip()
                        if not raw_dest:
                            continue
                        cpath = _canonical_path(raw_dest)
                        fname = str(it.get("filename") or os.path.basename(cpath))
                        ext = str(it.get("ext") or os.path.splitext(cpath)[1].lower())
                        mtype = str(it.get("media_type") or "image")
                        size = int(it.get("size") or 0)
                        mtime = float(it.get("mtime") or 0.0)
                        xxh = str(it.get("xxhash") or "").strip()
                        xxh_size = (
                            int(it["xxhash_size"])
                            if it.get("xxhash_size") is not None
                            else (size if xxh else None)
                        )
                        xxh_mtime_ns = (
                            int(it["xxhash_mtime_ns"])
                            if it.get("xxhash_mtime_ns") is not None
                            else None
                        )
                        integrity_status = str(it.get("integrity_status") or "ok")
                        params.append(
                            (
                                cpath,
                                root_id,
                                fname,
                                ext,
                                mtype,
                                mtime,
                                size,
                                0,  # is_offline
                                integrity_status,
                                now,
                                xxh,
                                xxh_size,
                                xxh_mtime_ns,
                                now,
                            )
                        )

                    if not params:
                        return 0

                    conn.executemany(
                        """
                        INSERT INTO media_items (
                            canonical_path, root_id, filename, ext, media_type,
                            mtime, size, is_offline, integrity_status, last_scrubbed_at,
                            xxhash, xxhash_size, xxhash_mtime_ns, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(canonical_path) DO UPDATE SET
                            root_id = excluded.root_id,
                            filename = excluded.filename,
                            ext = excluded.ext,
                            media_type = excluded.media_type,
                            mtime = excluded.mtime,
                            size = excluded.size,
                            is_offline = 0,
                            integrity_status = excluded.integrity_status,
                            last_scrubbed_at = excluded.last_scrubbed_at,
                            xxhash = CASE WHEN excluded.xxhash != '' THEN excluded.xxhash ELSE media_items.xxhash END,
                            xxhash_size = COALESCE(excluded.xxhash_size, media_items.xxhash_size),
                            xxhash_mtime_ns = COALESCE(excluded.xxhash_mtime_ns, media_items.xxhash_mtime_ns),
                            updated_at = excluded.updated_at
                        """,
                        params,
                    )

                    cnt_row = conn.execute(
                        "SELECT COUNT(*) AS cnt FROM media_items WHERE root_id = ?",
                        (root_id,),
                    ).fetchone()
                    conn.execute(
                        "UPDATE library_roots SET item_count = ?, last_synced_at = ? WHERE id = ?",
                        (int(cnt_row["cnt"]) if cnt_row else len(params), now, root_id),
                    )
                    self.invalidate_facets_cache()
                    return len(params)
            finally:
                conn.close()

    # -- Incremental Sync Helpers ------------------------------------------

    def get_existing_mtimes(self, root_id: int) -> dict[str, tuple[float, int]]:
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT canonical_path, mtime, size FROM media_items WHERE root_id = ?",
                (int(root_id),),
            ).fetchall()
            return {
                str(r["canonical_path"]): (float(r["mtime"]), int(r["size"]))
                for r in rows
            }

    def get_existing_sync_signatures(self, root_id: int) -> dict[str, tuple[float, int, float]]:
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT canonical_path, mtime, size, xmp_mtime FROM media_items WHERE root_id = ?",
                (int(root_id),),
            ).fetchall()
            return {
                str(r["canonical_path"]): (
                    float(r["mtime"]),
                    int(r["size"]),
                    float(r["xmp_mtime"] or 0.0),
                )
                for r in rows
            }

    def upsert_items(self, items: list[dict[str, Any]]) -> int:
        if not items:
            return 0
        now = time.time()
        params_preserve: list[tuple[Any, ...]] = []
        params_xmp_mtime_explicit: list[tuple[Any, ...]] = []
        params_xmp_synced: list[tuple[Any, ...]] = []
        ocr_updates: list[tuple[str, str]] = []
        for it in items:
            cpath = _canonical_path(str(it.get("canonical_path") or it.get("path") or ""))
            if not cpath:
                continue
            xmp_raw = it.get("xmp_tags", [])
            xmp_json = xmp_raw if isinstance(xmp_raw, str) else json.dumps(list(xmp_raw or []))
            ppl_raw = it.get("people_names", [])
            ppl_json = ppl_raw if isinstance(ppl_raw, str) else json.dumps(list(ppl_raw or []))
            ocr_text = str(it.get("ocr_text") or "").strip()
            if "ocr_text" in it:
                ocr_updates.append((cpath, ocr_text))
            row_tuple = (
                cpath,
                int(it["root_id"]),
                str(it.get("filename") or os.path.basename(cpath)),
                str(it.get("ext") or os.path.splitext(cpath)[1].lower()),
                str(it.get("media_type") or "image"),
                float(it.get("mtime") or 0.0),
                int(it.get("size") or 0),
                int(it.get("width") or 0),
                int(it.get("height") or 0),
                float(it["exif_ts"]) if it.get("exif_ts") is not None else None,
                int(it["year"]) if it.get("year") is not None else None,
                int(it["month"]) if it.get("month") is not None else None,
                str(it.get("camera") or ""),
                str(it.get("lens") or ""),
                float(it["focal_35mm"]) if it.get("focal_35mm") is not None else None,
                float(it["aperture"]) if it.get("aperture") is not None else None,
                float(it["exposure_time_sec"]) if it.get("exposure_time_sec") is not None else None,
                int(it["iso"]) if it.get("iso") is not None else None,
                float(it["lat"]) if it.get("lat") is not None else None,
                float(it["lon"]) if it.get("lon") is not None else None,
                str(it.get("place_tag") or ""),
                float(it["sharpness"]) if it.get("sharpness") is not None else None,
                float(it["quality_score"]) if it.get("quality_score") is not None else None,
                float(it["aesthetic_score"]) if it.get("aesthetic_score") is not None else None,
                str(it.get("exposure_status") or ""),
                float(it["horizon_tilt"]) if it.get("horizon_tilt") is not None else None,
                1 if it.get("is_blink") else 0,
                1 if it.get("any_smile") else 0,
                1 if it.get("any_eye_contact") else 0,
                1 if it.get("any_talking") else 0,
                str(it.get("clutter_type") or ""),
                xmp_json,
                int(it["xmp_rating"]) if it.get("xmp_rating") is not None else None,
                str(it.get("xmp_label") or ""),
                str(it.get("xmp_title") or ""),
                str(it.get("xmp_description") or ""),
                float(it.get("xmp_mtime") or 0.0),
                ppl_json,
                ocr_text,
                1 if it.get("has_develop_edits") else 0,
                1 if it.get("is_offline") else 0,
                float(it.get("updated_at") or now),
            )
            if it.get("xmp_synced"):
                params_xmp_synced.append(row_tuple)
            elif "xmp_mtime" in it:
                params_xmp_mtime_explicit.append(row_tuple)
            else:
                params_preserve.append(row_tuple)

        total_count = len(params_preserve) + len(params_xmp_mtime_explicit) + len(params_xmp_synced)
        if total_count == 0:
            return 0

        insert_head = """
            INSERT INTO media_items (
                canonical_path, root_id, filename, ext, media_type,
                mtime, size, width, height, exif_ts, year, month,
                camera, lens, focal_35mm, aperture, exposure_time_sec, iso,
                lat, lon, place_tag,
                sharpness, quality_score, aesthetic_score, exposure_status, horizon_tilt,
                is_blink, any_smile, any_eye_contact, any_talking, clutter_type,
                xmp_tags, xmp_rating, xmp_label, xmp_title, xmp_description, xmp_mtime,
                people_names, ocr_text, has_develop_edits, is_offline, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?
            )
            ON CONFLICT(canonical_path) DO UPDATE SET
                root_id = excluded.root_id,
                filename = excluded.filename,
                ext = excluded.ext,
                media_type = excluded.media_type,
                mtime = excluded.mtime,
                size = excluded.size,
                width = excluded.width,
                height = excluded.height,
                exif_ts = excluded.exif_ts,
                year = excluded.year,
                month = excluded.month,
                camera = excluded.camera,
                lens = excluded.lens,
                focal_35mm = excluded.focal_35mm,
                aperture = excluded.aperture,
                exposure_time_sec = COALESCE(excluded.exposure_time_sec, media_items.exposure_time_sec),
                iso = excluded.iso,
                lat = excluded.lat,
                lon = excluded.lon,
                place_tag = excluded.place_tag,
                sharpness = excluded.sharpness,
                quality_score = excluded.quality_score,
                aesthetic_score = COALESCE(excluded.aesthetic_score, media_items.aesthetic_score),
                exposure_status = excluded.exposure_status,
                horizon_tilt = excluded.horizon_tilt,
                is_blink = excluded.is_blink,
                any_smile = excluded.any_smile,
                any_eye_contact = excluded.any_eye_contact,
                any_talking = excluded.any_talking,
                clutter_type = excluded.clutter_type,
                xmp_tags = excluded.xmp_tags,
        """
        tail_common = """
                people_names = excluded.people_names,
                ocr_text = CASE WHEN excluded.ocr_text != '' THEN excluded.ocr_text ELSE media_items.ocr_text END,
                has_develop_edits = excluded.has_develop_edits,
                is_offline = excluded.is_offline,
                updated_at = excluded.updated_at
        """

        with self._lock, self._connection() as conn:
            if params_preserve:
                conn.executemany(
                    insert_head
                    + """
                xmp_rating = COALESCE(excluded.xmp_rating, media_items.xmp_rating),
                xmp_label = CASE WHEN excluded.xmp_label != '' THEN excluded.xmp_label ELSE media_items.xmp_label END,
                xmp_title = CASE WHEN excluded.xmp_title != '' THEN excluded.xmp_title ELSE media_items.xmp_title END,
                xmp_description = CASE WHEN excluded.xmp_description != '' THEN excluded.xmp_description ELSE media_items.xmp_description END,
                xmp_mtime = media_items.xmp_mtime,
                    """
                    + tail_common,
                    params_preserve,
                )
            if params_xmp_mtime_explicit:
                conn.executemany(
                    insert_head
                    + """
                xmp_rating = COALESCE(excluded.xmp_rating, media_items.xmp_rating),
                xmp_label = CASE WHEN excluded.xmp_label != '' THEN excluded.xmp_label ELSE media_items.xmp_label END,
                xmp_title = CASE WHEN excluded.xmp_title != '' THEN excluded.xmp_title ELSE media_items.xmp_title END,
                xmp_description = CASE WHEN excluded.xmp_description != '' THEN excluded.xmp_description ELSE media_items.xmp_description END,
                xmp_mtime = excluded.xmp_mtime,
                    """
                    + tail_common,
                    params_xmp_mtime_explicit,
                )
            if params_xmp_synced:
                conn.executemany(
                    insert_head
                    + """
                xmp_rating = CASE
                    WHEN excluded.xmp_mtime > 0.0 OR media_items.xmp_mtime > 0.0 THEN excluded.xmp_rating
                    ELSE COALESCE(excluded.xmp_rating, media_items.xmp_rating)
                END,
                xmp_label = CASE
                    WHEN excluded.xmp_mtime > 0.0 OR media_items.xmp_mtime > 0.0 THEN excluded.xmp_label
                    WHEN excluded.xmp_label != '' THEN excluded.xmp_label
                    ELSE media_items.xmp_label
                END,
                xmp_title = CASE
                    WHEN excluded.xmp_mtime > 0.0 OR media_items.xmp_mtime > 0.0 THEN excluded.xmp_title
                    WHEN excluded.xmp_title != '' THEN excluded.xmp_title
                    ELSE media_items.xmp_title
                END,
                xmp_description = CASE
                    WHEN excluded.xmp_mtime > 0.0 OR media_items.xmp_mtime > 0.0 THEN excluded.xmp_description
                    WHEN excluded.xmp_description != '' THEN excluded.xmp_description
                    ELSE media_items.xmp_description
                END,
                xmp_mtime = excluded.xmp_mtime,
                    """
                    + tail_common,
                    params_xmp_synced,
                )
            for cpath, ocr_text in ocr_updates:
                row = conn.execute(
                    "SELECT id FROM media_items WHERE canonical_path = ?",
                    (cpath,),
                ).fetchone()
                if row is not None:
                    mid = int(row["id"])
                    conn.execute("DELETE FROM media_ocr_fts WHERE media_id = ?", (mid,))
                    if ocr_text:
                        conn.execute(
                            "INSERT INTO media_ocr_fts (media_id, ocr_text) VALUES (?, ?)",
                            (mid, ocr_text),
                        )
            self.invalidate_facets_cache()
        return total_count

    def upsert_ocr_by_path(self, canonical_path: str, ocr_text: str) -> bool:
        """Updates `ocr_text` and syncs `media_ocr_fts` for an existing Library item."""
        cpath = _canonical_path(canonical_path)
        cleaned = str(ocr_text or "").strip()
        with self._lock, self._connection() as conn:
            row = conn.execute(
                "SELECT id FROM media_items WHERE canonical_path = ?",
                (cpath,),
            ).fetchone()
            if row is None:
                return False
            mid = int(row["id"])
            conn.execute(
                "UPDATE media_items SET ocr_text = ?, updated_at = ? WHERE id = ?",
                (cleaned, time.time(), mid),
            )
            conn.execute("DELETE FROM media_ocr_fts WHERE media_id = ?", (mid,))
            if cleaned:
                conn.execute(
                    "INSERT INTO media_ocr_fts (media_id, ocr_text) VALUES (?, ?)",
                    (mid, cleaned),
                )
            return True

    def search_ocr_fts(self, query: str, limit: int = 300) -> dict[int, float]:
        """Full-text FTS5 prefix search over `media_ocr_fts`, immune to FTS5 syntax errors."""
        tokens = re.findall(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ]+", str(query or ""), re.UNICODE)
        if not tokens:
            return {}
        fts_expr = " AND ".join(f'"{tok}"*' for tok in tokens[:12])
        eff_limit = max(1, min(1000, int(limit or 300)))
        with self._lock, self._connection() as conn:
            try:
                rows = conn.execute(
                    """
                    SELECT media_id, bm25(media_ocr_fts) AS rank
                    FROM media_ocr_fts
                    WHERE media_ocr_fts MATCH ?
                    ORDER BY rank ASC
                    LIMIT ?
                    """,
                    (fts_expr, eff_limit),
                ).fetchall()
            except sqlite3.OperationalError as e:
                logger.debug("FTS5 query failed for %r: %s", fts_expr, e)
                return {}
        return {
            int(r["media_id"]): round(max(0.0, -float(r["rank"])), 4)
            for r in rows
            if r["media_id"] is not None
        }

    def delete_missing_for_root(self, root_id: int, seen_paths: set[str]) -> int:
        seen_norm = {os.path.normcase(_canonical_path(p)) for p in seen_paths}
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT id, canonical_path FROM media_items WHERE root_id = ?",
                (int(root_id),),
            ).fetchall()
            to_delete = [
                int(r["id"])
                for r in rows
                if os.path.normcase(str(r["canonical_path"])) not in seen_norm
            ]
            if not to_delete:
                return 0
            deleted = 0
            for start in range(0, len(to_delete), 400):
                chunk = to_delete[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                conn.execute(
                    f"DELETE FROM media_ocr_fts WHERE media_id IN ({placeholders})",  # nosec B608 - strictly '?' placeholders
                    chunk,
                )
                conn.execute(
                    f"DELETE FROM video_frames WHERE media_id IN ({placeholders})",  # nosec B608 - strictly '?' placeholders
                    chunk,
                )
                cur = conn.execute(
                    f"DELETE FROM media_items WHERE id IN ({placeholders})",  # nosec B608 - strictly '?' placeholders
                    chunk,
                )
                deleted += int(cur.rowcount)
            if deleted > 0:
                self.invalidate_facets_cache()
            return deleted

    def get_all_online_id_paths(self) -> list[tuple[int, str]]:
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT id, canonical_path FROM media_items WHERE is_offline = 0 ORDER BY id ASC"
            ).fetchall()
            return [(int(r["id"]), str(r["canonical_path"])) for r in rows]

    def get_scoped_id_paths(
        self,
        root_id: Optional[int] = None,
        root_ids: Optional[Sequence[int]] = None,
        include_offline: bool = False,
    ) -> list[tuple[int, str]]:
        """Fast `(id, canonical_path)` scan optionally scoped by `root_id`/`root_ids` and `is_offline`."""
        where: list[str] = []
        params: list[Any] = []
        if not include_offline:
            where.append("is_offline = 0")
        norm_roots = self._normalize_root_ids(root_id, root_ids)
        self._append_root_filter(where, params, norm_roots)
        where_sql = (" WHERE " + " AND ".join(where)) if where else ""
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                f"SELECT id, canonical_path FROM media_items{where_sql} ORDER BY id ASC",  # nosec B608
                params,
            ).fetchall()
            return [(int(r["id"]), str(r["canonical_path"])) for r in rows]

    def get_online_image_id_signatures(self) -> list[tuple[int, str, int, float]]:
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT id, canonical_path, size, mtime FROM media_items WHERE is_offline = 0 AND media_type = 'image' ORDER BY id ASC"
            ).fetchall()
            return [
                (int(r["id"]), str(r["canonical_path"]), int(r["size"]), float(r["mtime"]))
                for r in rows
            ]

    def get_all_online_video_id_paths(self) -> list[tuple[int, str]]:
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT id, canonical_path FROM media_items WHERE is_offline = 0 AND media_type = 'video' ORDER BY id ASC"
            ).fetchall()
            return [(int(r["id"]), str(r["canonical_path"])) for r in rows]

    # -- Video Scene Embeddings & World Map Clustering (Phase 4) ------------

    def upsert_video_frames(
        self,
        media_id: int,
        frames: list[tuple[float, np.ndarray]],
        model_id: str = "clip-vit-b32",
    ) -> int:
        """Replaces stored scene frame embeddings (float16 BLOBs) for `(media_id, model_id)`."""
        mid = int(media_id)
        clean_model = str(model_id or "clip-vit-b32").strip().lower()
        now = time.time()
        rows_to_insert: list[tuple[int, float, str, int, bytes, float]] = []
        for ts, raw_vec in frames or []:
            vec = np.asarray(raw_vec, dtype=np.float32).ravel()
            norm = float(np.linalg.norm(vec))
            if vec.size == 0 or norm < 1e-12 or not math.isfinite(norm):
                continue
            vec_f16 = (vec / norm).astype(np.float16).tobytes()
            rows_to_insert.append((mid, round(max(0.0, float(ts)), 2), clean_model, int(vec.shape[0]), vec_f16, now))

        with self._lock, self._connection() as conn:
            conn.execute(
                "DELETE FROM video_frames WHERE media_id = ? AND model_id = ?",
                (mid, clean_model),
            )
            if rows_to_insert:
                conn.executemany(
                    "INSERT INTO video_frames (media_id, timestamp_sec, model_id, dim, embedding, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    rows_to_insert,
                )
        return len(rows_to_insert)

    def get_video_frame_count(self, model_id: Optional[str] = None) -> int:
        with self._lock, self._connection() as conn:
            if model_id:
                row = conn.execute(
                    "SELECT COUNT(*) FROM video_frames WHERE model_id = ?",
                    (str(model_id).strip().lower(),),
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) FROM video_frames").fetchone()
            return int(row[0]) if row else 0

    def search_video_frames(
        self,
        query_vec: np.ndarray,
        allowed_media_ids: Optional[set[int]] = None,
        top_k: int = 50,
        min_sim: float = 0.18,
        model_id: str = "clip-vit-b32",
    ) -> dict[int, tuple[float, float]]:
        """Chunked vectorized cosine search over `video_frames` isolated by `(model_id, dim)`."""
        q = np.asarray(query_vec, dtype=np.float32).ravel()
        q_norm = float(np.linalg.norm(q))
        if q.size == 0 or q_norm < 1e-12 or not math.isfinite(q_norm):
            return {}
        q = (q / q_norm).astype(np.float32)
        dim = int(q.shape[0])
        clean_model = str(model_id or "clip-vit-b32").strip().lower()
        eff_min_sim = float(min_sim)

        best_by_media: dict[int, tuple[float, float]] = {}
        with self._lock, self._connection() as conn:
            cur = conn.execute(
                "SELECT media_id, timestamp_sec, embedding FROM video_frames WHERE model_id = ? AND dim = ?",
                (clean_model, dim),
            )
            while True:
                batch = cur.fetchmany(4096)
                if not batch:
                    break
                mids: list[int] = []
                tss: list[float] = []
                vecs: list[np.ndarray] = []
                for r in batch:
                    mid = int(r["media_id"])
                    if allowed_media_ids is not None and mid not in allowed_media_ids:
                        continue
                    blob = r["embedding"]
                    if not blob:
                        continue
                    v = np.frombuffer(bytes(blob), dtype=np.float16).astype(np.float32)
                    if v.shape[0] != dim:
                        continue
                    mids.append(mid)
                    tss.append(float(r["timestamp_sec"]))
                    vecs.append(v)
                if not vecs:
                    continue
                sims = np.vstack(vecs) @ q
                for idx_i, sim_val in enumerate(sims):
                    sim_f = float(sim_val)
                    if sim_f < eff_min_sim or not math.isfinite(sim_f):
                        continue
                    mid = mids[idx_i]
                    prev = best_by_media.get(mid)
                    if prev is None or sim_f > prev[0]:
                        best_by_media[mid] = (round(sim_f, 4), round(tss[idx_i], 2))

        if not best_by_media:
            return {}
        eff_top_k = max(1, int(top_k or 50))
        sorted_items = sorted(best_by_media.items(), key=lambda kv: kv[1][0], reverse=True)[:eff_top_k]
        return dict(sorted_items)

    @staticmethod
    def _normalize_root_ids(
        root_id: Optional[int] = None,
        root_ids: Optional[Sequence[int]] = None,
    ) -> tuple[int, ...]:
        vals: set[int] = set()
        if root_id is not None:
            vals.add(int(root_id))
        if root_ids is not None:
            for r in root_ids:
                if r is not None:
                    vals.add(int(r))
        return tuple(sorted(vals))

    @staticmethod
    def _append_root_filter(
        where_clauses: list[str],
        params: list[Any],
        norm_root_ids: tuple[int, ...],
    ) -> None:
        if len(norm_root_ids) == 1:
            where_clauses.append("root_id = ?")
            params.append(norm_root_ids[0])
        elif len(norm_root_ids) > 1:
            placeholders = ",".join("?" for _ in norm_root_ids)
            where_clauses.append(f"root_id IN ({placeholders})")
            params.extend(norm_root_ids)

    def get_map_clusters(
        self,
        zoom: float = 2.0,
        root_id: Optional[int] = None,
        root_ids: Optional[Sequence[int]] = None,
        include_offline: bool = False,
        lat_min: Optional[float] = None,
        lat_max: Optional[float] = None,
        lon_min: Optional[float] = None,
        lon_max: Optional[float] = None,
    ) -> dict[str, Any]:
        """Clusters geotagged library items into zoom-scaled geographic grid cells."""
        where: list[str] = ["lat IS NOT NULL", "lon IS NOT NULL"]
        params: list[Any] = []
        if not include_offline:
            where.append("is_offline = 0")
        norm_roots = self._normalize_root_ids(root_id, root_ids)
        self._append_root_filter(where, params, norm_roots)
        if lat_min is not None:
            where.append("lat >= ?")
            params.append(float(lat_min))
        if lat_max is not None:
            where.append("lat <= ?")
            params.append(float(lat_max))
        if lon_min is not None:
            where.append("lon >= ?")
            params.append(float(lon_min))
        if lon_max is not None:
            where.append("lon <= ?")
            params.append(float(lon_max))
        where_sql = " WHERE " + " AND ".join(where)

        z_val = max(1.0, min(18.0, float(zoom or 2.0)))
        cell_deg = max(0.0005, min(25.0, 45.0 / (2.0 ** (z_val - 1.0))))

        # Pure SQL GROUP BY grid aggregation over idx_media_gps (O(clusters) RAM on 100k+ items)
        sql = (
            "SELECT "
            "  CAST((lat + 90.0) / ? AS INTEGER) AS gy, "
            "  CAST((lon + 180.0) / ? AS INTEGER) AS gx, "
            "  COUNT(*) AS cnt, "
            "  AVG(lat) AS avg_lat, "
            "  AVG(lon) AS avg_lon, "
            "  MIN(lat) AS min_lat, "
            "  MAX(lat) AS max_lat, "
            "  MIN(lon) AS min_lon, "
            "  MAX(lon) AS max_lon, "
            "  MIN(canonical_path) AS sample_path, "
            "  MAX(CASE WHEN place_tag != '' THEN place_tag ELSE '' END) AS label "
            f"FROM media_items{where_sql} "  # nosec B608
            "GROUP BY gy, gx "
            "ORDER BY cnt DESC, label ASC"
        )
        with self._lock, self._connection() as conn:
            rows = conn.execute(sql, [cell_deg, cell_deg, *params]).fetchall()

        if not rows:
            return {"total_geotagged": 0, "clusters": []}

        total_geotagged = 0
        pad = 0.0005
        clusters: list[dict[str, Any]] = []
        for r in rows:
            cnt = int(r["cnt"] or 0)
            if cnt <= 0:
                continue
            total_geotagged += cnt
            avg_lat = round(float(r["avg_lat"]), 5)
            avg_lon = round(float(r["avg_lon"]), 5)
            raw_label = str(r["label"] or "").strip()
            label = raw_label if raw_label else f"{avg_lat:.2f}, {avg_lon:.2f}"
            clusters.append(
                {
                    "id": f"{int(r['gy'])}_{int(r['gx'])}",
                    "lat": avg_lat,
                    "lon": avg_lon,
                    "lat_min": round(float(r["min_lat"]) - pad, 6),
                    "lat_max": round(float(r["max_lat"]) + pad, 6),
                    "lon_min": round(float(r["min_lon"]) - pad, 6),
                    "lon_max": round(float(r["max_lon"]) + pad, 6),
                    "count": cnt,
                    "label": label,
                    "sample_path": str(r["sample_path"] or ""),
                }
            )
        clusters.sort(key=lambda c: (-int(c["count"]), str(c["label"]).lower()))
        return {"total_geotagged": total_geotagged, "clusters": clusters}

    # -- Virtual Collections (Manual & Smart Albums) & XMP Mirroring -------

    def upsert_xmp_metadata_by_path(
        self,
        canonical_path: str,
        rating: Any = _XMP_FIELD_UNSET,
        label: Any = _XMP_FIELD_UNSET,
        title: Any = _XMP_FIELD_UNSET,
        description: Any = _XMP_FIELD_UNSET,
        xmp_tags: Any = _XMP_FIELD_UNSET,
        xmp_mtime: Any = _XMP_FIELD_UNSET,
    ) -> bool:
        """Mirrors XMP rating/label/title/description/tags onto an existing `media_items` row."""
        cpath = _canonical_path(canonical_path)
        sets: list[str] = []
        params: list[Any] = []
        if rating is not _XMP_FIELD_UNSET:
            sets.append("xmp_rating = ?")
            params.append(None if rating is None else max(-1, min(5, int(rating))))
        if label is not _XMP_FIELD_UNSET:
            sets.append("xmp_label = ?")
            params.append("" if label is None else str(label).strip()[:32])
        if title is not _XMP_FIELD_UNSET:
            sets.append("xmp_title = ?")
            params.append("" if title is None else str(title).strip()[:500])
        if description is not _XMP_FIELD_UNSET:
            sets.append("xmp_description = ?")
            params.append("" if description is None else str(description).strip()[:4000])
        if xmp_tags is not _XMP_FIELD_UNSET:
            clean_tags = [str(t).strip() for t in (xmp_tags or []) if isinstance(t, str) and t.strip()]
            sets.append("xmp_tags = ?")
            params.append(json.dumps(clean_tags, ensure_ascii=False))
        if xmp_mtime is not _XMP_FIELD_UNSET:
            sets.append("xmp_mtime = ?")
            params.append(0.0 if xmp_mtime is None else float(xmp_mtime))
        if not sets:
            return False
        sets.append("updated_at = ?")
        params.append(time.time())
        params.append(cpath)
        set_sql = ", ".join(sets)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        f"UPDATE media_items SET {set_sql} WHERE canonical_path = ?",  # nosec B608 - fixed column names
                        params,
                    )
                    if cur.rowcount == 0 and os.name == "nt":
                        cur = conn.execute(
                            f"UPDATE media_items SET {set_sql} WHERE canonical_path = ? COLLATE NOCASE",  # nosec B608 - fixed column names
                            params,
                        )
                if cur.rowcount > 0:
                    self.invalidate_facets_cache()
                return cur.rowcount > 0
            finally:
                conn.close()

    def upsert_gps_by_path(
        self,
        path: str,
        gps_lat: Optional[float],
        gps_lon: Optional[float],
        location_city: Optional[str] = None,
        location_country: Optional[str] = None,
    ) -> bool:
        """Updates `lat`, `lon`, and `place_tag` on an indexed `media_items` row."""
        if not isinstance(path, str) or not path.strip():
            return False
        cpath = _canonical_path(path)
        if gps_lat is None or gps_lon is None:
            lat_val: Optional[float] = None
            lon_val: Optional[float] = None
            place_val = ""
        else:
            lat_val = round(float(gps_lat), 6)
            lon_val = round(float(gps_lon), 6)
            city_s = str(location_city or "").strip()
            country_s = str(location_country or "").strip()
            if city_s and country_s:
                place_val = f"{city_s}, {country_s}"
            else:
                place_val = city_s or country_s

        now = time.time()
        params = (lat_val, lon_val, place_val[:200], now, cpath)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        "UPDATE media_items SET lat = ?, lon = ?, place_tag = ?, updated_at = ? "
                        "WHERE canonical_path = ?",
                        params,
                    )
                    if cur.rowcount == 0 and os.name == "nt":
                        cur = conn.execute(
                            "UPDATE media_items SET lat = ?, lon = ?, place_tag = ?, updated_at = ? "
                            "WHERE canonical_path = ? COLLATE NOCASE",
                            params,
                        )
                if cur.rowcount > 0:
                    self.invalidate_facets_cache()
                return cur.rowcount > 0
            finally:
                conn.close()

    def update_xmp_rating(
        self,
        canonical_path: str,
        rating: Optional[int],
        xmp_mtime: Optional[float] = None,
    ) -> bool:
        """Updates `xmp_rating` (and optional `xmp_mtime`) on an indexed `media_items` row."""
        return self.upsert_xmp_metadata_by_path(
            canonical_path,
            rating=rating,
            xmp_mtime=_XMP_FIELD_UNSET if xmp_mtime is None else float(xmp_mtime),
        )

    def update_xmp_label(
        self,
        canonical_path: str,
        label: str,
        xmp_mtime: Optional[float] = None,
    ) -> bool:
        """Updates `xmp_label` (and optional `xmp_mtime`) on an indexed `media_items` row."""
        return self.upsert_xmp_metadata_by_path(
            canonical_path,
            label=label,
            xmp_mtime=_XMP_FIELD_UNSET if xmp_mtime is None else float(xmp_mtime),
        )

    def update_xmp_rating_and_label(
        self,
        canonical_path: str,
        rating: Any = _XMP_FIELD_UNSET,
        label: Any = _XMP_FIELD_UNSET,
        xmp_mtime: Optional[float] = None,
    ) -> bool:
        """Atomically updates `xmp_rating` and/or `xmp_label` on an indexed `media_items` row."""
        return self.upsert_xmp_metadata_by_path(
            canonical_path,
            rating=rating,
            label=label,
            xmp_mtime=_XMP_FIELD_UNSET if xmp_mtime is None else float(xmp_mtime),
        )

    @staticmethod
    def _row_to_collection(row: sqlite3.Row, item_count: Optional[int] = None) -> dict[str, Any]:
        raw_q = row["query_json"] if row["query_json"] else "{}"
        try:
            parsed_q = sanitize_smart_query(json.loads(raw_q))
        except Exception:
            parsed_q = {}
        return {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "kind": str(row["kind"]),
            "query": parsed_q,
            "item_count": int(item_count) if item_count is not None else int(row["item_count"] or 0),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def list_collections(self) -> list[dict[str, Any]]:
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    c.id,
                    c.name,
                    c.kind,
                    c.query_json,
                    c.created_at,
                    c.updated_at,
                    COUNT(ci.canonical_path) AS item_count
                FROM collections c
                LEFT JOIN collection_items ci ON ci.collection_id = c.id
                GROUP BY c.id
                ORDER BY c.kind ASC, LOWER(c.name) ASC
                """
            ).fetchall()
            return [self._row_to_collection(r) for r in rows]

    def get_collection(self, collection_id: int) -> Optional[dict[str, Any]]:
        with self._lock, self._connection() as conn:
            row = conn.execute(
                """
                SELECT
                    c.id,
                    c.name,
                    c.kind,
                    c.query_json,
                    c.created_at,
                    c.updated_at,
                    COUNT(ci.canonical_path) AS item_count
                FROM collections c
                LEFT JOIN collection_items ci ON ci.collection_id = c.id
                WHERE c.id = ?
                GROUP BY c.id
                """,
                (int(collection_id),),
            ).fetchone()
            return self._row_to_collection(row) if row is not None else None

    def create_collection(
        self,
        name: str,
        kind: str = "manual",
        query: Optional[dict[str, Any]] = None,
        paths: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        clean_name = str(name or "").strip()[:120]
        if not clean_name:
            raise ValueError("Collection name must not be empty.")
        clean_kind = str(kind or "manual").strip().lower()
        if clean_kind not in ("manual", "smart"):
            raise ValueError("Collection kind must be 'manual' or 'smart'.")
        clean_query = sanitize_smart_query(query or {}) if clean_kind == "smart" else {}
        now = time.time()
        with self._lock, self._connection() as conn:
            try:
                cur = conn.execute(
                    """
                    INSERT INTO collections (name, kind, query_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (clean_name, clean_kind, json.dumps(clean_query, separators=(",", ":")), now, now),
                )
            except sqlite3.IntegrityError as e:
                raise ValueError(f"Collection '{clean_name}' already exists.") from e
            if cur.lastrowid is None:
                raise RuntimeError("Failed to retrieve inserted collection id.")
            cid = int(cur.lastrowid)
            if clean_kind == "manual" and paths:
                rows_to_add = [
                    (cid, _canonical_path(p), now)
                    for p in paths
                    if isinstance(p, str) and p.strip()
                ]
                if rows_to_add:
                    conn.executemany(
                        """
                        INSERT OR IGNORE INTO collection_items (collection_id, canonical_path, added_at)
                        VALUES (?, ?, ?)
                        """,
                        rows_to_add,
                    )
        self.invalidate_facets_cache()
        created = self.get_collection(cid)
        assert created is not None
        return created

    def update_collection(
        self,
        collection_id: int,
        name: Optional[str] = None,
        query: Optional[dict[str, Any]] = None,
    ) -> Optional[dict[str, Any]]:
        cid = int(collection_id)
        with self._lock, self._connection() as conn:
            existing = conn.execute(
                "SELECT id, name, kind, query_json FROM collections WHERE id = ?",
                (cid,),
            ).fetchone()
            if existing is None:
                return None
            new_name = str(existing["name"])
            if name is not None:
                cleaned = str(name).strip()[:120]
                if not cleaned:
                    raise ValueError("Collection name must not be empty.")
                new_name = cleaned
            new_q_json = str(existing["query_json"] or "{}")
            if query is not None and str(existing["kind"]) == "smart":
                new_q_json = json.dumps(sanitize_smart_query(query), separators=(",", ":"))
            try:
                conn.execute(
                    "UPDATE collections SET name = ?, query_json = ?, updated_at = ? WHERE id = ?",
                    (new_name, new_q_json, time.time(), cid),
                )
            except sqlite3.IntegrityError as e:
                raise ValueError(f"Collection '{new_name}' already exists.") from e
            self.invalidate_facets_cache()
        return self.get_collection(cid)

    def delete_collection(self, collection_id: int) -> bool:
        with self._lock, self._connection() as conn:
            cur = conn.execute("DELETE FROM collections WHERE id = ?", (int(collection_id),))
            if cur.rowcount > 0:
                self.invalidate_facets_cache()
            return cur.rowcount > 0

    def add_collection_items(self, collection_id: int, paths: list[str]) -> dict[str, int]:
        cid = int(collection_id)
        now = time.time()
        clean_paths = [_canonical_path(p) for p in (paths or []) if isinstance(p, str) and p.strip()]
        with self._lock, self._connection() as conn:
            exists = conn.execute(
                "SELECT kind FROM collections WHERE id = ?",
                (cid,),
            ).fetchone()
            if exists is None:
                raise KeyError("Collection not found")
            if str(exists["kind"]) != "manual":
                raise ValueError("Cannot manually add items to a smart album.")
            added = 0
            for cp in clean_paths:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO collection_items (collection_id, canonical_path, added_at)
                    VALUES (?, ?, ?)
                    """,
                    (cid, cp, now),
                )
                added += int(cur.rowcount)
            conn.execute("UPDATE collections SET updated_at = ? WHERE id = ?", (now, cid))
            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM collection_items WHERE collection_id = ?",
                (cid,),
            ).fetchone()
            self.invalidate_facets_cache()
            return {"added": added, "item_count": int(cnt_row["cnt"]) if cnt_row else 0}

    def remove_collection_items(self, collection_id: int, paths: list[str]) -> dict[str, int]:
        cid = int(collection_id)
        clean_paths = [_canonical_path(p) for p in (paths or []) if isinstance(p, str) and p.strip()]
        with self._lock, self._connection() as conn:
            exists = conn.execute(
                "SELECT kind FROM collections WHERE id = ?",
                (cid,),
            ).fetchone()
            if exists is None:
                raise KeyError("Collection not found")
            removed = 0
            for cp in clean_paths:
                cur = conn.execute(
                    "DELETE FROM collection_items WHERE collection_id = ? AND canonical_path = ?",
                    (cid, cp),
                )
                removed += int(cur.rowcount)
            conn.execute("UPDATE collections SET updated_at = ? WHERE id = ?", (time.time(), cid))
            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM collection_items WHERE collection_id = ?",
                (cid,),
            ).fetchone()
            self.invalidate_facets_cache()
            return {"removed": removed, "item_count": int(cnt_row["cnt"]) if cnt_row else 0}

    # -- Query, Timeline, Facets & Stats -----------------------------------

    @staticmethod
    def _extract_cursor_val(sort_key: str, row: sqlite3.Row) -> Any:
        if sort_key in ("date_desc", "date_asc"):
            ex = row["exif_ts"]
            mt = row["mtime"]
            return float(ex if ex is not None else (mt if mt is not None else 0.0))
        if sort_key == "sharpness_desc":
            v = row["sharpness"]
            return float(v if v is not None else -1.0)
        if sort_key == "quality_desc":
            v = row["quality_score"]
            return float(v if v is not None else -1.0)
        if sort_key == "aesthetic_desc":
            v = row["aesthetic_score"]
            return float(v) if v is not None else None
        if sort_key == "taste_desc":
            v = row["taste_score"]
            return float(v) if v is not None else None
        if sort_key == "size_desc":
            return int(row["size"] or 0)
        if sort_key == "name_asc":
            return str(row["filename"] or "").lower()
        return None

    @classmethod
    def _encode_cursor(cls, sort_key: str, row: sqlite3.Row) -> Optional[str]:
        if sort_key not in (
            "date_desc",
            "date_asc",
            "sharpness_desc",
            "quality_desc",
            "aesthetic_desc",
            "taste_desc",
            "size_desc",
            "name_asc",
        ):
            return None
        try:
            payload = {
                "s": sort_key,
                "v": cls._extract_cursor_val(sort_key, row),
                "id": int(row["id"]),
            }
            raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        except Exception:
            return None

    @staticmethod
    def _decode_cursor(cursor: Optional[str], sort_key: str) -> Optional[tuple[Any, int]]:
        if not cursor or not isinstance(cursor, str):
            return None
        token = cursor.strip()
        if not token:
            return None
        try:
            pad = "=" * (-len(token) % 4)
            data = json.loads(base64.urlsafe_b64decode(token + pad).decode("utf-8"))
            if not isinstance(data, dict) or str(data.get("s") or "") != sort_key:
                return None
            if "id" not in data or data["id"] is None:
                return None
            return data.get("v"), int(data["id"])
        except Exception:
            return None

    @staticmethod
    def _build_cursor_predicate(sort_key: str, val: Any, last_id: int) -> Optional[tuple[str, list[Any]]]:
        if sort_key == "date_desc":
            fv = float(val)
            return "(COALESCE(exif_ts, mtime) < ? OR (COALESCE(exif_ts, mtime) = ? AND id < ?))", [fv, fv, last_id]
        if sort_key == "date_asc":
            fv = float(val)
            return "(COALESCE(exif_ts, mtime) > ? OR (COALESCE(exif_ts, mtime) = ? AND id > ?))", [fv, fv, last_id]
        if sort_key == "sharpness_desc":
            fv = float(val)
            return "(COALESCE(sharpness, -1.0) < ? OR (COALESCE(sharpness, -1.0) = ? AND id < ?))", [fv, fv, last_id]
        if sort_key == "quality_desc":
            fv = float(val)
            return "(COALESCE(quality_score, -1.0) < ? OR (COALESCE(quality_score, -1.0) = ? AND id < ?))", [fv, fv, last_id]
        if sort_key == "aesthetic_desc":
            if val is None:
                return "(aesthetic_score IS NULL AND id < ?)", [last_id]
            fv = float(val)
            return "(aesthetic_score < ? OR aesthetic_score IS NULL OR (aesthetic_score = ? AND id < ?))", [fv, fv, last_id]
        if sort_key == "taste_desc":
            if val is None:
                return "(taste_score IS NULL AND id < ?)", [last_id]
            fv = float(val)
            return "(taste_score < ? OR taste_score IS NULL OR (taste_score = ? AND id < ?))", [fv, fv, last_id]
        if sort_key == "size_desc":
            iv = int(val)
            return "(size < ? OR (size = ? AND id < ?))", [iv, iv, last_id]
        if sort_key == "name_asc":
            sv = str(val or "").lower()
            return "(LOWER(filename) > ? OR (LOWER(filename) = ? AND id > ?))", [sv, sv, last_id]
        return None

    def query_items(
        self,
        q: str = "",
        root_id: Optional[int] = None,
        root_ids: Optional[Sequence[int]] = None,
        year: Optional[int] = None,
        month: Optional[int] = None,
        date_from: Optional[float] = None,
        date_to: Optional[float] = None,
        camera: Optional[str] = None,
        lens: Optional[str] = None,
        place: Optional[str] = None,
        person: Optional[str] = None,
        tag: Optional[str] = None,
        is_blink: Optional[bool] = None,
        any_smile: Optional[bool] = None,
        any_eye_contact: Optional[bool] = None,
        clutter_type: Optional[str] = None,
        exposure_status: Optional[str] = None,
        edited_only: Optional[bool] = None,
        lat_min: Optional[float] = None,
        lat_max: Optional[float] = None,
        lon_min: Optional[float] = None,
        lon_max: Optional[float] = None,
        media_type: Optional[str] = None,
        collection_id: Optional[int] = None,
        min_rating: Optional[int] = None,
        xmp_label: Optional[str] = None,
        survey_mark: Optional[str] = None,
        focal_min: Optional[float] = None,
        focal_max: Optional[float] = None,
        aperture_min: Optional[float] = None,
        aperture_max: Optional[float] = None,
        iso_min: Optional[int] = None,
        iso_max: Optional[int] = None,
        is_blurry: Optional[bool] = None,
        any_talking: Optional[bool] = None,
        ocr_query: Optional[str] = None,
        person_terms: Optional[list[str]] = None,
        tag_terms: Optional[list[str]] = None,
        exclude_terms: Optional[list[str]] = None,
        skip_smart_q: bool = False,
        include_offline: bool = False,
        sort: str = "date_desc",
        limit: int = 100,
        offset: int = 0,
        cursor: Optional[str] = None,
        skip_count: bool = False,
        vector_scores: Optional[dict[int, float]] = None,
        video_timestamps: Optional[dict[int, float]] = None,
        allowed_media_ids: Optional[set[int]] = None,
    ) -> dict[str, Any]:
        if allowed_media_ids is not None and len(allowed_media_ids) == 0:
            return {"total": 0, "items": [], "next_cursor": None}

        where_clauses: list[str] = []
        params: list[Any] = []

        smart_extra_q = ""
        if collection_id is not None:
            col = self.get_collection(int(collection_id))
            if col is None:
                return {"total": 0, "items": [], "next_cursor": None}
            if col["kind"] == "manual":
                where_clauses.append(
                    "EXISTS (SELECT 1 FROM collection_items ci "
                    "WHERE ci.collection_id = ? AND ci.canonical_path = media_items.canonical_path)"
                )
                params.append(int(collection_id))
            elif col["kind"] == "smart":
                sq = col.get("query") or {}
                if not skip_smart_q and vector_scores is None and sq.get("q"):
                    if not q:
                        q = str(sq["q"])
                    elif str(q).strip().lower() != str(sq["q"]).strip().lower():
                        smart_extra_q = str(sq["q"])
                if root_id is None and not root_ids and sq.get("root_ids"):
                    root_ids = [int(x) for x in sq["root_ids"]]
                if root_id is None and not root_ids and sq.get("root_id") is not None:
                    root_id = int(sq["root_id"])
                if year is None and sq.get("year") is not None:
                    year = int(sq["year"])
                if month is None and sq.get("month") is not None:
                    month = int(sq["month"])
                if date_from is None and sq.get("date_from") is not None:
                    date_from = float(sq["date_from"])
                if date_to is None and sq.get("date_to") is not None:
                    date_to = float(sq["date_to"])
                if not camera and sq.get("camera"):
                    camera = str(sq["camera"])
                if not lens and sq.get("lens"):
                    lens = str(sq["lens"])
                if not place and sq.get("place"):
                    place = str(sq["place"])
                if not person and sq.get("person"):
                    person = str(sq["person"])
                if not tag and sq.get("tag"):
                    tag = str(sq["tag"])
                if is_blink is None and sq.get("is_blink") is not None:
                    is_blink = bool(sq["is_blink"])
                if any_smile is None and sq.get("any_smile") is not None:
                    any_smile = bool(sq["any_smile"])
                if any_eye_contact is None and sq.get("any_eye_contact") is not None:
                    any_eye_contact = bool(sq["any_eye_contact"])
                if not clutter_type and sq.get("clutter_type"):
                    clutter_type = str(sq["clutter_type"])
                if not exposure_status and sq.get("exposure_status"):
                    exposure_status = str(sq["exposure_status"])
                if not media_type and sq.get("media_type"):
                    media_type = str(sq["media_type"])
                if sq.get("min_rating") is not None:
                    sq_min_r = int(sq["min_rating"])
                    min_rating = sq_min_r if min_rating is None else max(int(min_rating), sq_min_r)
                if sq.get("xmp_label"):
                    sq_lbl = str(sq["xmp_label"]).strip()
                    if not xmp_label:
                        xmp_label = sq_lbl
                    elif str(xmp_label).strip().lower() != sq_lbl.lower():
                        return {"total": 0, "items": [], "next_cursor": None}
                if edited_only is None and sq.get("edited_only") is not None:
                    edited_only = bool(sq["edited_only"])
                if sq.get("survey_mark"):
                    sq_sm = str(sq["survey_mark"]).strip().lower()
                    if sq_sm == "reject":
                        sq_sm = "loser"
                    if not survey_mark:
                        survey_mark = sq_sm
                    else:
                        caller_sm = str(survey_mark).strip().lower()
                        if caller_sm == "reject":
                            caller_sm = "loser"
                        if caller_sm != sq_sm:
                            return {"total": 0, "items": [], "next_cursor": None}
                if lat_min is None and sq.get("lat_min") is not None:
                    lat_min = float(sq["lat_min"])
                if lat_max is None and sq.get("lat_max") is not None:
                    lat_max = float(sq["lat_max"])
                if lon_min is None and sq.get("lon_min") is not None:
                    lon_min = float(sq["lon_min"])
                if lon_max is None and sq.get("lon_max") is not None:
                    lon_max = float(sq["lon_max"])

        if not include_offline:
            where_clauses.append("is_offline = 0")
        if exclude_terms:
            for ex_raw in exclude_terms:
                ex_clean = str(ex_raw or "").strip().lower()
                if not ex_clean:
                    continue
                like_ex = f"%{ex_clean}%"
                where_clauses.append(
                    "NOT ("
                    "LOWER(COALESCE(filename, '')) LIKE ? OR "
                    "LOWER(COALESCE(xmp_tags, '')) LIKE ? OR "
                    "LOWER(COALESCE(ocr_text, '')) LIKE ? OR "
                    "LOWER(COALESCE(place_tag, '')) LIKE ?"
                    ")"
                )
                params.extend([like_ex, like_ex, like_ex, like_ex])
        if min_rating is not None:
            where_clauses.append("xmp_rating IS NOT NULL AND xmp_rating >= ?")
            params.append(int(min_rating))
        if xmp_label:
            where_clauses.append("LOWER(xmp_label) = ?")
            params.append(str(xmp_label).strip().lower())
        sm_clean = str(survey_mark or "").strip().lower()
        if sm_clean == "reject":
            sm_clean = "loser"
        if sm_clean in ("winner", "loser"):
            where_clauses.append(
                "canonical_path COLLATE NOCASE IN (SELECT canonical_path FROM survey_marks WHERE mark = ?)"
            )
            params.append(sm_clean)
        elif sm_clean == "unmarked":
            where_clauses.append(
                "canonical_path COLLATE NOCASE NOT IN (SELECT canonical_path FROM survey_marks)"
            )
        if focal_min is not None:
            where_clauses.append("focal_35mm IS NOT NULL AND focal_35mm >= ?")
            params.append(float(focal_min))
        if focal_max is not None:
            where_clauses.append("focal_35mm IS NOT NULL AND focal_35mm <= ?")
            params.append(float(focal_max))
        if aperture_min is not None:
            where_clauses.append("aperture IS NOT NULL AND aperture >= ?")
            params.append(float(aperture_min))
        if aperture_max is not None:
            where_clauses.append("aperture IS NOT NULL AND aperture <= ?")
            params.append(float(aperture_max))
        if iso_min is not None:
            where_clauses.append("iso IS NOT NULL AND iso >= ?")
            params.append(int(iso_min))
        if iso_max is not None:
            where_clauses.append("iso IS NOT NULL AND iso <= ?")
            params.append(int(iso_max))
        if is_blurry is not None:
            from backend.highlight_picker import BLUR_ABSOLUTE_FLOOR

            if is_blurry:
                where_clauses.append("sharpness IS NOT NULL AND sharpness > 0 AND sharpness < ?")
                params.append(float(BLUR_ABSOLUTE_FLOOR))
            else:
                where_clauses.append("(sharpness IS NULL OR sharpness >= ?)")
                params.append(float(BLUR_ABSOLUTE_FLOOR))
        if any_talking is not None:
            where_clauses.append("any_talking = ?")
            params.append(1 if any_talking else 0)
        if person_terms:
            for p_term in person_terms:
                pt = str(p_term or "").strip().lower()
                if pt:
                    where_clauses.append("LOWER(people_names) LIKE ?")
                    params.append(f"%{pt}%")
        if tag_terms:
            for t_term in tag_terms:
                tt = str(t_term or "").strip().lower()
                if tt:
                    where_clauses.append("LOWER(xmp_tags) LIKE ?")
                    params.append(f"%{tt}%")
        if ocr_query and str(ocr_query).strip():
            fts_hits = self.search_ocr_fts(str(ocr_query).strip(), limit=500)
            if not fts_hits:
                return {"total": 0, "items": [], "next_cursor": None}
            fts_ids = sorted(fts_hits.keys())
            placeholders = ",".join("?" for _ in fts_ids)
            where_clauses.append(f"id IN ({placeholders})")
            params.extend(fts_ids)
        norm_roots = self._normalize_root_ids(root_id, root_ids)
        self._append_root_filter(where_clauses, params, norm_roots)
        if year is not None:
            where_clauses.append("year = ?")
            params.append(int(year))
        if month is not None:
            where_clauses.append("month = ?")
            params.append(int(month))
        if date_from is not None:
            where_clauses.append("COALESCE(exif_ts, mtime) >= ?")
            params.append(float(date_from))
        if date_to is not None:
            where_clauses.append("COALESCE(exif_ts, mtime) <= ?")
            params.append(float(date_to))
        if camera:
            where_clauses.append("camera = ?")
            params.append(str(camera).strip())
        if lens:
            where_clauses.append("lens = ?")
            params.append(str(lens).strip())
        if place:
            where_clauses.append("LOWER(place_tag) LIKE ?")
            params.append(f"%{str(place).strip().lower()}%")
        if person:
            where_clauses.append("LOWER(people_names) LIKE ?")
            params.append(f"%{str(person).strip().lower()}%")
        if tag:
            where_clauses.append("LOWER(xmp_tags) LIKE ?")
            params.append(f"%{str(tag).strip().lower()}%")
        if is_blink is not None:
            where_clauses.append("is_blink = ?")
            params.append(1 if is_blink else 0)
        if any_smile is not None:
            where_clauses.append("any_smile = ?")
            params.append(1 if any_smile else 0)
        if any_eye_contact is not None:
            where_clauses.append("any_eye_contact = ?")
            params.append(1 if any_eye_contact else 0)
        if clutter_type:
            if str(clutter_type).strip().lower() == "any":
                where_clauses.append("clutter_type != ''")
            else:
                where_clauses.append("clutter_type = ?")
                params.append(str(clutter_type).strip())
        if exposure_status:
            where_clauses.append("exposure_status = ?")
            params.append(str(exposure_status).strip())
        if edited_only:
            where_clauses.append("has_develop_edits = 1")
        if media_type:
            where_clauses.append("media_type = ?")
            params.append(str(media_type).strip().lower())
        if lat_min is not None:
            where_clauses.append("lat IS NOT NULL AND lat >= ?")
            params.append(float(lat_min))
        if lat_max is not None:
            where_clauses.append("lat IS NOT NULL AND lat <= ?")
            params.append(float(lat_max))
        if lon_min is not None:
            where_clauses.append("lon IS NOT NULL AND lon >= ?")
            params.append(float(lon_min))
        if lon_max is not None:
            where_clauses.append("lon IS NOT NULL AND lon <= ?")
            params.append(float(lon_max))

        for raw_text_q in (smart_extra_q, q):
            q_clean = str(raw_text_q or "").strip().lower()
            if not q_clean:
                continue
            if q_clean.startswith(("text:", "ocr:")):
                fts_term = q_clean.split(":", 1)[1].strip()
                fts_hits = self.search_ocr_fts(fts_term, limit=500)
                if not fts_hits:
                    return {"total": 0, "items": [], "next_cursor": None}
                fts_ids = sorted(fts_hits.keys())
                placeholders = ",".join("?" for _ in fts_ids)
                where_clauses.append(f"id IN ({placeholders})")
                params.extend(fts_ids)
            else:
                like = f"%{q_clean}%"
                where_clauses.append(
                    "(LOWER(filename) LIKE ? OR LOWER(canonical_path) LIKE ? "
                    "OR LOWER(camera) LIKE ? OR LOWER(lens) LIKE ? "
                    "OR LOWER(place_tag) LIKE ? OR LOWER(xmp_tags) LIKE ? "
                    "OR LOWER(people_names) LIKE ? OR LOWER(ocr_text) LIKE ?)"
                )
                params.extend([like] * 8)

        if vector_scores is not None:
            if not vector_scores:
                return {"total": 0, "items": [], "next_cursor": None}
            v_ids = sorted(int(k) for k in vector_scores.keys())
            placeholders = ",".join("?" for _ in v_ids)
            where_clauses.append(f"id IN ({placeholders})")
            params.extend(v_ids)

        use_temp_allowed_ids = False
        if allowed_media_ids is not None:
            if len(allowed_media_ids) <= 900:
                sorted_allowed = sorted(int(mid) for mid in allowed_media_ids)
                placeholders = ",".join("?" for _ in sorted_allowed)
                where_clauses.append(f"id IN ({placeholders})")
                params.extend(sorted_allowed)
            else:
                use_temp_allowed_ids = True
                where_clauses.append("id IN (SELECT mid FROM _tmp_allowed_ids)")

        where_sql = (" WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

        sort_map = {
            "date_desc": "COALESCE(exif_ts, mtime) DESC, id DESC",
            "date_asc": "COALESCE(exif_ts, mtime) ASC, id ASC",
            "sharpness_desc": "COALESCE(sharpness, -1.0) DESC, id DESC",
            "quality_desc": "COALESCE(quality_score, -1.0) DESC, id DESC",
            "aesthetic_desc": "aesthetic_score DESC, id DESC",
            "taste_desc": "taste_score DESC, id DESC",
            "size_desc": "size DESC, id DESC",
            "name_asc": "LOWER(filename) ASC, id ASC",
        }
        sort_key = str(sort or "date_desc").strip().lower()
        if sort_key not in sort_map:
            sort_key = "date_desc"
        order_sql = sort_map[sort_key]
        eff_limit = max(1, min(500, int(limit or 100)))
        eff_offset = max(0, int(offset or 0))

        with self._lock:
            conn = self._connect()
            try:
                if use_temp_allowed_ids and allowed_media_ids is not None:
                    conn.execute(
                        "CREATE TEMP TABLE IF NOT EXISTS _tmp_allowed_ids (mid INTEGER PRIMARY KEY)"
                    )
                    conn.execute("DELETE FROM _tmp_allowed_ids")
                    conn.executemany(
                        "INSERT OR IGNORE INTO _tmp_allowed_ids (mid) VALUES (?)",
                        [(int(mid),) for mid in allowed_media_ids],
                    )

                decoded_cursor = self._decode_cursor(cursor, sort_key)
                cursor_pred = (
                    self._build_cursor_predicate(sort_key, decoded_cursor[0], decoded_cursor[1])
                    if decoded_cursor is not None
                    else None
                )

                # v9.21.0: Keyset fast-path can skip redundant COUNT(*) on subsequent pages
                can_skip_count = (
                    bool(skip_count)
                    and cursor_pred is not None
                    and not (vector_scores is not None and str(sort or "").lower() in ("relevance", "semantic"))
                )
                if can_skip_count:
                    total = -1
                else:
                    total_row = conn.execute(
                        f"SELECT COUNT(*) AS cnt FROM media_items{where_sql}",  # nosec B608 - parameterized WHERE
                        params,
                    ).fetchone()
                    total = int(total_row["cnt"]) if total_row else 0
                    if total == 0:
                        return {"total": 0, "items": [], "next_cursor": None}

                def _attach_marks(target_items: list[dict[str, Any]]) -> None:
                    if not target_items:
                        return
                    cpaths = [str(it["canonical_path"]) for it in target_items if it.get("canonical_path")]
                    mark_map: dict[str, str] = {}
                    for start in range(0, len(cpaths), 400):
                        chunk = cpaths[start : start + 400]
                        ph = ",".join("?" for _ in chunk)
                        mrows = conn.execute(
                            f"SELECT canonical_path, mark FROM survey_marks WHERE canonical_path COLLATE NOCASE IN ({ph})",  # nosec B608
                            chunk,
                        ).fetchall()
                        for mr in mrows:
                            mark_map[os.path.normcase(str(mr["canonical_path"]))] = str(mr["mark"] or "")
                    for it in target_items:
                        it["survey_mark"] = mark_map.get(
                            os.path.normcase(str(it.get("canonical_path") or "")), ""
                        )

                if vector_scores is not None and str(sort or "").lower() in ("relevance", "semantic"):
                    rows = conn.execute(
                        f"SELECT * FROM media_items{where_sql}",  # nosec B608 - parameterized WHERE
                        params,
                    ).fetchall()
                    items = [
                        self._row_to_item(r, vector_scores=vector_scores, video_timestamps=video_timestamps)
                        for r in rows
                    ]
                    items.sort(key=lambda it: float(it.get("semantic_score", 0.0)), reverse=True)
                    page_items = items[eff_offset : eff_offset + eff_limit]
                    _attach_marks(page_items)
                    return {"total": total, "items": page_items, "next_cursor": None}

                if cursor_pred is not None:
                    c_sql, c_params = cursor_pred
                    page_where_clauses = [*where_clauses, c_sql]
                    page_where_sql = " WHERE " + " AND ".join(page_where_clauses)
                    rows = conn.execute(
                        f"SELECT * FROM media_items{page_where_sql} ORDER BY {order_sql} LIMIT ?",  # nosec B608 - whitelisted ORDER BY & predicate
                        [*params, *c_params, eff_limit + 1],
                    ).fetchall()
                    has_more = len(rows) > eff_limit
                    rows = rows[:eff_limit]
                    next_cursor = self._encode_cursor(sort_key, rows[-1]) if (has_more and rows) else None
                else:
                    rows = conn.execute(
                        f"SELECT * FROM media_items{where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",  # nosec B608 - whitelisted ORDER BY
                        [*params, eff_limit, eff_offset],
                    ).fetchall()
                    has_more = bool(rows) and (eff_offset + len(rows)) < total
                    next_cursor = self._encode_cursor(sort_key, rows[-1]) if has_more else None

                items = [
                    self._row_to_item(r, vector_scores=vector_scores, video_timestamps=video_timestamps)
                    for r in rows
                ]
                _attach_marks(items)
                return {
                    "total": total,
                    "total_skipped": can_skip_count,
                    "items": items,
                    "next_cursor": next_cursor,
                }
            finally:
                if use_temp_allowed_ids:
                    try:
                        conn.execute("DROP TABLE IF EXISTS _tmp_allowed_ids")
                    except sqlite3.Error:
                        pass
                conn.close()

    def get_timeline(
        self,
        granularity: str = "month",
        root_id: Optional[int] = None,
        root_ids: Optional[Sequence[int]] = None,
        include_offline: bool = False,
    ) -> list[dict[str, Any]]:
        gran = "year" if str(granularity or "month").strip().lower() == "year" else "month"
        where: list[str] = ["year IS NOT NULL"]
        params: list[Any] = []
        if not include_offline:
            where.append("is_offline = 0")
        norm_roots = self._normalize_root_ids(root_id, root_ids)
        self._append_root_filter(where, params, norm_roots)
        where_sql = " WHERE " + " AND ".join(where)

        with self._lock, self._connection() as conn:
            if gran == "year":
                rows = conn.execute(
                    f"""
                    SELECT year, COUNT(*) AS cnt, COALESCE(SUM(size), 0) AS total_bytes
                    FROM media_items{where_sql}
                    GROUP BY year
                    ORDER BY year DESC
                    """,  # nosec B608 - parameterized WHERE
                    params,
                ).fetchall()
                return [
                    {
                        "label": str(int(r["year"])),
                        "year": int(r["year"]),
                        "month": None,
                        "count": int(r["cnt"]),
                        "total_bytes": int(r["total_bytes"]),
                    }
                    for r in rows
                ]
            rows = conn.execute(
                f"""
                SELECT year, month, COUNT(*) AS cnt, COALESCE(SUM(size), 0) AS total_bytes
                FROM media_items{where_sql} AND month IS NOT NULL
                GROUP BY year, month
                ORDER BY year DESC, month DESC
                """,  # nosec B608 - parameterized WHERE
                params,
            ).fetchall()
            return [
                {
                    "label": f"{int(r['year']):04d}-{int(r['month']):02d}",
                    "year": int(r["year"]),
                    "month": int(r["month"]),
                    "count": int(r["cnt"]),
                    "total_bytes": int(r["total_bytes"]),
                }
                for r in rows
            ]

    def get_facets(
        self,
        root_id: Optional[int] = None,
        root_ids: Optional[Sequence[int]] = None,
        include_offline: bool = False,
    ) -> dict[str, Any]:
        norm_roots = self._normalize_root_ids(root_id, root_ids)
        cache_key = (norm_roots, bool(include_offline))
        with self._lock:
            cached = self._facets_cache.get(cache_key)
            if cached is not None:
                cached_at, cached_payload = cached
                if (time.monotonic() - cached_at) < self._facets_cache_ttl:
                    return copy.deepcopy(cached_payload)

            base_where: list[str] = []
            base_params: list[Any] = []
            self._append_root_filter(base_where, base_params, norm_roots)

            active_where = list(base_where)
            if not include_offline:
                active_where.append("is_offline = 0")
            active_sql = (" WHERE " + " AND ".join(active_where)) if active_where else ""
            base_sql = (" WHERE " + " AND ".join(base_where)) if base_where else ""

            with self._lock, self._connection() as conn:
                counts_row = conn.execute(
                    f"""
                    SELECT
                        COUNT(*) AS total,
                        SUM(CASE WHEN is_offline = 0 THEN 1 ELSE 0 END) AS online,
                        SUM(CASE WHEN is_offline = 1 THEN 1 ELSE 0 END) AS offline
                    FROM media_items{base_sql}
                    """,  # nosec B608 - parameterized WHERE
                    base_params,
                ).fetchone()

                cull_row = conn.execute(
                    f"""
                    SELECT
                        SUM(CASE WHEN is_blink = 1 THEN 1 ELSE 0 END) AS blinks,
                        SUM(CASE WHEN any_smile = 1 THEN 1 ELSE 0 END) AS smiling,
                        SUM(CASE WHEN any_eye_contact = 1 THEN 1 ELSE 0 END) AS eye_contact,
                        SUM(CASE WHEN clutter_type != '' THEN 1 ELSE 0 END) AS clutter,
                        SUM(CASE WHEN has_develop_edits = 1 THEN 1 ELSE 0 END) AS edited
                    FROM media_items{active_sql}
                    """,  # nosec B608 - parameterized WHERE
                    base_params,
                ).fetchone()

                def _top_col(col: str, limit_n: int = 30) -> list[dict[str, Any]]:
                    extra = f"{active_sql} {'AND' if active_where else 'WHERE'} {col} != ''"
                    rows = conn.execute(
                        f"SELECT {col} AS val, COUNT(*) AS cnt FROM media_items{extra} GROUP BY {col} ORDER BY cnt DESC, val ASC LIMIT ?",  # nosec B608 - internal column names
                        [*base_params, limit_n],
                    ).fetchall()
                    return [{"value": str(r["val"]), "count": int(r["cnt"])} for r in rows]

                cameras = _top_col("camera", 30)
                lenses = _top_col("lens", 30)
                places = _top_col("place_tag", 30)

                year_extra = f"{active_sql} {'AND' if active_where else 'WHERE'} year IS NOT NULL"
                year_rows = conn.execute(
                    f"SELECT year, COUNT(*) AS cnt FROM media_items{year_extra} GROUP BY year ORDER BY year DESC",  # nosec B608 - parameterized WHERE
                    base_params,
                ).fetchall()
                years = [{"value": int(r["year"]), "count": int(r["cnt"])} for r in year_rows]

                people_extra = f"{active_sql} {'AND' if active_where else 'WHERE'} people_names != '[]' AND people_names != ''"
                people_rows = conn.execute(
                    f"SELECT people_names AS raw_json, COUNT(*) AS cnt FROM media_items{people_extra} GROUP BY people_names",  # nosec B608
                    base_params,
                ).fetchall()

                tags_extra = f"{active_sql} {'AND' if active_where else 'WHERE'} xmp_tags != '[]' AND xmp_tags != ''"
                tags_rows = conn.execute(
                    f"SELECT xmp_tags AS raw_json, COUNT(*) AS cnt FROM media_items{tags_extra} GROUP BY xmp_tags",  # nosec B608
                    base_params,
                ).fetchall()

                survey_rows = conn.execute(
                    "SELECT mark, COUNT(*) AS cnt FROM survey_marks GROUP BY mark"
                ).fetchall()

            people_counter: Counter[str] = Counter()
            for r in people_rows:
                cnt = int(r["cnt"] or 0)
                if cnt <= 0:
                    continue
                for p_name in self._parse_json_list(r["raw_json"]):
                    people_counter[p_name] += cnt

            tag_counter: Counter[str] = Counter()
            for r in tags_rows:
                cnt = int(r["cnt"] or 0)
                if cnt <= 0:
                    continue
                for t_name in self._parse_json_list(r["raw_json"]):
                    tag_counter[t_name] += cnt

            winners_cnt = 0
            losers_cnt = 0
            for sr in survey_rows:
                mark_val = str(sr["mark"] or "").strip().lower()
                mark_cnt = int(sr["cnt"] or 0)
                if mark_val == "winner":
                    winners_cnt = mark_cnt
                elif mark_val == "loser":
                    losers_cnt = mark_cnt

            total_cnt = int(counts_row["total"] or 0) if counts_row else 0
            online_cnt = int(counts_row["online"] or 0) if counts_row else 0
            offline_cnt = int(counts_row["offline"] or 0) if counts_row else 0
            blinks_cnt = int(cull_row["blinks"] or 0) if cull_row else 0
            smiling_cnt = int(cull_row["smiling"] or 0) if cull_row else 0
            eye_contact_cnt = int(cull_row["eye_contact"] or 0) if cull_row else 0
            clutter_cnt = int(cull_row["clutter"] or 0) if cull_row else 0
            edited_cnt = int(cull_row["edited"] or 0) if cull_row else 0

            result = {
                "cameras": cameras,
                "lenses": lenses,
                "places": places,
                "years": years,
                "people": [{"value": k, "count": v} for k, v in people_counter.most_common(40)],
                "tags": [{"value": k, "count": v} for k, v in tag_counter.most_common(40)],
                "counts": {
                    "total": total_cnt,
                    "online": online_cnt,
                    "offline": offline_cnt,
                    "blinks": blinks_cnt,
                    "smiling": smiling_cnt,
                    "eye_contact": eye_contact_cnt,
                    "clutter": clutter_cnt,
                },
                "culling": {
                    "total": total_cnt,
                    "online": online_cnt,
                    "offline": offline_cnt,
                    "blinks": blinks_cnt,
                    "smiling": smiling_cnt,
                    "eye_contact": eye_contact_cnt,
                    "clutter": clutter_cnt,
                    "edited": edited_cnt,
                    "winners_count": winners_cnt,
                    "losers_count": losers_cnt,
                },
            }
            self._facets_cache[cache_key] = (time.monotonic(), copy.deepcopy(result))
            return result

    def get_stats(self) -> dict[str, Any]:
        with self._lock, self._connection() as conn:
            roots_cnt = int(conn.execute("SELECT COUNT(*) FROM library_roots").fetchone()[0])
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN is_offline = 0 THEN 1 ELSE 0 END) AS online,
                    SUM(CASE WHEN is_offline = 1 THEN 1 ELSE 0 END) AS offline
                FROM media_items
                """
            ).fetchone()
        db_bytes = 0
        for cand in (
            self.db_path,
            Path(f"{self.db_path}-wal"),
            Path(f"{self.db_path}-shm"),
        ):
            try:
                if cand.is_file():
                    db_bytes += int(cand.stat().st_size)
            except OSError:
                pass
        return {
            "roots_count": roots_cnt,
            "total_items": int(row["total"] or 0) if row else 0,
            "online_items": int(row["online"] or 0) if row else 0,
            "offline_items": int(row["offline"] or 0) if row else 0,
            "vector_count": self.vectors.count(),
            "db_size_bytes": db_bytes,
        }

    # -- Integrity Scrubbing & Bit-Rot Watch (v9.6.0) -------------------------

    def list_scrub_candidates(
        self,
        root_id: Optional[int] = None,
        only_unscrubbed: bool = False,
        max_files: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        """Returns online media items ordered oldest-scrubbed-first for incremental Bit-Rot checks."""
        where: list[str] = ["is_offline = 0"]
        params: list[Any] = []
        if root_id is not None:
            where.append("root_id = ?")
            params.append(int(root_id))
        if only_unscrubbed:
            where.append("(last_scrubbed_at IS NULL OR integrity_status = '')")
        where_sql = " WHERE " + " AND ".join(where)
        limit_sql = ""
        if max_files is not None and int(max_files) > 0:
            limit_sql = " LIMIT ?"
            params.append(int(max_files))

        sql = (
            "SELECT id, canonical_path, root_id, size, mtime, xxhash, xxhash_size, xxhash_mtime_ns, "
            "last_scrubbed_at, integrity_status "
            f"FROM media_items{where_sql} "  # nosec B608
            "ORDER BY COALESCE(last_scrubbed_at, 0.0) ASC, id ASC"
            f"{limit_sql}"
        )
        with self._lock, self._connection() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            {
                "id": int(r["id"]),
                "canonical_path": str(r["canonical_path"]),
                "root_id": int(r["root_id"]),
                "size": int(r["size"] or 0),
                "mtime": float(r["mtime"] or 0.0),
                "xxhash": str(r["xxhash"] or ""),
                "xxhash_size": int(r["xxhash_size"]) if r["xxhash_size"] is not None else None,
                "xxhash_mtime_ns": int(r["xxhash_mtime_ns"]) if r["xxhash_mtime_ns"] is not None else None,
                "last_scrubbed_at": float(r["last_scrubbed_at"]) if r["last_scrubbed_at"] is not None else None,
                "integrity_status": str(r["integrity_status"] or ""),
            }
            for r in rows
        ]

    def update_integrity_batch(self, records: list[dict[str, Any]]) -> int:
        """Persists scrub results (`integrity_status`, `last_scrubbed_at`, `xxhash` baseline) in one batch."""
        if not records:
            return 0
        rows_params: list[tuple[Any, ...]] = []
        for rec in records:
            mid = int(rec["id"])
            status = str(rec.get("integrity_status") or "ok")
            ts = float(rec.get("last_scrubbed_at") or time.time())
            if rec.get("update_baseline"):
                rows_params.append(
                    (
                        status,
                        ts,
                        str(rec.get("xxhash") or ""),
                        int(rec["xxhash_size"]) if rec.get("xxhash_size") is not None else None,
                        int(rec["xxhash_mtime_ns"]) if rec.get("xxhash_mtime_ns") is not None else None,
                        mid,
                    )
                )
            else:
                rows_params.append((status, ts, None, None, None, mid))

        with self._lock, self._connection() as conn:
            for status, ts, xh, xsz, xmt, mid in rows_params:
                if xh is not None:
                    conn.execute(
                        "UPDATE media_items SET integrity_status = ?, last_scrubbed_at = ?, "
                        "xxhash = ?, xxhash_size = ?, xxhash_mtime_ns = ? WHERE id = ?",
                        (status, ts, xh, xsz, xmt, mid),
                    )
                else:
                    conn.execute(
                        "UPDATE media_items SET integrity_status = ?, last_scrubbed_at = ? WHERE id = ?",
                        (status, ts, mid),
                    )
            conn.commit()
            self.invalidate_facets_cache()
        return len(rows_params)

    def get_integrity_summary(
        self,
        root_id: Optional[int] = None,
        limit_issues: int = 200,
    ) -> dict[str, Any]:
        """Returns aggregate Bit-Rot / Archive Integrity counters and flagged issue paths."""
        where: list[str] = ["is_offline = 0"]
        params: list[Any] = []
        if root_id is not None:
            where.append("root_id = ?")
            params.append(int(root_id))
        where_sql = " WHERE " + " AND ".join(where)

        with self._lock, self._connection() as conn:
            agg = conn.execute(
                f"SELECT COUNT(*) AS total_online, "  # nosec B608
                "SUM(CASE WHEN last_scrubbed_at IS NOT NULL THEN 1 ELSE 0 END) AS scrubbed, "
                "SUM(CASE WHEN integrity_status = 'ok' THEN 1 ELSE 0 END) AS ok_cnt, "
                "SUM(CASE WHEN integrity_status = 'suspected_bitrot' THEN 1 ELSE 0 END) AS bitrot_cnt, "
                "SUM(CASE WHEN integrity_status = 'unreadable' THEN 1 ELSE 0 END) AS unreadable_cnt, "
                "SUM(CASE WHEN integrity_status = 'zero_byte' THEN 1 ELSE 0 END) AS zero_cnt, "
                "SUM(CASE WHEN integrity_status = 'modified' THEN 1 ELSE 0 END) AS modified_cnt, "
                "MAX(last_scrubbed_at) AS last_scrubbed_at "
                f"FROM media_items{where_sql}",
                params,
            ).fetchone()

            issue_rows = conn.execute(
                f"SELECT id, canonical_path, filename, size, integrity_status, last_scrubbed_at "  # nosec B608
                f"FROM media_items{where_sql} "
                "AND integrity_status IN ('suspected_bitrot', 'unreadable', 'zero_byte') "
                "ORDER BY CASE integrity_status "
                "  WHEN 'suspected_bitrot' THEN 0 WHEN 'unreadable' THEN 1 ELSE 2 END, "
                "last_scrubbed_at DESC LIMIT ?",
                [*params, max(1, min(1000, int(limit_issues)))],
            ).fetchall()

        total_online = int(agg["total_online"] or 0) if agg else 0
        scrubbed = int(agg["scrubbed"] or 0) if agg else 0
        return {
            "total_online": total_online,
            "scrubbed": scrubbed,
            "unscrubbed": max(0, total_online - scrubbed),
            "ok": int(agg["ok_cnt"] or 0) if agg else 0,
            "suspected_bitrot": int(agg["bitrot_cnt"] or 0) if agg else 0,
            "unreadable": int(agg["unreadable_cnt"] or 0) if agg else 0,
            "zero_byte": int(agg["zero_cnt"] or 0) if agg else 0,
            "modified": int(agg["modified_cnt"] or 0) if agg else 0,
            "last_scrubbed_at": float(agg["last_scrubbed_at"]) if (agg and agg["last_scrubbed_at"] is not None) else None,
            "issues": [
                {
                    "id": int(r["id"]),
                    "path": str(r["canonical_path"]),
                    "filename": str(r["filename"]),
                    "size": int(r["size"] or 0),
                    "status": str(r["integrity_status"]),
                    "last_scrubbed_at": float(r["last_scrubbed_at"]) if r["last_scrubbed_at"] is not None else None,
                }
                for r in issue_rows
            ],
        }

    # -- Automatic "Then & Now" Time Travel (v9.6.0) --------------------------

    def get_person_yearly_evolution(
        self,
        person_name: str,
        person_paths: Optional[list[str]] = None,
        include_offline: bool = False,
        face_pose_by_path: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """Picks the single best deterministic portrait per year for a named person."""
        clean_name = str(person_name or "").strip()
        where: list[str] = ["year IS NOT NULL", "media_type = 'image'"]
        params: list[Any] = []
        if not include_offline:
            where.append("is_offline = 0")

        norm_target_paths: set[str] = set()
        if person_paths:
            for p in person_paths:
                if isinstance(p, str) and p.strip():
                    norm_target_paths.add(os.path.normcase(_canonical_path(p)))

        if norm_target_paths and clean_name:
            where.append("(LOWER(people_names) LIKE ? OR canonical_path != '')")
            params.append(f'%"{clean_name.lower()}"%')
        elif clean_name:
            where.append("LOWER(people_names) LIKE ?")
            params.append(f'%"{clean_name.lower()}"%')
        elif not norm_target_paths:
            return {"person_name": clean_name, "total_photos": 0, "years": [], "items": []}

        # If we have explicit PeopleStore paths, query matching rows directly (in chunks if needed)
        matched_rows: list[sqlite3.Row] = []
        seen_ids: set[int] = set()
        with self._lock, self._connection() as conn:
            if clean_name:
                name_where = ["year IS NOT NULL", "media_type = 'image'", "LOWER(people_names) LIKE ?"]
                name_params: list[Any] = [f'%"{clean_name.lower()}"%']
                if not include_offline:
                    name_where.append("is_offline = 0")
                sql_name = f"SELECT * FROM media_items WHERE {' AND '.join(name_where)}"  # nosec B608
                for r in conn.execute(sql_name, name_params).fetchall():
                    rid = int(r["id"])
                    if rid not in seen_ids:
                        seen_ids.add(rid)
                        matched_rows.append(r)

            if person_paths:
                canon_list = [_canonical_path(p) for p in person_paths if isinstance(p, str) and p.strip()]
                for start in range(0, len(canon_list), 400):
                    chunk = canon_list[start : start + 400]
                    placeholders = ",".join("?" for _ in chunk)
                    p_where = [
                        "year IS NOT NULL",
                        "media_type = 'image'",
                        f"canonical_path IN ({placeholders})",
                    ]
                    if not include_offline:
                        p_where.append("is_offline = 0")
                    sql_paths = f"SELECT * FROM media_items WHERE {' AND '.join(p_where)}"  # nosec B608
                    for r in conn.execute(sql_paths, chunk).fetchall():
                        rid = int(r["id"])
                        if rid not in seen_ids:
                            seen_ids.add(rid)
                            matched_rows.append(r)

        if not matched_rows:
            return {"person_name": clean_name, "total_photos": 0, "years": [], "items": []}

        by_year: dict[int, list[sqlite3.Row]] = {}
        for r in matched_rows:
            yr = int(r["year"])
            by_year.setdefault(yr, []).append(r)

        def _portrait_rank(row: sqlite3.Row) -> tuple[float, float, float, int]:
            not_blink = 1.0 if not bool(row["is_blink"]) else 0.0
            not_clutter = 1.0 if not str(row["clutter_type"] or "").strip() else 0.0
            cpath = str(row["canonical_path"])
            pose = ""
            if face_pose_by_path:
                pose = str(face_pose_by_path.get(cpath) or face_pose_by_path.get(os.path.normcase(cpath)) or "").lower()
            is_frontal = 1.0 if pose == "frontal" else 0.0
            eye_contact = 1.0 if bool(row["any_eye_contact"]) else 0.0
            smile = 1.0 if bool(row["any_smile"]) else 0.0
            not_talking = 1.0 if not bool(row["any_talking"]) else 0.0
            sharp = float(row["sharpness"]) if row["sharpness"] is not None else 0.0
            qual = float(row["quality_score"]) if row["quality_score"] is not None else 0.0
            aes = float(row["aesthetic_score"]) if row["aesthetic_score"] is not None else 0.0
            composite = (
                not_blink * 1000.0
                + not_clutter * 250.0
                + is_frontal * 180.0
                + eye_contact * 150.0
                + smile * 120.0
                + not_talking * 40.0
                + min(500.0, max(0.0, sharp)) * 0.25
                + qual * 0.5
                + aes * 0.25
            )
            return (composite, sharp, qual, int(row["id"]))

        sorted_years = sorted(by_year.keys())
        items_out: list[dict[str, Any]] = []
        years_meta: list[dict[str, Any]] = []
        for yr in sorted_years:
            candidates = by_year[yr]
            best_row = max(candidates, key=_portrait_rank)
            item = self._row_to_item(best_row)
            item["evolution_year"] = yr
            item["year_photo_count"] = len(candidates)
            items_out.append(item)
            years_meta.append({"year": yr, "count": len(candidates), "best_path": item["path"]})

        return {
            "person_name": clean_name,
            "total_photos": len(matched_rows),
            "years": years_meta,
            "items": items_out,
        }

    def get_location_time_travel(
        self,
        lat: float,
        lon: float,
        radius_m: float = 150.0,
        include_offline: bool = False,
    ) -> dict[str, Any]:
        """Finds photos taken within `radius_m` (25..5000m) of (lat, lon), grouped by year & season."""
        lat_f = float(lat)
        lon_f = float(lon)
        if not (math.isfinite(lat_f) and math.isfinite(lon_f) and -90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0):
            raise ValueError("Invalid latitude/longitude coordinates.")
        rad = max(25.0, min(5000.0, float(radius_m or 150.0)))

        lat_delta = rad / 111_320.0
        cos_lat = max(0.05, math.cos(math.radians(lat_f)))
        lon_delta = rad / (111_320.0 * cos_lat)

        where = [
            "lat IS NOT NULL",
            "lon IS NOT NULL",
            "lat >= ?",
            "lat <= ?",
            "lon >= ?",
            "lon <= ?",
        ]
        params: list[Any] = [
            lat_f - lat_delta,
            lat_f + lat_delta,
            lon_f - lon_delta,
            lon_f + lon_delta,
        ]
        if not include_offline:
            where.append("is_offline = 0")

        sql = f"SELECT * FROM media_items WHERE {' AND '.join(where)} ORDER BY COALESCE(exif_ts, mtime) ASC"  # nosec B608
        with self._lock, self._connection() as conn:
            rows = conn.execute(sql, params).fetchall()

        def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
            r_earth = 6_371_000.0
            phi1 = math.radians(lat1)
            phi2 = math.radians(lat2)
            dphi = math.radians(lat2 - lat1)
            dlam = math.radians(lon2 - lon1)
            a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2.0) ** 2
            return 2.0 * r_earth * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))

        def _season_for_month(mo: Optional[int]) -> tuple[int, str]:
            if mo in (12, 1, 2):
                return (1, "Winter")
            if mo in (3, 4, 5):
                return (2, "Spring")
            if mo in (6, 7, 8):
                return (3, "Summer")
            if mo in (9, 10, 11):
                return (4, "Autumn")
            return (0, "Unknown")

        within: list[tuple[float, sqlite3.Row]] = []
        for r in rows:
            dist = _haversine_m(lat_f, lon_f, float(r["lat"]), float(r["lon"]))
            if dist <= rad:
                within.append((dist, r))

        if not within:
            return {
                "lat": round(lat_f, 6),
                "lon": round(lon_f, 6),
                "radius_m": round(rad, 1),
                "total_photos": 0,
                "buckets": [],
                "items": [],
            }

        buckets_map: dict[tuple[int, int, str], list[tuple[float, sqlite3.Row]]] = {}
        for dist, r in within:
            yr = int(r["year"]) if r["year"] is not None else 0
            mo = int(r["month"]) if r["month"] is not None else None
            s_ord, s_name = _season_for_month(mo)
            buckets_map.setdefault((yr, s_ord, s_name), []).append((dist, r))

        def _spot_rank(entry: tuple[float, sqlite3.Row]) -> tuple[float, float, float]:
            dist, row = entry
            not_blink = 1.0 if not bool(row["is_blink"]) else 0.0
            not_clutter = 1.0 if not str(row["clutter_type"] or "").strip() else 0.0
            qual = float(row["quality_score"]) if row["quality_score"] is not None else 0.0
            aes = float(row["aesthetic_score"]) if row["aesthetic_score"] is not None else 0.0
            sharp = float(row["sharpness"]) if row["sharpness"] is not None else 0.0
            score = not_blink * 200.0 + not_clutter * 150.0 + qual + aes * 0.5 + min(300.0, sharp) * 0.1
            return (score, -dist, float(row["id"]))

        buckets_out: list[dict[str, Any]] = []
        items_out: list[dict[str, Any]] = []
        for yr, s_ord, s_name in sorted(buckets_map.keys()):
            entries = buckets_map[(yr, s_ord, s_name)]
            best_dist, best_row = max(entries, key=_spot_rank)
            item = self._row_to_item(best_row)
            label = f"{yr} · {s_name}" if yr > 0 else s_name
            item["time_travel_bucket"] = label
            item["distance_m"] = round(best_dist, 1)
            item["bucket_photo_count"] = len(entries)
            items_out.append(item)
            buckets_out.append(
                {
                    "year": yr if yr > 0 else None,
                    "season": s_name,
                    "label": label,
                    "count": len(entries),
                    "best_path": item["path"],
                    "distance_m": round(best_dist, 1),
                }
            )

        return {
            "lat": round(lat_f, 6),
            "lon": round(lon_f, 6),
            "radius_m": round(rad, 1),
            "total_photos": len(within),
            "buckets": buckets_out,
            "items": items_out,
        }

    def checkpoint_wal(self, mode: str = "PASSIVE") -> tuple[int, int, int]:
        """Runs a non-blocking SQLite WAL checkpoint to bound `.wal` file growth during large syncs."""
        safe_mode = mode.upper() if str(mode).upper() in ("PASSIVE", "FULL", "RESTART", "TRUNCATE") else "PASSIVE"
        with self._lock, self._connection() as conn:
            row = conn.execute(f"PRAGMA wal_checkpoint({safe_mode});").fetchone()
            if row is not None and len(row) >= 3:
                return (int(row[0]), int(row[1]), int(row[2]))
        return (0, 0, 0)

    def compact_and_check(self) -> dict[str, Any]:
        """Runs SQLite integrity check + WAL checkpoint + VACUUM, self-healing corrupt DBs."""
        db_str = str(self.db_path)
        size_before = 0
        try:
            if os.path.isfile(db_str):
                size_before = int(os.path.getsize(db_str))
        except OSError:
            size_before = 0

        def _quarantine_and_rebuild() -> dict[str, Any]:
            ts = int(time.time())
            corrupt_path = f"{db_str}.corrupt.{ts}"
            try:
                if os.path.isfile(db_str):
                    os.replace(db_str, corrupt_path)
                    logger.warning("Corrupt library DB quarantined to %s; rebuilding.", corrupt_path)
            except OSError as move_err:
                logger.warning("Failed to quarantine corrupt library DB %s: %s", db_str, move_err)
            for suffix in ("-wal", "-shm"):
                sidecar = f"{db_str}{suffix}"
                if os.path.isfile(sidecar):
                    try:
                        os.remove(sidecar)
                    except OSError:
                        pass
            self._init_db()
            self.invalidate_facets_cache()
            new_size = int(os.path.getsize(db_str)) if os.path.isfile(db_str) else 0
            return {
                "ok": True,
                "integrity": "rebuilt",
                "quarantined": True,
                "size_before": size_before,
                "size_after": new_size,
                "reclaimed_bytes": max(0, size_before - new_size),
            }

        try:
            with self._lock:
                conn = self._connect()
                try:
                    check_row = conn.execute("PRAGMA quick_check;").fetchone()
                    integrity = (
                        str(check_row[0]).strip().lower()
                        if check_row and check_row[0] is not None
                        else ""
                    )
                    if integrity != "ok":
                        raise sqlite3.DatabaseError(f"PRAGMA quick_check returned {integrity!r}")
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                    conn.execute("VACUUM;")
                finally:
                    conn.close()
        except sqlite3.DatabaseError as db_err:
            logger.warning("Library DB integrity check failed (%s); quarantining.", db_err)
            return _quarantine_and_rebuild()

        size_after = int(os.path.getsize(db_str)) if os.path.isfile(db_str) else 0
        return {
            "ok": True,
            "integrity": "ok",
            "quarantined": False,
            "size_before": size_before,
            "size_after": size_after,
            "reclaimed_bytes": max(0, size_before - size_after),
        }

    def get_dashboard_overview(self, *, include_offline: bool = False) -> dict[str, Any]:
        """Pure-SQL library dashboard overview (O(roots + extensions) RAM on 250k+ rows)."""
        from backend.highlight_picker import BLUR_ABSOLUTE_FLOOR

        where_sql = "" if include_offline else " WHERE is_offline = 0"
        with self._lock, self._connection() as conn:
            roots_rows = conn.execute(
                "SELECT id, path, label, is_offline FROM library_roots ORDER BY created_at ASC, id ASC"
            ).fetchall()
            online_roots = sum(1 for r in roots_rows if not bool(r["is_offline"]))
            offline_roots = sum(1 for r in roots_rows if bool(r["is_offline"]))

            sum_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_items,
                    SUM(CASE WHEN media_type = 'image' THEN 1 ELSE 0 END) AS total_photos,
                    SUM(CASE WHEN media_type = 'video' THEN 1 ELSE 0 END) AS total_videos,
                    SUM(CASE WHEN media_type = 'audio' THEN 1 ELSE 0 END) AS total_audio,
                    COALESCE(SUM(size), 0) AS total_bytes,
                    SUM(CASE WHEN sharpness IS NOT NULL AND sharpness > 0 AND sharpness < ? THEN 1 ELSE 0 END) AS blurry_count,
                    COALESCE(SUM(CASE WHEN sharpness IS NOT NULL AND sharpness > 0 AND sharpness < ? THEN size ELSE 0 END), 0) AS blurry_bytes,
                    SUM(CASE WHEN clutter_type != '' THEN 1 ELSE 0 END) AS clutter_count,
                    COALESCE(SUM(CASE WHEN clutter_type != '' THEN size ELSE 0 END), 0) AS clutter_bytes,
                    SUM(CASE WHEN is_blink = 1 THEN 1 ELSE 0 END) AS blink_count,
                    SUM(CASE WHEN xmp_rating IS NOT NULL AND xmp_rating > 0 THEN 1 ELSE 0 END) AS rated_count
                FROM media_items{where_sql}
                """,  # nosec B608
                [float(BLUR_ABSOLUTE_FLOOR), float(BLUR_ABSOLUTE_FLOOR)],
            ).fetchone()

            folder_rows = conn.execute(
                f"""
                SELECT
                    lr.id AS root_id,
                    lr.path AS root_path,
                    lr.is_offline AS root_offline,
                    COUNT(m.id) AS item_count,
                    COALESCE(SUM(m.size), 0) AS total_bytes
                FROM library_roots lr
                LEFT JOIN media_items m ON m.root_id = lr.id{'' if include_offline else ' AND m.is_offline = 0'}
                GROUP BY lr.id
                ORDER BY total_bytes DESC, lr.id ASC
                """,  # nosec B608
            ).fetchall()

            ext_rows = conn.execute(
                f"""
                SELECT
                    CASE WHEN ext != '' THEN LOWER(ext) ELSE '.none' END AS ext_key,
                    COALESCE(SUM(size), 0) AS total_bytes
                FROM media_items{where_sql}
                GROUP BY ext_key
                ORDER BY total_bytes DESC
                LIMIT 15
                """,  # nosec B608
            ).fetchall()

            health_where = (
                "(size = 0 OR integrity_status IN ('suspected_bitrot', 'unreadable', 'zero_byte'))"
                if include_offline
                else "is_offline = 0 AND (size = 0 OR integrity_status IN ('suspected_bitrot', 'unreadable', 'zero_byte'))"
            )
            health_rows = conn.execute(
                f"""
                SELECT canonical_path, size, integrity_status
                FROM media_items
                WHERE {health_where}
                ORDER BY size ASC, id DESC
                LIMIT 50
                """,  # nosec B608
            ).fetchall()

        summary = {
            "total_items": int(sum_row["total_items"] or 0) if sum_row else 0,
            "total_photos": int(sum_row["total_photos"] or 0) if sum_row else 0,
            "total_videos": int(sum_row["total_videos"] or 0) if sum_row else 0,
            "total_audio": int(sum_row["total_audio"] or 0) if sum_row else 0,
            "total_bytes": int(sum_row["total_bytes"] or 0) if sum_row else 0,
            "total_roots": len(roots_rows),
            "online_roots": online_roots,
            "offline_roots": offline_roots,
            "blurry_count": int(sum_row["blurry_count"] or 0) if sum_row else 0,
            "blurry_bytes": int(sum_row["blurry_bytes"] or 0) if sum_row else 0,
            "clutter_count": int(sum_row["clutter_count"] or 0) if sum_row else 0,
            "clutter_bytes": int(sum_row["clutter_bytes"] or 0) if sum_row else 0,
            "blink_count": int(sum_row["blink_count"] or 0) if sum_row else 0,
            "rated_count": int(sum_row["rated_count"] or 0) if sum_row else 0,
        }

        space_by_folder: dict[str, int] = {}
        folder_meta: dict[str, dict[str, Any]] = {}
        for r in folder_rows:
            rp = str(r["root_path"] or "")
            if not rp:
                continue
            b = int(r["total_bytes"] or 0)
            cnt = int(r["item_count"] or 0)
            space_by_folder[rp] = b
            folder_meta[rp] = {
                "root_id": int(r["root_id"]),
                "count": cnt,
                "bytes": b,
                "is_offline": bool(r["root_offline"]),
            }

        space_by_type = {str(r["ext_key"]): int(r["total_bytes"] or 0) for r in ext_rows}

        health_issues: list[dict[str, Any]] = []
        for r in health_rows:
            sz = int(r["size"] or 0)
            st = str(r["integrity_status"] or "").strip()
            if st == "suspected_bitrot":
                reason, detail = "Suspected Bit-Rot", "xxHash checksum mismatch with unchanged size/mtime"
            elif st == "unreadable":
                reason, detail = "Unreadable File", "Failed to read file during integrity scrub"
            elif sz == 0 or st == "zero_byte":
                reason, detail = "0-Byte File", "Empty file on disk (0 bytes)"
            else:
                reason, detail = "Integrity Issue", st or "Flagged during scrub"
            health_issues.append(
                {
                    "path": str(r["canonical_path"]),
                    "reason": reason,
                    "detail": detail,
                    "size": sz,
                }
            )

        return {
            "summary": summary,
            "space_by_folder": space_by_folder,
            "folder_meta": folder_meta,
            "space_by_type": space_by_type,
            "health_issues": health_issues,
        }

    # -- Personal Taste Model Helpers (v9.6.0 Step 2) -----------------------

    def list_all_items_for_taste(self) -> list[dict[str, Any]]:
        """Returns compact per-item metadata dicts for Personal Taste training & scoring."""
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    m.id,
                    m.canonical_path,
                    m.xmp_rating,
                    m.sharpness,
                    m.focal_35mm,
                    m.aperture,
                    m.exposure_status,
                    m.any_smile,
                    m.any_eye_contact,
                    m.is_blink,
                    m.clutter_type,
                    sm.mark AS survey_mark
                FROM media_items m
                LEFT JOIN survey_marks sm ON sm.canonical_path = m.canonical_path
                WHERE m.is_offline = 0
                """
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": int(r["id"]),
                    "canonical_path": str(r["canonical_path"]),
                    "path": str(r["canonical_path"]),
                    "xmp_rating": int(r["xmp_rating"]) if r["xmp_rating"] is not None else None,
                    "sharpness": float(r["sharpness"]) if r["sharpness"] is not None else None,
                    "focal_35mm": float(r["focal_35mm"]) if r["focal_35mm"] is not None else None,
                    "aperture": float(r["aperture"]) if r["aperture"] is not None else None,
                    "exposure_status": str(r["exposure_status"] or ""),
                    "any_smile": bool(r["any_smile"]),
                    "any_eye_contact": bool(r["any_eye_contact"]),
                    "is_blink": bool(r["is_blink"]),
                    "clutter_type": str(r["clutter_type"] or ""),
                    "survey_mark": str(r["survey_mark"] or ""),
                }
            )
        return out

    def get_collection_paths(self, album_ids: list[int]) -> set[str]:
        """Returns canonical paths belonging to any of the given manual collection IDs."""
        clean_ids = [int(cid) for cid in (album_ids or [])]
        if not clean_ids:
            return set()
        placeholders = ",".join("?" for _ in clean_ids)
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT canonical_path FROM collection_items WHERE collection_id IN ({placeholders})",  # nosec B608
                clean_ids,
            ).fetchall()
        return {str(r["canonical_path"]) for r in rows if r["canonical_path"]}

    def update_taste_scores_batch(self, scores_by_id: dict[int, float]) -> int:
        """Batch-updates `taste_score` on `media_items` inside a single SQLite transaction."""
        if not scores_by_id:
            return 0
        params = [
            (round(max(0.0, min(100.0, float(sc))), 1), int(mid))
            for mid, sc in scores_by_id.items()
            if isinstance(sc, (int, float)) and not isinstance(sc, bool) and math.isfinite(float(sc))
        ]
        if not params:
            return 0
        with self._lock, self._connection() as conn:
            conn.executemany(
                "UPDATE media_items SET taste_score = ? WHERE id = ?",
                params,
            )
        return len(params)

    def clear_taste_scores(self) -> int:
        """Clears all `taste_score` values in `media_items`."""
        with self._lock, self._connection() as conn:
            cur = conn.execute("UPDATE media_items SET taste_score = NULL WHERE taste_score IS NOT NULL")
            return int(cur.rowcount)

    # ------------------------------------------------------------------
    # Persistent Knockout Survey / VLM Compare winner & loser markers
    # ------------------------------------------------------------------
    SURVEY_MARKS_MAX_PER_KIND = 5000

    @staticmethod
    def _clean_mark_paths(paths: Any, limit: int) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in paths or []:
            if not isinstance(raw, str):
                continue
            s = raw.strip()
            if not s or len(s) > 4096 or "\x00" in s:
                continue
            cp = _canonical_path(s)
            key = os.path.normcase(cp)
            if key in seen:
                continue
            seen.add(key)
            out.append(cp)
        return out[-limit:]

    def get_survey_marks(self) -> dict[str, list[str]]:
        """Returns persisted `{winners, losers}` path lists (oldest first)."""
        winners: list[str] = []
        losers: list[str] = []
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT canonical_path, mark FROM survey_marks ORDER BY updated_at ASC, rowid ASC"
            ).fetchall()
        for r in rows:
            if str(r["mark"]) == "winner":
                winners.append(str(r["canonical_path"]))
            else:
                losers.append(str(r["canonical_path"]))
        return {"winners": winners, "losers": losers}

    def replace_survey_marks(self, winners: Any, losers: Any) -> dict[str, int]:
        """Atomically replaces all persisted markers. A path in both lists counts as winner."""
        limit = self.SURVEY_MARKS_MAX_PER_KIND
        w_list = self._clean_mark_paths(winners, limit)
        w_set = {os.path.normcase(p) for p in w_list}
        l_list = [p for p in self._clean_mark_paths(losers, limit) if os.path.normcase(p) not in w_set]
        now = time.time()
        rows = [(p, "winner", now) for p in w_list] + [(p, "loser", now) for p in l_list]
        with self._lock, self._connection() as conn:
            conn.execute("DELETE FROM survey_marks")
            if rows:
                conn.executemany(
                    "INSERT OR REPLACE INTO survey_marks (canonical_path, mark, updated_at) VALUES (?, ?, ?)",
                    rows,
                )
            self.invalidate_facets_cache()
        return {"winners": len(w_list), "losers": len(l_list)}

    def find_path_by_xxhash(self, digest: str) -> Optional[str]:
        """Returns the first indexed canonical_path matching `xxhash`, or None."""
        clean = str(digest or "").strip().lower()
        if not clean:
            return None
        with self._lock, self._connection() as conn:
            row = conn.execute(
                "SELECT canonical_path FROM media_items WHERE xxhash = ? LIMIT 1",
                (clean,),
            ).fetchone()
        return str(row["canonical_path"]) if row is not None else None

    def set_item_xxhash(
        self,
        canonical_path: str,
        digest: str,
        size: int,
        mtime_ns: int,
    ) -> bool:
        """Persists an already-computed xxHash64 baseline onto an indexed `media_items` row."""
        cpath = _canonical_path(canonical_path)
        clean_digest = str(digest or "").strip().lower()
        if not cpath or not clean_digest:
            return False
        now = time.time()
        params = (clean_digest, int(size), int(mtime_ns), "ok", now, now, cpath)
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        "UPDATE media_items SET xxhash = ?, xxhash_size = ?, xxhash_mtime_ns = ?, "
                        "integrity_status = ?, last_scrubbed_at = ?, updated_at = ? WHERE canonical_path = ?",
                        params,
                    )
                    if cur.rowcount == 0 and os.name == "nt":
                        cur = conn.execute(
                            "UPDATE media_items SET xxhash = ?, xxhash_size = ?, xxhash_mtime_ns = ?, "
                            "integrity_status = ?, last_scrubbed_at = ?, updated_at = ? "
                            "WHERE canonical_path = ? COLLATE NOCASE",
                            params,
                        )
                if cur.rowcount > 0:
                    self.invalidate_facets_cache()
                return cur.rowcount > 0
            finally:
                conn.close()

    def count_unmarked_online_items(self) -> int:
        """Returns exact count of online Library items without any Winner/Loser survey mark."""
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM media_items "
                    "WHERE is_offline = 0 AND canonical_path COLLATE NOCASE NOT IN (SELECT canonical_path FROM survey_marks)"
                ).fetchone()
                return int(row["cnt"] or 0) if row is not None else 0
            finally:
                conn.close()

    def clear_survey_marks(self) -> int:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute("DELETE FROM survey_marks")
                if cur.rowcount > 0:
                    self.invalidate_facets_cache()
                return int(cur.rowcount)
            finally:
                conn.close()

    def set_survey_mark(self, path: str, mark: Optional[str]) -> str:
        """Sets or clears a single photo's survey mark (`winner`, `loser`, or `""`)."""
        cleaned = self._clean_mark_paths([path], 1)
        if not cleaned:
            return ""
        canonical = cleaned[0]
        norm = str(mark or "").strip().lower()
        if norm == "reject":
            norm = "loser"
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    if norm in ("winner", "loser"):
                        conn.execute(
                            "DELETE FROM survey_marks WHERE canonical_path = ? COLLATE NOCASE AND canonical_path != ?",
                            (canonical, canonical),
                        )
                        conn.execute(
                            "INSERT OR REPLACE INTO survey_marks (canonical_path, mark, updated_at) VALUES (?, ?, ?)",
                            (canonical, norm, time.time()),
                        )
                        self.invalidate_facets_cache()
                        return norm
                    cur = conn.execute(
                        "DELETE FROM survey_marks WHERE canonical_path = ? COLLATE NOCASE",
                        (canonical,),
                    )
                if cur.rowcount > 0:
                    self.invalidate_facets_cache()
                return ""
            finally:
                conn.close()

    # -- Stack Exclusions (Unstacked Photos) --------------------------------

    def list_stack_exclusions(self) -> list[str]:
        """Returns canonical paths excluded from automatic stacking, ordered by `created_at ASC`."""
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT canonical_path FROM stack_exclusions ORDER BY created_at ASC"
            ).fetchall()
            return [str(r["canonical_path"]) for r in rows if r["canonical_path"]]

    def count_stack_exclusions(self) -> int:
        """Returns the number of paths currently excluded from automatic stacking."""
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM stack_exclusions").fetchone()
            return int(row["cnt"] or 0) if row is not None else 0

    def add_stack_exclusion(self, path: str) -> bool:
        """Adds `path` (canonicalized) to `stack_exclusions` so it remains unstacked."""
        if not isinstance(path, str) or not path.strip():
            return False
        canon = _canonical_path(path)
        with self._lock, self._connection() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO stack_exclusions (canonical_path, created_at) VALUES (?, ?)",
                (canon, time.time()),
            )
        return True

    def remove_stack_exclusion(self, path: str) -> bool:
        """Removes `path` (canonicalized) from `stack_exclusions`. Returns True if a row was deleted."""
        if not isinstance(path, str) or not path.strip():
            return False
        canon = _canonical_path(path)
        with self._lock, self._connection() as conn:
            cur = conn.execute(
                "DELETE FROM stack_exclusions WHERE canonical_path = ? COLLATE NOCASE",
                (canon,),
            )
            return bool((cur.rowcount or 0) > 0)

    def clear_stack_exclusions(self) -> int:
        """Deletes all rows from `stack_exclusions` and returns the count deleted."""
        with self._lock, self._connection() as conn:
            cur = conn.execute("DELETE FROM stack_exclusions")
            return int(cur.rowcount or 0)

    def get_taste_scores_by_paths(self, paths: list[str]) -> dict[str, float]:
        """Batch-fetches cached `taste_score` mapped by `os.path.normcase(canonical_path)`."""
        if not paths:
            return {}
        cpaths = list({_canonical_path(p) for p in paths if isinstance(p, str) and p.strip()})
        if not cpaths:
            return {}
        out: dict[str, float] = {}
        with self._lock, self._connection() as conn:
            for start in range(0, len(cpaths), 400):
                chunk = cpaths[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT canonical_path, taste_score FROM media_items WHERE taste_score IS NOT NULL AND canonical_path IN ({placeholders})",  # nosec B608
                    chunk,
                ).fetchall()
                for r in rows:
                    if r["taste_score"] is not None:
                        out[os.path.normcase(str(r["canonical_path"]))] = float(r["taste_score"])
        return out

    def get_items_by_paths(self, paths: list[str]) -> dict[str, dict[str, Any]]:
        """Batch-fetches indexed `media_items` dicts keyed by `os.path.normcase(canonical_path)`."""
        if not paths:
            return {}
        cpaths = list({_canonical_path(p) for p in paths if isinstance(p, str) and p.strip()})
        if not cpaths:
            return {}
        out: dict[str, dict[str, Any]] = {}
        with self._lock, self._connection() as conn:
            for start in range(0, len(cpaths), 400):
                chunk = cpaths[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT * FROM media_items WHERE canonical_path IN ({placeholders})",  # nosec B608 - strictly '?' placeholders
                    chunk,
                ).fetchall()
                for r in rows:
                    item = self._row_to_item(r)
                    out[os.path.normcase(str(r["canonical_path"]))] = item
        return out

    def get_gear_analytics_items(
        self,
        *,
        include_offline: bool = False,
        limit: int = 50000,
    ) -> list[dict[str, Any]]:
        """Fetches compact media metadata rows for Library-wide Gear & Optical Lab analytics."""
        lim = max(1, min(200000, int(limit)))
        where = "" if include_offline else "WHERE is_offline = 0"
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT canonical_path, size, mtime, exif_ts, year, media_type,
                       camera, lens, focal_35mm, aperture, exposure_time_sec, iso,
                       sharpness, quality_score, exposure_status,
                       is_blink, any_smile, any_eye_contact, clutter_type, people_names
                FROM media_items
                {where}
                ORDER BY COALESCE(exif_ts, mtime) DESC
                LIMIT ?
                """,  # nosec B608
                (lim,),
            ).fetchall()

        items: list[dict[str, Any]] = []
        for r in rows:
            sh = float(r["sharpness"]) if r["sharpness"] is not None else None
            exp_t = float(r["exposure_time_sec"]) if r["exposure_time_sec"] is not None else None
            fl35 = float(r["focal_35mm"]) if r["focal_35mm"] is not None else None
            ap = float(r["aperture"]) if r["aperture"] is not None else None
            iso_v = int(r["iso"]) if r["iso"] is not None else None
            yr = int(r["year"]) if r["year"] is not None else None
            pnames = self._parse_json_list(r["people_names"])
            items.append(
                {
                    "path": str(r["canonical_path"]),
                    "size": int(r["size"] or 0),
                    "mtime": float(r["mtime"] or 0.0),
                    "capture_ts": float(r["exif_ts"]) if r["exif_ts"] is not None else None,
                    "date_taken": f"{yr}:01:01 00:00:00" if yr else None,
                    "camera": str(r["camera"] or "") or None,
                    "lens_model": str(r["lens"] or "") or None,
                    "focal_length_35mm": fl35,
                    "fnumber": ap,
                    "exposure_time_sec": exp_t,
                    "iso": iso_v,
                    "sharpness": sh,
                    "quality_score": float(r["quality_score"]) if r["quality_score"] is not None else None,
                    "exposure_status": str(r["exposure_status"] or ""),
                    "is_blink": bool(r["is_blink"]),
                    "any_eyes_closed": bool(r["is_blink"]),
                    "any_smiling": bool(r["any_smile"]),
                    "any_looking_at_camera": bool(r["any_eye_contact"]),
                    "clutter_type": str(r["clutter_type"] or ""),
                    "face_count": 1 if (pnames or r["is_blink"] or r["any_smile"] or r["any_eye_contact"]) else 0,
                    "people": [
                        {"person_id": nm.lower(), "name": nm, "is_named": True, "is_priority": False}
                        for nm in pnames
                    ],
                }
            )
        return items


__all__ = [
    "LibraryStore",
    "LibraryVectorIndex",
]
