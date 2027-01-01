"""Unified read-only photo catalog bridge (Adobe Lightroom Classic & darktable).

SAFETY INVARIANT:
    DupFinder Pro NEVER writes to a Lightroom Classic `.lrcat` or darktable
    `library.db` SQLite database. All SQLite connections are opened strictly
    with `mode=ro` (`uri=True`). If the host catalog application holds a file
    lock, a short-lived temporary snapshot is read in read-only mode and
    deleted immediately in `finally`.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from typing import Any, Optional

from backend.lightroom_bridge import (
    LightroomCatalogIndex,
    detect_lightroom_catalogs,
    export_lightroom_rejects,
    get_pending_rejects_count,
)
from config import (
    APP_VERSION,
    CATALOG_ACTIONS_FILE,
    DARKTABLE_PLUGIN_DIR,
    DARKTABLE_REJECTS_FILE,
    LIGHTROOM_PLUGIN_DIR,
    LIGHTROOM_REJECTS_FILE,
)
from utils.helpers import win_long_path

logger = logging.getLogger(__name__)

_DARKTABLE_REQUIRED_TABLES = frozenset({"images", "film_rolls"})

_DARKTABLE_BASE_MODULES = frozenset(
    {
        "rawprepare",
        "demosaic",
        "colorin",
        "colorout",
        "gamma",
        "flip",
        "highlights",
        "temperature",
    }
)

_DARKTABLE_COLOR_LABELS: dict[int, str] = {
    0: "red",
    1: "yellow",
    2: "green",
    3: "blue",
    4: "purple",
}

_SQL_DARKTABLE_IMAGES_TEMPLATE = """
    SELECT
        fr.folder,
        i.filename,
        i.id,
        i.flags,
        {version_expr},
        {group_expr}
    FROM images AS i
    JOIN film_rolls AS fr ON i.film_id = fr.id
"""

_LUARC_BRIDGE_REQUIRE_RE = re.compile(
    r"""require\s*\(?\s*["']dupfinder_bridge["']\s*\)?"""
)

_LUARC_STALE_BLOCK_RE = re.compile(
    r"(?:^[ \t]*--[ \t]*(?:GlassBox Photo|DupFinder Pro)[ \t]*Bridge[^\n]*\n)?"
    r"(?:^[ \t]*package\.path[ \t]*=[^\n]*/\?\.lua[\"']?[ \t]*\n)?"
    r"^[ \t]*require[ \t]*\(?[ \t]*[\"']dupfinder_bridge[\"'][ \t]*\)?[ \t]*\n?",
    re.IGNORECASE | re.MULTILINE,
)

_LUARC_STALE_LINE_RE = re.compile(
    r"(?:^\s*--\s*(?:GlassBox Photo|DupFinder Pro)\s*Bridge.*|"
    r".*package\.path\s*=.*?(?:dupfinder|glassbox).*?/\?\.lua.*|"
    r"^\s*require\s*\(?\s*[\"']dupfinder_bridge[\"']\s*\)?\s*$)",
    re.IGNORECASE,
)

_VALID_CATALOG_COLORS: tuple[str, ...] = ("red", "yellow", "green", "blue", "purple")

_SQL_DARKTABLE_HISTORY_ENABLED = """
    SELECT imgid, operation
    FROM history
    WHERE enabled = 1
"""

_SQL_DARKTABLE_HISTORY_ALL = """
    SELECT imgid, operation
    FROM history
"""

_SQL_DARKTABLE_COLOR_LABELS = """
    SELECT imgid, color
    FROM color_labels
"""

_SQL_DARKTABLE_USER_TAGS = """
    SELECT ti.imgid, t.id
    FROM tagged_images AS ti
    JOIN tags AS t ON ti.tagid = t.id
    WHERE t.name NOT LIKE 'darktable|%'
"""


def _get_catalog_mtime_ns(path: Optional[str]) -> int:
    """Returns max st_mtime_ns across a SQLite catalog and its -wal/-shm sidecars."""
    if not path:
        return 0
    max_mtime = 0
    for candidate in (path, f"{path}-wal", f"{path}-shm"):
        try:
            st = os.stat(candidate)
            if st.st_mtime_ns > max_mtime:
                max_mtime = st.st_mtime_ns
        except OSError:
            continue
    return max_mtime


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


@dataclass
class CatalogPhotoMeta:
    """Normalized read-only metadata for a photo inside a supported catalog."""

    rating: int = 0
    pick: int = 0
    rejected: bool = False
    label: str = ""
    edited: bool = False
    edit_count: int = 0
    collections: int = 0
    virtual_copy: bool = False
    is_published: bool = False
    is_stack_leader: bool = False
    source: str = "lightroom"
    image_id: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rating": self.rating,
            "pick": self.pick,
            "rejected": self.rejected,
            "label": self.label,
            "edited": self.edited,
            "edit_count": self.edit_count,
            "collections": self.collections,
            "virtual_copy": self.virtual_copy,
            "is_published": self.is_published,
            "is_stack_leader": self.is_stack_leader,
            "source": self.source,
            "image_id": self.image_id,
        }


