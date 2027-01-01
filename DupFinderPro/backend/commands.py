import json
import os
import re
import shutil
import logging
import time
import uuid
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple
from send2trash import send2trash

from config import (
    SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
    VAULT_DIR,
    VAULT_METADATA,
)
from backend.quality_utils import extract_exif_summary
from backend.video_utils import extract_video_creation_timestamp
from utils.helpers import win_long_path
from utils.image_io import open_image_header_safe

logger = logging.getLogger(__name__)

_EXIF_DATE_RE = re.compile(r"^(\d{4})[:\-](\d{2})[:\-](\d{2})")
_EXIF_DATETIME_FULL_RE = re.compile(
    r"^(\d{4})[:\-](\d{2})[:\-](\d{2})[T\s]+(\d{2}):(\d{2}):(\d{2})"
)
_TAG_EXIF_IFD = 0x8769
_TAG_DATETIME = 306
_TAG_DATETIME_ORIGINAL = 36867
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
_WINDOWS_INVALID_CHARS = frozenset('<>:"|?*')


def validate_safe_filename(name: str) -> str:
    """Validates and normalizes a plain filename without path traversal or reserved device names."""
    if not isinstance(name, str):
        raise ValueError("Filename must be a string.")
    if "\x00" in name:
        raise ValueError("Filename must not contain null bytes.")
    if any(ord(c) < 32 for c in name):
        raise ValueError("Filename must not contain control characters.")

    cleaned = name.strip(" ")
    if not cleaned:
        raise ValueError("Filename must not be empty.")
    if len(cleaned) > 200:
        raise ValueError("Filename must not exceed 200 characters.")
    if "/" in cleaned or "\\" in cleaned:
        raise ValueError("Filename must not contain path separators.")
    if ".." in cleaned or cleaned == ".":
        raise ValueError("Filename must not contain '..' or be '.'.")
    if any(c in _WINDOWS_INVALID_CHARS for c in cleaned):
        raise ValueError("Filename contains invalid special characters.")
    if cleaned.endswith(".") or cleaned.endswith(" "):
        raise ValueError("Filename must not end with a dot or space.")

    stem_split = os.path.splitext(cleaned)[0].strip(" ").upper()
    stem_first = cleaned.split(".", 1)[0].strip(" ").upper()
    if stem_split in _WINDOWS_RESERVED_NAMES or stem_first in _WINDOWS_RESERVED_NAMES:
        raise ValueError(f"Filename '{cleaned}' uses a reserved Windows device name.")

    if os.path.basename(cleaned) != cleaned:
        raise ValueError("Invalid filename.")

    return cleaned


def _is_same_file(path_a: str, path_b: str) -> bool:
    try:
        return os.path.samefile(path_a, path_b)
    except OSError:
        return False


DEFAULT_SIDECAR_EXTENSIONS: Tuple[str, ...] = (".xmp", ".dop", ".pp3", ".cos")


def _normalize_sidecar_extensions(
    extensions: Optional[Iterable[str]] = None,
) -> Tuple[str, ...]:
    if extensions is None:
        return DEFAULT_SIDECAR_EXTENSIONS
    out: List[str] = []
    seen: Set[str] = set()
    for raw in extensions:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip().lower()
        if not cleaned:
            continue
        if not cleaned.startswith("."):
            cleaned = f".{cleaned}"
        if (
            len(cleaned) < 2
            or len(cleaned) > 16
            or "/" in cleaned
            or "\\" in cleaned
            or ".." in cleaned
            or "\x00" in cleaned
            or any(ord(c) < 32 or c.isspace() for c in cleaned)
        ):
            continue
        if cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
            if len(out) >= 12:
                break
    return tuple(out)


def find_sidecar_files(
    path: str,
    extensions: Optional[Iterable[str]] = None,
) -> list[str]:
    """
    Finds existing sidecar files in the same directory as `path` matching:
    - `<stem><ext>` (e.g. `IMG_1234.xmp`, `IMG_1234.cos`)
    - `<filename><ext>` (e.g. `IMG_1234.CR3.xmp`, `IMG_1234.CR3.dop`, `IMG_1234.CR3.pp3`)
    - darktable numbered duplicate sidecars `<stem>_<digits><orig_ext><ext>`
      (e.g. `IMG_1234_01.CR3.xmp`, `IMG_1234_02.CR3.xmp` — strictly digits after `_`)
    case-insensitively and deduplicated via `os.path.normcase`.
    Returns an empty list if `path` itself ends with one of the sidecar extensions.
    """
    if not isinstance(path, str) or not path.strip():
        return []
    exts = _normalize_sidecar_extensions(extensions)
    if not exts:
        return []
    norm_path = os.path.normpath(path)
    basename = os.path.basename(norm_path)
    if not basename or basename.lower().endswith(exts):
        return []
    parent_dir = os.path.dirname(norm_path)
    if not parent_dir or not os.path.isdir(win_long_path(parent_dir)):
        return []

    stem, orig_ext = os.path.splitext(basename)
    target_names_lower: Set[str] = set()
    for ext in exts:
        target_names_lower.add(f"{basename}{ext}".lower())
        if stem:
            target_names_lower.add(f"{stem}{ext}".lower())

    dup_sidecar_re = (
        re.compile(
            rf"^{re.escape(stem)}_(\d+){re.escape(orig_ext)}({'|'.join(re.escape(e) for e in exts)})$",
            re.IGNORECASE,
        )
        if (stem and orig_ext)
        else None
    )

    self_key = os.path.normcase(norm_path)
    seen: Set[str] = set()
    found: List[str] = []
    try:
        with os.scandir(win_long_path(parent_dir)) as it:
            for entry in it:
                try:
                    if entry.name.lower() not in target_names_lower and not (
                        dup_sidecar_re is not None and dup_sidecar_re.fullmatch(entry.name)
                    ):
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    cand = os.path.normpath(os.path.join(parent_dir, entry.name))
                    key = os.path.normcase(cand)
                    if key == self_key or key in seen:
                        continue
                    seen.add(key)
                    found.append(cand)
                except OSError:
                    continue
    except OSError:
        return []

    found.sort(key=lambda p: (len(os.path.basename(p)), os.path.normcase(p)))
    return found


def _compute_target_sidecar_name(
    sidecar_name: str,
    old_basename: str,
    new_basename: str,
) -> str:
    """Computes the target sidecar filename when renaming or consolidating its parent file."""
    sidecar_ext = os.path.splitext(sidecar_name)[1]
    if sidecar_name.lower() == f"{old_basename}{sidecar_ext}".lower():
        return f"{new_basename}{sidecar_ext}"

    old_stem, old_ext = os.path.splitext(old_basename)
    new_stem, new_ext = os.path.splitext(new_basename)
    if old_stem and old_ext and sidecar_ext:
        dup_re = re.compile(
            rf"^{re.escape(old_stem)}(_\d+){re.escape(old_ext)}{re.escape(sidecar_ext)}$",
            re.IGNORECASE,
        )
        match = dup_re.fullmatch(sidecar_name)
        if match:
            return f"{new_stem}{match.group(1)}{new_ext}{sidecar_ext}"

    return f"{new_stem}{sidecar_ext}"


def find_xmp_sidecars(path: str) -> list[str]:
    """Backward-compatible wrapper for finding `.xmp` sidecar files."""
    return find_sidecar_files(path, (".xmp",))


def _atomic_rename_file(src: str, dst: str) -> None:
    """Atomically renames `src` to `dst`, supporting case-only renames on Windows."""
    if src == dst:
        return
    if os.path.normcase(src) == os.path.normcase(dst):
        parent = os.path.dirname(src) or "."
        tmp_path = os.path.join(parent, f".dupfinder_ren_{uuid.uuid4().hex[:8]}.tmp")
        os.replace(win_long_path(src), win_long_path(tmp_path))
        try:
            os.replace(win_long_path(tmp_path), win_long_path(dst))
        except OSError:
            try:
                os.replace(win_long_path(tmp_path), win_long_path(src))
            except OSError as rollback_err:
                logger.error("Rollback failed for %s -> %s: %s", tmp_path, src, rollback_err)
            raise
        return
    os.replace(win_long_path(src), win_long_path(dst))


def _resolve_date_subdir(path: str) -> str:
    """
    Resolves a 'YYYY/YYYY-MM' date subdirectory for `path`.
    Reads EXIF DateTimeOriginal (36867) or DateTime (306) for images,
    falling back to file mtime, and finally 'unknown_date'.
    """
    if path and path.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS) and os.path.isfile(win_long_path(path)):
        try:
            with open_image_header_safe(win_long_path(path)) as img:
                exif = img.getexif()
                if exif:
                    sub_exif: Dict[int, Any] = {}
                    try:
                        ifd = exif.get_ifd(_TAG_EXIF_IFD)
                        if ifd:
                            sub_exif = dict(ifd)
                    except Exception as e:
                        logger.debug("EXIF IFD read skipped for %s: %s", path, e)

                    raw_dt = (
                        sub_exif.get(_TAG_DATETIME_ORIGINAL)
                        or exif.get(_TAG_DATETIME_ORIGINAL)
                        or sub_exif.get(_TAG_DATETIME)
                        or exif.get(_TAG_DATETIME)
                    )
                    if raw_dt is not None:
                        if isinstance(raw_dt, bytes):
                            text = raw_dt.decode("utf-8", errors="ignore").strip("\x00 ").strip()
                        else:
                            text = str(raw_dt).strip("\x00 ").strip()
                        match = _EXIF_DATE_RE.match(text)
                        if match:
                            year, month = int(match.group(1)), int(match.group(2))
                            if 1900 <= year <= 2200 and 1 <= month <= 12:
                                return f"{year:04d}/{year:04d}-{month:02d}"
        except Exception as e:
            logger.debug("EXIF date extraction failed for %s: %s", path, e)

    try:
        mtime = os.path.getmtime(path)
        dt = datetime.fromtimestamp(mtime)
        if 1900 <= dt.year <= 2200:
            return f"{dt.year:04d}/{dt.year:04d}-{dt.month:02d}"
    except (OSError, OverflowError, ValueError) as e:
        logger.debug("mtime date extraction failed for %s: %s", path, e)

    return "unknown_date"


def _resolve_consolidate_dest(
    target_dir: str,
    src_path: str,
    organize_by_date: bool = True,
    reserved: Optional[Set[str]] = None,
) -> str:
    """Computes a collision-free destination path in `target_dir[/YYYY/YYYY-MM]/<filename>`."""
    dest_dir = target_dir
    if organize_by_date:
        subdir = _resolve_date_subdir(src_path)
        dest_dir = os.path.join(target_dir, *subdir.split("/"))

    basename = os.path.basename(src_path)
    stem, ext = os.path.splitext(basename)
    res_set = reserved if reserved is not None else set()

    candidate = os.path.join(dest_dir, basename)
    norm_key = os.path.normcase(os.path.normpath(candidate))
    if norm_key not in res_set and not os.path.exists(candidate):
        res_set.add(norm_key)
        return candidate

    for idx in range(1, 10000):
        candidate = os.path.join(dest_dir, f"{stem}_{idx}{ext}")
        norm_key = os.path.normcase(os.path.normpath(candidate))
        if norm_key not in res_set and not os.path.exists(candidate):
            res_set.add(norm_key)
            return candidate

    fallback = _generate_unique_dest_path(dest_dir, basename, prefix_timestamp=False)
    res_set.add(os.path.normcase(os.path.normpath(fallback)))
    return fallback


def _generate_unique_dest_path(dest_dir: str, basename: str, prefix_timestamp: bool = False) -> str:
    """Generates a collision-free destination path inside dest_dir."""
    ts = int(time.time() * 1000)
    base, ext = os.path.splitext(basename)
    while True:
        uid = uuid.uuid4().hex[:8]
        if prefix_timestamp:
            candidate_name = f"{ts}-{uid}-{basename}"
        else:
            candidate_name = f"{base}-{ts}-{uid}{ext}"
        candidate_path = os.path.join(dest_dir, candidate_name)
        if not os.path.exists(candidate_path):
            return candidate_path


def _emit_throttled_progress(
    progress_cb: Optional[Callable[[int, int, str], None]],
    done: int,
    total: int,
    path: str,
    last_ts: float,
) -> float:
    """Emits progress on the first item, every 0.05s, and on the final item."""
    if progress_cb is None or total <= 0:
        return last_ts
    now = time.monotonic()
    if done <= 1 or done >= total or (now - last_ts) >= 0.05:
        try:
            progress_cb(min(done, total), total, os.path.basename(path or ""))
        except Exception as e:
            logger.debug("Error in command progress_cb: %s", e)
        return now
    return last_ts


class Command(ABC):
    """Abstract base class for a command."""
    @abstractmethod
    def execute(self) -> bool:
        """Executes the command. Returns True on success."""
        pass

    @abstractmethod
    def undo(self) -> bool:
        """Reverses the command. Returns True on success."""
        pass


