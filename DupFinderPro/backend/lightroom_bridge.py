"""Read-only Adobe Lightroom Classic (.lrcat) catalog bridge & reject list exporter.

SAFETY INVARIANT:
    DupFinder Pro NEVER writes to a Lightroom Classic `.lrcat` database.
    All SQLite connections are opened strictly with `mode=ro` (`uri=True`).
    If Lightroom Classic holds a file lock on the catalog, a short-lived
    temporary copy is read in read-only mode and deleted immediately in `finally`.
"""

from datetime import datetime
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
from typing import Any, Optional

from config import APP_VERSION, LIGHTROOM_PLUGIN_DIR, LIGHTROOM_REJECTS_FILE

logger = logging.getLogger(__name__)

_REQUIRED_TABLES = frozenset(
    {
        "AgLibraryRootFolder",
        "AgLibraryFolder",
        "AgLibraryFile",
        "Adobe_images",
    }
)

_SQL_CATALOG_BASE = """
    SELECT
        r.absolutePath,
        f.pathFromRoot,
        lf.baseName,
        lf.extension,
        i.id_local,
        i.rating,
        i.pick,
        {color_expr},
        {copy_expr}
    FROM Adobe_images AS i
    JOIN AgLibraryFile AS lf ON i.rootFile = lf.id_local
    JOIN AgLibraryFolder AS f ON lf.folder = f.id_local
    JOIN AgLibraryRootFolder AS r ON f.rootFolder = r.id_local
"""

_SQL_DEVELOP_COUNTS = """
    SELECT image, COUNT(*)
    FROM Adobe_libraryImageDevelopHistoryStep
    GROUP BY image
"""

_SQL_COLLECTION_COUNTS = """
    SELECT image, COUNT(*)
    FROM AgLibraryCollectionImage
    GROUP BY image
"""

_SQL_PUBLISHED_IMAGES = """
    SELECT DISTINCT image
    FROM AgLibraryPublishedCollectionImage
"""

_SQL_STACK_LEADERS = """
    SELECT image
    FROM AgLibraryFolderStackImage
    WHERE position = 1
      AND stack IN (
          SELECT stack
          FROM AgLibraryFolderStackImage
          GROUP BY stack
          HAVING COUNT(*) > 1
      )
"""


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def _get_lrcat_mtime_ns(path: Optional[str]) -> int:
    """Returns max st_mtime_ns across a `.lrcat` database and its `-wal`/`-shm` sidecars."""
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


def _build_full_path(
    root_abs: Any,
    path_from_root: Any,
    base_name: Any,
    extension: Any,
) -> Optional[str]:
    root_str = str(root_abs or "").strip()
    base_str = str(base_name or "").strip()
    if not root_str or not base_str:
        return None
    ext_str = str(extension or "").strip().lstrip(".")
    filename = f"{base_str}.{ext_str}" if ext_str else base_str
    rel_folder = str(path_from_root or "").strip().lstrip("/\\")
    if rel_folder:
        joined = os.path.join(root_str, rel_folder, filename)
    else:
        joined = os.path.join(root_str, filename)
    return os.path.normpath(joined)


