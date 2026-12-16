"""Silent Bit-Rot & Archive Integrity Scrubbing Worker for DupFinder Pro (v9.6.0).

Design invariants:
- 100% read-only on user media files and external catalogs.
- Strictly skips offline drives (`is_offline = 1`).
- Uses `win_long_path()` for all filesystem I/O while keeping unprefixed canonical paths
  as `HashCache` and `library.db` keys.
- Checks `cancel_event` before every file AND between streaming chunks so large videos
  never stall cancellation.
- Detects silent corruption (`suspected_bitrot`) whenever a file's computed `xxHash64`
  differs from its stored baseline while `(size, mtime_ns)` are unchanged.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable, Optional

import xxhash

from backend.hashing_utils import HashCache, get_hash_cache
from backend.library_store import LibraryStore
from utils.helpers import win_long_path

logger = logging.getLogger(__name__)

XXHASH_CACHE_ALGO = "full:xxHash"
_STREAM_CHUNK_BYTES = 262_144  # 256 KB streaming chunks


def compute_streaming_xxhash64(
    filepath: str,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[str]:
    """Computes `xxh64` hex digest in 256 KB chunks via `win_long_path()`. Returns `None` if cancelled."""
    lp = win_long_path(filepath)
    hasher = xxhash.xxh64()
    with open(lp, "rb") as fh:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return None
            chunk = fh.read(_STREAM_CHUNK_BYTES)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


class IntegrityScrubWorker:
    """Incremental background Bit-Rot & Archive Integrity verifier for `LibraryStore`."""

    def __init__(
        self,
        store: LibraryStore,
        hash_cache: Optional[HashCache] = None,
    ) -> None:
        self.store = store
        self.hash_cache = hash_cache

    def scrub(
        self,
        root_id: Optional[int] = None,
        only_unscrubbed: bool = False,
        max_files: Optional[int] = None,
        update_modified_baseline: bool = True,
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> dict[str, Any]:
        """Scrubs online library items, flagging bit-rot, zero-byte, and unreadable files."""
        t0 = time.monotonic()
        cache = self.hash_cache if self.hash_cache is not None else get_hash_cache()
        candidates = self.store.list_scrub_candidates(
            root_id=root_id,
            only_unscrubbed=only_unscrubbed,
            max_files=max_files,
        )
        total = len(candidates)
        processed = 0
        ok_cnt = 0
        bitrot_cnt = 0
        unreadable_cnt = 0
        zero_cnt = 0
        modified_cnt = 0
        baselined_cnt = 0
        cancelled = False
        issues: list[dict[str, Any]] = []

        pending_db: list[dict[str, Any]] = []
        pending_cache: list[tuple[str, int, int, str, str]] = []

        def _flush_batches() -> None:
            nonlocal pending_db, pending_cache
            if pending_db:
                self.store.update_integrity_batch(pending_db)
                pending_db = []
            if pending_cache and cache is not None:
                try:
                    cache.set_many(pending_cache)
                except Exception as exc:
                    logger.debug("Integrity scrub HashCache write skipped: %s", exc)
                pending_cache = []

        def _emit() -> None:
            if progress_cb is None:
                return
            try:
                progress_cb(
                    {
                        "processed": processed,
                        "total": total,
                        "ok": ok_cnt,
                        "suspected_bitrot": bitrot_cnt,
                        "unreadable": unreadable_cnt,
                        "zero_byte": zero_cnt,
                        "modified": modified_cnt,
                        "baselined": baselined_cnt,
                    }
                )
            except Exception as exc:
                logger.debug("Integrity scrub progress callback error: %s", exc)

        _emit()

        for cand in candidates:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break

            mid = int(cand["id"])
            cpath = str(cand["canonical_path"])
            lp = win_long_path(cpath)
            now_ts = time.time()

            # 1. Stat file via win_long_path
            try:
                st = os.stat(lp)
            except OSError:
                unreadable_cnt += 1
                processed += 1
                pending_db.append(
                    {
                        "id": mid,
                        "integrity_status": "unreadable",
                        "last_scrubbed_at": now_ts,
                        "update_baseline": False,
                    }
                )
                issues.append({"id": mid, "path": cpath, "status": "unreadable", "size": 0})
                if len(pending_db) >= 64:
                    _flush_batches()
                _emit()
                continue

            cur_size = int(st.st_size)
            cur_mtime_ns = int(st.st_mtime_ns)

            # 2. Zero-byte check
            if cur_size <= 0:
                zero_cnt += 1
                processed += 1
                pending_db.append(
                    {
                        "id": mid,
                        "integrity_status": "zero_byte",
                        "last_scrubbed_at": now_ts,
                        "update_baseline": False,
                    }
                )
                issues.append({"id": mid, "path": cpath, "status": "zero_byte", "size": 0})
                if len(pending_db) >= 64:
                    _flush_batches()
                _emit()
                continue

            # 3. Compute streaming xxHash64
            try:
                new_hash = compute_streaming_xxhash64(cpath, cancel_event=cancel_event)
            except OSError:
                unreadable_cnt += 1
                processed += 1
                pending_db.append(
                    {
                        "id": mid,
                        "integrity_status": "unreadable",
                        "last_scrubbed_at": now_ts,
                        "update_baseline": False,
                    }
                )
                issues.append({"id": mid, "path": cpath, "status": "unreadable", "size": cur_size})
                if len(pending_db) >= 64:
                    _flush_batches()
                _emit()
                continue

            if new_hash is None:
                cancelled = True
                break

            # 4. Resolve baseline hash from media_items first, else HashCache (`full:xxHash` / `xxhash`)
            stored_hash = str(cand.get("xxhash") or "").strip()
            stored_size = cand.get("xxhash_size")
            stored_mtime_ns = cand.get("xxhash_mtime_ns")

            if not stored_hash and cache is not None:
                try:
                    cached = cache.get(cpath, cur_size, cur_mtime_ns, XXHASH_CACHE_ALGO)
                    if not cached:
                        cached = cache.get(cpath, cur_size, cur_mtime_ns, "xxhash")
                    if isinstance(cached, str) and cached.strip():
                        stored_hash = cached.strip()
                        stored_size = cur_size
                        stored_mtime_ns = cur_mtime_ns
                except Exception:
                    pass

            if not stored_hash:
                # First-time baseline creation
                ok_cnt += 1
                baselined_cnt += 1
                pending_db.append(
                    {
                        "id": mid,
                        "integrity_status": "ok",
                        "last_scrubbed_at": now_ts,
                        "update_baseline": True,
                        "xxhash": new_hash,
                        "xxhash_size": cur_size,
                        "xxhash_mtime_ns": cur_mtime_ns,
                    }
                )
                pending_cache.append((cpath, cur_size, cur_mtime_ns, XXHASH_CACHE_ALGO, new_hash))
            elif new_hash == stored_hash:
                ok_cnt += 1
                # Ensure baseline metadata is synced to media_items
                needs_sync = (not cand.get("xxhash")) or stored_size != cur_size or stored_mtime_ns != cur_mtime_ns
                pending_db.append(
                    {
                        "id": mid,
                        "integrity_status": "ok",
                        "last_scrubbed_at": now_ts,
                        "update_baseline": needs_sync,
                        "xxhash": new_hash,
                        "xxhash_size": cur_size,
                        "xxhash_mtime_ns": cur_mtime_ns,
                    }
                )
            else:
                # Hash changed! Check whether (size, mtime_ns) are identical -> SILENT BIT-ROT!
                same_size = stored_size is not None and int(stored_size) == cur_size
                same_mtime = stored_mtime_ns is not None and int(stored_mtime_ns) == cur_mtime_ns
                if same_size and same_mtime:
                    bitrot_cnt += 1
                    pending_db.append(
                        {
                            "id": mid,
                            "integrity_status": "suspected_bitrot",
                            "last_scrubbed_at": now_ts,
                            "update_baseline": False,
                        }
                    )
                    issues.append(
                        {
                            "id": mid,
                            "path": cpath,
                            "status": "suspected_bitrot",
                            "size": cur_size,
                            "expected_hash": stored_hash,
                            "actual_hash": new_hash,
                        }
                    )
                    logger.warning(
                        "SUSPECTED BIT-ROT detected for %s (size=%d, mtime_ns=%d unchanged, hash %s != %s)",
                        cpath,
                        cur_size,
                        cur_mtime_ns,
                        new_hash,
                        stored_hash,
                    )
                else:
                    # Legitimate user edit (size or mtime changed)
                    modified_cnt += 1
                    pending_db.append(
                        {
                            "id": mid,
                            "integrity_status": "modified",
                            "last_scrubbed_at": now_ts,
                            "update_baseline": bool(update_modified_baseline),
                            "xxhash": new_hash,
                            "xxhash_size": cur_size,
                            "xxhash_mtime_ns": cur_mtime_ns,
                        }
                    )
                    if update_modified_baseline:
                        pending_cache.append((cpath, cur_size, cur_mtime_ns, XXHASH_CACHE_ALGO, new_hash))

            processed += 1
            if len(pending_db) >= 64:
                _flush_batches()
                if processed % 1000 < 64:
                    try:
                        self.store.checkpoint_wal("PASSIVE")
                    except Exception:
                        pass
            if processed % 10 == 0 or processed == total:
                _emit()

        _flush_batches()
        if processed >= 250:
            try:
                self.store.checkpoint_wal("PASSIVE")
            except Exception:
                pass
        _emit()

        duration_sec = round(max(0.0, time.monotonic() - t0), 3)
        summary = {
            "processed": processed,
            "total": total,
            "ok": ok_cnt,
            "suspected_bitrot": bitrot_cnt,
            "unreadable": unreadable_cnt,
            "zero_byte": zero_cnt,
            "modified": modified_cnt,
            "baselined": baselined_cnt,
            "issues": issues[:200],
            "cancelled": cancelled,
            "duration_sec": duration_sec,
        }
        logger.info("Integrity scrub finished: %s", {k: v for k, v in summary.items() if k != "issues"})
        return summary


__all__ = [
    "XXHASH_CACHE_ALGO",
    "IntegrityScrubWorker",
    "compute_streaming_xxhash64",
]