class MoveFilesCommand(Command):
    """
    A command to move a set of files. It manages file operations and updates
    a set of processed paths, decoupled from any GUI vault view.
    """
    def __init__(
        self,
        app_state: Any,
        file_paths: Set[str],
        mode: str,
        quarantine_path: Optional[str] = None,
        vault_view: Optional[Any] = None,
        on_complete: Optional[Callable[[str, Dict[str, str]], None]] = None,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
        sync_xmp: bool = False,
        sidecar_extensions: Optional[Iterable[str]] = None,
    ):
        self.app_state = app_state
        self.original_paths = list(file_paths)
        self.mode = mode
        self.quarantine_path = quarantine_path
        self._vault_view = vault_view if vault_view is not None else getattr(app_state, 'vault_view', None)
        self.on_complete = on_complete
        self.progress_cb = progress_cb
        self.sync_xmp = bool(sync_xmp)
        self.sidecar_extensions = sidecar_extensions

        # This map stores where each file was moved to, for undo purposes.
        self._move_map: Dict[str, str] = {}  # original_path -> new_path
        self._xmp_move_map: Dict[str, str] = {}  # original_xmp_path -> new_xmp_path

    def _load_vault_metadata(self) -> Dict[str, Any]:
        if self._vault_view is not None and hasattr(self._vault_view, '_load_vault_metadata'):
            return self._vault_view._load_vault_metadata()
        if not os.path.exists(VAULT_METADATA):
            return {}
        try:
            with open(VAULT_METADATA, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError) as e:
            logger.error("Failed to load vault metadata: %s", e)
            return {}

    def _save_vault_metadata(self, vault_data: Dict[str, Any]) -> None:
        if self._vault_view is not None and hasattr(self._vault_view, '_save_vault_metadata'):
            self._vault_view._save_vault_metadata(vault_data)
            return
        try:
            os.makedirs(VAULT_DIR, exist_ok=True)
            tmp_path = f"{VAULT_METADATA}.tmp"
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump(vault_data, f, indent=2)
            os.replace(tmp_path, VAULT_METADATA)
        except OSError as e:
            logger.error("Failed to save vault metadata: %s", e)

    def _notify_complete(self, action: str, affected_map: Dict[str, str]) -> None:
        if self.on_complete is not None:
            try:
                self.on_complete(action, affected_map)
            except Exception as e:
                logger.error("Error in MoveFilesCommand on_complete callback: %s", e)

    def execute(self) -> bool:
        """Moves the files and adds their original paths to the processed_paths set."""
        self._move_map.clear()
        self._xmp_move_map.clear()
        if self.mode == "quarantine" and not self.quarantine_path:
            logger.error("Cannot execute quarantine move without quarantine_path.")
            return False

        vault_data = self._load_vault_metadata() if self.mode == "vault" else {}
        total = len(self.original_paths)
        last_progress_ts = 0.0
        original_keys = {os.path.normcase(os.path.normpath(p)) for p in self.original_paths}
        processed_xmp_keys: Set[str] = set()

        for idx, path in enumerate(self.original_paths, start=1):
            try:
                sidecars = (
                    find_sidecar_files(path, self.sidecar_extensions)
                    if self.sync_xmp
                    else []
                )
                new_path = None
                if self.mode == "trash":
                    norm_path = os.path.normpath(os.path.abspath(path))
                    send2trash(norm_path)
                    # For trash, we can't reliably restore, so new_path is a placeholder.
                    new_path = f"TRASHED_{os.path.basename(norm_path)}"
                elif self.mode == "quarantine":
                    quarantine_dir = self.quarantine_path
                    if not quarantine_dir:
                        raise ValueError("quarantine_path is required for quarantine mode.")
                    os.makedirs(win_long_path(quarantine_dir), exist_ok=True)
                    new_path = _generate_unique_dest_path(
                        quarantine_dir, os.path.basename(path), prefix_timestamp=False
                    )
                    shutil.move(win_long_path(path), win_long_path(new_path))
                elif self.mode == "vault":
                    os.makedirs(win_long_path(VAULT_DIR), exist_ok=True)
                    new_path = _generate_unique_dest_path(
                        VAULT_DIR, os.path.basename(path), prefix_timestamp=True
                    )
                    shutil.move(win_long_path(path), win_long_path(new_path))
                    vaulted_name = os.path.basename(new_path)
                    vault_data[vaulted_name] = {'original_path': path, 'timestamp': time.ctime()}

                if new_path:
                    self._move_map[path] = new_path
                    if self.app_state is not None:
                        if hasattr(self.app_state, 'processed_paths'):
                            self.app_state.processed_paths.add(path)
                        if hasattr(self.app_state, 'selection'):
                            self.app_state.selection.discard(path)

                    for xmp_path in sidecars:
                        xmp_key = os.path.normcase(os.path.normpath(xmp_path))
                        if xmp_key in original_keys or xmp_key in processed_xmp_keys:
                            continue
                        if not os.path.isfile(win_long_path(xmp_path)):
                            continue
                        try:
                            if self.mode == "trash":
                                norm_xmp = os.path.normpath(os.path.abspath(xmp_path))
                                send2trash(norm_xmp)
                                self._xmp_move_map[xmp_path] = f"TRASHED_{os.path.basename(norm_xmp)}"
                            elif self.mode == "quarantine":
                                quarantine_dir = self.quarantine_path
                                if not quarantine_dir:
                                    continue
                                xmp_dest = _generate_unique_dest_path(
                                    quarantine_dir, os.path.basename(xmp_path), prefix_timestamp=False
                                )
                                shutil.move(win_long_path(xmp_path), win_long_path(xmp_dest))
                                self._xmp_move_map[xmp_path] = xmp_dest
                            elif self.mode == "vault":
                                xmp_dest = _generate_unique_dest_path(
                                    VAULT_DIR, os.path.basename(xmp_path), prefix_timestamp=True
                                )
                                shutil.move(win_long_path(xmp_path), win_long_path(xmp_dest))
                                vaulted_xmp_name = os.path.basename(xmp_dest)
                                vault_data[vaulted_xmp_name] = {
                                    'original_path': xmp_path,
                                    'timestamp': time.ctime(),
                                    'sidecar_of': path,
                                }
                                self._xmp_move_map[xmp_path] = xmp_dest
                            processed_xmp_keys.add(xmp_key)
                        except Exception as xmp_err:
                            logger.warning("Failed to sync sidecar %s: %s", xmp_path, xmp_err)

            except Exception as e:
                logger.error("Failed to move file %s in command: %s", path, e)
            finally:
                last_progress_ts = _emit_throttled_progress(
                    self.progress_cb, idx, total, path, last_progress_ts
                )

        if self.mode == "vault":
            self._save_vault_metadata(vault_data)

        self._notify_complete("execute", dict(self._move_map))
        return True

    def undo(self) -> bool:
        """Moves the files back to their original locations and removes them from processed_paths."""
        vault_data = self._load_vault_metadata() if self.mode == "vault" else {}
        restored: Dict[str, str] = {}
        all_ok = True

        for original_path, moved_path in list(self._move_map.items()):
            try:
                if self.mode == "trash":
                    logger.warning(
                        "Cannot undo 'Move to Trash' for %s. File was sent to system trash.",
                        original_path,
                    )
                    continue

                if not os.path.exists(win_long_path(moved_path)):
                    logger.warning("Cannot undo move: source file no longer exists at %s", moved_path)
                    all_ok = False
                    continue

                if os.path.exists(win_long_path(original_path)):
                    logger.warning("Cannot undo move: destination already exists at %s", original_path)
                    all_ok = False
                    continue

                parent_dir = os.path.dirname(original_path)
                if parent_dir:
                    os.makedirs(win_long_path(parent_dir), exist_ok=True)
                shutil.move(win_long_path(moved_path), win_long_path(original_path))

                if self.mode == "vault":
                    vaulted_name = os.path.basename(moved_path)
                    vault_data.pop(vaulted_name, None)

                if self.app_state is not None and hasattr(self.app_state, 'processed_paths'):
                    self.app_state.processed_paths.discard(original_path)

                restored[original_path] = moved_path
                self._move_map.pop(original_path, None)

            except Exception as e:
                logger.error("Failed to undo move for %s: %s", moved_path, e)
                all_ok = False

        if self.mode in ("vault", "quarantine") and self._xmp_move_map:
            for orig_xmp, moved_xmp in list(self._xmp_move_map.items()):
                try:
                    if not os.path.exists(win_long_path(moved_xmp)):
                        logger.warning("Cannot undo sidecar move: missing %s", moved_xmp)
                        continue
                    if os.path.exists(win_long_path(orig_xmp)):
                        logger.warning("Cannot undo sidecar move: destination exists at %s", orig_xmp)
                        continue
                    parent_dir = os.path.dirname(orig_xmp)
                    if parent_dir:
                        os.makedirs(win_long_path(parent_dir), exist_ok=True)
                    shutil.move(win_long_path(moved_xmp), win_long_path(orig_xmp))
                    if self.mode == "vault":
                        vault_data.pop(os.path.basename(moved_xmp), None)
                    self._xmp_move_map.pop(orig_xmp, None)
                except Exception as e:
                    logger.warning("Failed to undo sidecar move for %s: %s", moved_xmp, e)

        if self.mode == "vault":
            self._save_vault_metadata(vault_data)

        self._notify_complete("undo", restored)
        return all_ok


class ReplaceWithHardlinkCommand(Command):
    """
    Replaces exact duplicate files with NTFS/POSIX hardlinks pointing to a kept copy.

    - Atomically creates a temporary hardlink in the target directory and swaps via `os.replace`.
    - Verifies same device/volume (`st_dev`), distinct inodes (`st_ino`), distinct real paths,
      and identical file size before linking.
    - Full `undo()` breaks the hardlink by writing an independent copy via `shutil.copy2` +
      `os.replace`, restoring a dedicated inode.
    """

    def __init__(
        self,
        app_state: Any,
        replacements: Dict[str, str],
        on_complete: Optional[Callable[[str, Dict[str, str]], None]] = None,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ):
        self.app_state = app_state
        self.replacements: Dict[str, str] = dict(replacements)  # dup_path -> keep_path
        self.on_complete = on_complete
        self.progress_cb = progress_cb
        self._linked_map: Dict[str, str] = {}
        self.bytes_saved: int = 0
        self.skipped: int = 0
        self.warnings: list[str] = []

    def _notify_complete(self, action: str, affected_map: Dict[str, str]) -> None:
        if self.on_complete is not None:
            try:
                self.on_complete(action, affected_map)
            except Exception as e:
                logger.error("Error in ReplaceWithHardlinkCommand on_complete callback: %s", e)

    def execute(self) -> bool:
        self._linked_map.clear()
        self.bytes_saved = 0
        self.skipped = 0
        self.warnings = []

        total = len(self.replacements)
        last_progress_ts = 0.0

        for idx, (dup_path, keep_path) in enumerate(self.replacements.items(), start=1):
            tmp_link = None
            try:
                dup_norm = os.path.normpath(dup_path)
                keep_norm = os.path.normpath(keep_path)

                if not os.path.isfile(win_long_path(dup_norm)) or not os.path.isfile(win_long_path(keep_norm)):
                    self.skipped += 1
                    self.warnings.append(f"Skipped {os.path.basename(dup_norm)}: file missing")
                    continue

                if os.path.realpath(dup_norm) == os.path.realpath(keep_norm):
                    self.skipped += 1
                    self.warnings.append(f"Skipped {os.path.basename(dup_norm)}: same real path")
                    continue

                st_dup = os.stat(win_long_path(dup_norm))
                st_keep = os.stat(win_long_path(keep_norm))

                if st_dup.st_dev != st_keep.st_dev:
                    self.skipped += 1
                    self.warnings.append(
                        f"Skipped {os.path.basename(dup_norm)}: different volumes/drives"
                    )
                    continue

                if st_dup.st_ino == st_keep.st_ino:
                    self.skipped += 1
                    self.warnings.append(
                        f"Skipped {os.path.basename(dup_norm)}: already hardlinked"
                    )
                    continue

                if st_dup.st_size != st_keep.st_size:
                    self.skipped += 1
                    self.warnings.append(
                        f"Skipped {os.path.basename(dup_norm)}: file sizes differ"
                    )
                    continue

                target_dir = os.path.dirname(dup_norm) or "."
                tmp_link = os.path.join(
                    target_dir, f".dupfinder_hl_{uuid.uuid4().hex[:8]}.tmp"
                )
                os.link(win_long_path(keep_norm), win_long_path(tmp_link))
                os.replace(win_long_path(tmp_link), win_long_path(dup_norm))
                tmp_link = None

                self._linked_map[dup_path] = keep_path
                self.bytes_saved += int(st_dup.st_size)

                if self.app_state is not None:
                    if hasattr(self.app_state, "processed_paths"):
                        self.app_state.processed_paths.add(dup_path)
                    if hasattr(self.app_state, "selection"):
                        self.app_state.selection.discard(dup_path)

            except OSError as e:
                self.skipped += 1
                self.warnings.append(f"Hardlink failed for {os.path.basename(dup_path)}: {e}")
                logger.error("Failed to hardlink %s -> %s: %s", dup_path, keep_path, e)
                if tmp_link and os.path.exists(win_long_path(tmp_link)):
                    try:
                        os.remove(win_long_path(tmp_link))
                    except OSError:
                        pass
            finally:
                last_progress_ts = _emit_throttled_progress(
                    self.progress_cb, idx, total, dup_path, last_progress_ts
                )

        self._notify_complete("execute", dict(self._linked_map))
        return bool(self._linked_map)

    def undo(self) -> bool:
        restored: Dict[str, str] = {}
        all_ok = True

        for dup_path, keep_path in list(self._linked_map.items()):
            tmp_copy = None
            try:
                dup_norm = os.path.normpath(dup_path)
                if not os.path.isfile(win_long_path(dup_norm)):
                    logger.warning("Cannot undo hardlink: file missing at %s", dup_norm)
                    all_ok = False
                    continue

                target_dir = os.path.dirname(dup_norm) or "."
                tmp_copy = os.path.join(
                    target_dir, f".dupfinder_unhl_{uuid.uuid4().hex[:8]}.tmp"
                )
                shutil.copy2(win_long_path(dup_norm), win_long_path(tmp_copy))
                os.replace(win_long_path(tmp_copy), win_long_path(dup_norm))
                tmp_copy = None

                if self.app_state is not None and hasattr(self.app_state, "processed_paths"):
                    self.app_state.processed_paths.discard(dup_path)

                restored[dup_path] = keep_path
                self._linked_map.pop(dup_path, None)
            except OSError as e:
                logger.error("Failed to undo hardlink for %s: %s", dup_path, e)
                all_ok = False
                if tmp_copy and os.path.exists(win_long_path(tmp_copy)):
                    try:
                        os.remove(win_long_path(tmp_copy))
                    except OSError:
                        pass

        self._notify_complete("undo", restored)
        return all_ok