class BaseCatalogAdapter(ABC):
    """Abstract base class for read-only photo catalog adapters."""

    provider: str = ""

    @abstractmethod
    def load_catalog_readonly(self, catalog_path: str) -> dict[str, Any]:
        """Loads and indexes a catalog database strictly read-only."""

    @abstractmethod
    def disconnect(self) -> None:
        """Clears the loaded catalog index."""

    @abstractmethod
    def is_connected(self) -> bool:
        """Returns True if a catalog is currently loaded."""

    @abstractmethod
    def lookup(self, path: str) -> Optional[CatalogPhotoMeta]:
        """Looks up normalized catalog metadata for a local file path."""

    @abstractmethod
    def get_status(self) -> dict[str, Any]:
        """Returns current connection status, counts, and plugin/reject paths."""

    @abstractmethod
    def detect_catalogs(
        self, search_roots: Optional[list[str]] = None
    ) -> list[dict[str, Any]]:
        """Auto-detects local catalog files for this provider."""

    @abstractmethod
    def export_rejects(
        self,
        paths: list[str],
        output_file: Optional[str] = None,
    ) -> dict[str, Any]:
        """Atomically writes a reject list JSON for this provider's plugin."""

    def get_indexed_paths(self) -> list[str]:
        """Returns all file paths currently indexed in the loaded catalog."""
        return []

    def refresh_if_changed(self, min_interval_s: float = 2.0) -> bool:
        """Reloads the connected catalog strictly read-only if modified on disk (throttled)."""
        return False

    def audit_folders(
        self,
        folders: list[str],
        media_extensions: tuple[str, ...],
        limit: int = 250,
    ) -> dict[str, Any]:
        """Audits `folders` (strictly scoped) against the loaded read-only catalog.

        - `untracked`: media files on disk inside `folders` not present in the catalog.
        - `missing`: catalog entries inside `folders` whose file no longer exists on disk.
        """
        safe_limit = max(1, int(limit or 250))
        audited_folders: list[str] = []
        audited_roots_norm: list[str] = []
        seen_roots: set[str] = set()
        for raw_folder in folders or []:
            if not isinstance(raw_folder, str) or not raw_folder.strip():
                continue
            abs_folder = os.path.normpath(os.path.abspath(raw_folder.strip()))
            if not os.path.isdir(abs_folder):
                continue
            root_norm = os.path.normcase(abs_folder)
            if root_norm not in seen_roots:
                seen_roots.add(root_norm)
                audited_folders.append(abs_folder)
                audited_roots_norm.append(root_norm)

        connected = self.is_connected()
        if not connected or not audited_folders:
            return {
                "connected": connected,
                "provider": self.provider,
                "folders_audited": audited_folders,
                "untracked_count": 0,
                "missing_count": 0,
                "untracked": [],
                "missing": [],
                "truncated": False,
                "sidecar_editors": {"rawtherapee": 0, "art": 0, "total": 0},
            }

        ext_set = {
            e.lower() if e.startswith(".") else f".{e.lower()}"
            for e in (media_extensions or ())
            if isinstance(e, str) and e.strip()
        }

        indexed_paths = self.get_indexed_paths()
        indexed_norm_set: set[str] = {
            os.path.normcase(os.path.normpath(os.path.abspath(p)))
            for p in indexed_paths
            if isinstance(p, str) and p.strip()
        }

        from backend.rt_art_adapter import find_rt_art_sidecar, read_rt_art_sidecar

        untracked: list[dict[str, Any]] = []
        untracked_count = 0
        rt_edited_count = 0
        art_edited_count = 0
        seen_disk: set[str] = set()
        for root_dir in audited_folders:
            for dirpath, _dirnames, filenames in os.walk(root_dir):
                for fname in filenames:
                    ext = os.path.splitext(fname)[1].lower()
                    if ext not in ext_set:
                        continue
                    full_path = os.path.normpath(os.path.join(dirpath, fname))
                    key = os.path.normcase(full_path)
                    if key in seen_disk:
                        continue
                    seen_disk.add(key)
                    sc_path, sc_editor = find_rt_art_sidecar(full_path)
                    if sc_path and sc_editor:
                        rt_info = read_rt_art_sidecar(full_path)
                        if rt_info.get("edited"):
                            if sc_editor == "rawtherapee":
                                rt_edited_count += 1
                            elif sc_editor == "art":
                                art_edited_count += 1
                    if key not in indexed_norm_set:
                        untracked_count += 1
                        if len(untracked) < safe_limit:
                            try:
                                size = int(os.path.getsize(full_path))
                            except OSError:
                                size = 0
                            untracked.append(
                                {
                                    "path": full_path,
                                    "name": fname,
                                    "dir": os.path.dirname(full_path),
                                    "size": size,
                                }
                            )

        missing: list[dict[str, Any]] = []
        missing_count = 0
        seen_missing: set[str] = set()
        for raw_cat_path in indexed_paths:
            if not isinstance(raw_cat_path, str) or not raw_cat_path.strip():
                continue
            norm_cat = os.path.normpath(os.path.abspath(raw_cat_path))
            key_cat = os.path.normcase(norm_cat)
            if key_cat in seen_missing:
                continue
            in_scope = False
            for root_norm in audited_roots_norm:
                try:
                    if os.path.commonpath([root_norm, key_cat]) == root_norm:
                        in_scope = True
                        break
                except ValueError:
                    continue
            if not in_scope:
                continue
            if not os.path.exists(norm_cat):
                seen_missing.add(key_cat)
                missing_count += 1
                if len(missing) < safe_limit:
                    missing.append(
                        {
                            "path": norm_cat,
                            "name": os.path.basename(norm_cat),
                            "dir": os.path.dirname(norm_cat),
                        }
                    )

        truncated = (untracked_count > safe_limit) or (missing_count > safe_limit)
        return {
            "connected": True,
            "provider": self.provider,
            "folders_audited": audited_folders,
            "untracked_count": untracked_count,
            "missing_count": missing_count,
            "untracked": untracked,
            "missing": missing,
            "truncated": truncated,
            "sidecar_editors": {
                "rawtherapee": rt_edited_count,
                "art": art_edited_count,
                "total": rt_edited_count + art_edited_count,
            },
        }


class LightroomCatalogAdapter(BaseCatalogAdapter):
    """Thin BaseCatalogAdapter wrapper around LightroomCatalogIndex (100% compatible)."""

    provider: str = "lightroom"

    def __init__(self, index: Optional[LightroomCatalogIndex] = None) -> None:
        self._index: LightroomCatalogIndex = (
            index if index is not None else LightroomCatalogIndex()
        )
        self._last_mtime_ns: int = 0
        self._last_refresh_check: float = 0.0

    @property
    def underlying_index(self) -> LightroomCatalogIndex:
        return self._index

    def load_catalog_readonly(self, catalog_path: str) -> dict[str, Any]:
        stats = self._index.load_catalog_readonly(catalog_path)
        self._last_mtime_ns = _get_catalog_mtime_ns(stats.get("catalog_path"))
        self._last_refresh_check = time.monotonic()
        return {
            "provider": self.provider,
            **stats,
        }

    def refresh_if_changed(self, min_interval_s: float = 2.0) -> bool:
        if not self._index.is_connected():
            return False
        now = time.monotonic()
        if min_interval_s > 0 and (now - self._last_refresh_check) < min_interval_s:
            return False
        self._last_refresh_check = now
        cat_path = self._index.get_status().get("catalog_path")
        if not isinstance(cat_path, str) or not cat_path or not os.path.isfile(cat_path):
            return False
        cur_mtime = _get_catalog_mtime_ns(cat_path)
        if cur_mtime > 0 and cur_mtime != self._last_mtime_ns:
            try:
                self.load_catalog_readonly(cat_path)
                return True
            except Exception as e:
                logger.debug("Auto-refresh Lightroom catalog skipped: %s", e)
        return False

    def disconnect(self) -> None:
        self._index.disconnect()
        self._last_mtime_ns = 0
        self._last_refresh_check = 0.0

    def is_connected(self) -> bool:
        return self._index.is_connected()

    def get_indexed_paths(self) -> list[str]:
        return self._index.get_indexed_paths()

    def lookup(self, path: str) -> Optional[CatalogPhotoMeta]:
        raw = self._index.lookup(path)
        if raw is None:
            return None
        pick = _safe_int(raw.get("pick"), 0)
        raw_img_id = raw.get("edited_image_id")
        if raw_img_id is None:
            raw_img_id = raw.get("image_id")
        img_id_val = _safe_int(raw_img_id, -1)
        return CatalogPhotoMeta(
            rating=max(0, min(5, _safe_int(raw.get("rating"), 0))),
            pick=pick,
            rejected=(pick == -1),
            label=str(raw.get("label") or ""),
            edited=bool(raw.get("edited", False)),
            edit_count=max(0, _safe_int(raw.get("edit_count"), 0)),
            collections=max(0, _safe_int(raw.get("collections"), 0)),
            virtual_copy=bool(raw.get("virtual_copy", False)),
            is_published=bool(raw.get("published", False)),
            is_stack_leader=bool(raw.get("stack_leader", False)),
            source="lightroom",
            image_id=(img_id_val if img_id_val >= 0 else None),
        )

    def get_status(self) -> dict[str, Any]:
        st = self._index.get_status()
        st["provider"] = self.provider
        st["photo_count"] = int(st.get("indexed_count", 0))
        st["pending_rejects"] = get_pending_rejects_count(LIGHTROOM_REJECTS_FILE)
        st["plugin_dir"] = LIGHTROOM_PLUGIN_DIR
        st["rejects_file"] = LIGHTROOM_REJECTS_FILE
        return st

    def detect_catalogs(
        self, search_roots: Optional[list[str]] = None
    ) -> list[dict[str, Any]]:
        return detect_lightroom_catalogs(search_roots=search_roots)

    def export_rejects(
        self,
        paths: list[str],
        output_file: Optional[str] = None,
    ) -> dict[str, Any]:
        target = output_file if output_file else LIGHTROOM_REJECTS_FILE
        res = export_lightroom_rejects(paths, output_file=target)
        return {
            "provider": self.provider,
            **res,
        }


def _decode_darktable_flags(flags_raw: Any) -> tuple[int, bool]:
    """Decodes darktable `images.flags` bitmask for both < 3.6 and >= 3.6 schemas.

    Returns `(rating, is_rejected)`:
      - `raw_stars = flags & 7`
      - `is_rejected = bool(flags & 8) or (raw_stars == 6)`
      - `rating = 0 if raw_stars >= 6 else min(5, raw_stars)`
    """
    flags = _safe_int(flags_raw, 0)
    raw_stars = flags & 7
    is_rejected = bool(flags & 8) or (raw_stars == 6)
    rating = 0 if raw_stars >= 6 else min(5, raw_stars)
    return rating, is_rejected


