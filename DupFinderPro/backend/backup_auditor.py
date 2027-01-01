"""Offline 3-2-1 Backup & Redundancy Auditor for DupFinder Pro (v9.10.0).

Design invariants:
- Zero heavy imports at module load (stdlib only).
- Strictly read-only on user media files and external catalogs.
- Uses persisted Windows volume serial numbers (`vol:<HEX>`) when available so
  reassigned external drive letters never produce false redundancy or false SPOFs.
- Counts offline backup drives (`is_offline = 1`) as valid redundancy copies,
  while strictly excluding corrupt copies (`suspected_bitrot`, `unreadable`, `zero_byte`).
"""

from __future__ import annotations

from contextlib import closing
import ctypes
import logging
import os
import sys
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from backend.hashing_utils import HashCache
    from backend.library_store import LibraryStore

logger = logging.getLogger(__name__)

CORRUPT_INTEGRITY_STATUSES = ("suspected_bitrot", "unreadable", "zero_byte")
_VALID_SCOPES = frozenset({"important", "winners", "rated", "all"})


def resolve_drive_key(path: str) -> str:
    """Extracts a normalized drive or UNC share key from a file or directory path."""
    raw = str(path or "").strip()
    if not raw:
        return ""

    # Strip Windows extended-length prefixes (\\?\UNC\... or \\?\...)
    if raw.lower().startswith("\\\\?\\unc\\"):
        raw = "\\\\" + raw[8:]
    elif raw.startswith("\\\\?\\"):
        raw = raw[4:]

    # Windows UNC share (\\server\share\... or //server/share/...)
    if raw.startswith("\\\\") or raw.startswith("//"):
        norm_unc = raw.replace("/", "\\").lstrip("\\")
        parts = [p for p in norm_unc.split("\\") if p]
        if len(parts) >= 2:
            return f"\\\\{parts[0]}\\{parts[1]}"
        if len(parts) == 1:
            return f"\\\\{parts[0]}"
        return "\\\\"

    # Windows local drive letter (e.g. D:\Photos\...)
    if len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha():
        return f"{raw[0].upper()}:"

    # POSIX path — distinguish external mount points (/media/<user>/<vol>, /run/media/<user>/<vol>, /mnt/<vol>, /Volumes/<vol>)
    posix_norm = raw.replace("\\", "/")
    parts = [p for p in posix_norm.split("/") if p]
    if len(parts) >= 3 and parts[0] == "media":
        return f"mount:/media/{parts[1]}/{parts[2]}"
    if len(parts) >= 4 and parts[0] == "run" and parts[1] == "media":
        return f"mount:/run/media/{parts[2]}/{parts[3]}"
    if len(parts) >= 2 and parts[0] in ("mnt", "Volumes"):
        return f"mount:/{parts[0]}/{parts[1]}"
    return "/"


def get_windows_volume_serial(path: str) -> str:
    """Returns the 8-char uppercase hex Windows volume serial for a local drive, else ''."""
    if os.name != "nt":
        return ""
    drive = resolve_drive_key(path)
    if (
        not drive
        or drive.startswith("\\\\")
        or len(drive) != 2
        or drive[1] != ":"
        or not drive[0].isalpha()
    ):
        return ""
    try:
        serial = ctypes.c_uint32(0)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            f"{drive}\\",
            None,
            0,
            ctypes.byref(serial),
            None,
            None,
            None,
            0,
        )
        if ok and serial.value != 0:
            return f"{serial.value:08X}"
    except Exception as exc:
        logger.debug("GetVolumeInformationW failed for %s: %s", drive, exc)
    return ""


def get_posix_device_id(path: str) -> str:
    """Returns a persistent Linux filesystem UUID (or POSIX `st_dev` hex) for an online path."""
    if os.name == "nt":
        return ""
    raw = str(path or "").strip()
    if not raw:
        return ""
    if sys.platform.startswith("linux"):
        try:
            from utils.linux_platform import get_linux_volume_id

            vol_id = get_linux_volume_id(raw)
            if vol_id:
                return vol_id
        except Exception:
            pass
    try:
        st = os.stat(raw)
        if st.st_dev:
            return f"{int(st.st_dev):x}"
    except OSError:
        pass
    return ""


def resolve_physical_drive_id(path: str, volume_serial: str = "") -> str:
    """Resolves a stable physical storage identifier (`vol:`, `unc:`, `dev:`, `mount:`, or `drive:`)."""
    clean_serial = str(volume_serial or "").strip()
    if clean_serial:
        return f"vol:{clean_serial.upper()}"
    drive_key = resolve_drive_key(path)
    if drive_key.startswith("\\\\"):
        return f"unc:{drive_key.lower()}"
    if os.name != "nt":
        dev_id = get_posix_device_id(path)
        if dev_id:
            return f"dev:{dev_id}"
    if drive_key.startswith("mount:"):
        return drive_key.lower()
    return f"drive:{drive_key.upper()}"