class ConsolidateBestCommand(Command):
    """
    Consolidates the best file from each duplicate set into a target library directory,
    optionally organizing into EXIF/mtime YYYY/YYYY-MM subfolders and vaulting non-protected duplicates.

    - action == "copy_best": copies each best file collision-free via shutil.copy2.
    - action == "move_best_vault_dupes": moves unprotected best files (copies protected ones!)
      into target_dir and moves non-protected duplicate files into VAULT_DIR with VAULT_METADATA.
    - Full undo(): restores moved best files, removes newly created copies, restores vaulted
      duplicates, and cleans up processed_paths and VAULT_METADATA.
    """

    def __init__(
        self,
        app_state: Any,
        plan: List[Dict[str, Any]],
        target_dir: str,
        action: str = "copy_best",
        organize_by_date: bool = True,
        on_complete: Optional[Callable[[str, Dict[str, str]], None]] = None,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
        sync_xmp: bool = False,
        sidecar_extensions: Optional[Iterable[str]] = None,
    ):
        self.app_state = app_state
        self.plan: List[Dict[str, Any]] = [
            {
                "best_path": str(item.get("best_path", "")),
                "best_protected": bool(item.get("best_protected", False)),
                "dupe_paths": [str(p) for p in (item.get("dupe_paths") or []) if p],
            }
            for item in plan
        ]
        self.target_dir = os.path.normpath(target_dir)
        self.action = action
        self.organize_by_date = bool(organize_by_date)
        self.on_complete = on_complete
        self.progress_cb = progress_cb
        self.sync_xmp = bool(sync_xmp)
        self.sidecar_extensions = sidecar_extensions

        self._copied_files: List[str] = []
        self._moved_best: List[Tuple[str, str]] = []  # (src, dst)
        self._copied_xmp: List[str] = []
        self._moved_xmp: List[Tuple[str, str]] = []  # (src_xmp, dst_xmp)
        self._vaulted_dupes: Dict[str, str] = {}  # original_path -> vault_path
        self.consolidated_count: int = 0
        self.vaulted_count: int = 0
        self.bytes_saved: int = 0
        self.warnings: List[str] = []

    def _load_vault_metadata(self) -> Dict[str, Any]:
        if not os.path.exists(VAULT_METADATA):
            return {}
        try:
            with open(VAULT_METADATA, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError) as e:
            logger.error("Failed to load vault metadata: %s", e)
            return {}

    def _save_vault_metadata(self, vault_data: Dict[str, Any]) -> None:
        try:
            os.makedirs(VAULT_DIR, exist_ok=True)
            tmp_path = f"{VAULT_METADATA}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(vault_data, f, indent=2)
            os.replace(tmp_path, VAULT_METADATA)
        except OSError as e:
            logger.error("Failed to save vault metadata: %s", e)

    def _notify_complete(self, action: str, affected_map: Dict[str, str]) -> None:
        if self.on_complete is not None:
            try:
                self.on_complete(action, affected_map)
            except Exception as e:
                logger.error("Error in ConsolidateBestCommand on_complete callback: %s", e)

    def _cleanup_empty_parents(self, file_path: str) -> None:
        """Removes empty date subdirectories strictly inside target_dir after undo."""
        try:
            real_target = os.path.realpath(self.target_dir)
            cur = os.path.dirname(os.path.realpath(file_path))
            while cur and cur != real_target:
                if os.path.commonpath([cur, real_target]) != real_target:
                    break
                if os.path.isdir(cur) and not os.listdir(cur):
                    os.rmdir(cur)
                    cur = os.path.dirname(cur)
                else:
                    break
        except OSError as e:
            logger.debug("Skipping empty directory cleanup for %s: %s", file_path, e)

    def execute(self) -> bool:
        self._copied_files.clear()
        self._moved_best.clear()
        self._copied_xmp.clear()
        self._moved_xmp.clear()
        self._vaulted_dupes.clear()
        self.consolidated_count = 0
        self.vaulted_count = 0
        self.bytes_saved = 0
        self.warnings = []

        if self.action not in ("copy_best", "move_best_vault_dupes"):
            logger.error("Unsupported consolidate action: %s", self.action)
            return False

        try:
            os.makedirs(self.target_dir, exist_ok=True)
        except OSError as e:
            logger.error("Failed to create consolidate target directory %s: %s", self.target_dir, e)
            return False

        vault_data = self._load_vault_metadata() if self.action == "move_best_vault_dupes" else {}
        reserved: Set[str] = set()
        affected: Dict[str, str] = {}
        total = (
            sum(1 + len(entry["dupe_paths"]) for entry in self.plan)
            if self.action == "move_best_vault_dupes"
            else len(self.plan)
        )
        done = 0
        last_progress_ts = 0.0

        for entry in self.plan:
            best_path = entry["best_path"]
            best_protected = entry["best_protected"]
            dupe_paths = entry["dupe_paths"]
            entry_dupes_count = len(dupe_paths) if self.action == "move_best_vault_dupes" else 0

            if not best_path or not os.path.isfile(best_path):
                self.warnings.append(f"Skipped missing best file: {best_path}")
                done += 1 + entry_dupes_count
                last_progress_ts = _emit_throttled_progress(
                    self.progress_cb, done, total, best_path, last_progress_ts
                )
                continue

            try:
                best_sidecars = (
                    find_sidecar_files(best_path, self.sidecar_extensions)
                    if self.sync_xmp
                    else []
                )
                dest_path = _resolve_consolidate_dest(
                    self.target_dir,
                    best_path,
                    organize_by_date=self.organize_by_date,
                    reserved=reserved,
                )
                os.makedirs(win_long_path(os.path.dirname(dest_path)), exist_ok=True)

                if self.action == "copy_best" or best_protected:
                    shutil.copy2(win_long_path(best_path), win_long_path(dest_path))
                    self._copied_files.append(dest_path)
                else:
                    shutil.move(win_long_path(best_path), win_long_path(dest_path))
                    self._moved_best.append((best_path, dest_path))
                    if self.app_state is not None:
                        if hasattr(self.app_state, "processed_paths"):
                            self.app_state.processed_paths.add(best_path)
                        if hasattr(self.app_state, "selection"):
                            self.app_state.selection.discard(best_path)

                if best_sidecars:
                    best_basename = os.path.basename(best_path)
                    dest_dir = os.path.dirname(dest_path)
                    dest_basename = os.path.basename(dest_path)
                    for xmp_src in best_sidecars:
                        if not os.path.isfile(win_long_path(xmp_src)):
                            continue
                        try:
                            xmp_name = os.path.basename(xmp_src)
                            target_xmp_name = _compute_target_sidecar_name(
                                xmp_name, best_basename, dest_basename
                            )
                            xmp_dest = os.path.join(dest_dir, target_xmp_name)
                            xmp_key = os.path.normcase(os.path.normpath(xmp_dest))
                            if xmp_key in reserved or os.path.exists(win_long_path(xmp_dest)):
                                t_stem, t_ext = os.path.splitext(target_xmp_name)
                                resolved_xmp = None
                                for idx in range(1, 10000):
                                    cand = os.path.join(dest_dir, f"{t_stem}_{idx}{t_ext}")
                                    cand_key = os.path.normcase(os.path.normpath(cand))
                                    if cand_key not in reserved and not os.path.exists(win_long_path(cand)):
                                        resolved_xmp = cand
                                        xmp_key = cand_key
                                        break
                                if resolved_xmp is None:
                                    resolved_xmp = _generate_unique_dest_path(
                                        dest_dir, target_xmp_name, prefix_timestamp=False
                                    )
                                    xmp_key = os.path.normcase(os.path.normpath(resolved_xmp))
                                xmp_dest = resolved_xmp
                            reserved.add(xmp_key)
                            if self.action == "copy_best" or best_protected:
                                shutil.copy2(win_long_path(xmp_src), win_long_path(xmp_dest))
                                self._copied_xmp.append(xmp_dest)
                            else:
                                shutil.move(win_long_path(xmp_src), win_long_path(xmp_dest))
                                self._moved_xmp.append((xmp_src, xmp_dest))
                        except OSError as xmp_err:
                            logger.warning("Failed to consolidate sidecar %s: %s", xmp_src, xmp_err)

                self.consolidated_count += 1
                affected[best_path] = dest_path
                done += 1
                last_progress_ts = _emit_throttled_progress(
                    self.progress_cb, done, total, best_path, last_progress_ts
                )
            except OSError as e:
                logger.error("Failed to consolidate best file %s: %s", best_path, e)
                self.warnings.append(f"Failed to consolidate {os.path.basename(best_path)}: {e}")
                done += 1 + entry_dupes_count
                last_progress_ts = _emit_throttled_progress(
                    self.progress_cb, done, total, best_path, last_progress_ts
                )
                continue

            if self.action == "move_best_vault_dupes":
                for dup_path in dupe_paths:
                    try:
                        if not dup_path or not os.path.isfile(win_long_path(dup_path)):
                            continue
                        os.makedirs(win_long_path(VAULT_DIR), exist_ok=True)
                        file_size = os.path.getsize(win_long_path(dup_path))
                        vault_path = _generate_unique_dest_path(
                            VAULT_DIR, os.path.basename(dup_path), prefix_timestamp=True
                        )
                        shutil.move(win_long_path(dup_path), win_long_path(vault_path))
                        vaulted_name = os.path.basename(vault_path)
                        vault_data[vaulted_name] = {
                            "original_path": dup_path,
                            "timestamp": time.ctime(),
                        }
                        self._vaulted_dupes[dup_path] = vault_path
                        self.vaulted_count += 1
                        self.bytes_saved += int(file_size)
                        affected[dup_path] = vault_path

                        if self.app_state is not None:
                            if hasattr(self.app_state, "processed_paths"):
                                self.app_state.processed_paths.add(dup_path)
                            if hasattr(self.app_state, "selection"):
                                self.app_state.selection.discard(dup_path)
                    except OSError as e:
                        logger.error("Failed to vault duplicate %s during consolidate: %s", dup_path, e)
                        self.warnings.append(f"Failed to vault {os.path.basename(dup_path)}: {e}")
                    finally:
                        done += 1
                        last_progress_ts = _emit_throttled_progress(
                            self.progress_cb, done, total, dup_path, last_progress_ts
                        )

        if self.action == "move_best_vault_dupes" and self._vaulted_dupes:
            self._save_vault_metadata(vault_data)

        self._notify_complete("execute", affected)
        return bool(self._copied_files or self._moved_best or self._vaulted_dupes)

    def undo(self) -> bool:
        all_ok = True
        restored: Dict[str, str] = {}

        # 1. Restore moved best files back to their original paths
        remaining_moved: List[Tuple[str, str]] = []
        for src, dst in reversed(self._moved_best):
            try:
                if not os.path.exists(win_long_path(dst)):
                    logger.warning("Cannot undo consolidate move: missing %s", dst)
                    all_ok = False
                    remaining_moved.append((src, dst))
                    continue
                if os.path.exists(win_long_path(src)):
                    logger.warning("Cannot undo consolidate move: destination exists at %s", src)
                    all_ok = False
                    remaining_moved.append((src, dst))
                    continue
                parent = os.path.dirname(src)
                if parent:
                    os.makedirs(win_long_path(parent), exist_ok=True)
                shutil.move(win_long_path(dst), win_long_path(src))
                self._cleanup_empty_parents(dst)
                if self.app_state is not None and hasattr(self.app_state, "processed_paths"):
                    self.app_state.processed_paths.discard(src)
                restored[src] = dst
            except OSError as e:
                logger.error("Failed to undo consolidate move %s -> %s: %s", dst, src, e)
                all_ok = False
                remaining_moved.append((src, dst))
        remaining_moved.reverse()
        self._moved_best = remaining_moved

        # 2. Delete copied best files created in target_dir
        remaining_copied: List[str] = []
        for copied_path in reversed(self._copied_files):
            try:
                if os.path.isfile(win_long_path(copied_path)):
                    os.remove(win_long_path(copied_path))
                    self._cleanup_empty_parents(copied_path)
                restored[copied_path] = "REMOVED"
            except OSError as e:
                logger.error("Failed to remove consolidated copy %s: %s", copied_path, e)
                all_ok = False
                remaining_copied.append(copied_path)
        remaining_copied.reverse()
        self._copied_files = remaining_copied

        # 2b. Restore moved sidecars and remove copied sidecars
        remaining_moved_xmp: List[Tuple[str, str]] = []
        for src_xmp, dst_xmp in reversed(self._moved_xmp):
            try:
                if os.path.exists(win_long_path(dst_xmp)) and not os.path.exists(win_long_path(src_xmp)):
                    parent = os.path.dirname(src_xmp)
                    if parent:
                        os.makedirs(win_long_path(parent), exist_ok=True)
                    shutil.move(win_long_path(dst_xmp), win_long_path(src_xmp))
                    self._cleanup_empty_parents(dst_xmp)
            except OSError as e:
                logger.warning("Failed to undo consolidated sidecar move %s -> %s: %s", dst_xmp, src_xmp, e)
                remaining_moved_xmp.append((src_xmp, dst_xmp))
        remaining_moved_xmp.reverse()
        self._moved_xmp = remaining_moved_xmp

        remaining_copied_xmp: List[str] = []
        for copied_xmp in reversed(self._copied_xmp):
            try:
                if os.path.isfile(win_long_path(copied_xmp)):
                    os.remove(win_long_path(copied_xmp))
                    self._cleanup_empty_parents(copied_xmp)
            except OSError as e:
                logger.warning("Failed to remove consolidated sidecar copy %s: %s", copied_xmp, e)
                remaining_copied_xmp.append(copied_xmp)
        remaining_copied_xmp.reverse()
        self._copied_xmp = remaining_copied_xmp

        # 3. Restore all vaulted duplicates from VAULT_DIR and update VAULT_METADATA
        if self._vaulted_dupes:
            vault_data = self._load_vault_metadata()
            for orig_path, vault_path in list(self._vaulted_dupes.items()):
                try:
                    if not os.path.exists(win_long_path(vault_path)):
                        logger.warning("Cannot undo consolidate vault: missing %s", vault_path)
                        all_ok = False
                        continue
                    if os.path.exists(win_long_path(orig_path)):
                        logger.warning("Cannot undo consolidate vault: destination exists at %s", orig_path)
                        all_ok = False
                        continue
                    parent = os.path.dirname(orig_path)
                    if parent:
                        os.makedirs(win_long_path(parent), exist_ok=True)
                    shutil.move(win_long_path(vault_path), win_long_path(orig_path))
                    vault_data.pop(os.path.basename(vault_path), None)
                    if self.app_state is not None and hasattr(self.app_state, "processed_paths"):
                        self.app_state.processed_paths.discard(orig_path)
                    self._vaulted_dupes.pop(orig_path, None)
                    restored[orig_path] = vault_path
                except OSError as e:
                    logger.error("Failed to restore vaulted duplicate %s: %s", vault_path, e)
                    all_ok = False
            self._save_vault_metadata(vault_data)

        self._notify_complete("undo", restored)
        return all_ok


