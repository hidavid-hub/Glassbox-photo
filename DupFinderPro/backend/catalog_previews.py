"""Read-only edited preview resolver for darktable mipmaps and Lightroom Classic Previews.lrdata.

Strictly non-destructive and read-only:
- darktable: reads cached JPEG mipmaps from ``mipmaps-<hash>.d/<level>/<img_id>.jpg``
  without spawning ``darktable-cli`` or modifying ``library.db`` / cache files.
- Lightroom Classic: reads ``<Catalog> Previews.lrdata/previews.db`` (``?mode=ro`` with
  temp WAL snapshot fallback if locked) and extracts JPEG payloads from ``AgHg``
  ``.lrprev`` containers without touching ``.lrcat`` or ``Previews.lrdata``.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
import struct
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

from utils.helpers import win_long_path

logger = logging.getLogger(__name__)

_CACHE_LOCK = threading.Lock()
_CACHE_TTL_SEC = 30.0

# darktable mipmap directory discovery cache: normcase(catalog_path) -> (ts, [Path, ...])
_DT_MIPMAP_DIRS_CACHE: dict[str, tuple[float, list[Path]]] = {}

# Lightroom previews index cache:
# normcase(catalog_path) -> {"ts": float, "previews_dir": Optional[Path], "db_sig": tuple[int, int] | None, "entries": dict[int, tuple[str, str]]}
_LR_PREVIEWS_CACHE: dict[str, dict[str, Any]] = {}

# Approximate edge dimensions of darktable mipmap levels (0..8)
_DT_LEVEL_PX: dict[int, int] = {
    0: 180,
    1: 360,
    2: 720,
    3: 1440,
    4: 2880,
    5: 4096,
    6: 6144,
    7: 8192,
    8: 16384,
}

# Approximate edge dimensions of Lightroom Classic .lrprev levels (1..7)
_LR_LEVEL_PX: dict[int, int] = {
    1: 90,
    2: 180,
    3: 360,
    4: 720,
    5: 1440,
    6: 2880,
    7: 8192,
}

_LR_HEADER_STRUCT = struct.Struct(">4sHBBQI")
_LR_LEVEL_RE = re.compile(r"level_(\d+)", re.IGNORECASE)


def invalidate_catalog_preview_caches() -> None:
    """Clear cached mipmap directory lookups and Lightroom previews.db indices."""
    with _CACHE_LOCK:
        _DT_MIPMAP_DIRS_CACHE.clear()
        _LR_PREVIEWS_CACHE.clear()


def _safe_stat_sig(path: Path) -> Optional[tuple[int, int]]:
    try:
        st = os.stat(win_long_path(str(path)))
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None


def _read_bytes_ro(path: Path) -> Optional[bytes]:
    try:
        with open(win_long_path(str(path)), "rb") as fh:
            return fh.read()
    except OSError:
        return None


# ---------------------------------------------------------------------------
# darktable Mipmap Cache
# ---------------------------------------------------------------------------


def _scan_mipmaps_in_dir(base_dir: Path) -> list[Path]:
    found: list[Path] = []
    try:
        with os.scandir(win_long_path(str(base_dir))) as it:
            for entry in it:
                if entry.name.startswith("mipmaps-") and entry.name.endswith(".d"):
                    try:
                        if entry.is_dir():
                            found.append(base_dir / entry.name)
                    except OSError:
                        continue
    except OSError:
        return []
    found.sort(key=lambda p: p.name.lower())
    return found


def _find_darktable_mipmaps_dirs(catalog_path: str) -> list[Path]:
    raw_cat = str(catalog_path or "").strip()
    if not raw_cat:
        return []
    cache_key = os.path.normcase(raw_cat)
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _DT_MIPMAP_DIRS_CACHE.get(cache_key)
        if cached is not None and (now - cached[0]) < _CACHE_TTL_SEC:
            return list(cached[1])

    candidates: list[Path] = []
    seen: set[str] = set()
    cat_parent = Path(raw_cat).parent
    search_bases: list[Path] = [cat_parent]
    cat_parent_norm = os.path.normcase(os.path.abspath(str(cat_parent)))
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        default_win_cfg = os.path.normcase(os.path.abspath(str(Path(local_app) / "darktable")))
        if cat_parent_norm == default_win_cfg:
            search_bases.append(
                Path(local_app) / "Microsoft" / "Windows" / "INetCache" / "darktable"
            )
    default_posix_cfg = os.path.normcase(
        os.path.abspath(str(Path.home() / ".config" / "darktable"))
    )
    if cat_parent_norm == default_posix_cfg:
        search_bases.append(Path.home() / ".cache" / "darktable")

    for base in search_bases:
        for d in _scan_mipmaps_in_dir(base):
            dk = os.path.normcase(str(d))
            if dk not in seen:
                seen.add(dk)
                candidates.append(d)

    with _CACHE_LOCK:
        _DT_MIPMAP_DIRS_CACHE[cache_key] = (now, list(candidates))
    return candidates


def find_darktable_mipmaps_dir(catalog_path: str) -> Optional[Path]:
    """Locate the primary ``mipmaps-*.d`` directory for a darktable ``library.db``."""
    dirs = _find_darktable_mipmaps_dirs(catalog_path)
    return dirs[0] if dirs else None


def _ordered_dt_levels(target_size: Optional[int]) -> list[int]:
    levels = list(range(9))  # 0..8
    if target_size is None or target_size <= 0:
        return list(reversed(levels))
    ge_levels = [lvl for lvl in levels if _DT_LEVEL_PX.get(lvl, 0) >= target_size]
    lt_levels = [lvl for lvl in reversed(levels) if _DT_LEVEL_PX.get(lvl, 0) < target_size]
    return ge_levels + lt_levels


def resolve_darktable_edited_preview(
    catalog_path: str,
    image_id: Optional[int],
    target_size: Optional[int] = None,
) -> Optional[bytes]:
    """Return JPEG bytes from darktable's ``mipmaps-*.d`` cache for ``image_id``, if cached."""
    if image_id is None or int(image_id) < 0:
        return None
    dirs = _find_darktable_mipmaps_dirs(catalog_path)
    if not dirs:
        return None
    img_filename = f"{int(image_id)}.jpg"
    level_order = _ordered_dt_levels(target_size)
    for mdir in dirs:
        for lvl in level_order:
            candidate = mdir / str(lvl) / img_filename
            if not os.path.isfile(win_long_path(str(candidate))):
                continue
            data = _read_bytes_ro(candidate)
            if data and len(data) > 4 and data.startswith(b"\xff\xd8"):
                return data
    return None


