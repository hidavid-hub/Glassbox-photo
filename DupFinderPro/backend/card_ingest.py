"""Read-Only SD-Card & Camera-Folder Ingest Engine for GlassBox Photo.

Design invariants:
- Strictly READ-ONLY on `source_dir`: never deletes, renames, or modifies any file on the source card.
- Streaming 1 MB copy with simultaneous xxHash64 computation (zero double-reads).
- Atomic temp-file write + `os.replace` + `shutil.copystat` to preserve original timestamps.
- Duplicate detection against LibraryStore (`xxhash`), within-batch digests, and existing destination files.
- Automatic Library root registration, EXIF extraction, and xxHash64 baseline persistence for Bit-Rot / 3-2-1 Backup protection.
"""

from __future__ import annotations

from datetime import datetime
import logging
import os
import sys
import re
import secrets
import shutil
import string
import threading
from typing import Any, Callable, Optional

import xxhash

from backend.library_sync import (
    _TAG_DATETIME,
    _TAG_DATETIME_DIGITIZED,
    _TAG_DATETIME_ORIGINAL,
    _extract_basic_image_meta,
    _parse_exif_timestamp,
)
from backend.quality_utils import _collect_exif_dicts
from config import (
    SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_RAW_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
)
from utils.helpers import win_long_path
from utils.image_io import open_image_header_safe

logger = logging.getLogger(__name__)

DEFAULT_INGEST_PATTERN = "{YYYY}/{YYYY}-{MM}-{DD}_{Event}"
VALID_INGEST_PATTERNS = (
    "{YYYY}/{YYYY}-{MM}-{DD}_{Event}",
    "{YYYY}/{MM}/{YYYY}-{MM}-{DD}",
    "{YYYY}-{MM}-{DD}_{Event}",
    "{Event}",
    "",
)
INGEST_CHUNK_SIZE = 1024 * 1024  # 1 MB streaming chunks

_IMAGE_EXT_SET = frozenset(ext.lower() for ext in SUPPORTED_IMAGE_EXTENSIONS)
_VIDEO_EXT_SET = frozenset(ext.lower() for ext in SUPPORTED_VIDEO_EXTENSIONS)
_RAW_EXT_SET = frozenset(ext.lower() for ext in SUPPORTED_RAW_EXTENSIONS)

_SKIP_DIR_NAMES = frozenset({
    ".git",
    "$recycle.bin",
    "system volume information",
    "@eadir",
    "__pycache__",
    ".spotlight-v100",
    ".trashes",
})

_FORBIDDEN_FS_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MULTI_UNDERSCORE_RE = re.compile(r"_+")


def detect_media_drives() -> list[dict[str, Any]]:
    """Detects mounted drives / volumes containing a camera `DCIM` directory."""
    drives: list[dict[str, Any]] = []
    if os.name == "nt":
        for letter in string.ascii_uppercase[3:]:  # D: .. Z:
            drive_root = f"{letter}:\\"
            dcim_path = f"{letter}:\\DCIM"
            try:
                if os.path.isdir(dcim_path):
                    drives.append(
                        {
                            "drive": drive_root,
                            "dcim_path": dcim_path,
                            "label": f"{letter}: (DCIM)",
                        }
                    )
            except OSError as exc:
                logger.debug("Skipping drive %s during media detection: %s", drive_root, exc)
    else:
        if sys.platform.startswith("linux"):
            try:
                from utils.linux_platform import detect_linux_removable_drives

                linux_drives = detect_linux_removable_drives()
                for ld in linux_drives:
                    if ld.get("has_dcim"):
                        drives.append(
                            {
                                "drive": str(ld["drive"]),
                                "dcim_path": str(ld["dcim_path"]),
                                "label": f"{ld['label']} (DCIM)",
                            }
                        )
                if drives:
                    return drives
            except Exception as exc:
                logger.debug("Linux removable drive detection fallback: %s", exc)
        for mount_base in ("/media", "/run/media", "/Volumes"):
            try:
                if not os.path.isdir(mount_base):
                    continue
                with os.scandir(mount_base) as it:
                    entries = sorted(it, key=lambda e: e.name.lower())
                for entry in entries:
                    try:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        dcim_path = os.path.join(entry.path, "DCIM")
                        if os.path.isdir(dcim_path):
                            drives.append(
                                {
                                    "drive": entry.path,
                                    "dcim_path": dcim_path,
                                    "label": f"{entry.name} (DCIM)",
                                }
                            )
                    except OSError as exc:
                        logger.debug("Skipping mount entry %s: %s", entry.path, exc)
            except OSError as exc:
                logger.debug("Skipping mount base %s: %s", mount_base, exc)
    return drives