class RenameFileCommand(Command):
    """
    Safely renames a single file inside its parent directory with collision-free
    `-1`, `-2`, ... suffixing, Windows case-only rename support, and full `undo()`.
    """

    def __init__(
        self,
        app_state: Any,
        old_path: str,
        new_name: str,
        on_complete: Optional[Callable[[str, str, str], None]] = None,
        sync_xmp: bool = False,
        sidecar_extensions: Optional[Iterable[str]] = None,
    ):
        if not isinstance(old_path, str) or not old_path.strip():
            raise ValueError("old_path must be a non-empty string.")
        self.app_state = app_state
        self.old_path: str = os.path.normpath(old_path)
        safe_name = validate_safe_filename(new_name)
        old_ext = os.path.splitext(self.old_path)[1]
        if os.path.splitext(safe_name)[1] == "" and old_ext:
            safe_name = validate_safe_filename(f"{safe_name}{old_ext}")
        self.requested_name: str = safe_name
        self.new_path: Optional[str] = None
        self.on_complete = on_complete
        self.sync_xmp = bool(sync_xmp)
        self.sidecar_extensions = sidecar_extensions
        self._xmp_renames: List[Tuple[str, str]] = []

    def _notify_complete(self, action: str, src_path: str, dst_path: str) -> None:
        if self.on_complete is not None:
            try:
                self.on_complete(action, src_path, dst_path)
            except Exception as e:
                logger.error("Error in RenameFileCommand on_complete callback: %s", e)

    def _update_selection(self, src_path: str, dst_path: str) -> None:
        if self.app_state is None or not hasattr(self.app_state, "selection"):
            return
        src_key = os.path.normcase(os.path.normpath(src_path))
        matched = [
            p
            for p in list(self.app_state.selection)
            if isinstance(p, str) and os.path.normcase(os.path.normpath(p)) == src_key
        ]
        if matched:
            for p in matched:
                self.app_state.selection.discard(p)
            self.app_state.selection.add(dst_path)

    def execute(self) -> bool:
        old_norm = self.old_path
        if not old_norm or not os.path.isfile(old_norm):
            logger.warning("Cannot rename missing file: %s", old_norm)
            return False

        parent_dir = os.path.dirname(old_norm)
        candidate = os.path.normpath(os.path.join(parent_dir, self.requested_name))
        if os.path.dirname(candidate) != parent_dir:
            logger.error("Rename target escaped parent directory: %s", candidate)
            return False

        if os.path.exists(candidate) and not _is_same_file(old_norm, candidate):
            stem, ext = os.path.splitext(self.requested_name)
            resolved: Optional[str] = None
            for idx in range(1, 10000):
                alt = os.path.normpath(os.path.join(parent_dir, f"{stem}-{idx}{ext}"))
                if not os.path.exists(alt) or _is_same_file(old_norm, alt):
                    resolved = alt
                    break
            if resolved is None:
                resolved = _generate_unique_dest_path(
                    parent_dir, self.requested_name, prefix_timestamp=False
                )
            final_new_path = resolved
        else:
            final_new_path = candidate

        self._xmp_renames.clear()
        sidecars = (
            find_sidecar_files(old_norm, self.sidecar_extensions)
            if self.sync_xmp
            else []
        )

        try:
            _atomic_rename_file(old_norm, final_new_path)
        except OSError as e:
            logger.error("Failed to rename %s -> %s: %s", old_norm, final_new_path, e)
            return False

        if sidecars:
            old_basename = os.path.basename(old_norm)
            new_basename = os.path.basename(final_new_path)
            for xmp_src in sidecars:
                if not os.path.isfile(win_long_path(xmp_src)):
                    continue
                try:
                    xmp_name = os.path.basename(xmp_src)
                    target_xmp_name = _compute_target_sidecar_name(
                        xmp_name, old_basename, new_basename
                    )
                    xmp_cand = os.path.normpath(os.path.join(parent_dir, target_xmp_name))
                    if os.path.dirname(xmp_cand) != parent_dir:
                        continue
                    if os.path.exists(win_long_path(xmp_cand)) and not _is_same_file(xmp_src, xmp_cand):
                        t_stem, t_ext = os.path.splitext(target_xmp_name)
                        resolved_xmp: Optional[str] = None
                        for idx in range(1, 10000):
                            alt = os.path.normpath(os.path.join(parent_dir, f"{t_stem}-{idx}{t_ext}"))
                            if not os.path.exists(win_long_path(alt)) or _is_same_file(xmp_src, alt):
                                resolved_xmp = alt
                                break
                        if resolved_xmp is None:
                            resolved_xmp = _generate_unique_dest_path(
                                parent_dir, target_xmp_name, prefix_timestamp=False
                            )
                        xmp_dst = resolved_xmp
                    else:
                        xmp_dst = xmp_cand
                    _atomic_rename_file(xmp_src, xmp_dst)
                    self._xmp_renames.append((xmp_src, xmp_dst))
                except OSError as xmp_err:
                    logger.warning("Failed to rename sidecar %s: %s", xmp_src, xmp_err)

        self.new_path = final_new_path
        self._update_selection(self.old_path, self.new_path)
        self._notify_complete("execute", self.old_path, self.new_path)
        return True

    def undo(self) -> bool:
        current_new = self.new_path
        if not current_new or not os.path.isfile(current_new):
            logger.warning("Cannot undo rename: source file missing at %s", current_new)
            return False

        if os.path.exists(self.old_path) and not _is_same_file(current_new, self.old_path):
            logger.warning(
                "Cannot undo rename: destination already exists at %s", self.old_path
            )
            return False

        try:
            _atomic_rename_file(current_new, self.old_path)
        except OSError as e:
            logger.error("Failed to undo rename %s -> %s: %s", current_new, self.old_path, e)
            return False

        for old_xmp, new_xmp in reversed(self._xmp_renames):
            try:
                if os.path.isfile(new_xmp) and (
                    not os.path.exists(old_xmp) or _is_same_file(new_xmp, old_xmp)
                ):
                    _atomic_rename_file(new_xmp, old_xmp)
            except OSError as xmp_err:
                logger.warning("Failed to undo XMP rename %s -> %s: %s", new_xmp, old_xmp, xmp_err)
        self._xmp_renames.clear()

        self._update_selection(current_new, self.old_path)
        self._notify_complete("undo", current_new, self.old_path)
        return True


def _parse_exif_datetime_to_ts(raw_dt: Any) -> Optional[float]:
    """Parses EXIF 'YYYY:MM:DD HH:MM:SS' (or 'YYYY-MM-DD HH:MM:SS') into a local Unix timestamp."""
    if not isinstance(raw_dt, str):
        return None
    text = raw_dt.strip()
    if not text:
        return None
    match = _EXIF_DATETIME_FULL_RE.match(text)
    if not match:
        return None
    try:
        year, month, day, hour, minute, second = (int(g) for g in match.groups())
        if not (1970 <= year <= 2200):
            return None
        dt = datetime(year, month, day, hour, minute, second)
        ts = dt.timestamp()
        return ts if ts >= 0.0 else None
    except (ValueError, OverflowError, OSError):
        return None


