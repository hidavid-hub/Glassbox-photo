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

import ctypes
import logging
import os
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
    """Returns a stable hex POSIX `st_dev` identifier for an online path, else ''."""
    if os.name == "nt":
        return ""
    raw = str(path or "").strip()
    if not raw:
        return ""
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

    with store._lock:
        conn = store._connect()
        try:
            media_rows = conn.execute(
                """
                SELECT
                    id, canonical_path, filename, root_id, size, exif_ts,
                    xmp_rating, is_offline, integrity_status, xxhash
                FROM media_items
                """
            ).fetchall()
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
        finally:
            conn.close()

    winner_norm_set: set[str] = {
        os.path.normcase(os.path.normpath(str(r["canonical_path"])))
        for r in winner_rows
        if r["canonical_path"]
    }
    album_norm_set: set[str] = {
        os.path.normcase(os.path.normpath(str(r["canonical_path"])))
        for r in album_rows
        if r["canonical_path"]
    }
    catalog_norm_set: set[str] = {
        os.path.normcase(os.path.normpath(str(p)))
        for p in (catalog_important_paths or set())
        if isinstance(p, str) and p.strip()
    }

    # Optional HashCache fallback for rows with empty xxhash
    cache_hashes: dict[str, str] = {}
    if hash_cache is not None:
        missing_rows = [
            (str(r["canonical_path"]), int(r["size"] or 0))
            for r in media_rows
            if not str(r["xxhash"] or "").strip() and r["canonical_path"]
        ]
        if missing_rows:
            cache_hashes = _fallback_lookup_hash_cache(hash_cache, missing_rows)

    # Pass 1: Build global hash -> valid physical drives map and drive statistics across ALL rows
    hash_to_valid_drives: dict[str, set[str]] = {}
    prepared_rows: list[dict[str, Any]] = []

    for r in media_rows:
        mid = int(r["id"])
        cpath = str(r["canonical_path"] or "")
        fname = str(r["filename"] or os.path.basename(cpath))
        rid = int(r["root_id"])
        size = int(r["size"] or 0)
        exif_ts = float(r["exif_ts"]) if r["exif_ts"] is not None else None
        rating = int(r["xmp_rating"]) if r["xmp_rating"] is not None else None
        is_off = bool(r["is_offline"])
        status = str(r["integrity_status"] or "").strip().lower()
        xxh = str(r["xxhash"] or "").strip() or cache_hashes.get(cpath, "")

        rinfo = root_map.get(rid)
        if rinfo is None:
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
        pid = rinfo["physical_id"]
        dstat = drive_stats[pid]
        dstat["file_count"] += 1
        dstat["total_bytes"] += size

        # Corrupt copies NEVER count as valid backups
        if xxh and status not in CORRUPT_INTEGRITY_STATUSES:
            valid_set = hash_to_valid_drives.get(xxh)
            if valid_set is None:
                hash_to_valid_drives[xxh] = {pid}
            else:
                valid_set.add(pid)

        prepared_rows.append(
            {
                "id": mid,
                "canonical_path": cpath,
                "filename": fname,
                "root_id": rid,
                "size": size,
                "exif_ts": exif_ts,
                "xmp_rating": rating,
                "is_offline": is_off,
                "integrity_status": status,
                "xxhash": xxh,
                "drive_key": rinfo["drive_key"],
                "physical_id": pid,
                "drive_label": rinfo["label"] or rinfo["drive_key"],
            }
        )

    # Pass 2: Filter target items and classify redundancy
    total_checked = 0
    redundant_count = 0
    redundant_bytes = 0
    spof_count = 0
    spof_bytes = 0
    unhashed_count = 0
    all_spof: list[dict[str, Any]] = []

    for row in prepared_rows:
        if target_root_id is not None and row["root_id"] != target_root_id:
            continue
        if not include_offline and row["is_offline"]:
            continue

        norm_p = os.path.normcase(os.path.normpath(row["canonical_path"]))
        is_winner = norm_p in winner_norm_set
        in_manual_album = norm_p in album_norm_set
        is_catalog_pick = norm_p in catalog_norm_set
        rating = row["xmp_rating"]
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
        xxh = row["xxhash"]
        size = row["size"]

        if not xxh:
            unhashed_count += 1
            continue

        valid_drives = hash_to_valid_drives.get(xxh, set())
        if len(valid_drives) >= 2:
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
            if row["integrity_status"] in CORRUPT_INTEGRITY_STATUSES:
                reason_badges.append("Corrupt Copy")

            all_spof.append(
                {
                    "id": row["id"],
                    "canonical_path": row["canonical_path"],
                    "path": row["canonical_path"],
                    "filename": row["filename"],
                    "root_id": row["root_id"],
                    "size": size,
                    "exif_ts": row["exif_ts"],
                    "xmp_rating": rating,
                    "is_offline": row["is_offline"],
                    "integrity_status": row["integrity_status"],
                    "xxhash": xxh,
                    "drive_key": row["drive_key"],
                    "physical_id": row["physical_id"],
                    "drive_label": row["drive_label"],
                    "valid_drive_count": len(valid_drives),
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


__all__ = [
    "CORRUPT_INTEGRITY_STATUSES",
    "audit_backup_redundancy",
    "get_windows_volume_serial",
    "register_backup_copies_in_library",
    "resolve_drive_key",
    "resolve_physical_drive_id",
]