# ---------------------------------------------------------------------------
# Lightroom Classic Previews.lrdata
# ---------------------------------------------------------------------------


def find_lightroom_previews_dir(catalog_path: str) -> Optional[Path]:
    """Locate ``<Catalog> Previews.lrdata`` or ``Previews.lrdata`` beside an ``.lrcat`` file."""
    raw_cat = str(catalog_path or "").strip()
    if not raw_cat:
        return None
    cat_path = Path(raw_cat)
    parent = cat_path.parent
    stem = cat_path.stem
    candidates = [
        parent / f"{stem} Previews.lrdata",
        parent / "Previews.lrdata",
    ]
    for cand in candidates:
        if os.path.isdir(win_long_path(str(cand))) and os.path.isfile(
            win_long_path(str(cand / "previews.db"))
        ):
            return cand
    return None


def _sqlite_ro_uri(path: Path) -> str:
    return f"{Path(os.path.abspath(str(path))).as_uri()}?mode=ro"


def _copy_previews_db_snapshot(db_path: Path) -> Optional[tuple[str, str]]:
    try:
        tmp_dir = tempfile.mkdtemp(prefix="dupfinder_lrprev_")
        tmp_db = os.path.join(tmp_dir, "previews.db")
        shutil.copy2(win_long_path(str(db_path)), tmp_db)
        for suffix in ("-wal", "-shm"):
            side = str(db_path) + suffix
            if os.path.exists(win_long_path(side)):
                try:
                    shutil.copy2(win_long_path(side), tmp_db + suffix)
                except OSError:
                    pass
        return tmp_dir, tmp_db
    except OSError:
        return None