class FixExifDateCommand(Command):
    """
    Sets each file's filesystem mtime to its EXIF DateTimeOriginal / DateTimeDigitized,
    preserving original nanosecond (st_atime_ns, st_mtime_ns) for exact undo/redo.
    """

    def __init__(
        self,
        paths: List[str],
        app_state: Optional[Any] = None,
        on_complete: Optional[Callable[[str, Dict[str, float]], None]] = None,
    ):
        clean: List[str] = []
        seen: Set[str] = set()
        for raw in paths or []:
            if not isinstance(raw, str) or not raw.strip():
                continue
            norm = os.path.normpath(raw.strip())
            key = os.path.normcase(norm)
            if key not in seen:
                seen.add(key)
                clean.append(norm)
        self.paths: List[str] = clean
        self.app_state = app_state
        self.on_complete = on_complete
        self._original_times: Dict[str, Tuple[int, int]] = {}  # path -> (st_atime_ns, st_mtime_ns)
        self._applied_times: Dict[str, float] = {}  # path -> target_ts
        self.updated_count: int = 0
        self.skipped_count: int = 0

    def _notify_complete(self, action: str, affected_times: Dict[str, float]) -> None:
        if self.on_complete is not None:
            try:
                self.on_complete(action, affected_times)
            except Exception as e:
                logger.error("Error in FixExifDateCommand on_complete callback: %s", e)

    def execute(self) -> bool:
        self._original_times.clear()
        self._applied_times.clear()
        self.updated_count = 0
        self.skipped_count = 0

        for path in self.paths:
            if not path or not os.path.isfile(win_long_path(path)):
                self.skipped_count += 1
                continue
            try:
                if path.lower().endswith(SUPPORTED_VIDEO_EXTENSIONS):
                    target_ts = extract_video_creation_timestamp(path)
                else:
                    summary = extract_exif_summary(path)
                    raw_dt = summary.get("date_taken") or summary.get("datetime")
                    target_ts = _parse_exif_datetime_to_ts(raw_dt)
                if target_ts is None:
                    self.skipped_count += 1
                    continue

                lp = win_long_path(path)
                st = os.stat(lp)
                orig_atime_ns = int(st.st_atime_ns)
                orig_mtime_ns = int(st.st_mtime_ns)
                os.utime(lp, (float(st.st_atime), float(target_ts)))

                self._original_times[path] = (orig_atime_ns, orig_mtime_ns)
                self._applied_times[path] = float(target_ts)
                self.updated_count += 1
            except OSError as e:
                logger.warning("Failed to fix EXIF/video date for %s: %s", path, e)
                self.skipped_count += 1

        self._notify_complete("execute", dict(self._applied_times))
        return self.updated_count > 0

    def undo(self) -> bool:
        all_ok = True
        restored: Dict[str, float] = {}
        for path, (atime_ns, mtime_ns) in list(self._original_times.items()):
            try:
                lp = win_long_path(path)
                if not os.path.isfile(lp):
                    logger.warning("Cannot undo EXIF date fix: file missing at %s", path)
                    all_ok = False
                    continue
                os.utime(lp, ns=(atime_ns, mtime_ns))
                restored[path] = mtime_ns / 1_000_000_000.0
            except OSError as e:
                logger.error("Failed to undo EXIF date fix for %s: %s", path, e)
                all_ok = False

        self._notify_complete("undo", restored)
        return all_ok

    def redo(self) -> bool:
        if not self._applied_times:
            return self.execute()
        all_ok = True
        reapplied: Dict[str, float] = {}
        for path, target_ts in list(self._applied_times.items()):
            try:
                lp = win_long_path(path)
                if not os.path.isfile(lp):
                    all_ok = False
                    continue
                st = os.stat(lp)
                os.utime(lp, (float(st.st_atime), float(target_ts)))
                reapplied[path] = float(target_ts)
            except OSError as e:
                logger.error("Failed to redo EXIF date fix for %s: %s", path, e)
                all_ok = False

        self._notify_complete("redo", reapplied)
        return all_ok and bool(reapplied)


class WriteXmpTagsCommand(Command):
    """Undoable command that non-destructively merges tags into `.xmp` sidecar files.

    - Stores exact pre-execution raw bytes for every touched sidecar (`None` if newly created).
    - `undo()` deletes newly created sidecars or atomically restores exact original bytes.
    - `redo()` re-applies the tag merge while preserving original snapshots.
    - NEVER modifies original media files.
    """

    def __init__(
        self,
        tag_map: Dict[str, List[str]],
        naming: str = "filename",
        on_complete: Optional[Callable[[str, List[str]], None]] = None,
    ):
        from backend.xmp_writer import normalize_xmp_naming

        cleaned_map: Dict[str, List[str]] = {}
        for raw_path, raw_tags in (tag_map or {}).items():
            if not isinstance(raw_path, str) or not raw_path.strip():
                continue
            norm_path = os.path.normpath(raw_path.strip())
            clean_tags: List[str] = []
            seen_tags: Set[str] = set()
            for t in raw_tags or []:
                if not isinstance(t, str):
                    continue
                ct = t.strip()
                if ct and ct not in seen_tags:
                    seen_tags.add(ct)
                    clean_tags.append(ct)
            if clean_tags:
                cleaned_map[norm_path] = clean_tags

        self.tag_map: Dict[str, List[str]] = cleaned_map
        self.naming: str = normalize_xmp_naming(naming)
        self.on_complete = on_complete
        self._snapshots: Dict[str, Optional[bytes]] = {}  # xmp_path -> original bytes or None
        self._applied_sidecars: List[str] = []
        self.files_written: int = 0
        self.tags_written: int = 0

    @property
    def label(self) -> str:
        count = self.files_written or len(self.tag_map)
        noun = "sidecar" if count == 1 else "sidecars"
        return f"Auto-Tag: {count} XMP {noun}"

    @property
    def undo_label(self) -> str:
        return self.label

    @property
    def redo_label(self) -> str:
        return self.label

    def _notify_complete(self, action: str, sidecars: List[str]) -> None:
        if self.on_complete is not None:
            try:
                self.on_complete(action, sidecars)
            except Exception as e:
                logger.error("Error in WriteXmpTagsCommand on_complete callback: %s", e)

    def _apply_writes(self, capture_snapshots: bool) -> bool:
        from backend.xmp_writer import (
            find_existing_xmp_sidecar,
            resolve_xmp_sidecar_path,
            write_xmp_tags_atomic,
        )

        self._applied_sidecars = []
        self.files_written = 0
        self.tags_written = 0

        for image_path, tags in self.tag_map.items():
            if not tags:
                continue
            try:
                existing_sc = find_existing_xmp_sidecar(image_path, preferred_naming=self.naming)
                xmp_path = existing_sc or resolve_xmp_sidecar_path(image_path, naming=self.naming)

                if capture_snapshots and xmp_path not in self._snapshots:
                    lp_xmp = win_long_path(xmp_path)
                    if os.path.isfile(lp_xmp):
                        with open(lp_xmp, "rb") as fh:
                            self._snapshots[xmp_path] = fh.read()
                    else:
                        self._snapshots[xmp_path] = None

                res = write_xmp_tags_atomic(image_path, tags, naming=self.naming)
                self._applied_sidecars.append(res["xmp_path"])
                self.files_written += 1
                self.tags_written += len(res["tags_written"])
            except Exception as e:
                logger.warning("Failed to write XMP tags for %s: %s", image_path, e)

        return self.files_written > 0

    def execute(self) -> bool:
        self._snapshots.clear()
        ok = self._apply_writes(capture_snapshots=True)
        self._notify_complete("execute", list(self._applied_sidecars))
        return ok

    def undo(self) -> bool:
        all_ok = True
        touched: List[str] = []
        for xmp_path, orig_bytes in list(self._snapshots.items()):
            lp_xmp = win_long_path(xmp_path)
            try:
                if orig_bytes is None:
                    if os.path.isfile(lp_xmp):
                        os.remove(lp_xmp)
                    touched.append(xmp_path)
                else:
                    parent = os.path.dirname(xmp_path)
                    if parent:
                        os.makedirs(win_long_path(parent), exist_ok=True)
                    tmp_path = f"{xmp_path}.{uuid.uuid4().hex[:8]}.tmp"
                    lp_tmp = win_long_path(tmp_path)
                    try:
                        with open(lp_tmp, "wb") as fh:
                            fh.write(orig_bytes)
                        os.replace(lp_tmp, lp_xmp)
                    except Exception:
                        try:
                            if os.path.exists(lp_tmp):
                                os.remove(lp_tmp)
                        except OSError:
                            pass
                        raise
                    touched.append(xmp_path)
            except OSError as e:
                logger.error("Failed to undo XMP write for %s: %s", xmp_path, e)
                all_ok = False

        self._notify_complete("undo", touched)
        return all_ok

    def redo(self) -> bool:
        if not self._snapshots:
            return self.execute()
        ok = self._apply_writes(capture_snapshots=False)
        self._notify_complete("redo", list(self._applied_sidecars))
        return ok


class CopyFilesCommand(Command):
    """Undoable, strictly read-only-on-source command to copy files into a target folder.

    - Creates `target_dir` (and optional `YYYY/YYYY-MM` EXIF/mtime date subfolders).
    - Uses collision-safe naming (`stem (1).ext`, `stem (2).ext`, ...) so identically named
      files from different subfolders never overwrite each other.
    - Optionally copies matching sidecar files (`sync_xmp=True`) with synchronized names.
    - `undo()` removes only the newly created copies and never touches original source files.
    """

    def __init__(
        self,
        file_paths: List[str],
        target_dir: str,
        organize_by_date: bool = False,
        sync_xmp: bool = True,
        sidecar_extensions: Optional[Tuple[str, ...]] = None,
        numbered_prefix: bool = False,
    ) -> None:
        clean: List[str] = []
        seen: Set[str] = set()
        for raw in file_paths or []:
            if not isinstance(raw, str) or not raw.strip():
                continue
            norm = os.path.normpath(raw.strip())
            key = os.path.normcase(norm)
            if key not in seen:
                seen.add(key)
                clean.append(norm)
        self.file_paths: List[str] = clean
        self.target_dir: str = os.path.normpath(target_dir.strip())
        self.organize_by_date: bool = bool(organize_by_date)
        self.sync_xmp: bool = bool(sync_xmp)
        self.sidecar_extensions: Optional[Tuple[str, ...]] = (
            tuple(sidecar_extensions) if sidecar_extensions is not None else None
        )
        self.numbered_prefix: bool = bool(numbered_prefix)
        self.copied_files: List[str] = []
        self.copied_count: int = 0
        self.sidecars_copied_count: int = 0
        self.warnings: List[str] = []

    @property
    def label(self) -> str:
        count = self.copied_count or len(self.file_paths)
        noun = "file" if count == 1 else "files"
        folder_name = os.path.basename(self.target_dir.rstrip("\\/")) or self.target_dir
        return f"Copy {count} {noun} to {folder_name}"

    @property
    def undo_label(self) -> str:
        return self.label

    @property
    def redo_label(self) -> str:
        return self.label

    @staticmethod
    def _resolve_unique_dest(dest_dir: str, basename: str, reserved: Set[str]) -> str:
        stem, ext = os.path.splitext(basename)
        candidate = os.path.normpath(os.path.join(dest_dir, basename))
        norm_key = os.path.normcase(candidate)
        if norm_key not in reserved and not os.path.exists(win_long_path(candidate)):
            reserved.add(norm_key)
            return candidate

        for idx in range(1, 10000):
            candidate = os.path.normpath(os.path.join(dest_dir, f"{stem} ({idx}){ext}"))
            norm_key = os.path.normcase(candidate)
            if norm_key not in reserved and not os.path.exists(win_long_path(candidate)):
                reserved.add(norm_key)
                return candidate

        fallback = os.path.normpath(
            _generate_unique_dest_path(dest_dir, basename, prefix_timestamp=False)
        )
        reserved.add(os.path.normcase(fallback))
        return fallback

    def _cleanup_empty_parents(self, file_path: str) -> None:
        """Removes empty date subdirectories strictly inside target_dir after undo."""
        try:
            real_target = os.path.realpath(self.target_dir)
            cur = os.path.dirname(os.path.realpath(file_path))
            while cur and cur != real_target:
                if os.path.commonpath([cur, real_target]) != real_target:
                    break
                lp_cur = win_long_path(cur)
                if os.path.isdir(lp_cur) and not os.listdir(lp_cur):
                    os.rmdir(lp_cur)
                    cur = os.path.dirname(cur)
                else:
                    break
        except OSError as e:
            logger.debug("Skipping empty directory cleanup for %s: %s", file_path, e)

    def execute(self) -> bool:
        self.copied_files = []
        self.copied_count = 0
        self.sidecars_copied_count = 0
        self.warnings = []

        if not self.file_paths or not self.target_dir:
            return False

        try:
            os.makedirs(win_long_path(self.target_dir), exist_ok=True)
        except OSError as e:
            logger.error("Failed to create copy target directory %s: %s", self.target_dir, e)
            self.warnings.append(f"Failed to create target directory: {e}")
            return False

        reserved: Set[str] = set()
        source_keys: Set[str] = {os.path.normcase(p) for p in self.file_paths}
        copied_sidecar_sources: Set[str] = set()

        pad_width = 4 if len(self.file_paths) >= 1000 else 3
        seq_num = 0
        for src in self.file_paths:
            if not src or not os.path.isfile(win_long_path(src)):
                self.warnings.append(f"Skipped missing file: {src}")
                continue

            try:
                dest_dir = self.target_dir
                if self.organize_by_date:
                    subdir = _resolve_date_subdir(src)
                    dest_dir = os.path.normpath(os.path.join(self.target_dir, *subdir.split("/")))
                    os.makedirs(win_long_path(dest_dir), exist_ok=True)

                src_basename = os.path.basename(src)
                seq_num += 1
                target_basename = (
                    f"{seq_num:0{pad_width}d}_{src_basename}"
                    if self.numbered_prefix
                    else src_basename
                )
                dst = self._resolve_unique_dest(dest_dir, target_basename, reserved)
                shutil.copy2(win_long_path(src), win_long_path(dst))
                self.copied_files.append(dst)
                self.copied_count += 1

                if self.sync_xmp:
                    sidecars = find_sidecar_files(src, self.sidecar_extensions)
                    dst_basename = os.path.basename(dst)
                    for sc_src in sidecars:
                        sc_key = os.path.normcase(os.path.normpath(sc_src))
                        if sc_key in source_keys or sc_key in copied_sidecar_sources:
                            continue
                        if not os.path.isfile(win_long_path(sc_src)):
                            continue
                        try:
                            target_sc_name = _compute_target_sidecar_name(
                                os.path.basename(sc_src), src_basename, dst_basename
                            )
                            sc_dst = self._resolve_unique_dest(dest_dir, target_sc_name, reserved)
                            shutil.copy2(win_long_path(sc_src), win_long_path(sc_dst))
                            self.copied_files.append(sc_dst)
                            self.sidecars_copied_count += 1
                            copied_sidecar_sources.add(sc_key)
                        except OSError as sc_err:
                            logger.warning("Failed to copy sidecar %s: %s", sc_src, sc_err)
                            self.warnings.append(
                                f"Failed to copy sidecar {os.path.basename(sc_src)}: {sc_err}"
                            )
            except OSError as e:
                logger.error("Failed to copy file %s: %s", src, e)
                self.warnings.append(f"Failed to copy {os.path.basename(src)}: {e}")

        return self.copied_count > 0

    def undo(self) -> bool:
        all_ok = True
        source_keys: Set[str] = {os.path.normcase(os.path.normpath(p)) for p in self.file_paths}
        remaining: List[str] = []

        for copied_path in reversed(self.copied_files):
            try:
                copied_key = os.path.normcase(os.path.normpath(copied_path))
                if copied_key in source_keys:
                    logger.warning("Refusing to delete source file during copy undo: %s", copied_path)
                    continue
                lp = win_long_path(copied_path)
                if os.path.isfile(lp):
                    os.remove(lp)
                    self._cleanup_empty_parents(copied_path)
            except OSError as e:
                logger.error("Failed to remove copied file %s during undo: %s", copied_path, e)
                all_ok = False
                remaining.append(copied_path)

        remaining.reverse()
        self.copied_files = remaining
        return all_ok

    def redo(self) -> bool:
        return self.execute()