def sanitize_event_name(name: str) -> str:
    """Sanitizes a user-supplied event name into a safe single path token (max 64 chars)."""
    raw = str(name or "").strip()
    if not raw:
        return ""
    cleaned = _FORBIDDEN_FS_CHARS_RE.sub("_", raw)
    cleaned = _MULTI_UNDERSCORE_RE.sub("_", cleaned)
    cleaned = cleaned.strip(" ._")
    if len(cleaned) > 64:
        cleaned = cleaned[:64].rstrip(" ._")
    return cleaned


def resolve_ingest_dest_dir(
    dest_root: str,
    capture_ts: float,
    *,
    date_pattern: str = DEFAULT_INGEST_PATTERN,
    event_name: str = "",
) -> str:
    """Resolves the destination subfolder under `dest_root` for a given capture timestamp."""
    root_abs = os.path.abspath(dest_root)
    try:
        dt = datetime.fromtimestamp(float(capture_ts))
    except (TypeError, ValueError, OSError, OverflowError):
        dt = datetime.now()

    clean_event = sanitize_event_name(event_name)
    pattern = DEFAULT_INGEST_PATTERN if date_pattern is None else str(date_pattern)
    rendered = (
        pattern.replace("{YYYY}", f"{dt.year:04d}")
        .replace("{MM}", f"{dt.month:02d}")
        .replace("{DD}", f"{dt.day:02d}")
        .replace("{Event}", clean_event)
    )

    segments: list[str] = []
    for raw_seg in re.split(r"[/\\]+", rendered):
        seg = _FORBIDDEN_FS_CHARS_RE.sub("_", raw_seg)
        seg = _MULTI_UNDERSCORE_RE.sub("_", seg)
        if not clean_event:
            seg = seg.strip(" _-.")
        else:
            seg = seg.strip(" .")
        if not seg or seg in (".", ".."):
            continue
        segments.append(seg)

    if not segments:
        return root_abs
    return os.path.normpath(os.path.join(root_abs, *segments))


def _validate_source_and_dest(source_dir: str, dest_root: str) -> tuple[str, str]:
    """Validates that `source_dir` exists, `dest_root` is non-empty, and they are not identical or nested."""
    raw_src = str(source_dir or "").strip()
    raw_dst = str(dest_root or "").strip()
    if not raw_src or "\x00" in raw_src:
        raise ValueError("source_dir must be a valid existing folder path")
    if not raw_dst or "\x00" in raw_dst:
        raise ValueError("dest_root must be a non-empty folder path")

    src_abs = os.path.abspath(raw_src)
    dst_abs = os.path.abspath(raw_dst)
    if not os.path.isdir(win_long_path(src_abs)):
        raise ValueError(f"Source directory does not exist: {src_abs}")

    src_norm = os.path.normcase(os.path.normpath(src_abs))
    dst_norm = os.path.normcase(os.path.normpath(dst_abs))
    if src_norm == dst_norm:
        raise ValueError("Source and destination directories must not be identical")
    try:
        common = os.path.commonpath([src_norm, dst_norm])
    except ValueError:
        common = ""
    if common and (common == src_norm or common == dst_norm):
        raise ValueError("Source and destination directories must not be nested inside each other")

    return src_abs, dst_abs


