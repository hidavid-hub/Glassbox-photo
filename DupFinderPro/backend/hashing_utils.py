import hashlib
import logging
import os
import sqlite3
import threading
import time
from typing import Iterable, Optional

import xxhash
import imagehash

from config import HASH_CACHE_DB, PARTIAL_HASH_CHUNK_SIZE
from utils.helpers import win_long_path
from utils.image_io import get_native_image_size, open_image_safe

logger = logging.getLogger(__name__)


def make_set_key(paths: Iterable[str]) -> str:
    """Computes a canonical SHA-256 signature key for a set of file paths."""
    normed = sorted(
        os.path.normpath(p).lower() if os.name == "nt" else os.path.normpath(p)
        for p in paths
        if p
    )
    return hashlib.sha256("\n".join(normed).encode("utf-8")).hexdigest()


class HashCache:
    """Thread-safe persistent SQLite hash cache keyed by (path, size, mtime_ns, algo)."""

    def __init__(self, db_path: str = HASH_CACHE_DB):
        self.db_path = db_path
        self._lock = threading.Lock()
        self._conn: Optional[sqlite3.Connection] = None
        self._enabled = True
        self._init_db()

    def _configure_and_create_schema(self, conn: sqlite3.Connection) -> None:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=10000;")
        conn.execute("PRAGMA wal_autocheckpoint=1000;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS file_hashes (
                path TEXT NOT NULL,
                size INTEGER NOT NULL,
                mtime_ns INTEGER NOT NULL,
                algo TEXT NOT NULL,
                hash_value TEXT NOT NULL,
                PRIMARY KEY (path, size, mtime_ns, algo)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ignored_sets (
                sig_key TEXT PRIMARY KEY,
                created_at REAL NOT NULL
            )
            """
        )
        conn.commit()

    def _quarantine_corrupt_db(self) -> None:
        if not self.db_path or self.db_path == ":memory:":
            return
        ts = int(time.time())
        corrupt_path = f"{self.db_path}.corrupt.{ts}"
        try:
            if os.path.isfile(self.db_path):
                os.replace(self.db_path, corrupt_path)
                logger.warning(
                    "Corrupt hash cache DB moved to %s; initializing fresh cache.",
                    corrupt_path,
                )
        except OSError as move_err:
            logger.warning("Failed to rename corrupt hash cache DB %s: %s", self.db_path, move_err)
        for suffix in ("-wal", "-shm"):
            sidecar = f"{self.db_path}{suffix}"
            try:
                if os.path.isfile(sidecar):
                    os.remove(sidecar)
            except OSError:
                pass

    def _init_db(self) -> None:
        conn: Optional[sqlite3.Connection] = None
        try:
            db_dir = os.path.dirname(self.db_path)
            if db_dir:
                os.makedirs(db_dir, exist_ok=True)
            conn = sqlite3.connect(self.db_path, timeout=10.0, check_same_thread=False)
            check_row = conn.execute("PRAGMA quick_check;").fetchone()
            integrity = (
                str(check_row[0]).strip().lower()
                if check_row and check_row[0] is not None
                else ""
            )
            if integrity != "ok":
                raise sqlite3.DatabaseError(
                    f"PRAGMA quick_check returned '{integrity or 'unknown'}'"
                )
            self._configure_and_create_schema(conn)
            self._conn = conn
        except sqlite3.DatabaseError as db_err:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
                conn = None
            logger.warning(
                "Hash cache integrity check failed (%s); attempting automatic recovery.",
                db_err,
            )
            self._quarantine_corrupt_db()
            try:
                fresh_conn = sqlite3.connect(self.db_path, timeout=10.0, check_same_thread=False)
                self._configure_and_create_schema(fresh_conn)
                self._conn = fresh_conn
            except (OSError, sqlite3.Error) as recover_err:
                logger.warning(
                    "Hash cache recovery failed (%s); continuing without persistent cache.",
                    recover_err,
                )
                self._enabled = False
                self._conn = None
        except (OSError, sqlite3.Error) as e:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            logger.warning("Hash cache unavailable (%s); continuing without persistent cache.", e)
            self._enabled = False
            self._conn = None

    @property
    def enabled(self) -> bool:
        return self._enabled and self._conn is not None

    def get(self, path: str, size: int, mtime_ns: int, algo: str) -> Optional[str]:
        if not self.enabled:
            return None
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return None
                cur = conn.execute(
                    "SELECT hash_value FROM file_hashes WHERE path = ? AND size = ? AND mtime_ns = ? AND algo = ?",
                    (path, size, mtime_ns, algo),
                )
                row = cur.fetchone()
                return row[0] if row else None
        except sqlite3.Error as e:
            logger.warning("Hash cache read failed (%s); disabling cache.", e)
            self._enabled = False
            return None

    def get_many(
        self,
        algo_key: str,
        file_keys: list[tuple[str, int, int]],
    ) -> dict[tuple[str, int, int], str]:
        """Batch-fetches cached values for `(path, size, mtime_ns)` keys under `algo_key`.

        Uses chunked `WHERE algo = ? AND path IN (...)` queries against the primary key
        index so thousands of entries load in 1–2 SQLite round-trips instead of N queries.
        """
        if not self.enabled or not file_keys:
            return {}
        wanted: set[tuple[str, int, int]] = {
            (str(p), int(sz), int(mt))
            for p, sz, mt in file_keys
            if p
        }
        if not wanted:
            return {}
        unique_paths = list({p for p, _, _ in wanted})
        result: dict[tuple[str, int, int], str] = {}
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return {}
                for start in range(0, len(unique_paths), 400):
                    chunk = unique_paths[start : start + 400]
                    placeholders = ",".join("?" for _ in chunk)
                    sql = (
                        "SELECT path, size, mtime_ns, hash_value "
                        "FROM file_hashes "
                        f"WHERE algo = ? AND path IN ({placeholders})"  # nosec B608 - strictly '?' placeholders
                    )
                    rows = conn.execute(sql, [algo_key, *chunk]).fetchall()
                    for r_path, r_size, r_mtime, r_val in rows:
                        key = (str(r_path), int(r_size), int(r_mtime))
                        if key in wanted:
                            result[key] = r_val
        except sqlite3.Error as e:
            logger.warning("Hash cache batch read failed (%s); disabling cache.", e)
            self._enabled = False
            return {}
        return result

    def set(self, path: str, size: int, mtime_ns: int, algo: str, hash_value: str) -> None:
        if not self.enabled:
            return
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return
                conn.execute(
                    "INSERT OR REPLACE INTO file_hashes (path, size, mtime_ns, algo, hash_value) VALUES (?, ?, ?, ?, ?)",
                    (path, size, mtime_ns, algo, hash_value),
                )
                conn.commit()
        except sqlite3.Error as e:
            logger.warning("Hash cache write failed (%s); disabling cache.", e)
            self._enabled = False

    def set_many(self, entries: Iterable[tuple[str, int, int, str, str]]) -> None:
        if not self.enabled:
            return
        items = list(entries)
        if not items:
            return
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return
                conn.executemany(
                    "INSERT OR REPLACE INTO file_hashes (path, size, mtime_ns, algo, hash_value) VALUES (?, ?, ?, ?, ?)",
                    items,
                )
                conn.commit()
        except sqlite3.Error as e:
            logger.warning("Hash cache batch write failed (%s); disabling cache.", e)
            self._enabled = False

    def _get_db_size_bytes(self) -> int:
        total = 0
        for candidate in (self.db_path, f"{self.db_path}-wal", f"{self.db_path}-shm"):
            try:
                if candidate and os.path.isfile(candidate):
                    total += os.path.getsize(candidate)
            except OSError:
                continue
        return total

    def get_stats(self) -> dict:
        """Returns current cache status, path, on-disk size, and row count."""
        if not self.enabled:
            return {
                "enabled": False,
                "db_path": self.db_path,
                "size_bytes": self._get_db_size_bytes(),
                "entry_count": 0,
            }
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return {
                        "enabled": False,
                        "db_path": self.db_path,
                        "size_bytes": self._get_db_size_bytes(),
                        "entry_count": 0,
                    }
                cur = conn.execute("SELECT COUNT(*) FROM file_hashes")
                row = cur.fetchone()
                entry_count = int(row[0]) if row else 0
            return {
                "enabled": True,
                "db_path": self.db_path,
                "size_bytes": self._get_db_size_bytes(),
                "entry_count": entry_count,
            }
        except sqlite3.Error as e:
            logger.warning("Hash cache stats query failed (%s).", e)
            return {
                "enabled": False,
                "db_path": self.db_path,
                "size_bytes": self._get_db_size_bytes(),
                "entry_count": 0,
            }

    def checkpoint_wal(self, mode: str = "PASSIVE") -> tuple[int, int, int]:
        """Runs a safe WAL checkpoint and returns `(busy, log_frames, checkpointed_frames)`."""
        safe_mode = str(mode or "PASSIVE").strip().upper()
        if safe_mode not in {"PASSIVE", "FULL", "RESTART", "TRUNCATE"}:
            safe_mode = "PASSIVE"
        if not self.enabled:
            return (0, 0, 0)
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return (0, 0, 0)
                row = conn.execute(f"PRAGMA wal_checkpoint({safe_mode});").fetchone()
                if row is not None and len(row) >= 3:
                    return (int(row[0]), int(row[1]), int(row[2]))
                return (0, 0, 0)
        except sqlite3.Error as e:
            logger.debug("Hash cache WAL checkpoint skipped: %s", e)
            return (0, 0, 0)

    def _checkpoint_and_vacuum(self, conn: Optional[sqlite3.Connection] = None) -> None:
        """Runs WAL TRUNCATE checkpoint and VACUUM (caller must hold self._lock)."""
        active_conn = conn if conn is not None else self._conn
        if active_conn is None:
            return
        try:
            active_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        except sqlite3.Error as e:
            logger.debug("WAL checkpoint skipped: %s", e)
        try:
            active_conn.execute("VACUUM")
        except sqlite3.Error as e:
            logger.debug("SQLite VACUUM skipped: %s", e)
        try:
            active_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        except sqlite3.Error:
            pass

    def compact_and_check(self) -> dict:
        """Runs PRAGMA quick_check, WAL TRUNCATE checkpoint, and VACUUM; returns integrity & size stats."""
        size_before = self._get_db_size_bytes()
        if not self.enabled:
            return {
                "ok": False,
                "integrity": "disabled",
                "size_before_bytes": size_before,
                "size_after_bytes": size_before,
                "freed_bytes": 0,
                "entries": 0,
            }
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return {
                        "ok": False,
                        "integrity": "disabled",
                        "size_before_bytes": size_before,
                        "size_after_bytes": size_before,
                        "freed_bytes": 0,
                        "entries": 0,
                    }
                row = conn.execute("PRAGMA quick_check;").fetchone()
                integrity = str(row[0]).strip() if row and row[0] is not None else "unknown"
                is_ok = integrity.lower() == "ok"
                self._checkpoint_and_vacuum(conn)
                cnt_row = conn.execute("SELECT COUNT(*) FROM file_hashes").fetchone()
                entries = int(cnt_row[0]) if cnt_row else 0
            size_after = self._get_db_size_bytes()
            return {
                "ok": is_ok,
                "integrity": integrity,
                "size_before_bytes": size_before,
                "size_after_bytes": size_after,
                "freed_bytes": max(0, size_before - size_after),
                "entries": entries,
            }
        except sqlite3.Error as e:
            logger.warning("Hash cache compact_and_check failed (%s).", e)
            size_after = self._get_db_size_bytes()
            return {
                "ok": False,
                "integrity": f"error: {e}",
                "size_before_bytes": size_before,
                "size_after_bytes": size_after,
                "freed_bytes": 0,
                "entries": 0,
            }

    def prune_missing(self) -> dict:
        """Removes cache entries whose files no longer exist on disk and compacts the DB."""
        if not self.enabled:
            return {
                "removed": 0,
                "remaining": 0,
                "size_bytes": self._get_db_size_bytes(),
            }
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return {
                        "removed": 0,
                        "remaining": 0,
                        "size_bytes": self._get_db_size_bytes(),
                    }
                before_row = conn.execute("SELECT COUNT(*) FROM file_hashes").fetchone()
                before_count = int(before_row[0]) if before_row else 0

                cur = conn.execute("SELECT DISTINCT path FROM file_hashes")
                distinct_paths = [row[0] for row in cur.fetchall()]
                missing_paths = [(p,) for p in distinct_paths if not os.path.exists(win_long_path(p))]

                if missing_paths:
                    conn.executemany(
                        "DELETE FROM file_hashes WHERE path = ?",
                        missing_paths,
                    )
                    conn.commit()

                after_row = conn.execute("SELECT COUNT(*) FROM file_hashes").fetchone()
                remaining = int(after_row[0]) if after_row else 0
                removed = max(0, before_count - remaining)

                self._checkpoint_and_vacuum(conn)
            return {
                "removed": removed,
                "remaining": remaining,
                "size_bytes": self._get_db_size_bytes(),
            }
        except sqlite3.Error as e:
            logger.warning("Hash cache prune failed (%s).", e)
            return {
                "removed": 0,
                "remaining": 0,
                "size_bytes": self._get_db_size_bytes(),
            }

    def clear(self) -> dict:
        """Deletes all entries from the hash cache and compacts the DB."""
        if not self.enabled:
            return {
                "removed": 0,
                "remaining": 0,
                "size_bytes": self._get_db_size_bytes(),
            }
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return {
                        "removed": 0,
                        "remaining": 0,
                        "size_bytes": self._get_db_size_bytes(),
                    }
                before_row = conn.execute("SELECT COUNT(*) FROM file_hashes").fetchone()
                removed = int(before_row[0]) if before_row else 0
                conn.execute("DELETE FROM file_hashes")
                conn.commit()
                self._checkpoint_and_vacuum(conn)
            return {
                "removed": removed,
                "remaining": 0,
                "size_bytes": self._get_db_size_bytes(),
            }
        except sqlite3.Error as e:
            logger.warning("Hash cache clear failed (%s).", e)
            return {
                "removed": 0,
                "remaining": 0,
                "size_bytes": self._get_db_size_bytes(),
            }

    def add_ignored_set(self, paths: list[str]) -> bool:
        """Persists a duplicate set signature in the ignored_sets whitelist."""
        if not self.enabled or not paths:
            return False
        sig_key = make_set_key(paths)
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return False
                conn.execute(
                    "INSERT OR REPLACE INTO ignored_sets (sig_key, created_at) VALUES (?, ?)",
                    (sig_key, time.time()),
                )
                conn.commit()
            return True
        except sqlite3.Error as e:
            logger.warning("Failed to add ignored set (%s).", e)
            return False

    def is_set_ignored(self, paths: list[str]) -> bool:
        """Returns True if the given set of paths is whitelisted in ignored_sets."""
        if not self.enabled or not paths:
            return False
        sig_key = make_set_key(paths)
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return False
                cur = conn.execute(
                    "SELECT 1 FROM ignored_sets WHERE sig_key = ?",
                    (sig_key,),
                )
                return cur.fetchone() is not None
        except sqlite3.Error as e:
            logger.warning("Failed to check ignored set (%s).", e)
            return False

    def get_ignored_count(self) -> int:
        """Returns the total number of whitelisted (ignored) duplicate sets."""
        if not self.enabled:
            return 0
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return 0
                row = conn.execute("SELECT COUNT(*) FROM ignored_sets").fetchone()
                return int(row[0]) if row else 0
        except sqlite3.Error as e:
            logger.warning("Failed to count ignored sets (%s).", e)
            return 0

    def clear_ignored_sets(self) -> int:
        """Removes all entries from ignored_sets and returns the number of removed rows."""
        if not self.enabled:
            return 0
        try:
            with self._lock:
                conn = self._conn
                if not self._enabled or conn is None:
                    return 0
                row = conn.execute("SELECT COUNT(*) FROM ignored_sets").fetchone()
                removed = int(row[0]) if row else 0
                conn.execute("DELETE FROM ignored_sets")
                conn.commit()
            return removed
        except sqlite3.Error as e:
            logger.warning("Failed to clear ignored sets (%s).", e)
            return 0

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None


_cache_lock = threading.Lock()
_default_cache: Optional[HashCache] = None


def get_hash_cache() -> HashCache:
    """Returns the lazy-initialized process-wide HashCache instance."""
    global _default_cache
    if _default_cache is None:
        with _cache_lock:
            if _default_cache is None:
                _default_cache = HashCache()
    return _default_cache


def _get_file_stat(filepath: str, file_stat: Optional[tuple[int, int]] = None) -> Optional[tuple[int, int]]:
    if file_stat is not None:
        return file_stat
    try:
        st = os.stat(win_long_path(filepath))
        return st.st_size, st.st_mtime_ns
    except OSError:
        return None


def imagehash_to_int(hash_val) -> int:
    """Converts an ImageHash, hex string, or int into a 64-bit integer."""
    if isinstance(hash_val, int):
        return hash_val
    if isinstance(hash_val, str):
        return int(hash_val, 16)
    return int(str(hash_val), 16)


def hamming_distance(h1, h2) -> int:
    """Fast 64-bit Hamming distance compatible with ints, ImageHash objects, and hex strings."""
    if isinstance(h1, int) and isinstance(h2, int):
        return (h1 ^ h2).bit_count()
    return (imagehash_to_int(h1) ^ imagehash_to_int(h2)).bit_count()


def hash_file_chunk(
    filepath: str,
    algorithm: str,
    use_cache: bool = True,
    file_stat: Optional[tuple[int, int]] = None,
) -> tuple[str, Optional[str]]:
    """Calculates a partial hash of the first chunk of a file using the specified algorithm."""
    algo_key = f"partial:{algorithm}:{PARTIAL_HASH_CHUNK_SIZE}"
    stat_info = _get_file_stat(filepath, file_stat) if use_cache else None
    cache = get_hash_cache() if (use_cache and stat_info is not None) else None

    if cache is not None and stat_info is not None:
        cached = cache.get(filepath, stat_info[0], stat_info[1], algo_key)
        if cached is not None:
            return filepath, cached

    try:
        with open(win_long_path(filepath), "rb") as f:
            chunk = f.read(PARTIAL_HASH_CHUNK_SIZE)

        if "xxHash" in algorithm:
            hasher = xxhash.xxh64()
        else:  # Default to SHA-256
            hasher = hashlib.sha256()

        hasher.update(chunk)
        digest = hasher.hexdigest()

        if cache is not None and stat_info is not None:
            cache.set(filepath, stat_info[0], stat_info[1], algo_key, digest)

        return filepath, digest
    except Exception:
        return filepath, None


def partial_hash_file(
    filepath: str,
    chunk_size: int = 16384,
    algorithm: str = "xxHash",
    use_cache: bool = True,
    file_stat: Optional[tuple[int, int]] = None,
) -> tuple[str, Optional[str]]:
    """
    Fast partial hash: reads first `chunk_size` bytes + last `chunk_size` bytes
    for files larger than `2 * chunk_size`, otherwise reads the entire file.
    Uses xxHash (xxh64) by default with SHA-256 fallback.
    """
    algo_key = f"partial_head_tail:{algorithm}:{chunk_size}"
    stat_info = _get_file_stat(filepath, file_stat) if use_cache else None
    cache = get_hash_cache() if (use_cache and stat_info is not None) else None

    if cache is not None and stat_info is not None:
        cached = cache.get(filepath, stat_info[0], stat_info[1], algo_key)
        if cached is not None:
            return filepath, cached

    try:
        long_path = win_long_path(filepath)
        file_size = stat_info[0] if stat_info is not None else os.path.getsize(long_path)
        if "xxHash" in algorithm:
            hasher = xxhash.xxh64()
        else:
            hasher = hashlib.sha256()

        with open(long_path, "rb") as f:
            if file_size > chunk_size * 2:
                hasher.update(f.read(chunk_size))
                f.seek(-chunk_size, os.SEEK_END)
                hasher.update(f.read(chunk_size))
            else:
                hasher.update(f.read())

        digest = hasher.hexdigest()

        if cache is not None and stat_info is not None:
            cache.set(filepath, stat_info[0], stat_info[1], algo_key, digest)

        return filepath, digest
    except Exception:
        return filepath, None


def hash_full_file(
    filepath: str,
    algorithm: str,
    use_cache: bool = True,
    file_stat: Optional[tuple[int, int]] = None,
) -> tuple[str, Optional[str]]:
    """Calculates the full hash of a file using the specified algorithm."""
    algo_key = f"full:{algorithm}"
    stat_info = _get_file_stat(filepath, file_stat) if use_cache else None
    cache = get_hash_cache() if (use_cache and stat_info is not None) else None

    if cache is not None and stat_info is not None:
        cached = cache.get(filepath, stat_info[0], stat_info[1], algo_key)
        if cached is not None:
            return filepath, cached

    if "xxHash" in algorithm:
        hasher = xxhash.xxh64()
    else:  # Default to SHA-256
        hasher = hashlib.sha256()

    try:
        with open(win_long_path(filepath), "rb") as f:
            while chunk := f.read(65536):
                hasher.update(chunk)
        digest = hasher.hexdigest()

        if cache is not None and stat_info is not None:
            cache.set(filepath, stat_info[0], stat_info[1], algo_key, digest)

        return filepath, digest
    except Exception:
        return filepath, None


def perceptual_hash_image_fast(
    filepath: str, algorithm: str
) -> tuple[str, Optional[int], Optional[tuple[int, int]]]:
    """
    Top-level Windows-safe worker for ProcessPoolExecutor.
    Returns (filepath, 64-bit int perceptual hash, (width, height)).
    """
    try:
        with open_image_safe(win_long_path(filepath), max_dim=256) as img:
            resolution = get_native_image_size(img)
            if img.format == "JPEG":
                img.draft("L", (64, 64))
            if "dHash" in algorithm:
                hash_val = imagehash.dhash(img)
            else:  # Default to pHash
                hash_val = imagehash.phash(img)
            return filepath, int(str(hash_val), 16), resolution
    except Exception:
        return filepath, None, None


def perceptual_hash_image(
    filepath: str,
    algorithm: str,
    use_cache: bool = True,
    file_stat: Optional[tuple[int, int]] = None,
) -> tuple[str, Optional[imagehash.ImageHash]]:
    """Calculates the perceptual hash of an image file using the specified algorithm."""
    algo_key = f"perceptual:{algorithm}"
    stat_info = _get_file_stat(filepath, file_stat) if use_cache else None
    cache = get_hash_cache() if (use_cache and stat_info is not None) else None

    if cache is not None and stat_info is not None:
        cached = cache.get(filepath, stat_info[0], stat_info[1], algo_key)
        if cached is not None:
            hex_part = cached.split(":", 1)[0]
            try:
                return filepath, imagehash.hex_to_hash(hex_part)
            except Exception:
                pass

    try:
        with open_image_safe(win_long_path(filepath), max_dim=256) as img:
            resolution = get_native_image_size(img)
            if img.format == "JPEG":
                img.draft("L", (64, 64))
            if "dHash" in algorithm:
                hash_val = imagehash.dhash(img)
            else:  # Default to pHash
                hash_val = imagehash.phash(img)

            if cache is not None and stat_info is not None:
                cache.set(
                    filepath,
                    stat_info[0],
                    stat_info[1],
                    algo_key,
                    f"{str(hash_val)}:{resolution[0]}x{resolution[1]}",
                )

            return filepath, hash_val
    except Exception:
        return filepath, None