_XMP_META_UNSET: Any = object()


class WriteXmpMetadataCommand(Command):
    """Undoable command that non-destructively edits XMP metadata on `.xmp` sidecars.

    - Snapshots exact pre-execution raw bytes for every touched `.xmp` (`None` if newly created).
    - `undo()` atomically restores exact original bytes or deletes newly created sidecars.
    - NEVER modifies original media files.
    """

    def __init__(
        self,
        target_paths: List[str],
        rating: Any = _XMP_META_UNSET,
        label: Any = _XMP_META_UNSET,
        title: Any = _XMP_META_UNSET,
        description: Any = _XMP_META_UNSET,
        location: Any = _XMP_META_UNSET,
        tags: Any = _XMP_META_UNSET,
        add_tags: Any = _XMP_META_UNSET,
        remove_tags: Any = _XMP_META_UNSET,
        naming: str = "filename",
        on_complete: Optional[Callable[[str, List[str]], None]] = None,
    ):
        from backend.xmp_writer import normalize_xmp_naming

        cleaned: List[str] = []
        seen: Set[str] = set()
        for raw in target_paths or []:
            if not isinstance(raw, str) or not raw.strip():
                continue
            norm = os.path.normpath(raw.strip())
            nk = os.path.normcase(norm)
            if nk not in seen:
                seen.add(nk)
                cleaned.append(norm)

        self.target_paths: List[str] = cleaned
        self.rating: Any = rating
        self.label_val: Any = label
        self.title_val: Any = title
        self.description_val: Any = description
        self.location_val: Any = location
        self.tags_val: Any = tags
        self.add_tags_val: Any = add_tags
        self.remove_tags_val: Any = remove_tags
        self.naming: str = normalize_xmp_naming(naming)
        self.on_complete = on_complete
        self._snapshots: Dict[str, Optional[bytes]] = {}
        self._applied_sidecars: List[str] = []
        self.files_written: int = 0

    @property
    def label(self) -> str:
        count = self.files_written or len(self.target_paths)
        noun = "file" if count == 1 else "files"
        return f"Edit XMP Metadata ({count} {noun})"

    @property
    def undo_label(self) -> str:
        return self.label

    @property
    def redo_label(self) -> str:
        return self.label

    def _notify_complete(self, action: str, sidecars: List[str]) -> None:
        if self.on_complete is not None:
            try:
                self.on_complete(action, sidecars)
            except Exception as e:
                logger.error("Error in WriteXmpMetadataCommand on_complete callback: %s", e)

    def _apply_writes(self, capture_snapshots: bool) -> bool:
        from backend.xmp_writer import (
            _UNSET as _WRITER_UNSET,
            find_existing_xmp_sidecar,
            resolve_xmp_sidecar_path,
            write_xmp_metadata,
        )

        self._applied_sidecars = []
        self.files_written = 0

        r_arg = _WRITER_UNSET if self.rating is _XMP_META_UNSET else self.rating
        l_arg = _WRITER_UNSET if self.label_val is _XMP_META_UNSET else self.label_val
        t_arg = _WRITER_UNSET if self.title_val is _XMP_META_UNSET else self.title_val
        d_arg = _WRITER_UNSET if self.description_val is _XMP_META_UNSET else self.description_val
        loc_arg = _WRITER_UNSET if self.location_val is _XMP_META_UNSET else self.location_val
        tags_arg = _WRITER_UNSET if self.tags_val is _XMP_META_UNSET else self.tags_val
        add_tags_arg = _WRITER_UNSET if self.add_tags_val is _XMP_META_UNSET else self.add_tags_val
        remove_tags_arg = _WRITER_UNSET if self.remove_tags_val is _XMP_META_UNSET else self.remove_tags_val

        for image_path in self.target_paths:
            try:
                existing_sc = find_existing_xmp_sidecar(image_path, preferred_naming=self.naming)
                xmp_path = existing_sc or resolve_xmp_sidecar_path(image_path, naming=self.naming)

                if capture_snapshots and xmp_path not in self._snapshots:
                    lp_xmp = win_long_path(xmp_path)
                    if os.path.isfile(lp_xmp):
                        with open(lp_xmp, "rb") as fh:
                            self._snapshots[xmp_path] = fh.read()
                    else:
                        self._snapshots[xmp_path] = None

                res = write_xmp_metadata(
                    image_path,
                    rating=r_arg,
                    label=l_arg,
                    title=t_arg,
                    description=d_arg,
                    location=loc_arg,
                    tags=tags_arg,
                    add_tags=add_tags_arg,
                    remove_tags=remove_tags_arg,
                    naming=self.naming,
                )
                self._applied_sidecars.append(res["sidecar_path"])
                self.files_written += 1
            except Exception as e:
                logger.warning("Failed to write XMP metadata for %s: %s", image_path, e)

        return self.files_written > 0

    def execute(self) -> bool:
        self._snapshots.clear()
        ok = self._apply_writes(capture_snapshots=True)
        self._notify_complete("execute", list(self._applied_sidecars))
        return ok

    def undo(self) -> bool:
        all_ok = True
        touched: List[str] = []
        for xmp_path, orig_bytes in list(self._snapshots.items()):
            lp_xmp = win_long_path(xmp_path)
            try:
                if orig_bytes is None:
                    if os.path.isfile(lp_xmp):
                        os.remove(lp_xmp)
                    touched.append(xmp_path)
                else:
                    parent = os.path.dirname(xmp_path)
                    if parent:
                        os.makedirs(win_long_path(parent), exist_ok=True)
                    tmp_path = f"{xmp_path}.{uuid.uuid4().hex[:8]}.tmp"
                    lp_tmp = win_long_path(tmp_path)
                    try:
                        with open(lp_tmp, "wb") as fh:
                            fh.write(orig_bytes)
                        os.replace(lp_tmp, lp_xmp)
                    except Exception:
                        try:
                            if os.path.exists(lp_tmp):
                                os.remove(lp_tmp)
                        except OSError:
                            pass
                        raise
                    touched.append(xmp_path)
            except OSError as e:
                logger.error("Failed to undo XMP metadata write for %s: %s", xmp_path, e)
                all_ok = False

        self._notify_complete("undo", touched)
        return all_ok

    def redo(self) -> bool:
        ok = self._apply_writes(capture_snapshots=False)
        self._notify_complete("redo", list(self._applied_sidecars))
        return ok


class WriteXmpEnrichCommand(Command):
    """Undoable composite command that atomically writes XMP metadata and tags together.

    - Snapshots exact pre-write `.xmp` bytes (`None` if newly created) ONCE per unique sidecar path.
    - Writes metadata (`dc:title`, `dc:description`, `xmp:Rating`, `xmp:Label`, `Iptc4xmpCore:Location`)
      and merges tags (`dc:subject`, `lr:hierarchicalSubject`) in a single command.
    - `undo()` atomically restores exact original bytes or removes newly created sidecars in 1 step.
    - NEVER modifies original media files.
    """

    def __init__(
        self,
        items: List[Dict[str, Any]],
        naming: str = "filename",
        on_complete: Optional[Callable[[str, List[str]], None]] = None,
    ):
        from backend.xmp_writer import normalize_xmp_naming

        self.naming: str = normalize_xmp_naming(naming)
        self.on_complete = on_complete

        cleaned_items: List[Dict[str, Any]] = []
        for raw_item in items or []:
            if hasattr(raw_item, "model_dump") and not isinstance(raw_item, dict):
                raw_item = raw_item.model_dump()
            if not isinstance(raw_item, dict):
                continue
            raw_path = raw_item.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                continue
            norm_path = os.path.normpath(raw_path.strip())

            raw_tags = raw_item.get("tags")
            clean_tags: List[str] = []
            if isinstance(raw_tags, (list, tuple)):
                seen_tags: Set[str] = set()
                for t in raw_tags:
                    if not isinstance(t, str):
                        continue
                    ct = t.strip()
                    if ct and ct not in seen_tags:
                        seen_tags.add(ct)
                        clean_tags.append(ct)

            item_naming = (
                normalize_xmp_naming(raw_item.get("sidecar_naming"))
                if raw_item.get("sidecar_naming") is not None
                else self.naming
            )

            cleaned_items.append(
                {
                    "path": norm_path,
                    "title": raw_item.get("title"),
                    "description": raw_item.get("description"),
                    "rating": raw_item.get("rating"),
                    "label": raw_item.get("label"),
                    "location": raw_item.get("location"),
                    "tags": clean_tags,
                    "sidecar_naming": item_naming,
                }
            )

        self.items: List[Dict[str, Any]] = cleaned_items
        self._snapshots: Dict[str, Optional[bytes]] = {}
        self._applied_sidecars: List[str] = []
        self.applied_paths: List[str] = []
        self.files_written: int = 0
        self.tags_written: int = 0

    @property
    def description(self) -> str:
        n = self.files_written or len(self.items)
        return f"AI Enrich XMP ({n} photo{'s' if n != 1 else ''})"

    @property
    def label(self) -> str:
        return self.description

    @property
    def undo_label(self) -> str:
        return self.description

    @property
    def redo_label(self) -> str:
        return self.description

    def _notify_complete(self, action: str, sidecars: List[str]) -> None:
        if self.on_complete is not None:
            try:
                self.on_complete(action, sidecars)
            except Exception as e:
                logger.error("Error in WriteXmpEnrichCommand on_complete callback: %s", e)

    def _apply_writes(self, capture_snapshots: bool) -> bool:
        from backend.xmp_writer import (
            _UNSET as _WRITER_UNSET,
            find_existing_xmp_sidecar,
            resolve_xmp_sidecar_path,
            write_xmp_metadata,
            write_xmp_tags_atomic,
        )

        self._applied_sidecars = []
        self.applied_paths = []
        self.files_written = 0
        self.tags_written = 0
        seen_snap_keys: Set[str] = {os.path.normcase(k) for k in self._snapshots}

        for item in self.items:
            image_path = item["path"]
            item_naming = item["sidecar_naming"]
            has_meta = any(
                item.get(field) is not None
                for field in ("rating", "label", "title", "description", "location")
            )
            tags: List[str] = item["tags"]
            if not has_meta and not tags:
                continue

            try:
                existing_sc = find_existing_xmp_sidecar(image_path, preferred_naming=item_naming)
                xmp_path = existing_sc or resolve_xmp_sidecar_path(image_path, naming=item_naming)
                snap_key = os.path.normcase(xmp_path)

                if capture_snapshots and snap_key not in seen_snap_keys:
                    lp_xmp = win_long_path(xmp_path)
                    if os.path.isfile(lp_xmp):
                        with open(lp_xmp, "rb") as fh:
                            self._snapshots[xmp_path] = fh.read()
                    else:
                        self._snapshots[xmp_path] = None
                    seen_snap_keys.add(snap_key)

                written_sidecar = xmp_path
                if has_meta:
                    res_meta = write_xmp_metadata(
                        image_path,
                        rating=item["rating"] if item.get("rating") is not None else _WRITER_UNSET,
                        label=item["label"] if item.get("label") is not None else _WRITER_UNSET,
                        title=item["title"] if item.get("title") is not None else _WRITER_UNSET,
                        description=(
                            item["description"]
                            if item.get("description") is not None
                            else _WRITER_UNSET
                        ),
                        location=(
                            item["location"] if item.get("location") is not None else _WRITER_UNSET
                        ),
                        naming=item_naming,
                    )
                    written_sidecar = res_meta["sidecar_path"]

                if tags:
                    res_tags = write_xmp_tags_atomic(
                        image_path,
                        tags,
                        naming=item_naming,
                    )
                    written_sidecar = res_tags["xmp_path"]
                    self.tags_written += len(res_tags["tags_written"])

                self._applied_sidecars.append(written_sidecar)
                self.applied_paths.append(image_path)
                self.files_written += 1
            except Exception as e:
                logger.warning("Failed to enrich XMP for %s: %s", image_path, e)

        return self.files_written > 0

    def execute(self) -> bool:
        self._snapshots.clear()
        ok = self._apply_writes(capture_snapshots=True)
        self._notify_complete("execute", list(self._applied_sidecars))
        return ok

    def undo(self) -> bool:
        all_ok = True
        touched: List[str] = []
        for xmp_path, orig_bytes in list(self._snapshots.items()):
            lp_xmp = win_long_path(xmp_path)
            try:
                if orig_bytes is None:
                    if os.path.isfile(lp_xmp):
                        os.remove(lp_xmp)
                    touched.append(xmp_path)
                else:
                    parent = os.path.dirname(xmp_path)
                    if parent:
                        os.makedirs(win_long_path(parent), exist_ok=True)
                    tmp_path = f"{xmp_path}.{uuid.uuid4().hex[:8]}.tmp"
                    lp_tmp = win_long_path(tmp_path)
                    try:
                        with open(lp_tmp, "wb") as fh:
                            fh.write(orig_bytes)
                        os.replace(lp_tmp, lp_xmp)
                    except Exception:
                        try:
                            if os.path.exists(lp_tmp):
                                os.remove(lp_tmp)
                        except OSError:
                            pass
                        raise
                    touched.append(xmp_path)
            except OSError as e:
                logger.error("Failed to undo XMP enrich for %s: %s", xmp_path, e)
                all_ok = False

        self._notify_complete("undo", touched)
        return all_ok

    def redo(self) -> bool:
        if not self._snapshots:
            return self.execute()
        ok = self._apply_writes(capture_snapshots=False)
        self._notify_complete("redo", list(self._applied_sidecars))
        return ok


