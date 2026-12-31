"""RAW+JPEG companion pairing utilities for GlassBox Photo.

Pure stdlib + config/win_long_path helpers to:
- Detect RAW / JPEG companion files on disk (same directory, same stem).
- Expand action path lists so XMP edits, trash/vault/quarantine, copy, and batch rename
  stay synchronized across RAW+JPEG pairs.
- Collapse RAW+JPEG pairs in Library query and Stack Similar views so 1 RAW card
  represents the pair (with companion metadata attached).
"""

from __future__ import annotations

import os
from typing import Any, Callable, Optional

from config import SUPPORTED_RAW_EXTENSIONS
from utils.helpers import win_long_path

JPEG_PAIR_EXTS: frozenset[str] = frozenset({".jpg", ".jpeg"})
RAW_PAIR_EXTS: frozenset[str] = frozenset(e.lower() for e in SUPPORTED_RAW_EXTENSIONS)

_JPEG_PROBES: tuple[str, ...] = (
    (".jpg", ".jpeg") if os.name == "nt" else (".jpg", ".JPG", ".jpeg", ".JPEG")
)
_RAW_PROBES: tuple[str, ...] = (
    tuple(e.lower() for e in SUPPORTED_RAW_EXTENSIONS)
    if os.name == "nt"
    else tuple(
        ext
        for base_ext in SUPPORTED_RAW_EXTENSIONS
        for ext in (base_ext.lower(), base_ext.upper())
    )
)


def is_raw_path(path: str) -> bool:
    """Returns True if `path` has a supported camera RAW extension."""
    if not isinstance(path, str) or not path:
        return False
    return os.path.splitext(path)[1].lower() in RAW_PAIR_EXTS


def is_jpeg_path(path: str) -> bool:
    """Returns True if `path` has a `.jpg` or `.jpeg` extension."""
    if not isinstance(path, str) or not path:
        return False
    return os.path.splitext(path)[1].lower() in JPEG_PAIR_EXTS


def _norm_path_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def _resolve_disk_filename_case(path: str) -> str:
    """Returns `path` with exact on-disk basename casing preserved (Windows/macOS)."""
    parent_dir, base = os.path.split(path)
    if not base:
        return path
    try:
        real_base = os.path.basename(os.path.realpath(win_long_path(path)))
        if real_base and real_base.lower() == base.lower():
            return os.path.join(parent_dir, real_base)
    except OSError:
        pass
    return path


def find_paired_jpeg_on_disk(raw_path: str) -> Optional[str]:
    """Finds a matching `<stem>.jpg/.jpeg` companion in the same directory as `raw_path`."""
    if not is_raw_path(raw_path):
        return None
    parent_dir, base = os.path.split(raw_path)
    stem, _ext = os.path.splitext(base)
    if not stem:
        return None
    for ext in _JPEG_PROBES:
        cand = os.path.join(parent_dir, f"{stem}{ext}")
        try:
            if os.path.isfile(win_long_path(cand)):
                return _resolve_disk_filename_case(cand)
        except OSError:
            continue
    return None


def find_paired_raw_on_disk(jpeg_path: str) -> Optional[str]:
    """Finds a matching `<stem><raw_ext>` companion in the same directory as `jpeg_path`."""
    if not is_jpeg_path(jpeg_path):
        return None
    parent_dir, base = os.path.split(jpeg_path)
    stem, _ext = os.path.splitext(base)
    if not stem:
        return None
    for raw_ext in _RAW_PROBES:
        cand = os.path.join(parent_dir, f"{stem}{raw_ext}")
        try:
            if os.path.isfile(win_long_path(cand)):
                return _resolve_disk_filename_case(cand)
        except OSError:
            continue
    return None