def _read_darktable_schema_version(cur: sqlite3.Cursor) -> Optional[int]:
    """Reads the darktable library schema version.

    Real darktable catalogs store it in `db_info(key='version')` and leave
    `PRAGMA user_version` at 0, so `db_info` is preferred and `user_version`
    is only a fallback (e.g. older/synthetic catalogs).
    """
    try:
        cur.execute("SELECT value FROM db_info WHERE key = 'version'")
        row = cur.fetchone()
        if row and row[0] is not None:
            v = _safe_int(row[0], 0)
            if v > 0:
                return v
    except sqlite3.Error:
        pass
    try:
        cur.execute("PRAGMA user_version")
        row = cur.fetchone()
        if row and row[0] is not None:
            v = _safe_int(row[0], 0)
            if v > 0:
                return v
    except sqlite3.Error as e:
        logger.debug("Could not read darktable PRAGMA user_version: %s", e)
    return None


_DT_VERSION_WARNED: set[tuple[str, int]] = set()


_MAX_CATALOG_SNAPSHOT_BYTES = 4 * 1024 * 1024 * 1024  # 4 GB safety cap for temp snapshots


def _harden_readonly_sqlite(conn: sqlite3.Connection) -> None:
    """Applies defensive SQLite PRAGMAs for untrusted external catalog databases."""
    for pragma in (
        "PRAGMA query_only = ON",
        "PRAGMA trusted_schema = OFF",
        "PRAGMA cell_size_check = ON",
    ):
        try:
            conn.execute(pragma)
        except sqlite3.Error:
            pass


def _read_darktable_sqlite_readonly(
    db_path: str,
) -> tuple[dict[str, CatalogPhotoMeta], Optional[int]]:
    """Opens a darktable `library.db` strictly read-only and returns `(index, schema_version)`."""
    uri_path = f"{Path(db_path).resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri_path, uri=True, timeout=3.0)
    try:
        _harden_readonly_sqlite(conn)
        cur = conn.cursor()
        schema_version = _read_darktable_schema_version(cur)
        if schema_version is not None and (schema_version < 1 or schema_version > 60):
            warn_key = (os.path.normcase(str(db_path)), schema_version)
            if warn_key not in _DT_VERSION_WARNED:
                _DT_VERSION_WARNED.add(warn_key)
                logger.warning(
                    "darktable library.db schema version %s is outside tested range 1..60; continuing read-only.",
                    schema_version,
                )

        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {str(row[0]) for row in cur.fetchall() if row and row[0]}
        missing = _DARKTABLE_REQUIRED_TABLES - tables
        if missing:
            raise ValueError(
                f"Invalid darktable catalog: missing required tables ({', '.join(sorted(missing))})."
            )

        cur.execute("PRAGMA table_info(images)")
        image_cols = {str(row[1]) for row in cur.fetchall() if row and len(row) > 1}
        has_version = "version" in image_cols
        has_group_id = "group_id" in image_cols

        # 1. Real user edit counts from `history` (ignoring auto-applied base modules)
        real_edit_counts: dict[int, int] = {}
        if "history" in tables:
            try:
                cur.execute("PRAGMA table_info(history)")
                hist_cols = {str(row[1]) for row in cur.fetchall() if row and len(row) > 1}
                hist_sql = (
                    _SQL_DARKTABLE_HISTORY_ENABLED
                    if "enabled" in hist_cols
                    else _SQL_DARKTABLE_HISTORY_ALL
                )
                cur.execute(hist_sql)
                for img_id, operation in cur.fetchall():
                    if img_id is None:
                        continue
                    op_name = str(operation or "").strip().lower()
                    if not op_name or op_name in _DARKTABLE_BASE_MODULES:
                        continue
                    iid = _safe_int(img_id, -1)
                    if iid >= 0:
                        real_edit_counts[iid] = real_edit_counts.get(iid, 0) + 1
            except sqlite3.Error as e:
                logger.debug("Optional darktable history query skipped: %s", e)

        # 2. Color labels from `color_labels`
        color_labels_by_img: dict[int, list[int]] = {}
        if "color_labels" in tables:
            try:
                cur.execute(_SQL_DARKTABLE_COLOR_LABELS)
                for img_id, color_val in cur.fetchall():
                    if img_id is None:
                        continue
                    iid = _safe_int(img_id, -1)
                    cid = _safe_int(color_val, -1)
                    if iid >= 0 and cid in _DARKTABLE_COLOR_LABELS:
                        color_labels_by_img.setdefault(iid, []).append(cid)
            except sqlite3.Error as e:
                logger.debug("Optional darktable color_labels query skipped: %s", e)

        # 3. User tags (excluding internal `darktable|%` system tags)
        user_tags_by_img: dict[int, set[int]] = {}
        if "tagged_images" in tables and "tags" in tables:
            try:
                cur.execute(_SQL_DARKTABLE_USER_TAGS)
                for img_id, tag_id in cur.fetchall():
                    if img_id is None or tag_id is None:
                        continue
                    iid = _safe_int(img_id, -1)
                    tid = _safe_int(tag_id, -1)
                    if iid >= 0 and tid >= 0:
                        user_tags_by_img.setdefault(iid, set()).add(tid)
            except sqlite3.Error as e:
                logger.debug("Optional darktable tag query skipped: %s", e)

        # 4. Join images + film_rolls and aggregate virtual duplicates per file path
        version_expr = "i.version" if has_version else "0 AS version"
        group_expr = "i.group_id" if has_group_id else "0 AS group_id"
        images_sql = _SQL_DARKTABLE_IMAGES_TEMPLATE.format(  # nosec B608
            version_expr=version_expr,
            group_expr=group_expr,
        )
        cur.execute(images_sql)
        rows = cur.fetchall()

        group_counts: dict[int, int] = {}
        if has_group_id:
            for row in rows:
                gid = _safe_int(row[5], 0)
                if gid > 0:
                    group_counts[gid] = group_counts.get(gid, 0) + 1

        grouped: dict[str, dict[str, Any]] = {}
        for folder_raw, filename_raw, img_id_raw, flags_raw, version_raw, group_id_raw in rows:
            folder_str = str(folder_raw or "").strip()
            filename_str = str(filename_raw or "").strip()
            if not folder_str or not filename_str:
                continue

            full_path = os.path.normpath(os.path.join(folder_str, filename_str))
            key = os.path.normcase(full_path)

            img_id = _safe_int(img_id_raw, -1)
            version = _safe_int(version_raw, 0)
            group_id = _safe_int(group_id_raw, 0)
            is_stack_leader = bool(
                has_group_id
                and group_id > 0
                and img_id == group_id
                and group_counts.get(group_id, 0) > 1
            )
            rating, is_rejected = _decode_darktable_flags(flags_raw)
            edit_count = real_edit_counts.get(img_id, 0)
            has_real_edit = edit_count > 0

            cids = sorted(set(color_labels_by_img.get(img_id, [])))
            label = ", ".join(_DARKTABLE_COLOR_LABELS[c] for c in cids) if cids else ""
            tag_ids = user_tags_by_img.get(img_id, set())

            agg = grouped.get(key)
            if agg is None:
                grouped[key] = {
                    "rating": rating,
                    "all_rejected": is_rejected,
                    "label": label,
                    "edited": has_real_edit,
                    "edit_count": edit_count,
                    "tag_ids": set(tag_ids),
                    "virtual_copy": version > 0,
                    "is_stack_leader": is_stack_leader,
                    "image_id": img_id if img_id >= 0 else None,
                    "edited_image_id": img_id if (img_id >= 0 and has_real_edit) else None,
                }
            else:
                agg["rating"] = max(agg["rating"], rating)
                agg["all_rejected"] = agg["all_rejected"] and is_rejected
                if not agg["label"] and label:
                    agg["label"] = label
                agg["edited"] = agg["edited"] or has_real_edit
                agg["edit_count"] = max(agg["edit_count"], edit_count)
                agg["tag_ids"].update(tag_ids)
                agg["virtual_copy"] = agg["virtual_copy"] or (version > 0)
                agg["is_stack_leader"] = agg["is_stack_leader"] or is_stack_leader
                if img_id >= 0:
                    if agg.get("image_id") is None:
                        agg["image_id"] = img_id
                    if has_real_edit and agg.get("edited_image_id") is None:
                        agg["edited_image_id"] = img_id

        index: dict[str, CatalogPhotoMeta] = {}
        for key, agg in grouped.items():
            rejected = bool(agg["all_rejected"])
            resolved_img_id = agg.get("edited_image_id")
            if resolved_img_id is None:
                resolved_img_id = agg.get("image_id")
            index[key] = CatalogPhotoMeta(
                rating=int(agg["rating"]),
                pick=-1 if rejected else 0,
                rejected=rejected,
                label=str(agg["label"]),
                edited=bool(agg["edited"]),
                edit_count=int(agg["edit_count"]),
                collections=len(agg["tag_ids"]),
                virtual_copy=bool(agg["virtual_copy"]),
                is_stack_leader=bool(agg["is_stack_leader"]),
                source="darktable",
                image_id=int(resolved_img_id) if resolved_img_id is not None else None,
            )
        return index, schema_version
    finally:
        conn.close()