class BatchRenameCommand(Command):
    """
    Atomically batch-renames files using a two-phase temporary rename so Windows
    case-only renames and swap chains (A -> B, B -> A) execute safely without clobbering.
    Automatically renames matching sidecars (.xmp, .dop, .pp3, .cos) and supports full undo/redo.
    """

    def __init__(
        self,
        pairs: List[Tuple[str, str]],
        sync_sidecars: bool = True,
        sidecar_extensions: Optional[List[str]] = None,
        on_renamed: Optional[Callable[[List[Tuple[str, str]]], None]] = None,
    ) -> None:
        self.pairs: List[Tuple[str, str]] = [
            (os.path.normpath(str(src)), os.path.normpath(str(dst)))
            for src, dst in pairs
            if src and dst
        ]
        self.sync_sidecars: bool = bool(sync_sidecars)
        self.sidecar_extensions: Optional[List[str]] = (
            list(sidecar_extensions) if sidecar_extensions is not None else None
        )
        self.on_renamed = on_renamed
        self._done_pairs: List[Tuple[str, str]] = []
        self._done_sidecars: List[Tuple[str, str]] = []
        self.errors: List[str] = []

    @property
    def undo_label(self) -> str:
        return f"Batch Rename ({len(self._done_pairs)} file(s))"

    def _notify_renamed(self, moved_pairs: List[Tuple[str, str]]) -> None:
        if self.on_renamed is not None and moved_pairs:
            try:
                self.on_renamed(moved_pairs)
            except Exception as exc:
                logger.error("Error in BatchRenameCommand on_renamed callback: %s", exc)

    @staticmethod
    def _two_phase_rename(
        move_pairs: List[Tuple[str, str]],
    ) -> Tuple[List[Tuple[str, str]], List[str]]:
        """Performs a two-phase temp rename for all pairs to prevent swap/case-only clobbering."""
        staged: List[Tuple[str, str, str]] = []
        done: List[Tuple[str, str]] = []
        errors: List[str] = []

        # Phase 1: src -> unique temp file in same directory
        for src, dst in move_pairs:
            if src == dst:
                continue
            if not os.path.isfile(win_long_path(src)):
                errors.append(f"Source file not found: {os.path.basename(src)}")
                continue
            parent = os.path.dirname(src) or "."
            tmp_path = os.path.join(parent, f".dupfinder_bren_{uuid.uuid4().hex[:10]}.tmp")
            try:
                os.replace(win_long_path(src), win_long_path(tmp_path))
                staged.append((src, tmp_path, dst))
            except OSError as exc:
                errors.append(f"Failed to stage rename for {os.path.basename(src)}: {exc}")

        # Phase 2: temp file -> final dst (with rollback to src on failure)
        for src, tmp_path, dst in staged:
            try:
                dst_parent = os.path.dirname(dst)
                if dst_parent:
                    os.makedirs(win_long_path(dst_parent), exist_ok=True)
                os.replace(win_long_path(tmp_path), win_long_path(dst))
                done.append((src, dst))
            except OSError as exc:
                errors.append(
                    f"Failed to rename {os.path.basename(src)} -> {os.path.basename(dst)}: {exc}"
                )
                try:
                    if os.path.exists(win_long_path(tmp_path)):
                        os.replace(win_long_path(tmp_path), win_long_path(src))
                except OSError as rb_exc:
                    logger.error(
                        "BatchRename rollback failed for %s -> %s: %s", tmp_path, src, rb_exc
                    )

        return done, errors

    def execute(self) -> bool:
        self._done_pairs = []
        self._done_sidecars = []
        self.errors = []

        valid_pairs: List[Tuple[str, str]] = []
        sidecar_plan_by_src: Dict[str, List[Tuple[str, str]]] = {}
        seen_sidecars: Set[str] = set()

        for src, dst in self.pairs:
            if src == dst:
                continue
            if not os.path.isfile(win_long_path(src)):
                self.errors.append(f"Missing file: {os.path.basename(src)}")
                continue
            valid_pairs.append((src, dst))
            if self.sync_sidecars:
                sc_list = find_sidecar_files(src, self.sidecar_extensions)
                if sc_list:
                    src_base = os.path.basename(src)
                    dst_base = os.path.basename(dst)
                    dst_dir = os.path.dirname(dst)
                    planned_sc: List[Tuple[str, str]] = []
                    for sc_src in sc_list:
                        sc_key = os.path.normcase(os.path.normpath(sc_src))
                        if sc_key in seen_sidecars:
                            continue
                        seen_sidecars.add(sc_key)
                        sc_name = os.path.basename(sc_src)
                        target_sc_name = _compute_target_sidecar_name(sc_name, src_base, dst_base)
                        sc_dst = os.path.normpath(os.path.join(dst_dir, target_sc_name))
                        if sc_src != sc_dst:
                            planned_sc.append((sc_src, sc_dst))
                    if planned_sc:
                        sidecar_plan_by_src[os.path.normcase(src)] = planned_sc

        if not valid_pairs:
            return False

        done_orig, orig_errs = self._two_phase_rename(valid_pairs)
        self._done_pairs = done_orig
        self.errors.extend(orig_errs)

        if self.sync_sidecars and done_orig:
            sidecar_pairs_to_move: List[Tuple[str, str]] = []
            for src, _dst in done_orig:
                sc_entries = sidecar_plan_by_src.get(os.path.normcase(src))
                if sc_entries:
                    sidecar_pairs_to_move.extend(sc_entries)
            if sidecar_pairs_to_move:
                done_sc, sc_errs = self._two_phase_rename(sidecar_pairs_to_move)
                self._done_sidecars = done_sc
                self.errors.extend(sc_errs)

        if self._done_pairs:
            self._notify_renamed(list(self._done_pairs))
        return bool(self._done_pairs)

    def undo(self) -> bool:
        if not self._done_pairs and not self._done_sidecars:
            return True

        rev_orig = [(dst, src) for src, dst in reversed(self._done_pairs)]
        rev_sc = [(dst, src) for src, dst in reversed(self._done_sidecars)]

        undone_orig, orig_errs = self._two_phase_rename(rev_orig)
        undone_sc, sc_errs = self._two_phase_rename(rev_sc) if rev_sc else ([], [])

        if orig_errs or sc_errs:
            for err in (*orig_errs, *sc_errs):
                logger.warning("BatchRenameCommand undo warning: %s", err)

        if undone_orig:
            self._notify_renamed(list(undone_orig))

        return len(undone_orig) == len(self._done_pairs) and len(undone_sc) == len(
            self._done_sidecars
        )

    def redo(self) -> bool:
        return self.execute()


class WriteXmpGpsBatchCommand(Command):
    """Undoable command that atomically writes or clears `exif:GPS*` coordinates & altitude in `.xmp` sidecars (v9.16.2).

    - Snapshots exact pre-write `.xmp` bytes (`None` if newly created) ONCE per unique sidecar path.
    - `undo()` atomically restores exact original `.xmp` bytes or removes newly created sidecars in 1 step.
    - NEVER modifies original media files.
    """

    def __init__(
        self,
        items: List[Dict[str, Any]],
        naming: str = "filename",
        source_label: str = "GPX Track",
        on_complete: Optional[Callable[[str, List[str]], None]] = None,
    ) -> None:
        from backend.xmp_writer import normalize_xmp_naming

        self.naming: str = normalize_xmp_naming(naming)
        self.source_label: str = str(source_label or "GPS").strip() or "GPS"
        self.on_complete = on_complete

        cleaned_items: List[Dict[str, Any]] = []
        for raw_item in items or []:
            if not isinstance(raw_item, dict):
                continue
            raw_path = raw_item.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                continue
            cleaned_items.append(
                {
                    "path": os.path.normpath(raw_path.strip()),
                    "gps_lat": raw_item.get("gps_lat"),
                    "gps_lon": raw_item.get("gps_lon"),
                    "gps_alt": raw_item.get("gps_alt"),
                    "clear": bool(raw_item.get("clear", False)),
                    "city": str(raw_item.get("city") or ""),
                    "country": str(raw_item.get("country") or ""),
                }
            )

        self.items: List[Dict[str, Any]] = cleaned_items
        self._snapshots: Dict[str, Optional[bytes]] = {}
        self._applied_sidecars: List[str] = []
        self.applied_paths: List[str] = []
        self.files_written: int = 0
        self.errors: List[str] = []

    @property
    def description(self) -> str:
        n = self.files_written or len(self.items)
        return f"Geotag XMP ({self.source_label}: {n} photo{'s' if n != 1 else ''})"

    @property
    def label(self) -> str:
        return self.description

    @property
    def undo_label(self) -> str:
        return self.description

    @property
    def redo_label(self) -> str:
        return self.description

    def _notify_complete(self, action: str, paths: List[str]) -> None:
        if self.on_complete is not None:
            try:
                self.on_complete(action, paths)
            except Exception as exc:
                logger.error("Error in WriteXmpGpsBatchCommand on_complete callback: %s", exc)

    def _apply_writes(self, capture_snapshots: bool) -> bool:
        from backend.xmp_writer import (
            find_existing_xmp_sidecar,
            resolve_xmp_sidecar_path,
            write_xmp_gps,
        )

        self._applied_sidecars = []
        self.applied_paths = []
        self.files_written = 0
        self.errors = []
        seen_snap_keys: Set[str] = {os.path.normcase(k) for k in self._snapshots}

        for item in self.items:
            image_path = item["path"]
            clear = bool(item.get("clear", False))
            try:
                existing_sc = find_existing_xmp_sidecar(
                    image_path, preferred_naming=self.naming
                )
                xmp_path = existing_sc or resolve_xmp_sidecar_path(
                    image_path, naming=self.naming
                )
                snap_key = os.path.normcase(xmp_path)

                if capture_snapshots and snap_key not in seen_snap_keys:
                    lp_xmp = win_long_path(xmp_path)
                    if os.path.isfile(lp_xmp):
                        with open(lp_xmp, "rb") as fh:
                            self._snapshots[xmp_path] = fh.read()
                    else:
                        self._snapshots[xmp_path] = None
                    seen_snap_keys.add(snap_key)

                res = write_xmp_gps(
                    image_path,
                    item.get("gps_lat"),
                    item.get("gps_lon"),
                    preferred_naming=self.naming,
                    clear=clear,
                    gps_alt=item.get("gps_alt"),
                )
                sc_written = str(res.get("sidecar_path") or xmp_path)
                if sc_written:
                    self._applied_sidecars.append(sc_written)
                self.applied_paths.append(image_path)
                self.files_written += 1
            except Exception as exc:
                self.errors.append(f"{os.path.basename(image_path)}: {exc}")
                logger.warning("Failed to write XMP GPS for %s: %s", image_path, exc)

        return self.files_written > 0

    def execute(self) -> bool:
        self._snapshots.clear()
        ok = self._apply_writes(capture_snapshots=True)
        self._notify_complete("execute", list(self.applied_paths))
        return ok

    def undo(self) -> bool:
        all_ok = True
        for xmp_path, orig_bytes in list(self._snapshots.items()):
            lp_xmp = win_long_path(xmp_path)
            try:
                if orig_bytes is None:
                    if os.path.isfile(lp_xmp):
                        os.remove(lp_xmp)
                else:
                    parent = os.path.dirname(xmp_path) or "."
                    os.makedirs(win_long_path(parent), exist_ok=True)
                    tmp_path = os.path.join(
                        parent, f".dupfinder_gps_undo_{uuid.uuid4().hex[:8]}.tmp"
                    )
                    with open(win_long_path(tmp_path), "wb") as fh:
                        fh.write(orig_bytes)
                    os.replace(win_long_path(tmp_path), lp_xmp)
            except OSError as exc:
                logger.error("Failed to undo XMP GPS for %s: %s", xmp_path, exc)
                all_ok = False

        self._notify_complete("undo", list(self.applied_paths))
        return all_ok

    def redo(self) -> bool:
        ok = self._apply_writes(capture_snapshots=False)
        self._notify_complete("redo", list(self.applied_paths))
        return ok