def _read_lrcat_sqlite_readonly(db_path: str) -> dict[str, dict[str, Any]]:
    """Opens `db_path` strictly read-only and returns a normalized-path metadata map."""
    uri_path = f"{Path(db_path).resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri_path, uri=True, timeout=3.0)
    try:
        for _pragma in (
            "PRAGMA query_only = ON",
            "PRAGMA trusted_schema = OFF",
            "PRAGMA cell_size_check = ON",
        ):
            try:
                conn.execute(_pragma)
            except sqlite3.Error:
                pass
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {str(row[0]) for row in cur.fetchall() if row and row[0]}
        missing = _REQUIRED_TABLES - tables
        if missing:
            raise ValueError(
                f"Invalid Lightroom Classic catalog: missing required tables ({', '.join(sorted(missing))})."
            )

        cur.execute("PRAGMA table_info(Adobe_images)")
        image_cols = {str(row[1]) for row in cur.fetchall() if row and len(row) > 1}
        has_color_labels = "colorLabels" in image_cols
        has_copy_name = "copyName" in image_cols

        edit_counts: dict[int, int] = {}
        if "Adobe_libraryImageDevelopHistoryStep" in tables:
            try:
                cur.execute(_SQL_DEVELOP_COUNTS)
                for img_id, cnt in cur.fetchall():
                    if img_id is not None:
                        edit_counts[_safe_int(img_id)] = _safe_int(cnt)
            except sqlite3.Error as e:
                logger.debug("Optional Lightroom develop history query skipped: %s", e)

        collection_counts: dict[int, int] = {}
        if "AgLibraryCollectionImage" in tables:
            try:
                cur.execute(_SQL_COLLECTION_COUNTS)
                for img_id, cnt in cur.fetchall():
                    if img_id is not None:
                        collection_counts[_safe_int(img_id)] = _safe_int(cnt)
            except sqlite3.Error as e:
                logger.debug("Optional Lightroom collection query skipped: %s", e)

        published_images: set[int] = set()
        if "AgLibraryPublishedCollectionImage" in tables:
            try:
                cur.execute(_SQL_PUBLISHED_IMAGES)
                for row_pub in cur.fetchall():
                    if row_pub and row_pub[0] is not None:
                        published_images.add(_safe_int(row_pub[0]))
            except sqlite3.Error as e:
                logger.debug("Optional Lightroom published collection query skipped: %s", e)

        stack_leader_images: set[int] = set()
        if "AgLibraryFolderStackImage" in tables:
            try:
                cur.execute(_SQL_STACK_LEADERS)
                for row_stack in cur.fetchall():
                    if row_stack and row_stack[0] is not None:
                        stack_leader_images.add(_safe_int(row_stack[0]))
            except sqlite3.Error as e:
                logger.debug("Optional Lightroom stack leader query skipped: %s", e)

        # Static column expressions only (no user input) — bandit-safe
        color_expr = "i.colorLabels" if has_color_labels else "'' AS colorLabels"
        copy_expr = "i.copyName" if has_copy_name else "'' AS copyName"
        query = _SQL_CATALOG_BASE.format(color_expr=color_expr, copy_expr=copy_expr)  # nosec B608
        cur.execute(query)

        index: dict[str, dict[str, Any]] = {}
        for row in cur.fetchall():
            (
                root_abs,
                path_from_root,
                base_name,
                extension,
                img_id,
                rating_raw,
                pick_raw,
                label_raw,
                copy_name_raw,
            ) = row
            full_path = _build_full_path(root_abs, path_from_root, base_name, extension)
            if not full_path:
                continue

            rating = max(0, min(5, _safe_int(rating_raw, 0)))
            pick = _safe_int(pick_raw, 0)
            if pick > 0:
                pick = 1
            elif pick < 0:
                pick = -1
            label = str(label_raw or "").strip()
            img_id_int = _safe_int(img_id, -1)
            edit_count = edit_counts.get(img_id_int, 0)
            edited = edit_count > 0
            collections = collection_counts.get(img_id_int, 0)
            virtual_copy = bool(copy_name_raw is not None and str(copy_name_raw).strip() != "")
            published = img_id_int in published_images
            stack_leader = img_id_int in stack_leader_images

            key = os.path.normcase(full_path)
            existing = index.get(key)
            entry = {
                "path": full_path,
                "rating": rating,
                "pick": pick,
                "label": label,
                "edit_count": edit_count,
                "edited": edited,
                "collections": collections,
                "virtual_copy": virtual_copy,
                "published": published,
                "stack_leader": stack_leader,
                "image_id": img_id_int if img_id_int >= 0 else None,
                "edited_image_id": img_id_int if (img_id_int >= 0 and edited) else None,
            }
            if existing is None:
                index[key] = entry
            else:
                # Merge virtual copies conservatively: keep highest rating, pick, edit count, collections, published
                existing["rating"] = max(existing["rating"], rating)
                if pick == 1 or existing["pick"] == 1:
                    existing["pick"] = 1
                elif existing["pick"] == 0 and pick == -1:
                    existing["pick"] = -1
                if not existing["label"] and label:
                    existing["label"] = label
                existing["edit_count"] = max(existing["edit_count"], edit_count)
                existing["edited"] = existing["edited"] or edited
                if img_id_int >= 0:
                    if edited and not existing.get("edited_image_id"):
                        existing["edited_image_id"] = img_id_int
                    if existing.get("image_id") is None:
                        existing["image_id"] = img_id_int
                existing["collections"] = existing.get("collections", 0) + collections
                existing["virtual_copy"] = existing.get("virtual_copy", False) or virtual_copy
                existing["published"] = existing.get("published", False) or published
                existing["stack_leader"] = existing.get("stack_leader", False) or stack_leader

        return index
    finally:
        conn.close()