def _iter_default_darktable_config_dirs() -> list[str]:
    """Returns candidate darktable config directories in platform priority order."""
    dirs: list[str] = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        dirs.append(os.path.join(local_app_data, "darktable"))
    xdg_config_home = os.environ.get("XDG_CONFIG_HOME")
    if xdg_config_home and xdg_config_home.strip():
        dirs.append(os.path.join(os.path.expanduser(xdg_config_home.strip()), "darktable"))
    dirs.append(os.path.expanduser("~/.config/darktable"))
    dirs.append(
        os.path.expanduser("~/.var/app/org.darktable.Darktable/config/darktable")
    )
    dirs.append(os.path.expanduser("~/snap/darktable/current/.config/darktable"))
    return dirs


def _resolve_default_darktable_luarc() -> str:
    """Resolves the default darktable `luarc` path for the current platform.

    On Windows, uses `%LOCALAPPDATA%\\darktable\\luarc`. On Linux/POSIX, prefers
    the highest-priority config directory that already contains `library.db` or
    `luarc` (`$XDG_CONFIG_HOME/darktable`, `~/.config/darktable`, Flatpak, Snap),
    falling back to `$XDG_CONFIG_HOME/darktable/luarc` or `~/.config/darktable/luarc`.
    """
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return os.path.join(local_app_data, "darktable", "luarc")

    xdg_config_home = os.environ.get("XDG_CONFIG_HOME")
    posix_dirs: list[str] = []
    if xdg_config_home and xdg_config_home.strip():
        posix_dirs.append(
            os.path.join(os.path.expanduser(xdg_config_home.strip()), "darktable")
        )
    posix_dirs.append(os.path.expanduser("~/.config/darktable"))
    posix_dirs.append(
        os.path.expanduser("~/.var/app/org.darktable.Darktable/config/darktable")
    )
    posix_dirs.append(os.path.expanduser("~/snap/darktable/current/.config/darktable"))

    for cfg_dir in posix_dirs:
        if os.path.isfile(os.path.join(cfg_dir, "library.db")) or os.path.isfile(
            os.path.join(cfg_dir, "luarc")
        ):
            return os.path.join(cfg_dir, "luarc")

    return os.path.join(posix_dirs[0], "luarc")


