"""Batch Rename planning engine for DupFinder Pro (Phase 1 Workflow Boost).

Pure planning logic with zero side effects on disk:
- Supports case-insensitive tokens: {YYYY}, {MM}, {DD}, {Camera}, {Orig}, {Seq}, {Seq:03}, {Seq:04}.
- Preserves original file extension.
- Sanitizes forbidden Windows filename characters and guards against Windows reserved device names.
- Resolves capture dates from library metadata (exif_ts / year / month) or filesystem mtime.
- Collision-safe within the batch and against existing files on disk (ignoring other source files in the batch).
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Any, Optional

from utils.helpers import win_long_path

DEFAULT_RENAME_TEMPLATE = "{YYYY}-{MM}-{DD}_{Orig}"

_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_FORBIDDEN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_TOKEN_RE = re.compile(r"\{([A-Za-z]+)(?::([^}]*))?\}")


def _sanitize_stem(raw: str, fallback: str = "file") -> str:
    """Sanitizes a filename stem for safe cross-platform / Windows usage."""
    cleaned = _FORBIDDEN_CHARS_RE.sub("_", str(raw or ""))
    cleaned = cleaned.strip(" .")
    if not cleaned:
        cleaned = fallback
    # Guard against Windows reserved device names (exact or before first dot)
    first_part = cleaned.split(".", 1)[0].strip(" ").upper()
    if cleaned.upper() in _WINDOWS_RESERVED_NAMES or first_part in _WINDOWS_RESERVED_NAMES:
        cleaned = f"{cleaned}_"
    return cleaned


def _lookup_metadata(
    path: str,
    metadata_by_path: Optional[dict[str, dict[str, Any]]],
) -> dict[str, Any]:
    if not metadata_by_path:
        return {}
    norm = os.path.normpath(path)
    for key in (path, norm, os.path.normcase(norm)):
        hit = metadata_by_path.get(key)
        if isinstance(hit, dict):
            return hit
    try:
        real_key = os.path.normcase(os.path.realpath(path))
        hit = metadata_by_path.get(real_key)
        if isinstance(hit, dict):
            return hit
    except OSError:
        pass
    return {}


def _resolve_date_parts(path: str, meta: dict[str, Any]) -> tuple[str, str, str]:
    """Resolves (YYYY, MM, DD) from metadata_by_path or filesystem mtime."""
    exif_ts = meta.get("exif_ts")
    if exif_ts is not None:
        try:
            dt = datetime.fromtimestamp(float(exif_ts))
            if 1900 <= dt.year <= 2200:
                return (f"{dt.year:04d}", f"{dt.month:02d}", f"{dt.day:02d}")
        except (TypeError, ValueError, OSError, OverflowError):
            pass

    year_val = meta.get("year")
    if year_val is not None:
        try:
            year_int = int(year_val)
            if 1900 <= year_int <= 2200:
                month_raw = meta.get("month")
                day_raw = meta.get("day")
                month_int = int(month_raw) if month_raw is not None else 1
                day_int = int(day_raw) if day_raw is not None else 1
                month_int = max(1, min(12, month_int))
                day_int = max(1, min(31, day_int))
                return (f"{year_int:04d}", f"{month_int:02d}", f"{day_int:02d}")
        except (TypeError, ValueError):
            pass

    try:
        mtime = os.path.getmtime(win_long_path(path))
        dt = datetime.fromtimestamp(mtime)
        if 1900 <= dt.year <= 2200:
            return (f"{dt.year:04d}", f"{dt.month:02d}", f"{dt.day:02d}")
    except (OSError, OverflowError, ValueError):
        pass

    return ("0000", "00", "00")


def _render_template(
    template: str,
    *,
    yyyy: str,
    mm: str,
    dd: str,
    camera: str,
    orig: str,
    seq: int,
    ocr: str = "",
) -> str:
    """Renders case-insensitive rename tokens in `template`."""

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1).lower()
        fmt_spec = (match.group(2) or "").strip()
        if name == "yyyy":
            return yyyy
        if name == "mm":
            return mm
        if name == "dd":
            return dd
        if name == "camera":
            return camera
        if name == "orig":
            return orig
        if name in ("ocr", "text"):
            return ocr or "NoText"
        if name == "seq":
            if fmt_spec:
                width_str = fmt_spec.rstrip("dD").lstrip("0") or fmt_spec.rstrip("dD")
                try:
                    width = max(1, min(12, int(width_str)))
                    return f"{seq:0{width}d}"
                except ValueError:
                    return str(seq)
            return str(seq)
        return match.group(0)

    return _TOKEN_RE.sub(_replace, template)


def plan_batch_rename(
    paths: list[str],
    template: str = DEFAULT_RENAME_TEMPLATE,
    start_seq: int = 1,
    metadata_by_path: Optional[dict[str, dict[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """Computes a collision-safe batch rename plan for `paths`.

    Returns a list of dicts:
        {
            "src": str,
            "dst": str,
            "old_name": str,
            "new_name": str,
            "changed": bool,
            "status": "ok" | "unchanged" | "missing",
        }
    """
    eff_template = str(template or "").strip() or DEFAULT_RENAME_TEMPLATE
    seq_cursor = max(0, int(start_seq))

    # Pre-scan existing source paths so swaps / case-only renames within the batch aren't falsely treated as collisions
    norm_entries: list[tuple[str, bool]] = []
    source_keys: set[str] = set()
    for raw_p in paths:
        if not isinstance(raw_p, str) or not raw_p.strip():
            continue
        norm_p = os.path.normpath(raw_p.strip())
        exists = os.path.isfile(win_long_path(norm_p))
        norm_entries.append((norm_p, exists))
        if exists:
            source_keys.add(os.path.normcase(norm_p))

    reserved: set[str] = set()
    plan: list[dict[str, Any]] = []

    for norm_src, exists in norm_entries:
        old_name = os.path.basename(norm_src)
        parent_dir = os.path.dirname(norm_src)

        if not exists:
            plan.append(
                {
                    "src": norm_src,
                    "dst": norm_src,
                    "old_name": old_name,
                    "new_name": old_name,
                    "changed": False,
                    "status": "missing",
                }
            )
            continue

        orig_stem, ext = os.path.splitext(old_name)
        meta = _lookup_metadata(norm_src, metadata_by_path)
        yyyy, mm, dd = _resolve_date_parts(norm_src, meta)
        raw_camera = str(meta.get("camera") or "").strip()
        camera_clean = _FORBIDDEN_CHARS_RE.sub("_", raw_camera).strip(" .") if raw_camera else "Unknown"
        raw_ocr = str(meta.get("ocr_text") or "").strip()
        ocr_words = " ".join(raw_ocr.split())[:32].strip()
        ocr_clean = _FORBIDDEN_CHARS_RE.sub("_", ocr_words).replace(" ", "_").strip(" ._") if ocr_words else ""

        rendered = _render_template(
            eff_template,
            yyyy=yyyy,
            mm=mm,
            dd=dd,
            camera=camera_clean,
            orig=orig_stem,
            seq=seq_cursor,
            ocr=ocr_clean,
        )
        seq_cursor += 1

        max_stem_len = max(1, 185 - len(ext))
        base_stem = _sanitize_stem(rendered, fallback=f"file_{seq_cursor - 1}")
        if len(base_stem) > max_stem_len:
            base_stem = base_stem[:max_stem_len].rstrip(" .") or f"file_{seq_cursor - 1}"
            base_stem = _sanitize_stem(base_stem, fallback=f"file_{seq_cursor - 1}")

        def _is_available(cand_path: str) -> bool:
            cand_key = os.path.normcase(cand_path)
            if cand_key in reserved:
                return False
            if cand_key in source_keys:
                return True
            return not os.path.exists(win_long_path(cand_path))

        new_name = f"{base_stem}{ext}"
        dst_path = os.path.normpath(os.path.join(parent_dir, new_name))

        if not _is_available(dst_path):
            resolved_name: Optional[str] = None
            resolved_dst: Optional[str] = None
            for idx in range(1, 10000):
                suffix = f"_{idx}"
                trimmed = base_stem[: max(1, max_stem_len - len(suffix))].rstrip(" .")
                cand_name = f"{trimmed}{suffix}{ext}"
                cand_dst = os.path.normpath(os.path.join(parent_dir, cand_name))
                if _is_available(cand_dst):
                    resolved_name = cand_name
                    resolved_dst = cand_dst
                    break
            if resolved_name is not None and resolved_dst is not None:
                new_name = resolved_name
                dst_path = resolved_dst

        reserved.add(os.path.normcase(dst_path))
        changed = norm_src != dst_path
        plan.append(
            {
                "src": norm_src,
                "dst": dst_path,
                "old_name": old_name,
                "new_name": new_name,
                "changed": changed,
                "status": "ok" if changed else "unchanged",
            }
        )

    return plan