class LightroomCatalogIndex:
    """Thread-safe in-memory index of a read-only Lightroom Classic `.lrcat` catalog."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.catalog_path: Optional[str] = None
        self._index: dict[str, dict[str, Any]] = {}
        self.indexed_count: int = 0
        self.rated_count: int = 0
        self.edited_count: int = 0
        self.published_count: int = 0
        self.stack_leader_count: int = 0
        self.last_error: Optional[str] = None
        self._last_mtime_ns: int = 0

    def load_catalog_readonly(self, lrcat_path: str) -> dict[str, Any]:
        """Validates and indexes a `.lrcat` file strictly read-only.

        Falls back to a temporary copy if the `.lrcat` is locked by a running
        Lightroom Classic instance, cleaning up the copy reliably in `finally`.
        """
        if not isinstance(lrcat_path, str) or not lrcat_path.strip() or "\x00" in lrcat_path:
            raise ValueError("A valid .lrcat file path is required.")

        cleaned = lrcat_path.strip().strip('"').strip("'").strip()
        norm_path = os.path.normpath(os.path.abspath(os.path.expanduser(cleaned)))
        if not norm_path.lower().endswith(".lrcat"):
            raise ValueError("Selected file must have a .lrcat extension.")
        if not os.path.isfile(norm_path):
            raise ValueError(f"Lightroom catalog file not found: {norm_path}")

        tmp_dir_path: Optional[str] = None
        try:
            try:
                index = _read_lrcat_sqlite_readonly(norm_path)
            except sqlite3.OperationalError as lock_err:
                logger.info(
                    "Lightroom catalog '%s' appears locked (%s); reading temporary WAL-aware snapshot.",
                    norm_path,
                    lock_err,
                )
                tmp_dir_path = tempfile.mkdtemp(prefix="glassbox_lrcat_")
                tmp_lrcat_path = os.path.join(tmp_dir_path, os.path.basename(norm_path))
                shutil.copy2(norm_path, tmp_lrcat_path)
                for suffix in ("-wal", "-shm"):
                    sidecar_src = f"{norm_path}{suffix}"
                    if os.path.isfile(sidecar_src):
                        try:
                            shutil.copy2(sidecar_src, f"{tmp_lrcat_path}{suffix}")
                        except OSError:
                            pass
                index = _read_lrcat_sqlite_readonly(tmp_lrcat_path)
        except Exception as e:
            with self._lock:
                self.last_error = str(e)
            raise
        finally:
            if tmp_dir_path and os.path.isdir(tmp_dir_path):
                shutil.rmtree(tmp_dir_path, ignore_errors=True)

        indexed_count = len(index)
        rated_count = sum(1 for v in index.values() if v.get("rating", 0) > 0)
        edited_count = sum(1 for v in index.values() if v.get("edited"))
        published_count = sum(1 for v in index.values() if v.get("published"))
        stack_leader_count = sum(1 for v in index.values() if v.get("stack_leader"))
        cur_mtime_ns = _get_lrcat_mtime_ns(norm_path)

        with self._lock:
            self.catalog_path = norm_path
            self._index = index
            self.indexed_count = indexed_count
            self.rated_count = rated_count
            self.edited_count = edited_count
            self.published_count = published_count
            self.stack_leader_count = stack_leader_count
            self.last_error = None
            self._last_mtime_ns = cur_mtime_ns

        return {
            "catalog_path": norm_path,
            "indexed_count": indexed_count,
            "rated_count": rated_count,
            "edited_count": edited_count,
            "published_count": published_count,
            "stack_leader_count": stack_leader_count,
        }

    def disconnect(self) -> None:
        """Clears the loaded catalog index."""
        with self._lock:
            self.catalog_path = None
            self._index = {}
            self.indexed_count = 0
            self.rated_count = 0
            self.edited_count = 0
            self.published_count = 0
            self.stack_leader_count = 0
            self.last_error = None
            self._last_mtime_ns = 0

    def is_connected(self) -> bool:
        with self._lock:
            return self.catalog_path is not None

    def get_indexed_paths(self) -> list[str]:
        """Returns all indexed catalog file paths (preserving original case when available)."""
        with self._lock:
            return [str(v.get("path") or k) for k, v in self._index.items()]

    def lookup(self, path: str) -> Optional[dict[str, Any]]:
        """Looks up Lightroom metadata for a local file path (case-normalized on Windows)."""
        if not path or not isinstance(path, str):
            return None
        key = os.path.normcase(os.path.normpath(path))
        with self._lock:
            if not self._index:
                return None
            entry = self._index.get(key)
            return dict(entry) if entry is not None else None

    def get_status(self) -> dict[str, Any]:
        pending_rejects = get_pending_rejects_count(LIGHTROOM_REJECTS_FILE)
        with self._lock:
            return {
                "connected": self.catalog_path is not None,
                "catalog_path": self.catalog_path,
                "indexed_count": self.indexed_count,
                "rated_count": self.rated_count,
                "edited_count": self.edited_count,
                "published_count": self.published_count,
                "stack_leader_count": self.stack_leader_count,
                "pending_rejects": pending_rejects,
                "plugin_dir": LIGHTROOM_PLUGIN_DIR,
                "rejects_file": LIGHTROOM_REJECTS_FILE,
                "error": self.last_error,
            }


def get_pending_rejects_count(rejects_file: str = LIGHTROOM_REJECTS_FILE) -> int:
    """Returns the number of pending reject paths stored in `rejects_file`."""
    if not rejects_file or not os.path.isfile(rejects_file):
        return 0
    try:
        with open(rejects_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError, ValueError):
        return 0
    if not isinstance(data, dict):
        return 0
    paths = data.get("paths")
    if isinstance(paths, list):
        return len(paths)
    cnt = data.get("count")
    if isinstance(cnt, int) and not isinstance(cnt, bool) and cnt >= 0:
        return cnt
    return 0


def detect_lightroom_catalogs(
    search_roots: Optional[list[str]] = None,
    max_depth: int = 3,
) -> list[dict[str, Any]]:
    """Scans standard Lightroom Classic directories (up to `max_depth`) for `.lrcat` files.

    Ignores `Backups` folders, `.lrdata` bundles, and `*Helper*.lrcat` / `*Previews*.lrcat`.
    Returns a list of `{"path", "name", "size_mb", "mtime"}` dicts sorted by `mtime` descending.
    """
    if search_roots is None:
        roots = [
            os.path.expanduser("~/Pictures/Lightroom"),
            os.path.expanduser("~/OneDrive/Pictures/Lightroom"),
            os.path.expanduser("~/Pictures"),
        ]
    else:
        roots = [os.path.expanduser(str(r)) for r in search_roots if r]

    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    for raw_root in roots:
        if not raw_root or not os.path.isdir(raw_root):
            continue
        root_abs = os.path.normpath(os.path.abspath(raw_root))
        root_depth = root_abs.rstrip(os.sep).count(os.sep)

        for dirpath, dirnames, filenames in os.walk(root_abs):
            cur_depth = os.path.normpath(dirpath).rstrip(os.sep).count(os.sep) - root_depth
            if cur_depth >= max_depth:
                dirnames[:] = []
            else:
                dirnames[:] = [
                    d
                    for d in dirnames
                    if d.lower() != "backups" and not d.lower().endswith(".lrdata")
                ]

            for fname in filenames:
                low = fname.lower()
                if not low.endswith(".lrcat"):
                    continue
                if "helper" in low or "previews" in low:
                    continue
                full_path = os.path.normpath(os.path.join(dirpath, fname))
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
                        "name": fname,
                        "size_mb": round(st.st_size / (1024.0 * 1024.0), 2),
                        "mtime": float(st.st_mtime),
                    }
                )

    found.sort(key=lambda item: item["mtime"], reverse=True)
    return found


def export_lightroom_rejects(
    paths: list[str],
    output_file: str = LIGHTROOM_REJECTS_FILE,
) -> dict[str, Any]:
    """Atomically writes a reject list JSON for the DupFinder Pro Lightroom Classic plugin."""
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
        "exported": len(clean_paths),
        "rejects_file": output_file,
        "paths": clean_paths,
    }