def expand_paths_with_pairs(
    paths: list[str],
    *,
    enabled: bool = True,
    allowed_fn: Optional[Callable[[str], bool]] = None,
) -> list[str]:
    """Deduplicates `paths` (preserving order) and optionally appends on-disk RAW/JPEG companions."""
    out: list[str] = []
    seen: set[str] = set()
    for p in paths:
        if not isinstance(p, str) or not p:
            continue
        key = _norm_path_key(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
        if not enabled:
            continue
        companion: Optional[str] = None
        if is_raw_path(p):
            companion = find_paired_jpeg_on_disk(p)
        elif is_jpeg_path(p):
            companion = find_paired_raw_on_disk(p)
        if not companion:
            continue
        comp_key = _norm_path_key(companion)
        if comp_key in seen:
            continue
        if allowed_fn is not None:
            try:
                if not allowed_fn(companion):
                    continue
            except Exception:
                continue
        seen.add(comp_key)
        out.append(companion)
    return out


def collapse_raw_jpeg_pairs_with_indices(
    items: list[dict[str, Any]],
    *,
    check_disk_fallback: bool = True,
) -> tuple[list[dict[str, Any]], list[int], int]:
    """Collapses RAW+JPEG pairs in `items`, returning `(collapsed_items, kept_indices, paired_count)`.

    When a `(parent_dir, stem)` group contains both RAW and JPEG items, the first RAW item
    is kept (shallow-copied) with companion metadata attached and the paired JPEG item(s)
    are dropped. If `check_disk_fallback=True`, RAW items without an in-slice JPEG companion
    are also checked on disk so paginated slices still show the `RAW+JPG` badge.
    """
    if not items:
        return [], [], 0

    groups: dict[tuple[str, str], dict[str, list[int]]] = {}
    item_paths: list[str] = []
    for idx, item in enumerate(items):
        p = str(item.get("path") or item.get("canonical_path") or "")
        item_paths.append(p)
        if not p:
            continue
        raw_flag = is_raw_path(p)
        jpg_flag = False if raw_flag else is_jpeg_path(p)
        if not raw_flag and not jpg_flag:
            continue
        parent_dir, base = os.path.split(p)
        stem, _ext = os.path.splitext(base)
        if not stem:
            continue
        gkey = (os.path.normcase(os.path.normpath(parent_dir)), stem.lower())
        bucket = groups.get(gkey)
        if bucket is None:
            bucket = {"raw": [], "jpg": []}
            groups[gkey] = bucket
        bucket["raw" if raw_flag else "jpg"].append(idx)

    dropped_indices: set[int] = set()
    paired_meta_by_raw_idx: dict[int, dict[str, Any]] = {}
    paired_count = 0

    for bucket in groups.values():
        raw_idxs = bucket["raw"]
        jpg_idxs = bucket["jpg"]
        if not raw_idxs or not jpg_idxs:
            continue
        primary_raw_idx = raw_idxs[0]
        primary_jpg = items[jpg_idxs[0]]
        paired_path = str(
            primary_jpg.get("path") or primary_jpg.get("canonical_path") or ""
        )
        paired_filename = str(
            primary_jpg.get("filename") or os.path.basename(paired_path)
        )
        paired_ext = str(
            primary_jpg.get("ext") or os.path.splitext(paired_path)[1] or ".jpg"
        ).lower()
        try:
            paired_size = int(primary_jpg.get("size") or 0)
        except (TypeError, ValueError):
            paired_size = 0
        paired_meta_by_raw_idx[primary_raw_idx] = {
            "is_raw_jpeg_pair": True,
            "paired_path": paired_path,
            "paired_filename": paired_filename,
            "paired_ext": paired_ext,
            "paired_size": paired_size,
        }
        dropped_indices.update(jpg_idxs)
        paired_count += 1

    collapsed: list[dict[str, Any]] = []
    kept_indices: list[int] = []

    for idx, item in enumerate(items):
        if idx in dropped_indices:
            continue
        pair_meta = paired_meta_by_raw_idx.get(idx)
        if pair_meta is not None:
            copy_item = dict(item)
            copy_item.update(pair_meta)
            collapsed.append(copy_item)
            kept_indices.append(idx)
            continue

        p = item_paths[idx]
        if (
            check_disk_fallback
            and p
            and is_raw_path(p)
            and not bool(item.get("is_offline"))
        ):
            disk_jpg = find_paired_jpeg_on_disk(p)
            if disk_jpg:
                try:
                    disk_size = int(os.path.getsize(win_long_path(disk_jpg)))
                except OSError:
                    disk_size = 0
                copy_item = dict(item)
                copy_item.update(
                    {
                        "is_raw_jpeg_pair": True,
                        "paired_path": disk_jpg,
                        "paired_filename": os.path.basename(disk_jpg),
                        "paired_ext": (os.path.splitext(disk_jpg)[1] or ".jpg").lower(),
                        "paired_size": disk_size,
                    }
                )
                collapsed.append(copy_item)
                kept_indices.append(idx)
                paired_count += 1
                continue

        collapsed.append(item)
        kept_indices.append(idx)

    return collapsed, kept_indices, paired_count


def collapse_raw_jpeg_pairs(
    items: list[dict[str, Any]],
    *,
    check_disk_fallback: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    """Collapses RAW+JPEG pairs in `items`, returning `(collapsed_items, paired_count)`."""
    collapsed, _kept_indices, paired_count = collapse_raw_jpeg_pairs_with_indices(
        items,
        check_disk_fallback=check_disk_fallback,
    )
    return collapsed, paired_count