def detect_darktable_catalogs(
    search_roots: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    """Detects darktable `library.db` catalogs in standard locations or custom roots.

    Checks Windows `%LOCALAPPDATA%\\darktable\\library.db` as well as Linux/macOS
    native (`$XDG_CONFIG_HOME/darktable/library.db`, `~/.config/darktable/library.db`),
    Flatpak (`~/.var/app/org.darktable.Darktable/config/darktable/library.db`), and
    Snap (`~/snap/darktable/current/.config/darktable/library.db`) locations by default.
    Returns `[{"path", "name", "size_mb", "mtime"}]` sorted by `mtime` desc.
    """
    candidates: list[str] = []
    if search_roots is None:
        for cfg_dir in _iter_default_darktable_config_dirs():
            candidates.append(os.path.join(cfg_dir, "library.db"))
    else:
        for raw_root in search_roots:
            if not raw_root:
                continue
            expanded = os.path.expanduser(str(raw_root))
            if os.path.isfile(expanded) and expanded.lower().endswith(".db"):
                candidates.append(expanded)
            elif os.path.isdir(expanded):
                root_abs = os.path.normpath(os.path.abspath(expanded))
                root_depth = root_abs.rstrip(os.sep).count(os.sep)
                for dirpath, dirnames, filenames in os.walk(root_abs):
                    cur_depth = os.path.normpath(dirpath).rstrip(os.sep).count(os.sep) - root_depth
                    if cur_depth >= 2:
                        dirnames[:] = []
                    for fname in filenames:
                        if fname.lower() == "library.db":
                            candidates.append(os.path.join(dirpath, fname))

    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_path in candidates:
        if not raw_path or not os.path.isfile(raw_path):
            continue
        full_path = os.path.normpath(os.path.abspath(raw_path))
        key = os.path.normcase(full_path)
        if key in seen:
            continue
        try:
            st = os.stat(full_path)
        except OSError:
            continue
        seen.add(key)
        found.append(
            {
                "path": full_path,
                "name": os.path.basename(full_path),
                "size_mb": round(st.st_size / (1024.0 * 1024.0), 2),
                "mtime": float(st.st_mtime),
            }
        )

    found.sort(key=lambda item: item["mtime"], reverse=True)
    return found


def export_darktable_rejects(
    paths: list[str],
    output_file: str = DARKTABLE_REJECTS_FILE,
) -> dict[str, Any]:
    """Atomically writes a reject list JSON for the DupFinder Pro darktable Lua script."""
    clean_paths: list[str] = []
    seen: set[str] = set()
    for raw in paths or []:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned or "\x00" in cleaned:
            continue
        norm = os.path.normpath(cleaned)
        key = os.path.normcase(norm)
        if key not in seen:
            seen.add(key)
            clean_paths.append(norm)

    payload = {
        "version": APP_VERSION,
        "provider": "darktable",
        "exported_at": datetime.now().isoformat(),
        "count": len(clean_paths),
        "paths": clean_paths,
    }

    parent = os.path.dirname(output_file)
    if parent:
        os.makedirs(parent, exist_ok=True)

    tmp_path = f"{output_file}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp_path, output_file)

    return {
        "ok": True,
        "provider": "darktable",
        "exported": len(clean_paths),
        "rejects_file": output_file,
        "paths": clean_paths,
    }


class DarktableCatalogAdapter(BaseCatalogAdapter):
    """Thread-safe read-only adapter for darktable's `library.db` SQLite catalog."""

    provider: str = "darktable"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.catalog_path: Optional[str] = None
        self._index: dict[str, CatalogPhotoMeta] = {}
        self.indexed_count: int = 0
        self.rated_count: int = 0
        self.edited_count: int = 0
        self.stack_leader_count: int = 0
        self.schema_version: Optional[int] = None
        self.last_error: Optional[str] = None
        self._last_mtime_ns: int = 0
        self._last_refresh_check: float = 0.0

    def load_catalog_readonly(self, catalog_path: str) -> dict[str, Any]:
        """Validates and indexes a darktable `.db` catalog strictly read-only.

        Falls back to a temporary snapshot directory (including `-wal` and `-shm`
        sidecars so recent in-session star ratings are preserved) if darktable
        holds a file lock, and always removes the snapshot in `finally`.
        """
        if not isinstance(catalog_path, str) or not catalog_path.strip() or "\x00" in catalog_path:
            raise ValueError("A valid darktable library.db file path is required.")

        cleaned = catalog_path.strip().strip('"').strip("'").strip()
        norm_path = os.path.normpath(os.path.abspath(os.path.expanduser(cleaned)))
        if not norm_path.lower().endswith(".db"):
            raise ValueError("Selected darktable catalog file must have a .db extension.")
        if not os.path.isfile(norm_path):
            raise ValueError(f"darktable catalog file not found: {norm_path}")

        tmp_dir_path: Optional[str] = None
        try:
            try:
                index, schema_version = _read_darktable_sqlite_readonly(norm_path)
            except sqlite3.OperationalError as lock_err:
                logger.info(
                    "darktable catalog '%s' appears locked (%s); reading temporary WAL-aware snapshot.",
                    norm_path,
                    lock_err,
                )
                if os.path.getsize(norm_path) > _MAX_CATALOG_SNAPSHOT_BYTES:
                    raise ValueError("darktable catalog exceeds 4 GB temporary snapshot safety limit.")
                tmp_dir_path = tempfile.mkdtemp(prefix="dupfinder_dt_")
                base_name = os.path.basename(norm_path)
                tmp_db_path = os.path.join(tmp_dir_path, base_name)
                shutil.copy2(norm_path, tmp_db_path)
                for suffix in ("-wal", "-shm"):
                    sidecar_src = f"{norm_path}{suffix}"
                    if os.path.isfile(sidecar_src):
                        try:
                            shutil.copy2(sidecar_src, f"{tmp_db_path}{suffix}")
                        except OSError:
                            pass
                index, schema_version = _read_darktable_sqlite_readonly(tmp_db_path)
        except Exception as e:
            with self._lock:
                self.last_error = str(e)
            raise
        finally:
            if tmp_dir_path and os.path.isdir(tmp_dir_path):
                shutil.rmtree(tmp_dir_path, ignore_errors=True)

        indexed_count = len(index)
        rated_count = sum(1 for meta in index.values() if meta.rating > 0)
        edited_count = sum(1 for meta in index.values() if meta.edited)
        stack_leader_count = sum(1 for meta in index.values() if meta.is_stack_leader)
        cur_mtime = _get_catalog_mtime_ns(norm_path)

        with self._lock:
            self.catalog_path = norm_path
            self._index = index
            self.indexed_count = indexed_count
            self.rated_count = rated_count
            self.edited_count = edited_count
            self.stack_leader_count = stack_leader_count
            self.schema_version = schema_version
            self.last_error = None
            self._last_mtime_ns = cur_mtime
            self._last_refresh_check = time.monotonic()

        return {
            "provider": self.provider,
            "catalog_path": norm_path,
            "indexed_count": indexed_count,
            "rated_count": rated_count,
            "edited_count": edited_count,
            "stack_leader_count": stack_leader_count,
            "schema_version": schema_version,
        }

    def refresh_if_changed(self, min_interval_s: float = 2.0) -> bool:
        with self._lock:
            cat_path = self.catalog_path
            last_mtime = self._last_mtime_ns
            last_check = self._last_refresh_check
        if not cat_path or not os.path.isfile(cat_path):
            return False
        now = time.monotonic()
        if min_interval_s > 0 and (now - last_check) < min_interval_s:
            return False
        with self._lock:
            self._last_refresh_check = now
        cur_mtime = _get_catalog_mtime_ns(cat_path)
        if cur_mtime > 0 and cur_mtime != last_mtime:
            try:
                self.load_catalog_readonly(cat_path)
                return True
            except Exception as e:
                logger.debug("Auto-refresh darktable catalog skipped: %s", e)
        return False

    def disconnect(self) -> None:
        with self._lock:
            self.catalog_path = None
            self._index = {}
            self.indexed_count = 0
            self.rated_count = 0
            self.edited_count = 0
            self.stack_leader_count = 0
            self.schema_version = None
            self.last_error = None

    def is_connected(self) -> bool:
        with self._lock:
            return self.catalog_path is not None

    def get_indexed_paths(self) -> list[str]:
        with self._lock:
            return list(self._index.keys())

    def lookup(self, path: str) -> Optional[CatalogPhotoMeta]:
        if not path or not isinstance(path, str):
            return None
        key = os.path.normcase(os.path.normpath(path))
        with self._lock:
            if not self._index:
                return None
            return self._index.get(key)

    def get_status(self) -> dict[str, Any]:
        pending_rejects = get_pending_rejects_count(DARKTABLE_REJECTS_FILE)
        with self._lock:
            return {
                "provider": self.provider,
                "connected": self.catalog_path is not None,
                "catalog_path": self.catalog_path,
                "indexed_count": self.indexed_count,
                "photo_count": self.indexed_count,
                "rated_count": self.rated_count,
                "edited_count": self.edited_count,
                "stack_leader_count": self.stack_leader_count,
                "schema_version": self.schema_version,
                "pending_rejects": pending_rejects,
                "plugin_dir": DARKTABLE_PLUGIN_DIR,
                "rejects_file": DARKTABLE_REJECTS_FILE,
                "error": self.last_error,
            }

    def detect_catalogs(
        self, search_roots: Optional[list[str]] = None
    ) -> list[dict[str, Any]]:
        return detect_darktable_catalogs(search_roots=search_roots)

    def export_rejects(
        self,
        paths: list[str],
        output_file: Optional[str] = None,
    ) -> dict[str, Any]:
        target = output_file if output_file else DARKTABLE_REJECTS_FILE
        return export_darktable_rejects(paths, output_file=target)


# ---------------------------------------------------------------------------
# digiKam (`digikam4.db`) Read-Only Catalog Bridge (v9.20.1)
# ---------------------------------------------------------------------------

_DIGIKAM_COLOR_TAGS: dict[str, str] = {
    "color label red": "Red",
    "color label orange": "Red",
    "color label yellow": "Yellow",
    "color label green": "Green",
    "color label blue": "Blue",
    "color label magenta": "Purple",
    "color label purple": "Purple",
}


def detect_digikam_catalogs(
    search_roots: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    """Detects digiKam `digikam4.db` SQLite catalogs in standard locations or custom roots."""
    candidates: list[str] = []
    if search_roots:
        for root in search_roots:
            if not root:
                continue
            p = os.path.normpath(str(root))
            if os.path.isfile(win_long_path(p)) and p.lower().endswith(".db"):
                candidates.append(p)
            elif os.path.isdir(win_long_path(p)):
                cand = os.path.join(p, "digikam4.db")
                if os.path.isfile(win_long_path(cand)):
                    candidates.append(cand)
    else:
        home = os.path.expanduser("~")
        default_dirs = [
            os.path.join(home, "Pictures"),
            os.path.join(home, "Bilder"),
            os.path.join(home, ".local", "share", "digikam"),
            os.path.join(home, ".config", "digikam"),
        ]
        for env_key in ("APPDATA", "LOCALAPPDATA"):
            env_val = os.environ.get(env_key)
            if env_val:
                default_dirs.append(os.path.join(env_val, "digikam"))
        for d in default_dirs:
            cand = os.path.join(d, "digikam4.db")
            if os.path.isfile(win_long_path(cand)):
                candidates.append(os.path.normpath(cand))

    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in candidates:
        key = os.path.normcase(p)
        if key in seen:
            continue
        seen.add(key)
        try:
            st = os.stat(win_long_path(p))
            results.append(
                {
                    "path": p,
                    "name": os.path.basename(p),
                    "size_bytes": int(st.st_size),
                    "mtime": float(st.st_mtime),
                    "provider": "digikam",
                }
            )
        except OSError:
            continue
    return results


def _resolve_digikam_root_path(identifier: str, specific_path: str) -> str:
    """Reconstructs a filesystem root path from digiKam `AlbumRoots.identifier` & `specificPath`."""
    from urllib.parse import unquote

    spec = unquote(str(specific_path or "").strip())
    ident = str(identifier or "").strip()
    # Handle Windows/Linux drive/mount hints like `volumeid:?path=C:/My%20Photos` or `volumeid:?uuid=...`
    if "path=" in ident.lower():
        idx = ident.lower().find("path=")
        base = unquote(ident[idx + 5 :].split("&", 1)[0].strip())
        if base:
            if spec and spec != "/":
                return os.path.normpath(os.path.join(base, spec.lstrip("/\\")))
            return os.path.normpath(base)
    return os.path.normpath(spec) if spec else ""


def _read_digikam_sqlite_readonly(db_path: str) -> dict[str, CatalogPhotoMeta]:
    """Reads `digikam4.db` strictly read-only (`mode=ro` + defensive SQLite PRAGMAs)."""
    norm_db = os.path.normpath(db_path)
    if not os.path.isfile(win_long_path(norm_db)):
        raise FileNotFoundError(f"digiKam catalog not found: {norm_db}")

    uri = f"{Path(norm_db).resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    try:
        _harden_readonly_sqlite(conn)
        conn.row_factory = sqlite3.Row
        tables = {
            str(r[0]).lower()
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if not {"albumroots", "albums", "images"}.issubset(tables):
            raise ValueError("Selected SQLite file is not a valid digiKam digikam4.db catalog")

        root_map: dict[int, str] = {}
        for row in conn.execute("SELECT id, identifier, specificPath FROM AlbumRoots"):
            root_map[int(row["id"])] = _resolve_digikam_root_path(
                str(row["identifier"] or ""),
                str(row["specificPath"] or ""),
            )

        album_map: dict[int, str] = {}
        for row in conn.execute("SELECT id, albumRoot, relativePath FROM Albums"):
            base = root_map.get(int(row["albumRoot"]), "")
            rel = str(row["relativePath"] or "").strip("/\\")
            album_dir = os.path.normpath(os.path.join(base, rel)) if (base and rel) else (base or rel)
            album_map[int(row["id"])] = album_dir

        ratings_map: dict[int, int] = {}
        if "imageinformation" in tables:
            for row in conn.execute("SELECT imageid, rating FROM ImageInformation"):
                try:
                    r_val = int(row["rating"])
                    if r_val > 0:
                        ratings_map[int(row["imageid"])] = min(5, r_val)
                except (TypeError, ValueError):
                    pass

        tags_by_image: dict[int, list[str]] = {}
        color_by_image: dict[int, str] = {}
        pick_by_image: dict[int, int] = {}
        if {"imagetags", "tags"}.issubset(tables):
            for row in conn.execute(
                "SELECT it.imageid, t.name FROM ImageTags it JOIN Tags t ON t.id = it.tagid"
            ):
                iid = int(row["imageid"])
                tname = str(row["name"] or "").strip()
                if not tname:
                    continue
                low = tname.lower()
                if low in _DIGIKAM_COLOR_TAGS:
                    color_by_image[iid] = _DIGIKAM_COLOR_TAGS[low]
                elif low == "pick label rejected":
                    pick_by_image[iid] = -1
                elif low == "pick label accepted":
                    pick_by_image[iid] = 1
                elif not low.startswith("_digikam_internal_tags_") and not low.startswith("color label ") and not low.startswith("pick label "):
                    tags_by_image.setdefault(iid, []).append(tname)

        edited_ids: set[int] = set()
        if "imagehistory" in tables:
            for row in conn.execute("SELECT imageid, history FROM ImageHistory"):
                if str(row["history"] or "").strip():
                    edited_ids.add(int(row["imageid"]))
        if "imagerelations" in tables:
            for row in conn.execute("SELECT subject FROM ImageRelations WHERE type = 2"):
                edited_ids.add(int(row["subject"]))

        index: dict[str, CatalogPhotoMeta] = {}
        for row in conn.execute("SELECT id, album, name, status FROM Images"):
            if row["status"] is not None and int(row["status"]) != 1:
                continue
            iid = int(row["id"])
            album_dir = album_map.get(int(row["album"]), "")
            fname = str(row["name"] or "").strip()
            if not album_dir or not fname:
                continue
            full_path = os.path.normpath(os.path.join(album_dir, fname))
            key = os.path.normcase(full_path)
            p_flag = pick_by_image.get(iid, 0)
            is_ed = iid in edited_ids
            user_tags = tags_by_image.get(iid, [])
            index[key] = CatalogPhotoMeta(
                rating=ratings_map.get(iid, 0),
                pick=p_flag,
                rejected=(p_flag == -1),
                label=color_by_image.get(iid, ""),
                edited=is_ed,
                edit_count=1 if is_ed else 0,
                collections=len(user_tags),
                source="digikam",
                image_id=iid,
            )
        return index
    finally:
        conn.close()


class DigiKamCatalogAdapter(BaseCatalogAdapter):
    """Thread-safe read-only adapter for digiKam's `digikam4.db` SQLite catalog (v9.20.1)."""

    provider: str = "digikam"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.catalog_path: Optional[str] = None
        self._index: dict[str, CatalogPhotoMeta] = {}
        self._last_mtime: float = 0.0
        self._last_check_ts: float = 0.0
        self.indexed_count: int = 0
        self.rated_count: int = 0
        self.edited_count: int = 0
        self.last_error: Optional[str] = None

    def load_catalog_readonly(self, catalog_path: str) -> dict[str, Any]:
        if not isinstance(catalog_path, str) or not catalog_path.strip() or "\x00" in catalog_path:
            raise ValueError("A valid digiKam digikam4.db file path is required.")
        norm = os.path.normpath(os.path.abspath(os.path.expanduser(catalog_path.strip())))
        if not norm.lower().endswith(".db"):
            raise ValueError("Selected digiKam catalog file must have a .db extension.")
        if not os.path.isfile(win_long_path(norm)):
            raise ValueError(f"digiKam catalog file not found: {norm}")
        tmp_dir_path: Optional[str] = None
        try:
            try:
                index = _read_digikam_sqlite_readonly(norm)
            except sqlite3.OperationalError as lock_err:
                logger.info(
                    "digiKam catalog '%s' appears locked (%s); reading temporary WAL-aware snapshot.",
                    norm,
                    lock_err,
                )
                if os.path.getsize(win_long_path(norm)) > _MAX_CATALOG_SNAPSHOT_BYTES:
                    raise ValueError("digiKam catalog exceeds 4 GB temporary snapshot safety limit.")
                tmp_dir_path = tempfile.mkdtemp(prefix="dupfinder_dk_")
                base_name = os.path.basename(norm)
                tmp_db_path = os.path.join(tmp_dir_path, base_name)
                shutil.copy2(win_long_path(norm), tmp_db_path)
                for suffix in ("-wal", "-shm"):
                    sidecar_src = f"{norm}{suffix}"
                    if os.path.isfile(win_long_path(sidecar_src)):
                        try:
                            shutil.copy2(win_long_path(sidecar_src), f"{tmp_db_path}{suffix}")
                        except OSError:
                            pass
                index = _read_digikam_sqlite_readonly(tmp_db_path)
        except Exception as exc:
            with self._lock:
                self.last_error = str(exc)
            raise
        finally:
            if tmp_dir_path and os.path.isdir(tmp_dir_path):
                shutil.rmtree(tmp_dir_path, ignore_errors=True)

        mtime = float(_get_catalog_mtime_ns(norm))
        rated = sum(1 for m in index.values() if m.rating > 0)
        edited = sum(1 for m in index.values() if m.edited)
        with self._lock:
            self.catalog_path = norm
            self._index = index
            self._last_mtime = mtime
            self.indexed_count = len(index)
            self.rated_count = rated
            self.edited_count = edited
            self.last_error = None
        return {
            "provider": self.provider,
            "catalog_path": norm,
            "indexed_count": len(index),
            "rated_count": rated,
            "edited_count": edited,
        }

    def refresh_if_changed(self, min_interval_s: float = 2.0) -> bool:
        now = time.monotonic()
        with self._lock:
            cat_path = self.catalog_path
            prev_mtime = self._last_mtime
            if min_interval_s > 0.0 and (now - self._last_check_ts) < min_interval_s:
                return False
            self._last_check_ts = now
        if not cat_path or not os.path.isfile(win_long_path(cat_path)):
            return False
        try:
            cur_mtime = float(_get_catalog_mtime_ns(cat_path))
            if cur_mtime and cur_mtime != prev_mtime:
                self.load_catalog_readonly(cat_path)
                return True
        except Exception as exc:
            with self._lock:
                self.last_error = str(exc)
        return False

    def disconnect(self) -> None:
        with self._lock:
            self.catalog_path = None
            self._index = {}
            self._last_mtime = 0.0
            self.indexed_count = 0
            self.rated_count = 0
            self.edited_count = 0
            self.last_error = None

    def is_connected(self) -> bool:
        with self._lock:
            return self.catalog_path is not None

    def get_indexed_paths(self) -> list[str]:
        with self._lock:
            return list(self._index.keys())

    def lookup(self, path: str) -> Optional[CatalogPhotoMeta]:
        if not path or not isinstance(path, str):
            return None
        key = os.path.normcase(os.path.normpath(path))
        with self._lock:
            return self._index.get(key) if self._index else None

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "provider": self.provider,
                "connected": self.catalog_path is not None,
                "catalog_path": self.catalog_path,
                "indexed_count": self.indexed_count,
                "photo_count": self.indexed_count,
                "rated_count": self.rated_count,
                "edited_count": self.edited_count,
                "stack_leader_count": 0,
                "schema_version": "digikam4",
                "pending_rejects": 0,
                "plugin_dir": "",
                "rejects_file": "",
                "error": self.last_error,
            }

    def detect_catalogs(
        self, search_roots: Optional[list[str]] = None
    ) -> list[dict[str, Any]]:
        return detect_digikam_catalogs(search_roots=search_roots)

    def export_rejects(
        self,
        paths: list[str],
        output_file: Optional[str] = None,
    ) -> dict[str, Any]:
        clean = _clean_unique_paths(paths)
        return {
            "ok": True,
            "provider": self.provider,
            "exported": len(clean),
            "count": len(clean),
            "rejects_file": "",
            "note": "digiKam syncs ratings & rejects via standard .xmp sidecars.",
        }


def _clean_unique_paths(paths: Optional[list[Any]]) -> list[str]:
    clean: list[str] = []
    seen: set[str] = set()
    for raw in paths or []:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned or "\x00" in cleaned:
            continue
        norm = os.path.normpath(cleaned)
        key = os.path.normcase(norm)
        if key not in seen:
            seen.add(key)
            clean.append(norm)
    return clean


def export_catalog_actions(
    provider: str,
    picks: Optional[list[str]] = None,
    rejects: Optional[list[str]] = None,
    labels: Optional[dict[str, list[str]]] = None,
    groups: Optional[list[dict[str, Any]]] = None,
    tags: Optional[list[dict[str, Any]]] = None,
    output_file: str = CATALOG_ACTIONS_FILE,
    ratings: Optional[dict[Any, list[str]]] = None,
    collections: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Atomically writes unified bidirectional catalog actions JSON (schema v2)."""
    prov = str(provider or "lightroom").strip().lower() or "lightroom"
    clean_picks = _clean_unique_paths(picks)
    clean_rejects = _clean_unique_paths(rejects)

    clean_labels: dict[str, list[str]] = {"green": [], "red": []}
    if isinstance(labels, dict):
        for color_key, color_paths in labels.items():
            ck = str(color_key or "").strip().lower()
            if not ck:
                continue
            merged_color = list(clean_labels.get(ck, [])) + list(color_paths or [])
            cleaned_color = _clean_unique_paths(merged_color)
            if ck in ("green", "red") or ck in _VALID_CATALOG_COLORS:
                if ck in ("green", "red") or cleaned_color:
                    clean_labels[ck] = cleaned_color
            elif cleaned_color:
                clean_labels[ck] = cleaned_color

    clean_ratings: dict[str, list[str]] = {}
    if isinstance(ratings, dict):
        for r_key, r_paths in ratings.items():
            if isinstance(r_key, bool):
                continue
            rk_str = str(r_key).strip()
            if rk_str in ("1", "2", "3", "4", "5"):
                merged_r = list(clean_ratings.get(rk_str, [])) + list(r_paths or [])
                cleaned_r = _clean_unique_paths(merged_r)
                if cleaned_r:
                    clean_ratings[rk_str] = cleaned_r

    clean_groups: list[dict[str, Any]] = []
    for grp in groups or []:
        if not isinstance(grp, dict):
            continue
        leader_list = _clean_unique_paths([grp.get("leader")])
        if not leader_list:
            continue
        leader = leader_list[0]
        members = _clean_unique_paths(grp.get("members"))
        label = str(grp.get("label") or "").strip()
        clean_groups.append(
            {
                "leader": leader,
                "members": members,
                "label": label,
            }
        )

    clean_tags: list[dict[str, Any]] = []
    for item in tags or []:
        if not isinstance(item, dict):
            continue
        tag_name = str(item.get("tag") or "").strip()
        tag_paths = _clean_unique_paths(item.get("paths"))
        if not tag_name or not tag_paths:
            continue
        clean_tags.append(
            {
                "tag": tag_name,
                "paths": tag_paths,
            }
        )

    clean_collections: list[dict[str, Any]] = []
    for col in collections or []:
        if not isinstance(col, dict):
            continue
        col_name = str(col.get("name") or "").strip() or "GlassBox Selection"
        col_paths = _clean_unique_paths(col.get("paths"))
        if not col_paths:
            continue
        clean_collections.append(
            {
                "name": col_name,
                "paths": col_paths,
            }
        )

    payload = {
        "schema_version": 2,
        "version": APP_VERSION,
        "provider": prov,
        "exported_at": datetime.now().isoformat(),
        "picks": clean_picks,
        "rejects": clean_rejects,
        "labels": clean_labels,
        "ratings": clean_ratings,
        "groups": clean_groups,
        "tags": clean_tags,
        "collections": clean_collections,
    }

    parent = os.path.dirname(output_file)
    if parent:
        os.makedirs(parent, exist_ok=True)

    tmp_path = f"{output_file}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp_path, output_file)

    total_rated = sum(len(v) for v in clean_ratings.values())
    total_color_labels = sum(
        len(v) for k, v in clean_labels.items() if k in _VALID_CATALOG_COLORS
    )

    counts_dict: dict[str, int] = {
        "picks": len(clean_picks),
        "rejects": len(clean_rejects),
        "groups": len(clean_groups),
        "tags": len(clean_tags),
        "ratings": total_rated,
        "color_labels": total_color_labels,
    }
    if clean_collections:
        counts_dict["collections"] = len(clean_collections)

    return {
        "ok": True,
        "provider": prov,
        "actions_file": output_file,
        "counts": counts_dict,
    }


def install_lightroom_plugin(
    plugin_dir: str = LIGHTROOM_PLUGIN_DIR,
    modules_dir: Optional[str] = None,
) -> dict[str, Any]:
    """Idempotently installs or updates `DupFinderPro.lrplugin` in Lightroom Classic's `Modules` folder."""
    if not isinstance(plugin_dir, str) or not plugin_dir.strip() or "\x00" in plugin_dir:
        raise ValueError("Invalid Lightroom plugin_dir.")

    norm_src_base = os.path.normpath(os.path.abspath(os.path.expanduser(plugin_dir.strip())))
    if norm_src_base.lower().endswith(".lrplugin") and os.path.isdir(norm_src_base):
        src_bundle_dir = norm_src_base
    else:
        src_bundle_dir = os.path.join(norm_src_base, "DupFinderPro.lrplugin")

    if not os.path.isdir(src_bundle_dir):
        raise FileNotFoundError(f"Lightroom plugin bundle not found: {src_bundle_dir}")

    for required_lua in ("Info.lua", "ImportRejects.lua"):
        req_path = os.path.join(src_bundle_dir, required_lua)
        if not os.path.isfile(req_path):
            raise FileNotFoundError(
                f"Required Lightroom plugin file missing: {req_path}"
            )

    if modules_dir is None or (isinstance(modules_dir, str) and not modules_dir.strip()):
        if os.name == "nt":
            appdata = os.environ.get("APPDATA") or os.path.expanduser("~\\AppData\\Roaming")
            raw_modules = os.path.join(appdata, "Adobe", "Lightroom", "Modules")
        elif sys.platform == "darwin":
            raw_modules = os.path.expanduser(
                "~/Library/Application Support/Adobe/Lightroom/Modules"
            )
        else:
            raw_modules = os.path.expanduser("~/.local/share/Adobe/Lightroom/Modules")
    else:
        if not isinstance(modules_dir, str) or "\x00" in modules_dir:
            raise ValueError("Invalid Lightroom modules_dir.")
        raw_modules = os.path.expanduser(modules_dir.strip())

    norm_modules_dir = os.path.normpath(os.path.abspath(raw_modules))
    target_plugin_dir = os.path.join(norm_modules_dir, "DupFinderPro.lrplugin")

    src_files: list[tuple[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(src_bundle_dir):
        dirnames[:] = [d for d in dirnames if d != "__pycache__" and not d.startswith(".")]
        for fname in sorted(filenames):
            if fname.endswith(".tmp") or fname.startswith("."):
                continue
            full_src = os.path.join(dirpath, fname)
            if os.path.isfile(full_src):
                rel_path = os.path.relpath(full_src, src_bundle_dir)
                src_files.append((rel_path, full_src))

    existed_before = os.path.isdir(target_plugin_dir)
    if existed_before and src_files:
        all_identical = True
        for rel_path, full_src in src_files:
            dst_file = os.path.join(target_plugin_dir, rel_path)
            if not os.path.isfile(dst_file):
                all_identical = False
                break
            try:
                with open(full_src, "rb") as fs, open(dst_file, "rb") as fd:
                    if fs.read() != fd.read():
                        all_identical = False
                        break
            except OSError:
                all_identical = False
                break
        if all_identical:
            return {
                "ok": True,
                "installed_path": target_plugin_dir,
                "modules_dir": norm_modules_dir,
                "already_installed": True,
                "updated": False,
                "files_copied": 0,
            }

    os.makedirs(target_plugin_dir, exist_ok=True)
    copied_count = 0
    for rel_path, full_src in src_files:
        dst_file = os.path.join(target_plugin_dir, rel_path)
        dst_parent = os.path.dirname(dst_file)
        if dst_parent:
            os.makedirs(dst_parent, exist_ok=True)
        with open(full_src, "rb") as fs:
            data = fs.read()
        tmp_dst = f"{dst_file}.tmp"
        with open(tmp_dst, "wb") as fd:
            fd.write(data)
        os.replace(tmp_dst, dst_file)
        copied_count += 1

    return {
        "ok": True,
        "installed_path": target_plugin_dir,
        "modules_dir": norm_modules_dir,
        "already_installed": False,
        "updated": existed_before,
        "files_copied": copied_count,
    }


def install_darktable_lua_bridge(
    plugin_dir: str = DARKTABLE_PLUGIN_DIR,
    luarc_path: Optional[str] = None,
) -> dict[str, Any]:
    """Idempotently registers `dupfinder_bridge.lua` inside darktable's `luarc` file.

    Self-heals stale `package.path` entries if the application folder moved since
    initial installation, creating a timestamped backup (`luarc.bak.<YYYYMMDD_HHMMSS>`)
    before modifying an existing `luarc` and writing UTF-8 without BOM atomically.
    """
    norm_plugin_dir = os.path.normpath(os.path.abspath(os.path.expanduser(str(plugin_dir))))
    lua_script = os.path.join(norm_plugin_dir, "dupfinder_bridge.lua")
    if not os.path.isfile(lua_script):
        raise FileNotFoundError(
            f"darktable Lua bridge script not found: {lua_script}"
        )

    if luarc_path is None or not str(luarc_path).strip():
        target_luarc = _resolve_default_darktable_luarc()
    else:
        cleaned = str(luarc_path).strip()
        if "\x00" in cleaned:
            raise ValueError("Invalid luarc_path.")
        target_luarc = os.path.expanduser(cleaned)

    norm_luarc = os.path.normpath(os.path.abspath(target_luarc))
    parent_dir = os.path.dirname(norm_luarc)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    existing_content = ""
    existed = os.path.isfile(norm_luarc)
    if existed:
        with open(norm_luarc, "r", encoding="utf-8", errors="replace") as fh:
            existing_content = fh.read()
        if existing_content.startswith("\ufeff"):
            existing_content = existing_content.lstrip("\ufeff")

    plugin_dir_fwd = norm_plugin_dir.replace("\\", "/").rstrip("/")
    expected_pkg_token = f"{plugin_dir_fwd}/?.lua"

    had_existing_require = bool(_LUARC_BRIDGE_REQUIRE_RE.search(existing_content))
    if had_existing_require:
        has_expected_pkg = (
            expected_pkg_token.lower() in existing_content.lower()
            if os.name == "nt"
            else expected_pkg_token in existing_content
        )
        if has_expected_pkg:
            return {
                "ok": True,
                "luarc_path": norm_luarc,
                "backup_path": None,
                "already_installed": True,
                "updated_path": False,
                "plugin_dir": norm_plugin_dir,
            }

    backup_path: Optional[str] = None
    if existed:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = f"{norm_luarc}.bak.{ts}"
        shutil.copy2(norm_luarc, backup_path)

    base_content = existing_content
    updated_path = False
    if had_existing_require:
        updated_path = True
        stripped = _LUARC_STALE_BLOCK_RE.sub("", base_content)
        kept_lines = [
            ln for ln in stripped.splitlines() if not _LUARC_STALE_LINE_RE.match(ln)
        ]
        base_content = "\n".join(kept_lines).strip()
        if base_content:
            base_content += "\n"

    snippet = (
        f"-- GlassBox Photo Bridge (v{APP_VERSION})\n"
        f'package.path = package.path .. ";{plugin_dir_fwd}/?.lua"\n'
        'require "dupfinder_bridge"\n'
    )
    if base_content:
        sep = "" if base_content.endswith("\n") else "\n"
        new_content = f"{base_content}{sep}\n{snippet}"
    else:
        new_content = snippet

    tmp_path = f"{norm_luarc}.tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(new_content)
    os.replace(tmp_path, norm_luarc)

    return {
        "ok": True,
        "luarc_path": norm_luarc,
        "backup_path": backup_path,
        "already_installed": False,
        "updated_path": updated_path,
        "plugin_dir": norm_plugin_dir,
    }


__all__ = [
    "BaseCatalogAdapter",
    "CatalogPhotoMeta",
    "DarktableCatalogAdapter",
    "LightroomCatalogAdapter",
    "detect_darktable_catalogs",
    "export_catalog_actions",
    "export_darktable_rejects",
    "install_darktable_lua_bridge",
    "install_lightroom_plugin",
]