def _read_previews_db_entries(db_path: Path) -> dict[int, tuple[str, str]]:
    """Read ``ImageCacheEntry`` ``imageId -> (uuid, digest)`` strictly read-only."""
    conn: Optional[sqlite3.Connection] = None
    tmp_dir: Optional[str] = None
    try:
        try:
            conn = sqlite3.connect(_sqlite_ro_uri(db_path), uri=True, timeout=1.5)
        except sqlite3.OperationalError:
            snap = _copy_previews_db_snapshot(db_path)
            if snap is None:
                return {}
            tmp_dir, tmp_db = snap
            conn = sqlite3.connect(_sqlite_ro_uri(Path(tmp_db)), uri=True, timeout=1.5)

        cur = conn.cursor()
        cur.execute("PRAGMA query_only = ON;")
        cur.execute("SELECT * FROM ImageCacheEntry")
        col_names = [str(desc[0]).lower() for desc in (cur.description or ())]
        if not col_names:
            return {}

        id_idx = next(
            (i for i, c in enumerate(col_names) if c in ("imageid", "id_local", "image_id")),
            None,
        )
        uuid_idx = next((i for i, c in enumerate(col_names) if c == "uuid"), None)
        digest_idx = next((i for i, c in enumerate(col_names) if c == "digest"), None)
        if id_idx is None or uuid_idx is None:
            return {}

        entries: dict[int, tuple[str, str]] = {}
        for row in cur.fetchall():
            try:
                img_id = int(row[id_idx])
            except (TypeError, ValueError):
                continue
            uuid_str = str(row[uuid_idx] or "").strip()
            digest_str = str(row[digest_idx] or "").strip() if digest_idx is not None else ""
            if img_id >= 0 and uuid_str:
                entries[img_id] = (uuid_str, digest_str)
        return entries
    except Exception as exc:
        logger.debug("Failed reading Lightroom previews.db %s: %s", db_path, exc)
        return {}
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error as exc:
                logger.debug("Ignoring close error on previews.db: %s", exc)
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _get_lightroom_previews_index(
    catalog_path: str,
) -> tuple[Optional[Path], dict[int, tuple[str, str]]]:
    raw_cat = str(catalog_path or "").strip()
    if not raw_cat:
        return None, {}
    cache_key = os.path.normcase(raw_cat)
    now = time.monotonic()

    with _CACHE_LOCK:
        cached = _LR_PREVIEWS_CACHE.get(cache_key)
        if cached is not None and (now - float(cached.get("ts", 0.0))) < _CACHE_TTL_SEC:
            pdir = cached.get("previews_dir")
            if pdir is None:
                return None, {}
            sig = _safe_stat_sig(pdir / "previews.db")
            if sig is not None and sig == cached.get("db_sig"):
                return pdir, dict(cached.get("entries") or {})

    previews_dir = find_lightroom_previews_dir(raw_cat)
    if previews_dir is None:
        with _CACHE_LOCK:
            _LR_PREVIEWS_CACHE[cache_key] = {
                "ts": now,
                "previews_dir": None,
                "db_sig": None,
                "entries": {},
            }
        return None, {}

    db_path = previews_dir / "previews.db"
    db_sig = _safe_stat_sig(db_path)
    entries = _read_previews_db_entries(db_path) if db_sig is not None else {}

    with _CACHE_LOCK:
        _LR_PREVIEWS_CACHE[cache_key] = {
            "ts": now,
            "previews_dir": previews_dir,
            "db_sig": db_sig,
            "entries": entries,
        }
    return previews_dir, entries


def _find_lrprev_file(previews_dir: Path, uuid_str: str, digest_str: str) -> Optional[Path]:
    if not uuid_str:
        return None
    filename = f"{uuid_str}-{digest_str}.lrprev" if digest_str else f"{uuid_str}.lrprev"
    u0 = uuid_str[0]
    u4 = uuid_str[:4] if len(uuid_str) >= 4 else uuid_str
    candidates = [
        previews_dir / u0 / u4 / filename,
        previews_dir / u0.upper() / u4.upper() / filename,
        previews_dir / filename,
    ]
    for cand in candidates:
        if os.path.isfile(win_long_path(str(cand))):
            return cand
    # Case-insensitive or digest-mismatch fallback inside the uuid[:4] bucket
    bucket_dir = previews_dir / u0.upper() / u4.upper()
    if not os.path.isdir(win_long_path(str(bucket_dir))):
        bucket_dir = previews_dir / u0 / u4
    if os.path.isdir(win_long_path(str(bucket_dir))):
        prefix = uuid_str.lower()
        try:
            with os.scandir(win_long_path(str(bucket_dir))) as it:
                for entry in it:
                    low = entry.name.lower()
                    if low.endswith(".lrprev") and low.startswith(prefix):
                        return bucket_dir / entry.name
        except OSError:
            pass
    return None