def _fallback_lookup_hash_cache(
    hash_cache: Any,
    missing_rows: list[tuple[str, int]],
) -> dict[str, str]:
    """Optional fallback lookup for items missing `xxhash` in `media_items`."""
    if hash_cache is None or not missing_rows:
        return {}
    found: dict[str, str] = {}

    get_hash_fn = getattr(hash_cache, "get_hash", None)
    if callable(get_hash_fn):
        for cpath, _size in missing_rows:
            try:
                val = get_hash_fn(cpath, "full:xxHash")
                if isinstance(val, str) and val.strip():
                    found[cpath] = val.strip()
            except Exception:
                continue
        return found

    # Batch-read directly from HashCache SQLite connection if available
    if getattr(hash_cache, "enabled", False) and getattr(hash_cache, "_conn", None) is not None:
        lock = getattr(hash_cache, "_lock", None)
        conn = getattr(hash_cache, "_conn", None)
        if conn is None:
            return found
        size_by_path = {cpath: sz for cpath, sz in missing_rows}
        unique_paths = list(size_by_path.keys())
        try:
            for start in range(0, len(unique_paths), 400):
                chunk = unique_paths[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                sql = (
                    "SELECT path, size, hash_value FROM file_hashes "
                    f"WHERE algo = 'full:xxHash' AND path IN ({placeholders})"  # nosec B608
                )
                if lock is not None:
                    with lock:
                        rows = conn.execute(sql, chunk).fetchall()
                else:
                    rows = conn.execute(sql, chunk).fetchall()
                for r_path, r_size, r_val in rows:
                    rp = str(r_path)
                    if (
                        isinstance(r_val, str)
                        and r_val.strip()
                        and int(r_size) == size_by_path.get(rp)
                    ):
                        found[rp] = r_val.strip()
        except Exception as exc:
            logger.debug("Backup auditor HashCache fallback skipped: %s", exc)
    return found


def audit_backup_redundancy(
    store: LibraryStore,
    *,
    scope: str = "important",
    min_rating: int = 4,
    root_id: Optional[int] = None,
    include_offline: bool = True,
    limit: int = 100,
    offset: int = 0,
    hash_cache: Optional[HashCache] = None,
    catalog_important_paths: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Audits 3-2-1 physical-drive redundancy across online and offline library roots."""
    clean_scope = str(scope or "important").strip().lower()
    if clean_scope not in _VALID_SCOPES:
        clean_scope = "important"
    eff_min_rating = max(1, min(5, int(min_rating)))
    eff_limit = max(1, min(1000, int(limit)))
    eff_offset = max(0, int(offset))
    target_root_id = int(root_id) if root_id is not None else None

    roots = store.list_roots()
    root_map: dict[int, dict[str, Any]] = {}
    drive_stats: dict[str, dict[str, Any]] = {}

    for r in roots:
        rid = int(r["id"])
        rpath = str(r.get("path") or "")
        label = str(r.get("label") or "")
        is_off = bool(r.get("is_offline"))
        vserial = str(r.get("volume_serial") or "").strip().upper()
        dkey = resolve_drive_key(rpath)
        pid = resolve_physical_drive_id(rpath, vserial)
        root_map[rid] = {
            "root_path": rpath,
            "label": label,
            "is_offline": is_off,
            "volume_serial": vserial,
            "drive_key": dkey,
            "physical_id": pid,
        }
        dstat = drive_stats.get(pid)
        if dstat is None:
            drive_stats[pid] = {
                "drive_key": dkey,
                "physical_id": pid,
                "volume_serial": vserial,
                "label": label or dkey,
                "is_offline": is_off,
                "file_count": 0,
                "total_bytes": 0,
                "root_ids": [rid],
            }
        else:
            if rid not in dstat["root_ids"]:
                dstat["root_ids"].append(rid)
            # Physical drive is online if any root on it is online
            if not is_off:
                dstat["is_offline"] = False
            if not dstat["volume_serial"] and vserial:
                dstat["volume_serial"] = vserial

    def _resolve_root_info(rid: int, cpath: str = "", is_off: bool = False) -> dict[str, Any]:
        rinfo = root_map.get(rid)
        if rinfo is not None:
            return rinfo
        dkey = resolve_drive_key(cpath)
        pid = resolve_physical_drive_id(cpath)
        rinfo = {
            "root_path": "",
            "label": dkey,
            "is_offline": is_off,
            "volume_serial": "",
            "drive_key": dkey,
            "physical_id": pid,
        }
        if pid not in drive_stats:
            drive_stats[pid] = {
                "drive_key": dkey,
                "physical_id": pid,
                "volume_serial": "",
                "label": dkey,
                "is_offline": is_off,
                "file_count": 0,
                "total_bytes": 0,
                "root_ids": [rid],
            }
        return rinfo

    # Map xxhash -> first physical_id (str), upgraded to "__MULTI__" on 2nd distinct physical drive
    hash_to_drive_state: dict[str, str] = {}
    _MULTI_DRIVE = "__MULTI__"
    cache_hashes: dict[str, str] = {}
    corrupt_set = frozenset(CORRUPT_INTEGRITY_STATUSES)

    # Read-only WAL queries run without acquiring store._lock so concurrent UI reads never block
    with closing(store._connect()) as conn:
        # 1. Per-root file counts & byte totals directly in SQL
        for r_agg in conn.execute(
            "SELECT root_id, COUNT(*), COALESCE(SUM(size), 0) FROM media_items GROUP BY root_id"
        ).fetchall():
            rid = int(r_agg[0])
            cnt = int(r_agg[1] or 0)
            tot_bytes = int(r_agg[2] or 0)
            rinfo = root_map.get(rid)
            if rinfo is None:
                sample = conn.execute(
                    "SELECT canonical_path, is_offline FROM media_items WHERE root_id = ? LIMIT 1",
                    (rid,),
                ).fetchone()
                sample_path = str(sample[0] or "") if sample else ""
                sample_off = bool(sample[1]) if sample else False
                rinfo = _resolve_root_info(rid, sample_path, sample_off)
            dstat = drive_stats[str(rinfo["physical_id"])]
            dstat["file_count"] += cnt
            dstat["total_bytes"] += tot_bytes

        # 2. Fetch winner & manual-album sets once
        winner_rows = conn.execute(
            "SELECT canonical_path FROM survey_marks WHERE mark = 'winner'"
        ).fetchall()
        album_rows = conn.execute(
            """
            SELECT DISTINCT ci.canonical_path
            FROM collection_items ci
            JOIN collections c ON c.id = ci.collection_id
            WHERE c.kind = 'manual'
            """
        ).fetchall()

        winner_norm_set: set[str] = {
            os.path.normcase(os.path.normpath(str(r[0])))
            for r in winner_rows
            if r[0]
        }
        album_norm_set: set[str] = {
            os.path.normcase(os.path.normpath(str(r[0])))
            for r in album_rows
            if r[0]
        }
        catalog_norm_set: set[str] = {
            os.path.normcase(os.path.normpath(str(p)))
            for p in (catalog_important_paths or set())
            if isinstance(p, str) and p.strip()
        }

        # 3. Pass 1: Stream global xxhash -> valid physical drives from covering partial index
        cur_hash = conn.execute(
            "SELECT xxhash, root_id, integrity_status FROM media_items WHERE xxhash != ''"
        )
        while True:
            batch = cur_hash.fetchmany(4096)
            if not batch:
                break
            for xxh_raw, rid_raw, status_raw in batch:
                status = str(status_raw or "").strip().lower()
                if status in corrupt_set:
                    continue
                xxh = str(xxh_raw or "").strip()
                if not xxh:
                    continue
                rid = int(rid_raw)
                rinfo = root_map.get(rid)
                pid = str(rinfo["physical_id"]) if rinfo is not None else f"root:{rid}"
                prev_pid = hash_to_drive_state.get(xxh)
                if prev_pid is None:
                    hash_to_drive_state[xxh] = pid
                elif prev_pid != pid and prev_pid != _MULTI_DRIVE:
                    hash_to_drive_state[xxh] = _MULTI_DRIVE

        # Optional HashCache fallback ONLY for rows with empty xxhash
        if hash_cache is not None:
            cur_missing = conn.execute(
                "SELECT canonical_path, root_id, size, integrity_status, is_offline "
                "FROM media_items WHERE xxhash = '' OR xxhash IS NULL"
            )
            while True:
                batch = cur_missing.fetchmany(4096)
                if not batch:
                    break
                missing_pairs = [
                    (str(r[0]), int(r[2] or 0))
                    for r in batch
                    if r[0]
                ]
                if not missing_pairs:
                    continue
                chunk_found = _fallback_lookup_hash_cache(hash_cache, missing_pairs)
                if not chunk_found:
                    continue
                cache_hashes.update(chunk_found)
                for cpath_raw, rid_raw, _sz, status_raw, is_off_raw in batch:
                    cpath = str(cpath_raw or "")
                    xxh = chunk_found.get(cpath, "")
                    if not xxh:
                        continue
                    status = str(status_raw or "").strip().lower()
                    if status in corrupt_set:
                        continue
                    rinfo = _resolve_root_info(int(rid_raw), cpath, bool(is_off_raw))
                    pid = str(rinfo["physical_id"])
                    prev_pid = hash_to_drive_state.get(xxh)
                    if prev_pid is None:
                        hash_to_drive_state[xxh] = pid
                    elif prev_pid != pid and prev_pid != _MULTI_DRIVE:
                        hash_to_drive_state[xxh] = _MULTI_DRIVE

        # 4. Pass 2: SQL-filtered streaming classification for target scope
        total_checked = 0
        redundant_count = 0
        redundant_bytes = 0
        spof_count = 0
        spof_bytes = 0
        unhashed_count = 0
        all_spof: list[dict[str, Any]] = []

        base_where: list[str] = []
        base_params: list[Any] = []
        if target_root_id is not None:
            base_where.append("m.root_id = ?")
            base_params.append(target_root_id)
        if not include_offline:
            base_where.append("m.is_offline = 0")

        seen_mids: set[int] = set()

        def _iter_pass2_rows():
            select_cols = (
                "SELECT m.id, m.canonical_path, m.filename, m.root_id, m.size, m.exif_ts, "
                "m.xmp_rating, m.is_offline, m.integrity_status, m.xxhash FROM media_items m"
            )
            if clean_scope == "all":
                w_sql = f" WHERE {' AND '.join(base_where)}" if base_where else ""
                cur = conn.execute(f"{select_cols}{w_sql}", base_params)  # nosec B608 - strictly parameterized
                while True:
                    b = cur.fetchmany(4096)
                    if not b:
                        break
                    yield from b
                return

            if clean_scope == "rated":
                w_clauses = [*base_where, "m.xmp_rating >= ?"]
                cur = conn.execute(
                    f"{select_cols} WHERE {' AND '.join(w_clauses)}",  # nosec B608 - strictly parameterized
                    [*base_params, eff_min_rating],
                )
                while True:
                    b = cur.fetchmany(4096)
                    if not b:
                        break
                    yield from b
                return

            def _iter_by_paths(raw_paths: list[str]):
                chunk_size = 400
                for idx in range(0, len(raw_paths), chunk_size):
                    chunk = raw_paths[idx : idx + chunk_size]
                    if not chunk:
                        continue
                    placeholders = ",".join("?" for _ in chunk)
                    w_clauses = [*base_where, f"m.canonical_path COLLATE NOCASE IN ({placeholders})"]
                    cur_c = conn.execute(
                        f"{select_cols} WHERE {' AND '.join(w_clauses)}",  # nosec B608 - strictly parameterized
                        [*base_params, *chunk],
                    )
                    yield from cur_c.fetchall()

            if clean_scope == "winners":
                win_paths = [str(r[0]) for r in winner_rows if r and r[0]]
                if win_paths:
                    yield from _iter_by_paths(win_paths)
                return

            # clean_scope == "important": fast indexed scan for rated + indexed chunk lookups for winners/albums/catalog
            w_rated = [*base_where, "m.xmp_rating >= ?"]
            cur_r = conn.execute(
                f"{select_cols} WHERE {' AND '.join(w_rated)}",  # nosec B608 - strictly parameterized
                [*base_params, eff_min_rating],
            )
            while True:
                b = cur_r.fetchmany(4096)
                if not b:
                    break
                yield from b

            extra_raw: list[str] = []
            seen_extra: set[str] = set()
            for p_src in (
                *(str(r[0]) for r in winner_rows if r and r[0]),
                *(str(r[0]) for r in album_rows if r and r[0]),
                *(str(p) for p in (catalog_important_paths or ()) if isinstance(p, str) and p.strip()),
            ):
                np_k = os.path.normcase(os.path.normpath(p_src))
                if np_k not in seen_extra:
                    seen_extra.add(np_k)
                    extra_raw.append(p_src)
            if extra_raw:
                yield from _iter_by_paths(extra_raw)

        for r in _iter_pass2_rows():
            mid = int(r[0])
            if mid in seen_mids:
                continue
            seen_mids.add(mid)
            cpath = str(r[1] or "")
            fname = str(r[2] or os.path.basename(cpath))
            rid = int(r[3])
            size = int(r[4] or 0)
            exif_ts = float(r[5]) if r[5] is not None else None
            rating = int(r[6]) if r[6] is not None else None
            is_off = bool(r[7])
            status = str(r[8] or "").strip().lower()
            xxh = str(r[9] or "").strip() or cache_hashes.get(cpath, "")

            norm_p = os.path.normcase(os.path.normpath(cpath))
            is_winner = norm_p in winner_norm_set
            in_manual_album = norm_p in album_norm_set
            is_catalog_pick = norm_p in catalog_norm_set
            has_high_rating = rating is not None and rating >= eff_min_rating

            if clean_scope == "important":
                if not (has_high_rating or is_winner or in_manual_album or is_catalog_pick):
                    continue
            elif clean_scope == "winners":
                if not is_winner:
                    continue
            elif clean_scope == "rated":
                if not has_high_rating:
                    continue

            total_checked += 1
            if not xxh:
                unhashed_count += 1
                continue

            if hash_to_drive_state.get(xxh) == _MULTI_DRIVE:
                redundant_count += 1
                redundant_bytes += size
            else:
                spof_count += 1
                spof_bytes += size
                reason_badges: list[str] = []
                if is_winner:
                    reason_badges.append("★ Winner")
                if has_high_rating:
                    reason_badges.append(f"{rating}★")
                if in_manual_album:
                    reason_badges.append("Album")
                if is_catalog_pick:
                    reason_badges.append("Catalog Pick")
                if status in corrupt_set:
                    reason_badges.append("Corrupt Copy")

                rinfo = _resolve_root_info(rid, cpath, is_off)
                all_spof.append(
                    {
                        "id": mid,
                        "canonical_path": cpath,
                        "path": cpath,
                        "filename": fname,
                        "root_id": rid,
                        "size": size,
                        "exif_ts": exif_ts,
                        "xmp_rating": rating,
                        "is_offline": is_off,
                        "integrity_status": status,
                        "xxhash": xxh,
                        "drive_key": rinfo["drive_key"],
                        "physical_id": str(rinfo["physical_id"]),
                        "drive_label": rinfo["label"] or rinfo["drive_key"],
                        "valid_drive_count": 1 if hash_to_drive_state.get(xxh) is not None else 0,
                        "is_winner": is_winner,
                        "in_manual_album": in_manual_album,
                        "is_catalog_pick": is_catalog_pick,
                        "reason_badges": reason_badges,
                    }
                )

    # Sort SPOF items: is_winner desc, xmp_rating desc, size desc, canonical_path asc
    all_spof.sort(
        key=lambda it: (
            0 if it["is_winner"] else 1,
            -(it["xmp_rating"] if it["xmp_rating"] is not None else -1),
            -int(it["size"]),
            str(it["canonical_path"]).lower(),
        )
    )
    paged_spof = all_spof[eff_offset : eff_offset + eff_limit]

    drives = sorted(
        drive_stats.values(),
        key=lambda d: (-int(d["total_bytes"]), str(d["drive_key"])),
    )

    return {
        "scope": clean_scope,
        "min_rating": eff_min_rating,
        "summary": {
            "total_checked": total_checked,
            "redundant_count": redundant_count,
            "redundant_bytes": redundant_bytes,
            "spof_count": spof_count,
            "spof_bytes": spof_bytes,
            "unhashed_count": unhashed_count,
            "drives": drives,
        },
        "total_spof": len(all_spof),
        "spof_items": paged_spof,
    }


def register_backup_copies_in_library(
    store: LibraryStore,
    target_dir: str,
    source_to_dest: list[tuple[str, str]],
) -> int:
    """Registers newly copied backup files in `LibraryStore` carrying over source `xxhash` baselines."""
    if not target_dir or not source_to_dest:
        return 0

    from utils.helpers import win_long_path

    serial = get_windows_volume_serial(target_dir)

    # Lookup source metadata & xxhash baselines in batches
    norm_sources = list(
        {
            os.path.normpath(os.path.abspath(str(src).strip()))
            for src, _dest in source_to_dest
            if src
        }
    )
    src_meta_by_norm: dict[str, dict[str, Any]] = {}
    if norm_sources:
        with store._lock:
            conn = store._connect()
            try:
                for start in range(0, len(norm_sources), 400):
                    chunk = norm_sources[start : start + 400]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = conn.execute(
                        f"""
                        SELECT canonical_path, media_type, size, mtime, xxhash, xxhash_size, xxhash_mtime_ns
                        FROM media_items
                        WHERE canonical_path COLLATE NOCASE IN ({placeholders})
                        """,  # nosec B608 - strictly '?' placeholders
                        chunk,
                    ).fetchall()
                    for r in rows:
                        cp = str(r["canonical_path"] or "")
                        if cp:
                            src_meta_by_norm[os.path.normcase(os.path.normpath(cp))] = {
                                "media_type": str(r["media_type"] or "image"),
                                "size": int(r["size"] or 0),
                                "mtime": float(r["mtime"] or 0.0),
                                "xxhash": str(r["xxhash"] or "").strip(),
                                "xxhash_size": r["xxhash_size"],
                                "xxhash_mtime_ns": r["xxhash_mtime_ns"],
                            }
            finally:
                conn.close()

    copied_items: list[dict[str, Any]] = []
    for src_path, dest_path in source_to_dest:
        if not dest_path:
            continue
        dest_canon = os.path.normpath(os.path.abspath(str(dest_path).strip()))
        src_canon = os.path.normpath(os.path.abspath(str(src_path).strip())) if src_path else ""
        smeta = src_meta_by_norm.get(os.path.normcase(src_canon), {}) if src_canon else {}

        dest_size = int(smeta.get("size") or 0)
        dest_mtime = float(smeta.get("mtime") or 0.0)
        dest_mtime_ns: Optional[int] = smeta.get("xxhash_mtime_ns")
        try:
            st = os.stat(win_long_path(dest_canon))
            dest_size = int(st.st_size)
            dest_mtime = float(st.st_mtime)
            dest_mtime_ns = int(st.st_mtime_ns)
        except OSError:
            pass

        xxh = str(smeta.get("xxhash") or "").strip()
        copied_items.append(
            {
                "canonical_path": dest_canon,
                "filename": os.path.basename(dest_canon),
                "ext": os.path.splitext(dest_canon)[1].lower(),
                "media_type": str(smeta.get("media_type") or "image"),
                "size": dest_size,
                "mtime": dest_mtime,
                "xxhash": xxh,
                "xxhash_size": dest_size if xxh else None,
                "xxhash_mtime_ns": dest_mtime_ns if xxh else None,
                "integrity_status": "ok",
            }
        )

    return store.register_backup_target_items(
        target_dir,
        copied_items,
        volume_serial=serial,
    )


DEFAULT_SIDECAR_EXTS: tuple[str, ...] = (".xmp", ".pp3", ".arp", ".dop", ".cos")


def _sha256_file_small(path: str, max_bytes: int = 16 * 1024 * 1024) -> Optional[str]:
    import hashlib
    from utils.helpers import win_long_path

    lp = win_long_path(path)
    try:
        st = os.stat(lp)
        if st.st_size > max_bytes:
            return None
        h = hashlib.sha256()
        with open(lp, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _collect_sidecars_rel(
    root_dir: str, ext_set: frozenset[str]
) -> dict[str, dict[str, Any]]:
    from utils.helpers import win_long_path

    out: dict[str, dict[str, Any]] = {}
    root_abs = os.path.normpath(os.path.abspath(root_dir))
    for dp, _dns, fns in os.walk(win_long_path(root_abs)):
        for fn in fns:
            ext = os.path.splitext(fn)[1].lower()
            if ext not in ext_set:
                continue
            full_p = os.path.join(dp, fn)
            rel_raw = os.path.relpath(full_p, win_long_path(root_abs))
            rel_key = rel_raw.replace("\\", "/").lower()
            try:
                st = os.stat(full_p)
                out[rel_key] = {
                    "rel_path": rel_raw.replace("\\", "/"),
                    "full_path": os.path.normpath(os.path.join(root_abs, rel_raw)),
                    "ext": ext,
                    "size": int(st.st_size),
                    "mtime": float(st.st_mtime),
                }
            except OSError:
                continue
    return out


def audit_sidecar_drift(
    primary_dir: str,
    backup_dir: str,
    *,
    sidecar_exts: tuple[str, ...] = DEFAULT_SIDECAR_EXTS,
    mtime_tolerance_s: float = 2.0,
    limit: int = 500,
) -> dict[str, Any]:
    """Read-only Primary vs. Backup sidecar & metadata drift diff engine (v9.24.0).

    Detects:
    - `missing_in_backup`: sidecar exists in Primary, missing in Backup.
    - `missing_in_primary`: sidecar exists only in Backup.
    - `primary_newer`: Primary & Backup differ in content and Primary has newer mtime.
    - `backup_newer`: Primary & Backup differ in content and Backup has newer mtime.
    - `content_mismatch`: Primary & Backup differ in content with similar mtime.
    - `in_sync`: identical SHA-256 content in both trees.
    """
    p_dir = os.path.normpath(os.path.abspath(str(primary_dir or "").strip()))
    b_dir = os.path.normpath(os.path.abspath(str(backup_dir or "").strip()))
    if not p_dir or not os.path.isdir(p_dir):
        raise ValueError(f"Primary directory not found: {primary_dir}")
    if not b_dir or not os.path.isdir(b_dir):
        raise ValueError(f"Backup directory not found: {backup_dir}")
    if os.path.normcase(p_dir) == os.path.normcase(b_dir):
        raise ValueError("Primary and Backup directories must be different.")

    ext_set = frozenset(e.lower() if e.startswith(".") else f".{e.lower()}" for e in sidecar_exts)
    safe_limit = max(1, min(5000, int(limit or 500)))

    prim_map = _collect_sidecars_rel(p_dir, ext_set)
    back_map = _collect_sidecars_rel(b_dir, ext_set)
    all_keys = sorted(set(prim_map.keys()) | set(back_map.keys()))

    counts: dict[str, int] = {
        "in_sync": 0,
        "missing_in_backup": 0,
        "missing_in_primary": 0,
        "primary_newer": 0,
        "backup_newer": 0,
        "content_mismatch": 0,
    }
    drifted_items: list[dict[str, Any]] = []

    for key in all_keys:
        p_info = prim_map.get(key)
        b_info = back_map.get(key)

        if p_info is not None and b_info is None:
            status = "missing_in_backup"
        elif p_info is None and b_info is not None:
            status = "missing_in_primary"
        else:
            assert p_info is not None and b_info is not None
            h_p = _sha256_file_small(p_info["full_path"])
            h_b = _sha256_file_small(b_info["full_path"])
            if h_p is not None and h_p == h_b:
                status = "in_sync"
            else:
                dt = float(p_info["mtime"]) - float(b_info["mtime"])
                if dt > mtime_tolerance_s:
                    status = "primary_newer"
                elif dt < -mtime_tolerance_s:
                    status = "backup_newer"
                else:
                    status = "content_mismatch"

        counts[status] += 1
        if status != "in_sync" and len(drifted_items) < safe_limit:
            ref = p_info or b_info
            assert ref is not None
            drifted_items.append(
                {
                    "rel_path": ref["rel_path"],
                    "ext": ref["ext"],
                    "status": status,
                    "primary_path": p_info["full_path"] if p_info else None,
                    "backup_path": b_info["full_path"] if b_info else None,
                    "primary_mtime": p_info["mtime"] if p_info else None,
                    "backup_mtime": b_info["mtime"] if b_info else None,
                    "primary_size": p_info["size"] if p_info else None,
                    "backup_size": b_info["size"] if b_info else None,
                }
            )

    drifted_total = len(all_keys) - counts["in_sync"]
    return {
        "ok": True,
        "primary_dir": p_dir,
        "backup_dir": b_dir,
        "total_sidecars_checked": len(all_keys),
        "in_sync_count": counts["in_sync"],
        "missing_in_backup_count": counts["missing_in_backup"],
        "missing_in_primary_count": counts["missing_in_primary"],
        "primary_newer_count": counts["primary_newer"],
        "backup_newer_count": counts["backup_newer"],
        "content_mismatch_count": counts["content_mismatch"],
        "drifted_total": drifted_total,
        "items": drifted_items,
        "truncated": drifted_total > safe_limit,
    }


def _sha256_file_streaming(path: str) -> str:
    import hashlib
    from utils.helpers import win_long_path

    h = hashlib.sha256()
    with open(win_long_path(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def find_healthy_backup_for_corrupt(
    corrupt_path: str,
    expected_sha256: str,
    candidate_paths: list[str],
) -> Optional[dict[str, Any]]:
    """Finds the first online backup copy whose live SHA-256 matches `expected_sha256`."""
    from utils.helpers import win_long_path

    want = str(expected_sha256 or "").strip().lower()
    if len(want) != 64:
        return None
    corrupt_key = os.path.normcase(os.path.normpath(os.path.abspath(corrupt_path)))
    for raw_c in candidate_paths or []:
        if not isinstance(raw_c, str) or not raw_c.strip():
            continue
        c_norm = os.path.normpath(os.path.abspath(raw_c.strip()))
        if os.path.normcase(c_norm) == corrupt_key:
            continue
        if not os.path.isfile(win_long_path(c_norm)):
            continue
        try:
            got = _sha256_file_streaming(c_norm)
            if got.lower() == want:
                return {
                    "path": c_norm,
                    "sha256": got,
                    "size": int(os.path.getsize(win_long_path(c_norm))),
                }
        except OSError:
            continue
    return None


def repair_bitrot_from_backup(
    corrupt_path: str,
    healthy_backup_path: str,
    *,
    expected_sha256: Optional[str] = None,
    quarantine_dir: Optional[str] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Double-verified bit-rot restore from a healthy backup copy (v9.24.1).

    Invariants:
    - Healthy backup source is strictly read-only.
    - If `expected_sha256` is provided, the backup copy MUST match it byte-for-byte.
    - The damaged file is ALWAYS backed up into `quarantine_dir` before replacement.
    - The restored copy is written to a temp file, re-hashed (double-verified), and
      only then atomically swapped in via `os.replace()`.
    """
    import shutil
    import time
    import uuid
    from config import APP_DIR
    from utils.helpers import win_long_path

    c_norm = os.path.normpath(os.path.abspath(str(corrupt_path or "").strip()))
    b_norm = os.path.normpath(os.path.abspath(str(healthy_backup_path or "").strip()))
    if not c_norm or not os.path.isfile(win_long_path(c_norm)):
        raise ValueError(f"Corrupt target file not found: {corrupt_path}")
    if not b_norm or not os.path.isfile(win_long_path(b_norm)):
        raise ValueError(f"Healthy backup source not found: {healthy_backup_path}")
    if os.path.normcase(c_norm) == os.path.normcase(b_norm):
        raise ValueError("Corrupt target and healthy backup source must be different files.")

    backup_sha = _sha256_file_streaming(b_norm)
    want_sha = str(expected_sha256 or "").strip().lower()
    if want_sha and backup_sha.lower() != want_sha:
        raise ValueError(
            f"Healthy backup SHA-256 mismatch: expected {want_sha[:12]}…, got {backup_sha[:12]}…."
        )

    corrupt_sha = _sha256_file_streaming(c_norm)
    backup_size = int(os.path.getsize(win_long_path(b_norm)))
    corrupt_size = int(os.path.getsize(win_long_path(c_norm)))

    q_root = os.path.normpath(
        os.path.abspath(quarantine_dir or os.path.join(APP_DIR, "bitrot_quarantine"))
    )
    ts_tag = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
    q_name = f"{os.path.basename(c_norm)}.corrupt.{ts_tag}.{uuid.uuid4().hex[:6]}"
    q_path = os.path.join(q_root, q_name)

    if corrupt_sha.lower() == backup_sha.lower():
        return {
            "ok": True,
            "dry_run": bool(dry_run),
            "already_healthy": True,
            "repaired": False,
            "corrupt_path": c_norm,
            "healthy_backup_path": b_norm,
            "verified_sha256": backup_sha,
            "quarantine_path": None,
        }

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "already_healthy": False,
            "repaired": False,
            "corrupt_path": c_norm,
            "healthy_backup_path": b_norm,
            "corrupt_sha256": corrupt_sha,
            "verified_sha256": backup_sha,
            "corrupt_size": corrupt_size,
            "backup_size": backup_size,
            "planned_quarantine_path": q_path,
        }

    # 1. Preserve damaged file in quarantine first
    os.makedirs(win_long_path(q_root), exist_ok=True)
    shutil.copy2(win_long_path(c_norm), win_long_path(q_path))
    if not os.path.isfile(win_long_path(q_path)):
        raise OSError("Failed to verify quarantine copy before bit-rot repair.")

    # 2. Write healthy backup to temp file next to target & double-verify SHA-256
    target_dir = os.path.dirname(c_norm) or "."
    tmp_restore = os.path.join(target_dir, f".glassbox_repair_{uuid.uuid4().hex[:10]}.tmp")
    try:
        shutil.copy2(win_long_path(b_norm), win_long_path(tmp_restore))
        restored_sha = _sha256_file_streaming(tmp_restore)
        if restored_sha.lower() != backup_sha.lower():
            raise OSError("Post-copy SHA-256 verification failed during bit-rot repair.")
        os.replace(win_long_path(tmp_restore), win_long_path(c_norm))
    except Exception:
        if os.path.isfile(win_long_path(tmp_restore)):
            try:
                os.remove(win_long_path(tmp_restore))
            except OSError:
                pass
        raise

    return {
        "ok": True,
        "dry_run": False,
        "already_healthy": False,
        "repaired": True,
        "corrupt_path": c_norm,
        "healthy_backup_path": b_norm,
        "corrupt_sha256": corrupt_sha,
        "verified_sha256": backup_sha,
        "quarantine_path": q_path,
        "size": backup_size,
    }


def render_archive_health_report_html(
    *,
    integrity_summary: Optional[dict[str, Any]] = None,
    backup_audit: Optional[dict[str, Any]] = None,
    sidecar_diff: Optional[dict[str, Any]] = None,
    app_version: str = "",
) -> str:
    """Renders a self-contained, offline, print-ready Archive Health & 3-2-1 Compliance HTML report (v9.24.2)."""
    from datetime import datetime, timezone
    import html as _html

    esc = _html.escape
    integ = integrity_summary or {}
    backup = backup_audit or {}
    bsum = backup.get("summary") if isinstance(backup.get("summary"), dict) else {}
    spof_items = backup.get("spof_items") if isinstance(backup.get("spof_items"), list) else []

    total_files = int(integ.get("total_online") or integ.get("total") or bsum.get("total_checked") or bsum.get("total_files") or 0)
    scrubbed = int(integ.get("scrubbed", 0) or 0)
    bitrot = int(integ.get("suspected_bitrot", 0) or 0) + int(integ.get("unreadable", 0) or 0) + int(integ.get("zero_byte", 0) or 0)
    redundant = int(bsum.get("redundant_count", 0) or 0)
    spof_count = int(bsum.get("spof_count", len(spof_items)) or 0)
    drive_count = int(bsum.get("drive_count") or len(bsum.get("drives") or []) or 0)

    if bitrot > 0:
        compliance_label = "CRITICAL — BIT-ROT / UNREADABLE FILES DETECTED"
        badge_cls = "badge-crit"
    elif spof_count > 0:
        compliance_label = "ATTENTION — SINGLE-POINT-OF-FAILURE FILES PRESENT"
        badge_cls = "badge-warn"
    else:
        compliance_label = "HEALTHY & 3-2-1 REDUNDANT"
        badge_cls = "badge-ok"

    gen_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    ver_txt = f"v{esc(str(app_version))}" if app_version else ""

    sidecar_html = ""
    if isinstance(sidecar_diff, dict) and sidecar_diff.get("ok"):
        sidecar_html = (
            "<section class='card'>"
            "<h2>Primary vs. Backup Sidecar Drift</h2>"
            "<div class='kpi-grid'>"
            f"<div class='kpi'><span>Checked</span><strong>{int(sidecar_diff.get('total_sidecars_checked', 0)):,}</strong></div>"
            f"<div class='kpi'><span>In Sync</span><strong>{int(sidecar_diff.get('in_sync_count', 0)):,}</strong></div>"
            f"<div class='kpi'><span>Missing in Backup</span><strong>{int(sidecar_diff.get('missing_in_backup_count', 0)):,}</strong></div>"
            f"<div class='kpi'><span>Primary Newer</span><strong>{int(sidecar_diff.get('primary_newer_count', 0)):,}</strong></div>"
            f"<div class='kpi'><span>Backup Newer</span><strong>{int(sidecar_diff.get('backup_newer_count', 0)):,}</strong></div>"
            f"<div class='kpi'><span>Content Mismatch</span><strong>{int(sidecar_diff.get('content_mismatch_count', 0)):,}</strong></div>"
            "</div></section>"
        )

    rows_html = []
    for it in spof_items[:100]:
        cpath = esc(str(it.get("canonical_path") or it.get("path") or ""))
        dkey = esc(str(it.get("drive_key") or ""))
        sz_mb = float(it.get("size") or 0) / (1024.0 * 1024.0)
        rating = int(it.get("xmp_rating") or 0)
        rows_html.append(
            f"<tr><td>{dkey}</td><td>{sz_mb:.2f} MB</td><td>{rating}&#9733;</td><td class='mono'>{cpath}</td></tr>"
        )
    spof_table = (
        "<table><thead><tr><th>Drive</th><th>Size</th><th>Rating</th><th>Path</th></tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody></table>"
        if rows_html
        else "<p class='muted'>Zero Single-Point-of-Failure files found in the audited scope.</p>"
    )

    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'/>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'/>"
        f"<title>GlassBox Photo {ver_txt} — Archive Health &amp; 3-2-1 Compliance Report</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;padding:24px;background:#f4f6fa;color:#0f172a;}"
        ".wrap{max-width:980px;margin:0 auto;display:flex;flex-direction:column;gap:18px;}"
        "header{display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:12px;border-bottom:2px solid #cbd5e1;padding-bottom:14px;}"
        "h1{margin:0;font-size:22px;}h2{margin:0 0 12px;font-size:16px;}"
        ".meta{font-size:12px;color:#475569;margin-top:4px;}"
        ".badge{padding:6px 12px;border-radius:999px;font-size:12px;font-weight:700;}"
        ".badge-ok{background:#dcfce7;color:#166534;}.badge-warn{background:#fef3c7;color:#92400e;}.badge-crit{background:#fee2e2;color:#991b1b;}"
        ".card{background:#fff;border:1px solid #cbd5e1;border-radius:10px;padding:16px;}"
        ".kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;}"
        ".kpi{background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px 12px;display:flex;flex-direction:column;gap:4px;}"
        ".kpi span{font-size:11px;color:#64748b;text-transform:uppercase;}.kpi strong{font-size:20px;}"
        "table{width:100%;border-collapse:collapse;font-size:12px;}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #e2e8f0;}"
        "th{background:#f8fafc;font-weight:600;}.mono{font-family:ui-monospace,Consolas,monospace;word-break:break-all;}"
        ".muted{color:#64748b;font-size:13px;}"
        "@media print{body{background:#fff;padding:0;}.card{break-inside:avoid;border-color:#94a3b8;}}"
        "</style></head><body><div class='wrap'>"
        f"<header><div><h1>GlassBox Photo {ver_txt} — Archive Health &amp; 3-2-1 Report</h1>"
        f"<div class='meta'>Generated {esc(gen_ts)} · 100% Offline Local Audit · Use Browser Print → Save as PDF</div></div>"
        f"<span class='badge {badge_cls}'>{esc(compliance_label)}</span></header>"
        "<section class='card'><h2>Archive Integrity &amp; Redundancy Summary</h2><div class='kpi-grid'>"
        f"<div class='kpi'><span>Total Files</span><strong>{total_files:,}</strong></div>"
        f"<div class='kpi'><span>Scrubbed (SHA-256)</span><strong>{scrubbed:,}</strong></div>"
        f"<div class='kpi'><span>Bit-Rot / Errors</span><strong>{bitrot:,}</strong></div>"
        f"<div class='kpi'><span>Physical Drives</span><strong>{drive_count:,}</strong></div>"
        f"<div class='kpi'><span>Redundant (&ge;2)</span><strong>{redundant:,}</strong></div>"
        f"<div class='kpi'><span>At-Risk (SPOF)</span><strong>{spof_count:,}</strong></div>"
        "</div></section>"
        f"{sidecar_html}"
        f"<section class='card'><h2>Single-Point-of-Failure Files (Top {min(100, len(spof_items))})</h2>{spof_table}</section>"
        "</div></body></html>"
    )


__all__ = [
    "CORRUPT_INTEGRITY_STATUSES",
    "DEFAULT_SIDECAR_EXTS",
    "audit_backup_redundancy",
    "audit_sidecar_drift",
    "find_healthy_backup_for_corrupt",
    "get_windows_volume_serial",
    "register_backup_copies_in_library",
    "render_archive_health_report_html",
    "repair_bitrot_from_backup",
    "resolve_drive_key",
    "resolve_physical_drive_id",
]