class WriteXmpTemplateBatchCommand(Command):
    """Undoable command that atomically applies an XMP/IPTC metadata template to `.xmp` sidecars (v9.18.2).

    - Snapshots exact pre-write `.xmp` bytes (`None` if newly created) ONCE per unique sidecar path.
    - `undo()` atomically restores exact original `.xmp` bytes or removes newly created sidecars in 1 step.
    - NEVER modifies original media files.
    """

    def __init__(
        self,
        paths: List[str],
        template: Dict[str, Any],
        naming: str = "filename",
        overwrite_existing: Optional[bool] = None,
        on_complete: Optional[Callable[[str, List[str]], None]] = None,
    ) -> None:
        from backend.xmp_writer import normalize_xmp_naming

        self.paths: List[str] = [
            os.path.normpath(str(p).strip()) for p in (paths or []) if str(p or "").strip()
        ]
        self.template: Dict[str, Any] = dict(template or {})
        self.naming: str = normalize_xmp_naming(naming)
        self.overwrite_existing: bool = (
            bool(overwrite_existing)
            if overwrite_existing is not None
            else bool(self.template.get("overwrite_existing", False))
        )
        self.on_complete = on_complete
        self._snapshots: Dict[str, Optional[bytes]] = {}
        self.applied_paths: List[str] = []
        self.applied_sidecars: List[str] = []
        self.files_written: int = 0
        self.errors: List[str] = []

    @property
    def description(self) -> str:
        tname = str(self.template.get("name") or "Template").strip() or "Template"
        n = self.files_written or len(self.paths)
        return f"Apply XMP Template '{tname}' ({n} photo{'s' if n != 1 else ''})"

    @property
    def label(self) -> str:
        return self.description

    @property
    def undo_label(self) -> str:
        return self.description

    @property
    def redo_label(self) -> str:
        return self.description

    def _notify_complete(self, action: str, paths: List[str]) -> None:
        if self.on_complete is not None:
            try:
                self.on_complete(action, paths)
            except Exception as exc:
                logger.error("Error in WriteXmpTemplateBatchCommand on_complete callback: %s", exc)

    def _apply_writes(self, capture_snapshots: bool) -> bool:
        from backend.xmp_writer import (
            find_existing_xmp_sidecar,
            resolve_xmp_sidecar_path,
            write_xmp_template_fields,
        )

        self.applied_paths = []
        self.applied_sidecars = []
        self.files_written = 0
        self.errors = []
        seen_snap_keys: Set[str] = {os.path.normcase(k) for k in self._snapshots}

        for image_path in self.paths:
            try:
                existing_sc = find_existing_xmp_sidecar(image_path, preferred_naming=self.naming)
                xmp_path = existing_sc or resolve_xmp_sidecar_path(image_path, naming=self.naming)
                snap_key = os.path.normcase(xmp_path)

                if capture_snapshots and snap_key not in seen_snap_keys:
                    lp_xmp = win_long_path(xmp_path)
                    if os.path.isfile(lp_xmp):
                        with open(lp_xmp, "rb") as fh:
                            self._snapshots[xmp_path] = fh.read()
                    else:
                        self._snapshots[xmp_path] = None
                    seen_snap_keys.add(snap_key)

                res = write_xmp_template_fields(
                    image_path,
                    creator=self.template.get("creator"),
                    rights=self.template.get("rights"),
                    usage_terms=self.template.get("usage_terms"),
                    location=self.template.get("location"),
                    tags=self.template.get("tags"),
                    preferred_naming=self.naming,
                    overwrite_existing=self.overwrite_existing,
                )
                sc_written = str(res.get("sidecar_path") or xmp_path)
                if sc_written:
                    self.applied_sidecars.append(sc_written)
                self.applied_paths.append(image_path)
                self.files_written += 1
            except Exception as exc:
                self.errors.append(f"{os.path.basename(image_path)}: {exc}")
                logger.warning("Failed to apply XMP template to %s: %s", image_path, exc)

        return self.files_written > 0

    def execute(self) -> bool:
        self._snapshots.clear()
        ok = self._apply_writes(capture_snapshots=True)
        self._notify_complete("execute", list(self.applied_paths))
        return ok

    def undo(self) -> bool:
        all_ok = True
        for xmp_path, orig_bytes in list(self._snapshots.items()):
            lp_xmp = win_long_path(xmp_path)
            try:
                if orig_bytes is None:
                    if os.path.isfile(lp_xmp):
                        os.remove(lp_xmp)
                else:
                    parent = os.path.dirname(xmp_path) or "."
                    os.makedirs(win_long_path(parent), exist_ok=True)
                    tmp_path = os.path.join(
                        parent, f".dupfinder_tpl_undo_{uuid.uuid4().hex[:8]}.tmp"
                    )
                    with open(win_long_path(tmp_path), "wb") as fh:
                        fh.write(orig_bytes)
                    os.replace(win_long_path(tmp_path), lp_xmp)
            except OSError as exc:
                logger.error("Failed to undo XMP template for %s: %s", xmp_path, exc)
                all_ok = False

        self._notify_complete("undo", list(self.applied_paths))
        return all_ok

    def redo(self) -> bool:
        ok = self._apply_writes(capture_snapshots=False)
        self._notify_complete("redo", list(self.applied_paths))
        return ok


class ApplyCullingRuleCommand(Command):
    """Applies a declarative culling rule to matched paths with byte-exact `.xmp` & survey_mark Undo/Redo (v9.23.1)."""

    def __init__(
        self,
        paths: Iterable[str],
        actions: Iterable[Dict[str, Any]],
        *,
        rule_name: str = "Culling Rule",
        naming: str = "filename",
        library_store: Any = None,
        on_complete: Optional[Callable[[str, List[str]], None]] = None,
    ) -> None:
        self.paths: List[str] = [str(p).strip() for p in (paths or []) if isinstance(p, str) and str(p).strip()]
        self.actions: List[dict[str, Any]] = [dict(a) for a in (actions or [])]
        self.rule_name: str = str(rule_name or "Culling Rule")
        self.undo_label: str = f"Culling Rule: {self.rule_name}"
        self.naming: str = str(naming or "filename")
        self.library_store = library_store
        self.on_complete = on_complete
        self._xmp_snapshots: Dict[str, Optional[bytes]] = {}
        self._prev_survey_marks: Dict[str, str] = {}
        self.applied_paths: List[str] = []
        self.xmp_written: int = 0
        self.survey_updated: int = 0

    def _notify_complete(self, action: str, paths: List[str]) -> None:
        if self.on_complete is not None:
            try:
                self.on_complete(action, paths)
            except Exception as exc:
                logger.debug("ApplyCullingRuleCommand on_complete failed: %s", exc)

    def _plan_effects(self) -> tuple[Optional[str], Optional[int], Optional[str], List[str]]:
        survey_mark: Optional[str] = None
        rating: Optional[int] = None
        label: Optional[str] = None
        tags: List[str] = []
        for act in self.actions:
            atype = str(act.get("type") or "").lower()
            if atype == "mark_reject":
                survey_mark = "loser"
                if rating is None:
                    rating = -1
            elif atype == "mark_winner":
                survey_mark = "winner"
            elif atype == "set_rating":
                rating = int(act.get("value", 0))
            elif atype == "set_label":
                label = str(act.get("value") or "")
            elif atype == "add_tag":
                tv = str(act.get("value") or "").strip()
                if tv and tv not in tags:
                    tags.append(tv)
        return survey_mark, rating, label, tags

    def _apply(self, capture_snapshots: bool) -> bool:
        from backend.xmp_writer import (
            find_existing_xmp_sidecar,
            resolve_xmp_sidecar_path,
            write_xmp_metadata,
        )

        survey_mark, rating, label, tags = self._plan_effects()
        needs_xmp = (rating is not None) or (label is not None) or bool(tags)
        self.applied_paths = []
        self.xmp_written = 0
        self.survey_updated = 0

        if capture_snapshots and survey_mark is not None and self.library_store is not None:
            self._prev_survey_marks.clear()
            try:
                all_marks = self.library_store.get_survey_marks() or {}
                w_set = {os.path.normcase(os.path.normpath(x)) for x in (all_marks.get("winners") or [])}
                l_set = {os.path.normcase(os.path.normpath(x)) for x in (all_marks.get("losers") or [])}
                for p in self.paths:
                    nk = os.path.normcase(os.path.normpath(p))
                    self._prev_survey_marks[p] = "winner" if nk in w_set else ("loser" if nk in l_set else "")
            except Exception:
                for p in self.paths:
                    self._prev_survey_marks[p] = ""

        if survey_mark is not None and self.library_store is not None and self.paths:
            for p in self.paths:
                try:
                    self.library_store.set_survey_mark(p, survey_mark)
                    self.survey_updated += 1
                except Exception as exc:
                    logger.warning("ApplyCullingRuleCommand survey mark update failed for %s: %s", p, exc)

        seen_xmp: set[str] = set()
        for p in self.paths:
            if not os.path.isfile(win_long_path(p)):
                continue
            if needs_xmp:
                existing_sc = find_existing_xmp_sidecar(p, preferred_naming=self.naming)
                xmp_path = existing_sc or resolve_xmp_sidecar_path(p, naming=self.naming)
                xmp_key = os.path.normcase(os.path.normpath(xmp_path))
                if capture_snapshots and xmp_key not in seen_xmp:
                    lp_xmp = win_long_path(xmp_path)
                    if os.path.isfile(lp_xmp):
                        with open(lp_xmp, "rb") as fh:
                            self._xmp_snapshots[xmp_path] = fh.read()
                    else:
                        self._xmp_snapshots[xmp_path] = None
                    seen_xmp.add(xmp_key)
                try:
                    write_xmp_metadata(
                        p,
                        rating=rating,
                        label=label,
                        tags=tags if tags else None,
                        naming=self.naming,
                    )
                    self.xmp_written += 1
                except Exception as exc:
                    logger.warning("ApplyCullingRuleCommand XMP write failed for %s: %s", p, exc)
            self.applied_paths.append(p)

        return (self.xmp_written > 0) or (self.survey_updated > 0)

    def execute(self) -> bool:
        self._xmp_snapshots.clear()
        ok = self._apply(capture_snapshots=True)
        self._notify_complete("execute", list(self.applied_paths))
        return ok

    def undo(self) -> bool:
        all_ok = True
        for xmp_path, orig_bytes in list(self._xmp_snapshots.items()):
            lp_xmp = win_long_path(xmp_path)
            try:
                if orig_bytes is None:
                    if os.path.isfile(lp_xmp):
                        os.remove(lp_xmp)
                else:
                    parent = os.path.dirname(xmp_path) or "."
                    os.makedirs(win_long_path(parent), exist_ok=True)
                    tmp_path = os.path.join(parent, f".dupfinder_rule_undo_{uuid.uuid4().hex[:8]}.tmp")
                    with open(win_long_path(tmp_path), "wb") as fh:
                        fh.write(orig_bytes)
                    os.replace(win_long_path(tmp_path), lp_xmp)
            except OSError as exc:
                logger.error("Failed to undo culling rule XMP %s: %s", xmp_path, exc)
                all_ok = False

        if self._prev_survey_marks and self.library_store is not None:
            for p, prev_m in self._prev_survey_marks.items():
                try:
                    self.library_store.set_survey_mark(p, prev_m or None)
                except Exception as exc:
                    logger.warning("Failed to restore survey mark for %s on undo: %s", p, exc)
                    all_ok = False

        self._notify_complete("undo", list(self.applied_paths))
        return all_ok

    def redo(self) -> bool:
        ok = self._apply(capture_snapshots=False)
        self._notify_complete("redo", list(self.applied_paths))
        return ok