def compute_file_xxhash64(path: str) -> str:
    """Computes streaming xxHash64 hex digest for `path` in 1 MB chunks."""
    hasher = xxhash.xxh64()
    with open(win_long_path(path), "rb") as fh:
        while True:
            chunk = fh.read(INGEST_CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _extract_image_capture_ts(filepath: str, fallback_mtime: float) -> float:
    """Reads EXIF capture timestamp from image header safely, falling back to `fallback_mtime`."""
    try:
        with open_image_header_safe(win_long_path(filepath)) as img:
            base_exif, sub_exif = _collect_exif_dicts(img)
            raw_dt = (
                sub_exif.get(_TAG_DATETIME_ORIGINAL)
                or base_exif.get(_TAG_DATETIME_ORIGINAL)
                or sub_exif.get(_TAG_DATETIME_DIGITIZED)
                or base_exif.get(_TAG_DATETIME)
            )
            parsed = _parse_exif_timestamp(raw_dt)
            if parsed is not None:
                return float(parsed)
    except Exception as exc:
        logger.debug("EXIF capture timestamp read skipped for %s: %s", filepath, exc)
    return float(fallback_mtime)


def scan_card_media(
    source_dir: str,
    *,
    include_videos: bool = True,
    max_files: int = 20000,
) -> list[dict[str, Any]]:
    """Iteratively scans `source_dir` (auto-descending into `DCIM` when present) for supported media."""
    src_abs = os.path.abspath(source_dir)
    base_name = os.path.basename(os.path.normpath(src_abs)).upper()
    dcim_candidate = os.path.join(src_abs, "DCIM")
    if base_name != "DCIM" and os.path.isdir(win_long_path(dcim_candidate)):
        walk_root = dcim_candidate
    else:
        walk_root = src_abs

    allowed_exts = _IMAGE_EXT_SET | _VIDEO_EXT_SET if include_videos else _IMAGE_EXT_SET
    limit = max(0, int(max_files))
    items: list[dict[str, Any]] = []
    stack: list[str] = [walk_root]

    while stack and len(items) < limit:
        cur_dir = stack.pop()
        try:
            with os.scandir(win_long_path(cur_dir)) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError as exc:
            logger.debug("Skipping unreadable directory %s: %s", cur_dir, exc)
            continue

        subdirs: list[str] = []
        for entry in entries:
            if len(items) >= limit:
                break
            name_lower = entry.name.lower()
            try:
                if entry.is_dir(follow_symlinks=False):
                    if name_lower not in _SKIP_DIR_NAMES:
                        subdirs.append(os.path.join(cur_dir, entry.name))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
            except OSError as exc:
                logger.debug("Skipping unreadable entry %s: %s", entry.name, exc)
                continue

            _, ext_raw = os.path.splitext(entry.name)
            ext = ext_raw.lower()
            if ext not in allowed_exts:
                continue

            fpath = os.path.join(cur_dir, entry.name)
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as exc:
                logger.debug("Skipping stat failure for %s: %s", fpath, exc)
                continue

            size = int(st.st_size)
            mtime = float(st.st_mtime)
            is_video = ext in _VIDEO_EXT_SET
            is_raw = ext in _RAW_EXT_SET
            media_type = "video" if is_video else "image"
            capture_ts = mtime if is_video else _extract_image_capture_ts(fpath, mtime)

            items.append(
                {
                    "path": fpath,
                    "filename": entry.name,
                    "ext": ext,
                    "size": size,
                    "mtime": mtime,
                    "capture_ts": capture_ts,
                    "is_raw": is_raw,
                    "is_video": is_video,
                    "media_type": media_type,
                }
            )

        # Reverse so stack pops in ascending alphabetical order.
        for sub in reversed(subdirs):
            stack.append(sub)

    return items


def _get_free_dest_bytes(dest_root: str) -> int:
    """Returns available disk space in bytes for `dest_root` (walking up to existing ancestor)."""
    cur = os.path.abspath(dest_root)
    while cur:
        try:
            if os.path.exists(win_long_path(cur)):
                return int(shutil.disk_usage(win_long_path(cur)).free)
        except OSError:
            return 0
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return 0


def _dest_file_matches_digest(dest_path: str, expected_size: int, expected_digest: str) -> bool:
    """Checks whether `dest_path` already exists with matching byte size and xxHash64 digest."""
    if not expected_digest:
        return False
    wpath = win_long_path(dest_path)
    try:
        if not os.path.isfile(wpath):
            return False
        if int(os.path.getsize(wpath)) != int(expected_size):
            return False
        return compute_file_xxhash64(dest_path) == expected_digest
    except OSError:
        return False


def _is_duplicate_digest(
    digest: str,
    *,
    seen_digests: set[str],
    dest_path: str,
    expected_size: int,
    store: Any = None,
) -> bool:
    if not digest:
        return False
    if digest in seen_digests:
        return True
    if store is not None:
        try:
            if store.find_path_by_xxhash(digest):
                return True
        except Exception as exc:
            logger.debug("Library store xxHash lookup skipped: %s", exc)
    if _dest_file_matches_digest(dest_path, expected_size, digest):
        return True
    return False


def preview_card_ingest(
    source_dir: str,
    dest_root: str,
    *,
    event_name: str = "",
    date_pattern: str = DEFAULT_INGEST_PATTERN,
    include_videos: bool = True,
    skip_duplicates: bool = True,
    store: Any = None,
) -> dict[str, Any]:
    """Scans `source_dir` read-only and returns an ingest preview summary without copying files."""
    src_abs, dst_abs = _validate_source_and_dest(source_dir, dest_root)
    media_items = scan_card_media(src_abs, include_videos=include_videos)

    seen_digests: set[str] = set()
    target_folders_set: set[str] = set()
    sample_items: list[dict[str, Any]] = []

    new_files = 0
    duplicate_files = 0
    raw_count = 0
    jpeg_count = 0
    video_count = 0
    total_bytes = 0
    new_bytes = 0

    for item in media_items:
        fsize = int(item["size"])
        total_bytes += fsize
        if item["is_video"]:
            video_count += 1
        elif item["is_raw"]:
            raw_count += 1
        else:
            jpeg_count += 1

        dest_dir = resolve_ingest_dest_dir(
            dst_abs,
            item["capture_ts"],
            date_pattern=date_pattern,
            event_name=event_name,
        )
        target_folders_set.add(dest_dir)
        dest_path = os.path.join(dest_dir, item["filename"])

        is_dup = False
        if skip_duplicates:
            digest = ""
            try:
                digest = compute_file_xxhash64(item["path"])
            except OSError as exc:
                logger.debug("Preview xxHash failed for %s: %s", item["path"], exc)
            if digest:
                is_dup = _is_duplicate_digest(
                    digest,
                    seen_digests=seen_digests,
                    dest_path=dest_path,
                    expected_size=fsize,
                    store=store,
                )
                seen_digests.add(digest)

        if is_dup:
            duplicate_files += 1
        else:
            new_files += 1
            new_bytes += fsize

        if len(sample_items) < 50:
            try:
                dest_rel = os.path.relpath(dest_path, dst_abs).replace("\\", "/")
            except ValueError:
                dest_rel = item["filename"]
            sample_items.append(
                {
                    "filename": item["filename"],
                    "ext": item["ext"],
                    "size": fsize,
                    "status": "duplicate" if is_dup else "new",
                    "dest_rel": dest_rel,
                }
            )

    return {
        "ok": True,
        "source_dir": src_abs,
        "dest_root": dst_abs,
        "total_files": len(media_items),
        "new_files": new_files,
        "duplicate_files": duplicate_files,
        "raw_count": raw_count,
        "jpeg_count": jpeg_count,
        "video_count": video_count,
        "total_bytes": total_bytes,
        "new_bytes": new_bytes,
        "free_dest_bytes": _get_free_dest_bytes(dst_abs),
        "target_folders": sorted(target_folders_set),
        "sample_items": sample_items,
    }


def _pick_collision_safe_dest_path(dest_dir: str, filename: str) -> str:
    """Returns a non-colliding file path inside `dest_dir` (`stem_1.ext`, `stem_2.ext`, ...)."""
    candidate = os.path.join(dest_dir, filename)
    if not os.path.exists(win_long_path(candidate)):
        return candidate
    stem, ext = os.path.splitext(filename)
    counter = 1
    while True:
        candidate = os.path.join(dest_dir, f"{stem}_{counter}{ext}")
        if not os.path.exists(win_long_path(candidate)):
            return candidate
        counter += 1


def _find_or_register_library_root(store: Any, dest_root_abs: str) -> Optional[int]:
    """Finds the deepest existing Library root covering `dest_root_abs`, or registers a new root."""
    dst_norm = os.path.normcase(os.path.normpath(dest_root_abs))
    best_root_id: Optional[int] = None
    best_len = -1

    try:
        roots = store.list_roots() or []
    except Exception as exc:
        logger.debug("Listing library roots failed: %s", exc)
        roots = []

    for r in roots:
        rpath = str(r.get("path") or "").strip()
        if not rpath:
            continue
        r_norm = os.path.normcase(os.path.normpath(os.path.abspath(rpath)))
        try:
            common = os.path.commonpath([dst_norm, r_norm])
        except ValueError:
            continue
        if common == r_norm and len(r_norm) > best_len:
            best_len = len(r_norm)
            best_root_id = int(r["id"])

    if best_root_id is not None:
        return best_root_id

    try:
        created = store.add_root(dest_root_abs)
        if isinstance(created, dict) and created.get("id") is not None:
            return int(created["id"])
    except Exception as exc:
        logger.warning("Failed to register ingest destination root %s: %s", dest_root_abs, exc)
    return None


def _remove_file_quietly(path: str) -> None:
    try:
        os.remove(win_long_path(path))
    except OSError as exc:
        logger.debug("Could not remove temp ingest file %s: %s", path, exc)


def run_card_ingest(
    source_dir: str,
    dest_root: str,
    *,
    event_name: str = "",
    date_pattern: str = DEFAULT_INGEST_PATTERN,
    include_videos: bool = True,
    skip_duplicates: bool = True,
    auto_index: bool = True,
    store: Any = None,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> dict[str, Any]:
    """Copies media from `source_dir` (strictly read-only) into `dest_root` with streaming xxHash64 dedup."""
    src_abs, dst_abs = _validate_source_and_dest(source_dir, dest_root)
    os.makedirs(win_long_path(dst_abs), exist_ok=True)

    media_items = scan_card_media(src_abs, include_videos=include_videos)
    total = len(media_items)

    cancelled = False
    skipped_duplicates = 0
    error_count = 0
    imported_bytes = 0
    imported_paths: list[str] = []
    imported_records: list[tuple[str, str, str, str, float]] = []
    seen_digests: set[str] = set()
    target_folders_set: set[str] = set()

    for idx, item in enumerate(media_items):
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break

        src_path = item["path"]
        filename = item["filename"]
        ext = item["ext"]
        media_type = item["media_type"]
        capture_ts = float(item["capture_ts"])

        dest_dir = resolve_ingest_dest_dir(
            dst_abs,
            capture_ts,
            date_pattern=date_pattern,
            event_name=event_name,
        )
        os.makedirs(win_long_path(dest_dir), exist_ok=True)

        token = secrets.token_hex(6)
        tmp_path = os.path.join(dest_dir, f".tmp_ingest_{token}{ext}")
        hasher = xxhash.xxh64()
        copied_bytes = 0
        aborted_mid_copy = False

        try:
            with (
                open(win_long_path(src_path), "rb") as src_fh,
                open(win_long_path(tmp_path), "wb") as dst_fh,
            ):
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        aborted_mid_copy = True
                        break
                    chunk = src_fh.read(INGEST_CHUNK_SIZE)
                    if not chunk:
                        break
                    dst_fh.write(chunk)
                    hasher.update(chunk)
                    copied_bytes += len(chunk)
        except OSError as exc:
            logger.warning("Card ingest copy failed for %s: %s", src_path, exc)
            _remove_file_quietly(tmp_path)
            error_count += 1
            if progress_cb is not None:
                try:
                    progress_cb(idx + 1, total, filename)
                except Exception as cb_exc:
                    logger.debug("Ingest progress callback error: %s", cb_exc)
            continue

        if aborted_mid_copy:
            _remove_file_quietly(tmp_path)
            break

        digest = hasher.hexdigest()
        base_dest_path = os.path.join(dest_dir, filename)

        if skip_duplicates and _is_duplicate_digest(
            digest,
            seen_digests=seen_digests,
            dest_path=base_dest_path,
            expected_size=copied_bytes,
            store=store,
        ):
            _remove_file_quietly(tmp_path)
            seen_digests.add(digest)
            skipped_duplicates += 1
            if progress_cb is not None:
                try:
                    progress_cb(idx + 1, total, filename)
                except Exception as cb_exc:
                    logger.debug("Ingest progress callback error: %s", cb_exc)
            continue

        dest_path = _pick_collision_safe_dest_path(dest_dir, filename)
        try:
            os.replace(win_long_path(tmp_path), win_long_path(dest_path))
        except OSError as exc:
            logger.warning("Card ingest replace failed for %s -> %s: %s", tmp_path, dest_path, exc)
            _remove_file_quietly(tmp_path)
            error_count += 1
            if progress_cb is not None:
                try:
                    progress_cb(idx + 1, total, filename)
                except Exception as cb_exc:
                    logger.debug("Ingest progress callback error: %s", cb_exc)
            continue

        try:
            shutil.copystat(win_long_path(src_path), win_long_path(dest_path))
        except OSError as exc:
            logger.debug("copystat skipped for %s: %s", dest_path, exc)

        seen_digests.add(digest)
        imported_paths.append(dest_path)
        imported_bytes += copied_bytes
        target_folders_set.add(dest_dir)
        imported_records.append((dest_path, digest, media_type, ext, capture_ts))

        if progress_cb is not None:
            try:
                progress_cb(idx + 1, total, filename)
            except Exception as cb_exc:
                logger.debug("Ingest progress callback error: %s", cb_exc)

    matched_root_id: Optional[int] = None
    indexed_count = 0

    if auto_index and store is not None and imported_records:
        matched_root_id = _find_or_register_library_root(store, dst_abs)
        if matched_root_id is not None:
            upsert_batch: list[dict[str, Any]] = []
            xxhash_batch: list[tuple[str, str, int, int]] = []

            for dest_path, digest, media_type, ext, capture_ts in imported_records:
                try:
                    st = os.stat(win_long_path(dest_path))
                    fsize = int(st.st_size)
                    mtime = float(st.st_mtime)
                    mtime_ns = int(st.st_mtime_ns)
                except OSError as exc:
                    logger.debug("Stat failed during ingest auto-index for %s: %s", dest_path, exc)
                    continue

                meta: dict[str, Any] = {}
                if media_type == "image":
                    try:
                        meta = _extract_basic_image_meta(dest_path)
                    except Exception as exc:
                        logger.debug("EXIF extraction skipped during ingest for %s: %s", dest_path, exc)

                exif_ts = meta.get("exif_ts")
                eff_ts = exif_ts if exif_ts is not None else (capture_ts or mtime)
                try:
                    eff_dt = datetime.fromtimestamp(float(eff_ts))
                    year_val: Optional[int] = eff_dt.year
                    month_val: Optional[int] = eff_dt.month
                except (TypeError, ValueError, OSError, OverflowError):
                    year_val = None
                    month_val = None

                upsert_batch.append(
                    {
                        "canonical_path": dest_path,
                        "root_id": matched_root_id,
                        "filename": os.path.basename(dest_path),
                        "ext": ext,
                        "media_type": media_type,
                        "mtime": mtime,
                        "size": fsize,
                        "width": int(meta.get("width") or 0),
                        "height": int(meta.get("height") or 0),
                        "exif_ts": exif_ts,
                        "year": year_val,
                        "month": month_val,
                        "camera": str(meta.get("camera") or ""),
                        "lens": str(meta.get("lens") or ""),
                        "focal_35mm": meta.get("focal_35mm"),
                        "aperture": meta.get("aperture"),
                        "exposure_time_sec": meta.get("exposure_time_sec"),
                        "iso": meta.get("iso"),
                        "lat": meta.get("lat"),
                        "lon": meta.get("lon"),
                        "place_tag": str(meta.get("place_tag") or ""),
                    }
                )
                xxhash_batch.append((dest_path, digest, fsize, mtime_ns))

            if upsert_batch:
                try:
                    store.upsert_items(upsert_batch)
                    indexed_count = len(upsert_batch)
                except Exception as exc:
                    logger.warning("Library upsert during ingest failed: %s", exc)

                for dest_path, digest, fsize, mtime_ns in xxhash_batch:
                    try:
                        store.set_item_xxhash(
                            dest_path,
                            digest=digest,
                            size=fsize,
                            mtime_ns=mtime_ns,
                        )
                    except Exception as exc:
                        logger.debug("Persisting xxHash64 baseline failed for %s: %s", dest_path, exc)

    return {
        "ok": True,
        "cancelled": bool(cancelled),
        "imported_count": len(imported_paths),
        "skipped_duplicates": skipped_duplicates,
        "error_count": error_count,
        "imported_bytes": imported_bytes,
        "imported_paths": imported_paths,
        "dest_root": dst_abs,
        "root_id": matched_root_id,
        "target_folders": sorted(target_folders_set),
        "indexed_count": indexed_count,
    }