def extract_lrprev_jpeg(data: bytes, target_size: Optional[int] = None) -> Optional[bytes]:
    """Extract the most suitable JPEG payload from an ``AgHg`` ``.lrprev`` binary blob."""
    if not data or len(data) < _LR_HEADER_STRUCT.size:
        return None

    chunks: list[tuple[int, bytes]] = []
    offset = 0
    total_len = len(data)
    fallback_idx = 0

    while offset + _LR_HEADER_STRUCT.size <= total_len:
        magic, header_len, _version, _kind, payload_len, padding = _LR_HEADER_STRUCT.unpack_from(
            data, offset
        )
        if magic != b"AgHg" or header_len < _LR_HEADER_STRUCT.size:
            break
        payload_start = offset + header_len
        payload_end = payload_start + payload_len
        if payload_end > total_len or payload_start > total_len:
            break

        name_bytes = data[offset + _LR_HEADER_STRUCT.size : payload_start]
        name = name_bytes.split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
        m = _LR_LEVEL_RE.search(name)
        if m:
            level_num = int(m.group(1))
        else:
            fallback_idx += 1
            level_num = fallback_idx

        payload = data[payload_start:payload_end]
        if len(payload) > 4 and payload.startswith(b"\xff\xd8"):
            chunks.append((level_num, payload))

        next_offset = payload_end + padding
        if next_offset < total_len and data[next_offset : next_offset + 4] != b"AgHg":
            aligned = (payload_end + 3) & ~3
            if aligned < total_len and data[aligned : aligned + 4] == b"AgHg":
                next_offset = aligned
        if next_offset <= offset:
            break
        offset = next_offset

    if not chunks:
        return None

    chunks.sort(key=lambda item: item[0])
    if target_size is None or target_size <= 0:
        return chunks[-1][1]

    for level_num, payload in chunks:
        approx_px = _LR_LEVEL_PX.get(level_num, 45 * (2**min(level_num, 10)))
        if approx_px >= target_size:
            return payload
    return chunks[-1][1]


def resolve_lightroom_edited_preview(
    catalog_path: str,
    image_id: Optional[int],
    target_size: Optional[int] = None,
) -> Optional[bytes]:
    """Return cached JPEG bytes from ``Previews.lrdata`` for ``image_id``, if present."""
    if image_id is None or int(image_id) < 0:
        return None
    previews_dir, entries = _get_lightroom_previews_index(catalog_path)
    if previews_dir is None or not entries:
        return None
    row = entries.get(int(image_id))
    if row is None:
        return None
    uuid_str, digest_str = row
    lrprev_path = _find_lrprev_file(previews_dir, uuid_str, digest_str)
    if lrprev_path is None:
        return None
    raw = _read_bytes_ro(lrprev_path)
    if raw is None:
        return None
    return extract_lrprev_jpeg(raw, target_size=target_size)


# ---------------------------------------------------------------------------
# Unified Facade & Diagnostics
# ---------------------------------------------------------------------------


def get_catalog_preview_cache_status(catalog: Any) -> dict[str, Any]:
    """Inspect whether the connected catalog exposes a readable preview cache."""
    if catalog is None:
        return {"available": False, "provider": None, "cache_path": None, "reason": "no_catalog"}
    try:
        status = catalog.get_status()
    except Exception:
        status = {}
    if not status or not status.get("connected"):
        return {"available": False, "provider": None, "cache_path": None, "reason": "disconnected"}

    provider = str(status.get("provider") or "lightroom")
    catalog_path = str(status.get("catalog_path") or "")
    if not catalog_path:
        return {"available": False, "provider": provider, "cache_path": None, "reason": "no_catalog_path"}

    if provider == "darktable":
        mdir = find_darktable_mipmaps_dir(catalog_path)
        if mdir is not None:
            return {
                "available": True,
                "provider": "darktable",
                "cache_path": str(mdir),
                "reason": "ok",
            }
        return {
            "available": False,
            "provider": "darktable",
            "cache_path": None,
            "reason": "no_mipmaps_dir",
        }

    pdir = find_lightroom_previews_dir(catalog_path)
    if pdir is not None:
        return {
            "available": True,
            "provider": "lightroom",
            "cache_path": str(pdir),
            "reason": "ok",
        }
    return {
        "available": False,
        "provider": "lightroom",
        "cache_path": None,
        "reason": "no_previews_lrdata",
    }


def resolve_catalog_edited_preview(
    catalog: Any,
    path: str,
    target_size: Optional[int] = None,
    enabled: bool = True,
) -> Optional[tuple[bytes, str]]:
    """Return ``(jpeg_bytes, provider)`` if ``path`` is edited in the connected catalog."""
    if not enabled or catalog is None or not path:
        return None
    try:
        meta = catalog.lookup(path)
    except Exception:
        return None
    if meta is None or not getattr(meta, "edited", False):
        return None
    image_id = getattr(meta, "image_id", None)
    if image_id is None:
        return None

    try:
        status = catalog.get_status()
    except Exception:
        return None
    if not status or not status.get("connected"):
        return None
    catalog_path = str(status.get("catalog_path") or "")
    if not catalog_path:
        return None

    provider = str(getattr(meta, "source", None) or status.get("provider") or "lightroom")
    if provider == "darktable":
        jpeg = resolve_darktable_edited_preview(catalog_path, image_id, target_size=target_size)
        return (jpeg, "darktable") if jpeg else None
    jpeg = resolve_lightroom_edited_preview(catalog_path, image_id, target_size=target_size)
    return (jpeg, "lightroom") if jpeg else None
