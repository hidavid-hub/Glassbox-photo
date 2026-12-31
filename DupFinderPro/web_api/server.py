import asyncio
import base64
from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import asynccontextmanager
import csv
from datetime import datetime, timezone
import functools
import gc
from io import BytesIO
import json
import logging
import math
import mimetypes
import os

# Cap BLAS/OpenMP thread pools before numpy/cv2/onnxruntime load on Windows
for _blas_env_var in (
    "OPENBLAS_NUM_THREADS",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    os.environ.setdefault(_blas_env_var, "2")

# Ensure Windows registry quirks never serve ES modules or CSS as text/plain
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
import platform
import queue
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import urlparse
import webbrowser

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
import numpy as np
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from backend.aesthetic_scorer import AESTHETIC_CACHE_ALGO, release_aesthetic_cache
from backend.ai_embeddings import (
    AIEmbeddingEngine,
    get_ai_engine_info,
    get_gpu_acceleration_info,
    is_valid_model_name,
    list_available_models,
    resolve_model_path,
)
from backend.audio_utils import get_audio_backend_info
from backend.auto_tagger import detect_clutter_batch, release_auto_tagger_memory, suggest_tags_batch
from backend.face_culling import (
    DEFAULT_BLINK_EAR_THRESHOLD,
    FACE_CACHE_ALGO,
    apply_blink_threshold_to_face_dict,
    get_face_culling_status,
    release_face_sessions,
)
from backend.face_identity import (
    DEFAULT_FACE_CLUSTER_THRESHOLD,
    PeopleStore,
    cluster_face_embeddings,
    extract_face_embeddings_batch,
    get_face_identity_status,
    get_people_store,
    identify_faces_in_photo,
    is_face_identity_ready,
    match_known_people_for_files,
    release_face_identity_session,
    reverse_search_faces_from_image,
)
from backend.geo_tagger import release_geo_index
from backend.highlight_picker import BLUR_ABSOLUTE_FLOOR, select_highlights_mmr
from backend.raw_jpeg_pairing import expand_paths_with_pairs
from backend.commands import (
    BatchRenameCommand,
    Command,
    ConsolidateBestCommand,
    CopyFilesCommand,
    FixExifDateCommand,
    MoveFilesCommand,
    RenameFileCommand,
    ReplaceWithHardlinkCommand,
    WriteXmpEnrichCommand,
    WriteXmpMetadataCommand,
    WriteXmpTagsCommand,
    _XMP_META_UNSET,
    _emit_throttled_progress,
    _resolve_consolidate_dest,
    validate_safe_filename,
)
from backend.catalog_bridge import (
    BaseCatalogAdapter,
    CatalogPhotoMeta,
    DarktableCatalogAdapter,
    LightroomCatalogAdapter,
    detect_darktable_catalogs,
    export_catalog_actions,
    export_darktable_rejects,
    install_darktable_lua_bridge,
)
from backend.catalog_previews import (
    get_catalog_preview_cache_status,
    invalidate_catalog_preview_caches,
    resolve_catalog_edited_preview,
)
from backend.gear_analytics import (
    aggregate_gear_analytics,
    normalize_camera_name,
    normalize_lens_name,
)
from backend.hashing_utils import get_hash_cache
from backend.library_store import LibraryStore
from backend.library_sync import (
    LibrarySyncWorker,
    resolve_active_library_vector_model,
)
from backend.ocr_engine import (
    OCR_PACKAGES_DIR,
    ensure_ocr_packages_on_path,
    extract_text_batch,
    extract_text_for_photo,
    get_ocr_backend_info,
    group_similar_documents,
    release_ocr_sessions,
    set_preferred_ocr_engine,
)
from backend.lightroom_bridge import (
    LightroomCatalogIndex,
    detect_lightroom_catalogs,
    export_lightroom_rejects,
    get_pending_rejects_count,
)
from backend.quality_utils import (
    BLUR_TYPE_CACHE_ALGO,
    EXIF_CACHE_ALGO,
    QUALITY_CACHE_ALGO,
    classify_blur_type,
    compute_image_quality,
    extract_exif_summary,
    extract_gear_exif_fast,
    is_copy_like_filename,
)
from backend.scanner import DuplicateFinderBackend, filter_companion_pairs_in_set
from backend.text_search import (
    ClipTextEncoder,
    delete_catalog_model,
    download_catalog_model,
    get_model_catalog,
    get_semantic_encoder_info,
    is_siglip2_ready,
    is_text_search_ready,
    normalize_sensitivity,
    parse_compound_query,
    release_text_encoder,
)
from backend.update_checker import (
    check_github_latest_release,
    open_release_url_in_browser,
)
from backend.video_search import grab_video_frame_as_jpg, index_video_scenes_batch
from backend.video_utils import extract_video_thumbnail, get_video_backend_info
from backend.xmp_writer import (
    detect_xmp_develop_edits,
    normalize_xmp_naming,
    read_xmp_metadata,
    read_xmp_tags,
)
from config import (
    APP_DIR,
    APP_NAME,
    APP_VERSION,
    BASE_DIR as CONFIG_BASE_DIR,
    CATALOG_ACTIONS_FILE,
    DEFAULT_SIMILARITY_THRESHOLD,
    DARKTABLE_PLUGIN_DIR,
    DARKTABLE_REJECTS_FILE,
    EXPORTS_DIR as CONFIG_EXPORTS_DIR,
    LIGHTROOM_PLUGIN_DIR,
    LIGHTROOM_REJECTS_FILE,
    LOG_FILE,
    MODELS_DIR,
    PEOPLE_DB,
    PROFILES_DIR,
    RESOURCE_DIR,
    SESSIONS_DIR,
    SETTINGS_FILE,
    SUPPORTED_AUDIO_EXTENSIONS,
    SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_RAW_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
    VAULT_DIR,
    VAULT_METADATA,
    WEB_UI_DIR as CONFIG_WEB_UI_DIR,
)
from utils.explorer_menu import (
    is_explorer_menu_enabled,
    is_explorer_menu_supported,
    set_explorer_menu_enabled,
)
from utils.helpers import open_path_in_os, reveal_path_in_file_manager, win_long_path
from utils.image_io import HEIC_SUPPORTED, RAW_SUPPORTED, open_image_safe
from utils.offline_thumb_cache import OfflineThumbCache
from utils.report_generator import generate_enhanced_html_report
from utils.thumbnail_cache import ThumbnailLoader
from web_api.routers.catalog import build_catalog_router
from web_api.routers.creative_media import build_creative_media_router
from web_api.routers.integrity_backup import build_integrity_backup_router
from web_api.routers.library import build_library_router
from web_api.routers.mobile_companion import build_mobile_companion_router
from web_api.routers.vlm import build_vlm_router
from web_api.routers.workflow_tools import build_workflow_tools_router
from web_api.ranking import (
    choose_best_index,
    explain_best_reason,
    flag_blink_metas,
    flag_blurry_metas,
    flag_eye_focus_metas,
)
from web_api.schemas import (
    AppSettings,
    AutoTagApplyRequest,
    AutoTagSuggestRequest,
    CatalogActionGroup,
    CatalogActionTag,
    CatalogConnectRequest,
    CatalogDialogRequest,
    CatalogExportActionsRequest,
    CatalogExportRejectsRequest,
    CatalogOpenPluginFolderRequest,
    ClutterAnalyzeRequest,
    ConsolidateRequest,
    CopyToFolderRequest,
    DEFAULT_SETTINGS,
    DeleteEmptyRequest,
    DeviceSelectRequest,
    ExplorerMenuRequest,
    ExportRequest,
    FixExifDateRequest,
    HardlinkActionRequest,
    HighlightsPickRequest,
    PeopleClusterRequest,
    PeopleMergeRequest,
    PeopleAssignRequest,
    PeopleRematchUnnamedRequest,
    PeopleUnassignRequest,
    StackExclusionRequest,
    PersonIdentifyPhotoRequest,
    PersonPatchRequest,
    IgnoreSetRequest,
    InstanceFocusRequest,
    LightroomCatalogRequest,
    LightroomExportRejectsRequest,
    ModelCatalogActionRequest,
    ModelSelectRequest,
    OpenActionRequest,
    OpenReleaseUrlRequest,
    ProcessActionRequest,
    ProfileSaveRequest,
    RenameActionRequest,
    ScanStartRequest,
    SettingsPatchRequest,
    SurveyKnockoutRequest,
    SurveyMarksRequest,
    SurveySessionRequest,
    LibraryRootAddRequest,
    LibrarySyncRequest,
    OcrBatchRequest,
    OcrDocDedupRequest,
    OcrEngineSelectRequest,
    OcrExtractRequest,
    PeopleRebuildPrototypesRequest,
    PeopleRematchUnnamedRequest,
    VideoGrabFrameRequest,
    VideoSceneIndexRequest,
    MapSettingsRequest,
    SemanticEncoderSelectRequest,
    ReverseFaceSearchRequest,
    ReverseFaceSavePersonRequest,
    CollectionCreateRequest,
    CollectionUpdateRequest,
    CollectionItemsRequest,
    XmpEnrichItem,
    XmpEnrichRequest,
    XmpMetadataWriteRequest,
    IntegrityScrubRequest,
    IntegrityExportRequest,
    BackupSyncRequest,
    BackupExportRequest,
    TasteTrainRequest,
    PhotobookSequenceRequest,
    PhotobookPrintCheckRequest,
    GalleryExportRequest,
    VlmModelPullRequest,
    VlmModelDeleteRequest,
    VlmCompareRequest,
    VlmBenchmarkRequest,
    VlmCaptionRequest,
    VlmFilterRequest,
    LibraryHighlightsRequest,
    LibraryStacksRequest,
    ValidateFoldersRequest,
    ValidateImageRequest,
    VaultNamesRequest,
    build_default_settings,
)

logger = logging.getLogger(__name__)

WEB_UI_DIR = CONFIG_WEB_UI_DIR
EXPORTS_DIR = CONFIG_EXPORTS_DIR
OFFLINE_THUMBS_DIR = os.path.join(APP_DIR, "offline_thumbs")
LAST_SESSION_FILE = os.path.join(SESSIONS_DIR, "last_session.json")
_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9 _-]{1,64}$")
_VALID_CLEANUP_ACTIONS = ("trash", "vault", "quarantine", "hardlink")
_VALID_THEMES = ("dark", "light")
_VALID_DENSITIES = ("comfortable", "compact")
_VALID_CATALOG_PROVIDERS = ("lightroom", "darktable")
_VALID_AUTO_TAG_LANGUAGES = ("en", "de")
_VALID_XMP_NAMINGS = ("filename", "stem")
_VALID_LIBRARY_SORTS = (
    "date_desc",
    "date_asc",
    "sharpness_desc",
    "quality_desc",
    "aesthetic_desc",
    "taste_desc",
    "size_desc",
    "name_asc",
    "name_desc",
    "rating_desc",
    "semantic",
    "relevance",
)
_SUPPORTED_MEDIA_EXTENSIONS = (
    *SUPPORTED_AUDIO_EXTENSIONS,
    *SUPPORTED_VIDEO_EXTENSIONS,
    *SUPPORTED_IMAGE_EXTENSIONS,
)
_KNOWN_ONNX_MODELS: tuple[tuple[str, str], ...] = (
    ("mobilenetv2-12.onnx", "MobileNetV2 (Fast)"),
    ("dinov2-small-int8.onnx", "DINOv2-Small (Visual / Crops)"),
    ("clip-vit-b32-vision-int8.onnx", "CLIP ViT-B/32 Vision (Semantic)"),
)
_THIRD_PARTY_LICENSES: tuple[dict[str, str], ...] = (
    {"name": "OpenAI CLIP (ViT-B/32)", "category": "AI Model", "license": "MIT"},
    {"name": "Meta DINOv2 (ViT-S/14)", "category": "AI Model", "license": "Apache-2.0"},
    {"name": "MobileNetV2", "category": "AI Model", "license": "Apache-2.0"},
    {"name": "YuNet Face Detection (OpenCV Zoo)", "category": "AI Model", "license": "MIT"},
    {"name": "MediaPipe Face Landmarker ONNX", "category": "AI Model", "license": "Apache-2.0"},
    {"name": "FFmpeg (via PyAV)", "category": "Media Engine", "license": "LGPL-2.1+"},
    {"name": "LibRaw (via rawpy)", "category": "RAW Engine", "license": "LGPL-2.1 / CDDL"},
    {"name": "libheif (via pillow-heif)", "category": "HEIC Engine", "license": "LGPL-3.0"},
    {"name": "ONNX Runtime / DirectML", "category": "AI Runtime", "license": "MIT"},
    {"name": "GeoNames (cities15000)", "category": "Offline Geo Data", "license": "CC-BY-4.0"},
    {
        "name": "FastAPI, Uvicorn, Pydantic, PyWebView, NumPy, Pillow, xxhash",
        "category": "Core Stack",
        "license": "MIT / BSD-3-Clause / HPND",
    },
)


# Request schemas & AppSettings/DEFAULT_SETTINGS are defined in web_api.schemas
# and re-exported above for backward compatibility.


# ---------------------------------------------------------------------------
# Headless StateManager (zero GUI/Tkinter dependency)
# ---------------------------------------------------------------------------

class WebStateManager:
    """Thread-safe headless state & command history manager for the Web API."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.processed_paths: set[str] = set()
        self.selection: set[str] = set()
        self.vault_view = None
        self._undo_stack: list[Command] = []
        self._redo_stack: list[Command] = []

    def reset(self) -> None:
        with self._lock:
            self.processed_paths.clear()
            self.selection.clear()
            self._undo_stack.clear()
            self._redo_stack.clear()

    def execute_command(self, command: Command) -> bool:
        with self._lock:
            ok = command.execute()
            if ok:
                self._undo_stack.append(command)
                self._redo_stack.clear()
            return ok

    def undo(self) -> bool:
        with self._lock:
            if not self._undo_stack:
                return False
            cmd = self._undo_stack.pop()
            ok = cmd.undo()
            self._redo_stack.append(cmd)
            return ok

    def redo(self) -> bool:
        with self._lock:
            if not self._redo_stack:
                return False
            cmd = self._redo_stack.pop()
            redo_fn = getattr(cmd, "redo", None)
            ok = redo_fn() if callable(redo_fn) else cmd.execute()
            self._undo_stack.append(cmd)
            return ok

    def can_undo(self) -> bool:
        with self._lock:
            return bool(self._undo_stack)

    def can_redo(self) -> bool:
        with self._lock:
            return bool(self._redo_stack)

    @staticmethod
    def _describe_command(cmd: Command) -> str:
        if isinstance(cmd, MoveFilesCommand):
            count = len(cmd._move_map) or len(cmd.original_paths)
            dest = (
                "Vault"
                if cmd.mode == "vault"
                else ("Quarantine" if cmd.mode == "quarantine" else "Trash")
            )
            return f"Move {count} file(s) to {dest}"
        if isinstance(cmd, RenameFileCommand):
            name = os.path.basename(cmd.old_path)
            return f"Rename {name}"
        if isinstance(cmd, FixExifDateCommand):
            count = cmd.updated_count or len(cmd.paths)
            return f"Fix EXIF date ({count} file(s))"
        if isinstance(cmd, ConsolidateBestCommand):
            count = (cmd.consolidated_count + cmd.vaulted_count) or len(cmd.plan)
            return f"Consolidate {count} file(s)"
        if isinstance(cmd, ReplaceWithHardlinkCommand):
            count = len(cmd._linked_map) or len(cmd.replacements)
            return f"Hardlink {count} file(s)"
        if isinstance(cmd, WriteXmpTagsCommand):
            return cmd.undo_label
        if isinstance(cmd, WriteXmpMetadataCommand):
            return cmd.undo_label
        if isinstance(cmd, WriteXmpEnrichCommand):
            return cmd.undo_label
        if isinstance(cmd, CopyFilesCommand):
            return cmd.undo_label
        if isinstance(cmd, BatchRenameCommand):
            return cmd.undo_label
        return str(getattr(cmd, "label", "") or cmd.__class__.__name__)

    @property
    def undo_label(self) -> Optional[str]:
        with self._lock:
            if not self._undo_stack:
                return None
            return self._describe_command(self._undo_stack[-1])

    @property
    def redo_label(self) -> Optional[str]:
        with self._lock:
            if not self._redo_stack:
                return None
            return self._describe_command(self._redo_stack[-1])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_min_date(min_date: Any) -> Optional[float]:
    if min_date is None or min_date == "":
        return None
    if isinstance(min_date, (int, float)):
        return float(min_date)
    if isinstance(min_date, str):
        text = min_date.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            pass
        try:
            dt = datetime.fromisoformat(text)
            return dt.timestamp()
        except ValueError:
            return None
    return None


# Backward-compatible alias for unit tests and external callers
_choose_best_index = choose_best_index


def _rescue_earliest_mtime(best_path: str, all_paths: list[str], is_protected: bool = False) -> bool:
    """Preserves the earliest mtime across a duplicate set onto the kept unprotected best file."""
    if is_protected or not best_path or not os.path.isfile(best_path):
        return False
    mtimes: list[float] = []
    for p in all_paths:
        if not p:
            continue
        try:
            mtimes.append(os.stat(p).st_mtime)
        except OSError:
            continue
    if not mtimes:
        return False
    earliest_mtime = min(mtimes)
    try:
        st = os.stat(best_path)
        if earliest_mtime < st.st_mtime:
            os.utime(best_path, (st.st_atime, earliest_mtime))
            return True
    except OSError as e:
        logger.debug("Failed to rescue earliest mtime for %s: %s", best_path, e)
    return False


def _is_localhost_origin(origin: str) -> bool:
    try:
        parsed = urlparse(origin)
        return parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost")
    except Exception:
        return False


def _sanitize_profile_name(name: str) -> str:
    cleaned = re.sub(r"\s+", " ", name.strip())
    if not cleaned or cleaned in (".", "..") or not _PROFILE_NAME_RE.fullmatch(cleaned):
        raise HTTPException(
            status_code=400,
            detail="Invalid profile name: must match ^[A-Za-z0-9 _-]{1,64}$",
        )
    return cleaned


def _is_valid_quarantine_path(path: str) -> bool:
    """Returns True if `path` is empty or contains no null bytes or '..' path segments."""
    if not isinstance(path, str):
        return False
    stripped = path.strip()
    if not stripped:
        return True
    if "\x00" in stripped:
        return False
    parts = re.split(r"[\\/]+", stripped)
    return ".." not in parts


def _normalize_recent_folders(folders: Any, limit: int = 10) -> list[str]:
    """Normalizes, deduplicates (case-insensitive on Windows), and caps recent folders."""
    if not isinstance(folders, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in folders:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned or "\x00" in cleaned:
            continue
        norm = os.path.normpath(cleaned)
        key = os.path.normcase(norm)
        if key in seen:
            continue
        seen.add(key)
        out.append(norm)
        if len(out) >= limit:
            break
    return out


def _normalize_sidecar_extensions(
    extensions: Any,
    *,
    strict: bool = False,
    limit: int = 12,
) -> list[str]:
    """Normalizes and validates sidecar extensions (lowercase, leading '.', no path separators/'..', max 12)."""
    if not isinstance(extensions, list):
        if strict:
            raise ValueError("Invalid sidecar_extensions: must be a list of extension strings.")
        return [".xmp", ".dop", ".pp3", ".cos"]
    out: list[str] = []
    seen: set[str] = set()
    for raw in extensions:
        if not isinstance(raw, str):
            if strict:
                raise ValueError("Invalid sidecar_extensions: each entry must be a string.")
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
            if strict:
                raise ValueError(
                    f"Invalid sidecar extension '{raw}': must be a plain extension like '.xmp' without path separators or '..'."
                )
            continue
        if cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
            if len(out) > limit:
                if strict:
                    raise ValueError(f"At most {limit} sidecar extensions are allowed.")
                return out[:limit]
    return out


def _redact_home_path(text: str) -> str:
    """Replaces the current user's home directory path with '~' for safe diagnostic sharing."""
    if not text:
        return text
    home = os.path.expanduser("~")
    if not home or home == "~":
        return text
    variants = {
        home,
        home.replace("\\", "/"),
        home.replace("/", "\\"),
    }
    flags = re.IGNORECASE if os.name == "nt" else 0
    out = text
    for variant in sorted(variants, key=len, reverse=True):
        if variant:
            out = re.sub(re.escape(variant), "~", out, flags=flags)
    return out


def _read_recent_logs(max_lines: int = 40) -> list[str]:
    """Reads up to `max_lines` trailing lines from LOG_FILE with home paths redacted."""
    if not LOG_FILE or not os.path.isfile(LOG_FILE):
        return []
    try:
        with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        tail = lines[-max_lines:] if len(lines) > max_lines else lines
        return [_redact_home_path(line.rstrip("\r\n")) for line in tail]
    except OSError:
        return []


def _load_vault_metadata() -> dict[str, Any]:
    if not os.path.exists(VAULT_METADATA):
        return {}
    try:
        with open(VAULT_METADATA, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError) as e:
        logger.error("Failed to load vault metadata: %s", e)
        return {}


def _save_vault_metadata(data: dict[str, Any]) -> None:
    os.makedirs(VAULT_DIR, exist_ok=True)
    tmp_path = f"{VAULT_METADATA}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp_path, VAULT_METADATA)


def _encode_jpeg_bytes(img: Image.Image, quality: int = 82) -> bytes:
    if img.mode != "RGB":
        if img.mode in ("RGBA", "LA"):
            bg = Image.new("RGB", img.size, (24, 24, 27))
            bg.paste(img, mask=img.split()[-1])
            rgb = bg
        else:
            rgb = img.convert("RGB")
    else:
        rgb = img
    buf = BytesIO()
    rgb.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def _open_folder_dialog_subprocess() -> str:
    """Opens a native folder dialog in an isolated Python subprocess (main-thread-safe)."""
    script = (
        "import tkinter as tk; from tkinter import filedialog; "
        "r = tk.Tk(); r.withdraw(); "
        "r.attributes('-topmost', True); "
        "p = filedialog.askdirectory(title='Select Folder to Scan'); "
        "r.destroy(); "
        "print(p or '', end='')"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=300,
        )
        return proc.stdout.strip()
    except Exception as e:
        logger.error("Folder dialog subprocess failed: %s", e)
        return ""


def _open_image_dialog_subprocess() -> str:
    """Opens a native single-image file dialog in an isolated Python subprocess."""
    ext_patterns = " ".join(f"*{ext}" for ext in SUPPORTED_IMAGE_EXTENSIONS)
    script = (
        "import tkinter as tk; from tkinter import filedialog; "
        "r = tk.Tk(); r.withdraw(); "
        "r.attributes('-topmost', True); "
        f"p = filedialog.askopenfilename(title='Select Reference Image', "
        f"filetypes=[('Image Files', '{ext_patterns}'), ('All Files', '*.*')]); "
        "r.destroy(); "
        "print(p or '', end='')"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=300,
        )
        return proc.stdout.strip()
    except Exception as e:
        logger.error("Image dialog subprocess failed: %s", e)
        return ""


def _open_lrcat_dialog_subprocess() -> str:
    """Opens a native Lightroom Classic catalog (.lrcat) file dialog in an isolated subprocess."""
    script = (
        "import tkinter as tk; from tkinter import filedialog; "
        "r = tk.Tk(); r.withdraw(); "
        "r.attributes('-topmost', True); "
        "p = filedialog.askopenfilename(title='Select Lightroom Classic Catalog (.lrcat)', "
        "filetypes=[('Lightroom Classic Catalog', '*.lrcat'), ('All Files', '*.*')]); "
        "r.destroy(); "
        "print(p or '', end='')"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=300,
        )
        return proc.stdout.strip()
    except Exception as e:
        logger.error("Lightroom catalog dialog subprocess failed: %s", e)
        return ""


def _open_catalog_dialog_subprocess(provider: str = "lightroom") -> str:
    """Opens a native catalog file dialog for Lightroom (.lrcat) or darktable (.db)."""
    if provider == "darktable":
        script = (
            "import tkinter as tk; from tkinter import filedialog; "
            "r = tk.Tk(); r.withdraw(); "
            "r.attributes('-topmost', True); "
            "p = filedialog.askopenfilename(title='Select darktable Library (library.db)', "
            "filetypes=[('darktable Library', '*.db'), ('All Files', '*.*')]); "
            "r.destroy(); "
            "print(p or '', end='')"
        )
        try:
            proc = subprocess.run(
                [sys.executable, "-c", script],
                capture_output=True,
                text=True,
                timeout=300,
            )
            return proc.stdout.strip()
        except Exception as e:
            logger.error("darktable catalog dialog subprocess failed: %s", e)
            return ""
    return _open_lrcat_dialog_subprocess()


# ---------------------------------------------------------------------------
# Application Context
# ---------------------------------------------------------------------------

class AppContext:
    def __init__(
        self,
        initial_folders: Optional[list[str]] = None,
        initial_reverse_image: Optional[str] = None,
        instance_token: Optional[str] = None,
    ) -> None:
        self.lock = threading.Lock()
        self.instance_token: Optional[str] = instance_token
        self.state = WebStateManager()
        self.thumbnail_loader = ThumbnailLoader(max_cache_items=0, max_workers=4)
        self._thumb_bytes_lock = threading.Lock()
        self._thumb_bytes_cache: OrderedDict[tuple, bytes] = OrderedDict()
        self._thumb_bytes_max = 500
        self._thumb_bytes_max_bytes: int = 24 * 1024 * 1024
        self._thumb_bytes_total: int = 0

        self._preview_bytes_lock = threading.Lock()
        self._preview_bytes_cache: OrderedDict[tuple, bytes] = OrderedDict()
        self._preview_bytes_max = 160
        self._preview_bytes_max_bytes: int = 16 * 1024 * 1024
        self._preview_bytes_total: int = 0

        self._path_guard_lock = threading.Lock()
        self._path_guard_gen: int = 0
        self._session_roots_cache: Optional[
            tuple[tuple[str, ...], str, str, tuple[str, ...], Optional[str], Optional[str]]
        ] = None
        self._lib_roots_cache: Optional[
            tuple[float, int, tuple[str, ...], tuple[str, ...]]
        ] = None
        self._known_paths_cache: Optional[
            tuple[tuple[Any, ...], Any, Any, frozenset[str]]
        ] = None

        self.scanning: bool = False
        self.status: str = "Ready"
        self.progress: float = 0.0
        self.scan_started_at: Optional[float] = None
        self.scan_elapsed_final: Optional[float] = None
        self.mode: str = "exact"
        default_model_path = resolve_model_path(None)
        default_model_name: Optional[str] = (
            os.path.basename(default_model_path) if default_model_path else None
        )
        self.active_ai_model: Optional[str] = default_model_name
        self.compute_device: str = "auto"
        self.settings: dict[str, Any] = build_default_settings(active_ai_model=default_model_name)
        self.offline_thumb_cache = OfflineThumbCache(
            OFFLINE_THUMBS_DIR,
            max_bytes=int(self.settings.get("offline_thumb_cache_mb", 500)) * 1024 * 1024,
        )
        self.lightroom_index = LightroomCatalogIndex()
        self.lightroom_adapter = LightroomCatalogAdapter(self.lightroom_index)
        self.darktable_adapter = DarktableCatalogAdapter()
        self.catalog_adapters: dict[str, BaseCatalogAdapter] = {
            "lightroom": self.lightroom_adapter,
            "darktable": self.darktable_adapter,
        }
        self._extra_settings: dict[str, Any] = {}
        self._settings_io_lock = threading.Lock()
        self._closing: bool = False
        self._shutdown_done: bool = False
        self._ingest_lock = threading.Lock()
        self._ingest_cancel = threading.Event()
        self._ingest_state: dict[str, Any] = {
            "running": False,
            "done": 0,
            "total": 0,
            "current_file": "",
            "result": None,
            "error": None,
        }
        self._load_settings()
        self.initial_folders: list[str] = [
            os.path.normpath(f.strip()) for f in (initial_folders or []) if f and f.strip()
        ]
        self.initial_reverse_image: Optional[str] = None
        self.folders: list[str] = []
        self.protected_folders: list[str] = []
        self.allowed_reference_paths: set[str] = set()
        if isinstance(initial_reverse_image, str) and initial_reverse_image.strip():
            norm_rev = os.path.normpath(os.path.abspath(initial_reverse_image.strip()))
            if os.path.isfile(norm_rev):
                self.initial_reverse_image = norm_rev
                self.allowed_reference_paths.add(os.path.normcase(norm_rev))
        self.query_image_path: Optional[str] = None
        self.query_image_meta: Optional[dict[str, Any]] = None
        self.keyword_search_info: Optional[dict[str, Any]] = None
        self.exclude_patterns: Optional[str] = None
        self.duplicates: list[dict] = []
        self.total_wasted_space: int = 0
        self.dashboard_stats: dict = {"space_by_folder": {}, "space_by_type": {}, "cloned_folders": []}
        self.empty_folders: list[str] = []
        self.health_issues: list[dict[str, Any]] = []
        self.clutter_flags: dict[str, dict[str, Any]] = {}
        self.error: Optional[str] = None

        self.cancel_event = threading.Event()
        self.scan_thread: Optional[threading.Thread] = None
        self.webview_window: Any = None

        self._sse_lock = threading.Lock()
        self._sse_subscribers: list[queue.Queue] = []

        self._gear_cache_lock = threading.Lock()
        self._gear_cache_key: Optional[tuple] = None
        self._gear_cache_payload: Optional[dict[str, Any]] = None

        self._avatar_cache_lock = threading.Lock()
        self._avatar_cache: OrderedDict[tuple[str, int, str, int], bytes] = OrderedDict()
        self._avatar_cache_bytes: int = 0
        self._avatar_cache_max_bytes: int = 4 * 1024 * 1024

        self._survey_tile_cache_lock = threading.Lock()
        self._survey_tile_cache: OrderedDict[tuple, bytes] = OrderedDict()
        self._survey_tile_cache_bytes: int = 0
        self._survey_tile_cache_max_bytes: int = 8 * 1024 * 1024
        self._tile_decode_sem = threading.BoundedSemaphore(2)

        self._survey_lock = threading.Lock()
        self.survey_session: dict[str, Any] = {
            "title": "Survey View",
            "paths": [],
            "knocked_out": [],
            "updated_at": 0.0,
        }

        self._library_store_lock = threading.Lock()
        self._library_store: Optional[LibraryStore] = None
        self._library_sync_lock = threading.Lock()
        self._library_sync_cancel = threading.Event()
        self._library_sync_thread: Optional[threading.Thread] = None
        self._library_sync_status: dict[str, Any] = {
            "running": False,
            "phase": "idle",
            "processed": 0,
            "total": 0,
            "last_summary": None,
            "error": None,
            "started_at": 0.0,
            "finished_at": 0.0,
        }

        self._ocr_lock = threading.Lock()
        self._ocr_cancel = threading.Event()
        self._ocr_thread: Optional[threading.Thread] = None
        self._ocr_status: dict[str, Any] = {
            "running": False,
            "processed": 0,
            "total": 0,
            "extracted": 0,
            "error": None,
            "started_at": 0.0,
            "finished_at": 0.0,
        }

        self._video_index_lock = threading.Lock()
        self._video_index_cancel = threading.Event()
        self._video_index_thread: Optional[threading.Thread] = None
        self._video_index_status: dict[str, Any] = {
            "running": False,
            "processed": 0,
            "total": 0,
            "frames_indexed": 0,
            "error": None,
            "started_at": 0.0,
            "finished_at": 0.0,
        }
        self._integrity_lock = threading.Lock()
        self._integrity_cancel = threading.Event()
        self._integrity_thread: Optional[threading.Thread] = None
        self._vlm_pull_manager: Any = None
        self._vlm_ollama_installer: Any = None
        self._mobile_companion: Any = None
        self._folder_watcher: Any = None
        self._inspector_focus_seq: int = 0
        self._inspector_focus_item: Optional[dict[str, Any]] = None
        self._vlm_job_lock = threading.Lock()
        self._vlm_job_cancel = threading.Event()
        self._vlm_job_thread: Optional[threading.Thread] = None
        self._vlm_job_status: dict[str, Any] = {
            "running": False,
            "kind": "",
            "processed": 0,
            "total": 0,
            "results": [],
            "error": None,
            "cancelled": False,
            "started_at": 0.0,
            "finished_at": 0.0,
        }
        self._integrity_status: dict[str, Any] = {
            "running": False,
            "processed": 0,
            "total": 0,
            "ok": 0,
            "suspected_bitrot": 0,
            "unreadable": 0,
            "zero_byte": 0,
            "modified": 0,
            "baselined": 0,
            "error": None,
            "started_at": 0.0,
            "finished_at": 0.0,
        }
        self._backup_sync_lock = threading.Lock()
        self._backup_sync_cancel = threading.Event()
        self._backup_sync_thread: Optional[threading.Thread] = None
        self._backup_sync_status: dict[str, Any] = {
            "running": False,
            "processed": 0,
            "total": 0,
            "copied_count": 0,
            "sidecars_copied_count": 0,
            "skipped_offline": 0,
            "target_dir": "",
            "error": None,
            "cancelled": False,
        }

    def _load_settings(self) -> None:
        """Fault-tolerantly loads persisted user settings from SETTINGS_FILE."""
        if not os.path.isfile(SETTINGS_FILE):
            return
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("Failed to load settings from %s: %s", SETTINGS_FILE, e)
            return
        if not isinstance(data, dict):
            return

        model_val = data.get("active_ai_model")
        if isinstance(model_val, str) and model_val.strip():
            candidate = model_val.strip()
            if is_valid_model_name(candidate):
                resolved = resolve_model_path(candidate)
                if resolved:
                    selected_name = os.path.basename(resolved)
                    self.active_ai_model = selected_name
                    self.settings["active_ai_model"] = selected_name

        device_val = data.get("compute_device")
        if isinstance(device_val, str) and device_val.strip().lower() in ("auto", "cpu"):
            dev = device_val.strip().lower()
            self.compute_device = dev
            self.settings["compute_device"] = dev

        ocr_eng_val = data.get("ocr_engine")
        if isinstance(ocr_eng_val, str) and ocr_eng_val.strip().lower() in ("auto", "windows_ocr", "rapidocr"):
            eng_norm = ocr_eng_val.strip().lower()
            self.settings["ocr_engine"] = eng_norm
            try:
                set_preferred_ocr_engine(eng_norm)
            except ValueError:
                pass

        qpath_val = data.get("quarantine_path")
        if isinstance(qpath_val, str) and _is_valid_quarantine_path(qpath_val):
            self.settings["quarantine_path"] = qpath_val.strip()

        excl_val = data.get("default_exclude_patterns")
        if isinstance(excl_val, str):
            self.settings["default_exclude_patterns"] = excl_val.strip()

        preserve_val = data.get("preserve_earliest_date")
        if isinstance(preserve_val, bool):
            self.settings["preserve_earliest_date"] = preserve_val

        action_val = data.get("default_cleanup_action")
        if isinstance(action_val, str) and action_val.strip().lower() in _VALID_CLEANUP_ACTIONS:
            self.settings["default_cleanup_action"] = action_val.strip().lower()

        win_w = data.get("window_width")
        if isinstance(win_w, int) and not isinstance(win_w, bool) and 800 <= win_w <= 7680:
            self.settings["window_width"] = win_w

        win_h = data.get("window_height")
        if isinstance(win_h, int) and not isinstance(win_h, bool) and 600 <= win_h <= 4320:
            self.settings["window_height"] = win_h

        if "window_x" in data:
            win_x = data.get("window_x")
            if win_x is None:
                self.settings["window_x"] = None
            elif isinstance(win_x, int) and not isinstance(win_x, bool) and -10000 <= win_x <= 20000:
                self.settings["window_x"] = win_x

        if "window_y" in data:
            win_y = data.get("window_y")
            if win_y is None:
                self.settings["window_y"] = None
            elif isinstance(win_y, int) and not isinstance(win_y, bool) and -10000 <= win_y <= 20000:
                self.settings["window_y"] = win_y

        theme_val = data.get("theme")
        if isinstance(theme_val, str) and theme_val.strip().lower() in _VALID_THEMES:
            self.settings["theme"] = theme_val.strip().lower()

        insp_w = data.get("inspector_width")
        if isinstance(insp_w, int) and not isinstance(insp_w, bool) and 260 <= insp_w <= 1200:
            self.settings["inspector_width"] = insp_w

        sb_col = data.get("sidebar_collapsed")
        if isinstance(sb_col, bool):
            self.settings["sidebar_collapsed"] = sb_col

        density_val = data.get("density")
        if isinstance(density_val, str) and density_val.strip().lower() in _VALID_DENSITIES:
            self.settings["density"] = density_val.strip().lower()

        ignore_pairs_val = data.get("ignore_raw_jpeg_pairs")
        if isinstance(ignore_pairs_val, bool):
            self.settings["ignore_raw_jpeg_pairs"] = ignore_pairs_val

        protect_deriv_val = data.get("protect_derivative_copies")
        if isinstance(protect_deriv_val, bool):
            self.settings["protect_derivative_copies"] = protect_deriv_val

        sync_xmp_val = data.get("sync_xmp_sidecars")
        if isinstance(sync_xmp_val, bool):
            self.settings["sync_xmp_sidecars"] = sync_xmp_val

        sidecar_ext_val = data.get("sidecar_extensions")
        if isinstance(sidecar_ext_val, list):
            self.settings["sidecar_extensions"] = _normalize_sidecar_extensions(
                sidecar_ext_val, strict=False
            )

        recent_val = data.get("recent_folders")
        if isinstance(recent_val, list):
            self.settings["recent_folders"] = _normalize_recent_folders(recent_val, limit=10)

        cat_provider_val = data.get("catalog_provider")
        if (
            isinstance(cat_provider_val, str)
            and cat_provider_val.strip().lower() in _VALID_CATALOG_PROVIDERS
        ):
            self.settings["catalog_provider"] = cat_provider_val.strip().lower()

        lr_val = data.get("lightroom_catalog_path")
        if isinstance(lr_val, str) and lr_val.strip():
            cleaned_lr = os.path.normpath(lr_val.strip())
            self.settings["lightroom_catalog_path"] = cleaned_lr
            if os.path.isfile(cleaned_lr) and cleaned_lr.lower().endswith(".lrcat"):
                try:
                    self.lightroom_index.load_catalog_readonly(cleaned_lr)
                except Exception as e:
                    logger.warning("Could not auto-load Lightroom catalog '%s': %s", cleaned_lr, e)
        elif lr_val is None:
            self.settings["lightroom_catalog_path"] = None

        dt_val = data.get("darktable_catalog_path")
        if isinstance(dt_val, str) and dt_val.strip():
            cleaned_dt = os.path.normpath(dt_val.strip())
            self.settings["darktable_catalog_path"] = cleaned_dt
            if os.path.isfile(cleaned_dt) and cleaned_dt.lower().endswith(".db"):
                try:
                    self.darktable_adapter.load_catalog_readonly(cleaned_dt)
                except Exception as e:
                    logger.warning("Could not auto-load darktable catalog '%s': %s", cleaned_dt, e)
        elif dt_val is None:
            self.settings["darktable_catalog_path"] = None

        fc_enabled_val = data.get("face_culling_enabled")
        if isinstance(fc_enabled_val, bool):
            self.settings["face_culling_enabled"] = fc_enabled_val

        ear_thresh_val = data.get("blink_ear_threshold")
        if (
            isinstance(ear_thresh_val, (int, float))
            and not isinstance(ear_thresh_val, bool)
            and 0.10 <= float(ear_thresh_val) <= 0.35
        ):
            self.settings["blink_ear_threshold"] = round(float(ear_thresh_val), 3)

        at_thresh_val = data.get("auto_tag_threshold")
        if (
            isinstance(at_thresh_val, (int, float))
            and not isinstance(at_thresh_val, bool)
            and 0.15 <= float(at_thresh_val) <= 0.45
        ):
            self.settings["auto_tag_threshold"] = round(float(at_thresh_val), 3)

        at_sug_val = data.get("auto_tag_suggest_threshold")
        if (
            isinstance(at_sug_val, (int, float))
            and not isinstance(at_sug_val, bool)
            and 0.10 <= float(at_sug_val) <= 0.40
        ):
            self.settings["auto_tag_suggest_threshold"] = round(float(at_sug_val), 3)

        at_max_val = data.get("auto_tag_max_per_photo")
        if (
            isinstance(at_max_val, int)
            and not isinstance(at_max_val, bool)
            and 1 <= at_max_val <= 15
        ):
            self.settings["auto_tag_max_per_photo"] = at_max_val

        at_season_val = data.get("auto_tag_include_season")
        if isinstance(at_season_val, bool):
            self.settings["auto_tag_include_season"] = at_season_val

        at_loc_val = data.get("auto_tag_include_location")
        if isinstance(at_loc_val, bool):
            self.settings["auto_tag_include_location"] = at_loc_val

        at_people_val = data.get("auto_tag_include_people")
        if isinstance(at_people_val, bool):
            self.settings["auto_tag_include_people"] = at_people_val

        fi_enabled_val = data.get("face_identity_enabled")
        if isinstance(fi_enabled_val, bool):
            self.settings["face_identity_enabled"] = fi_enabled_val

        fi_thresh_val = data.get("face_cluster_threshold")
        if isinstance(fi_thresh_val, (int, float)) and not isinstance(fi_thresh_val, bool):
            self.settings["face_cluster_threshold"] = round(
                max(0.30, min(0.70, float(fi_thresh_val))), 3
            )

        at_lang_val = data.get("auto_tag_language")
        if isinstance(at_lang_val, str) and at_lang_val.strip().lower() in _VALID_AUTO_TAG_LANGUAGES:
            self.settings["auto_tag_language"] = at_lang_val.strip().lower()

        xmp_naming_val = data.get("xmp_sidecar_naming")
        if isinstance(xmp_naming_val, str) and xmp_naming_val.strip().lower() in _VALID_XMP_NAMINGS:
            self.settings["xmp_sidecar_naming"] = xmp_naming_val.strip().lower()

        map_online_val = data.get("map_online_tiles")
        if isinstance(map_online_val, bool):
            self.settings["map_online_tiles"] = map_online_val

        map_style_val = data.get("map_tile_style")
        if isinstance(map_style_val, str) and map_style_val.strip().lower() in ("dark", "light", "osm"):
            self.settings["map_tile_style"] = map_style_val.strip().lower()

        sem_enc_val = data.get("semantic_encoder")
        if isinstance(sem_enc_val, str) and sem_enc_val.strip().lower() in ("auto", "clip", "siglip2"):
            self.settings["semantic_encoder"] = sem_enc_val.strip().lower()

        vlm_en_val = data.get("vlm_enabled")
        if isinstance(vlm_en_val, bool):
            self.settings["vlm_enabled"] = vlm_en_val
        vlm_prov_val = data.get("vlm_provider")
        if isinstance(vlm_prov_val, str) and vlm_prov_val.strip().lower() in ("ollama", "openai_compat"):
            self.settings["vlm_provider"] = vlm_prov_val.strip().lower()
        vlm_url_val = data.get("vlm_base_url")
        if isinstance(vlm_url_val, str) and vlm_url_val.strip():
            try:
                from backend.vlm_copilot import validate_loopback_base_url

                self.settings["vlm_base_url"] = validate_loopback_base_url(vlm_url_val)
            except ValueError:
                pass
        vlm_mod_val = data.get("vlm_model")
        if isinstance(vlm_mod_val, str) and vlm_mod_val.strip():
            self.settings["vlm_model"] = vlm_mod_val.strip()[:96]
        vlm_lang_val = data.get("vlm_language")
        if isinstance(vlm_lang_val, str) and vlm_lang_val.strip().lower() in ("auto", "en", "de"):
            self.settings["vlm_language"] = vlm_lang_val.strip().lower()

        vlm_bench_val = data.get("vlm_benchmarks")
        if isinstance(vlm_bench_val, dict):
            cleaned_bench: dict[str, dict[str, Any]] = {}
            for k, v in vlm_bench_val.items():
                if isinstance(k, str) and k.strip() and isinstance(v, dict):
                    cleaned_bench[k.strip().lower()] = dict(v)
            self.settings["vlm_benchmarks"] = cleaned_bench

        show_cat_prev_val = data.get("show_catalog_edited_previews")
        if isinstance(show_cat_prev_val, bool):
            self.settings["show_catalog_edited_previews"] = show_cat_prev_val

        last_ws_val = data.get("last_workspace")
        if isinstance(last_ws_val, str) and last_ws_val.strip().lower() in ("session", "library"):
            self.settings["last_workspace"] = last_ws_val.strip().lower()

        for _bool_key in (
            "library_ai_search",
            "library_auto_watch",
            "library_include_offline",
            "library_show_all",
            "library_show_edited",
            "library_inspector_collapsed",
            "library_stack_similar",
            "library_stack_only",
            "session_show_all",
            "show_help_hints",
            "dismissed_ai_setup_banner",
            "loupe_auto_advance",
            "pair_raw_jpeg",
        ):
            _bval = data.get(_bool_key)
            if isinstance(_bval, bool):
                self.settings[_bool_key] = _bval

        _stk_mode = data.get("library_stack_mode")
        if isinstance(_stk_mode, str) and _stk_mode.strip().lower() in ("visual", "burst"):
            self.settings["library_stack_mode"] = _stk_mode.strip().lower()

        _stk_sens = data.get("library_stack_sensitivity")
        if isinstance(_stk_sens, str) and _stk_sens.strip().lower() in ("strict", "balanced", "loose"):
            self.settings["library_stack_sensitivity"] = _stk_sens.strip().lower()

        _stk_win = data.get("library_stack_window")
        if isinstance(_stk_win, (int, float)) and not isinstance(_stk_win, bool):
            self.settings["library_stack_window"] = max(5, min(86400, int(_stk_win)))

        _otc_mb = data.get("offline_thumb_cache_mb")
        if isinstance(_otc_mb, (int, float)) and not isinstance(_otc_mb, bool):
            _otc_clamped = max(0, min(4096, int(_otc_mb)))
            self.settings["offline_thumb_cache_mb"] = _otc_clamped
            self.offline_thumb_cache.set_max_bytes(_otc_clamped * 1024 * 1024)

        lib_sort_val = data.get("library_sort")
        if isinstance(lib_sort_val, str):
            _sort_clean = lib_sort_val.strip().lower()
            if _sort_clean in _VALID_LIBRARY_SORTS:
                self.settings["library_sort"] = _sort_clean

        # Forward-compatibility (v8.0+): preserve unknown keys without failing
        known_keys = set(self.settings.keys())
        self._extra_settings = {
            k: v for k, v in data.items() if isinstance(k, str) and k not in known_keys
        }

    def update_window_geometry(
        self,
        width: Optional[int] = None,
        height: Optional[int] = None,
        x: Optional[int] = None,
        y: Optional[int] = None,
    ) -> None:
        """Updates persisted window geometry with valid values and saves settings."""
        updates: dict[str, int] = {}
        if width is not None and not isinstance(width, bool):
            try:
                w = int(width)
                if 800 <= w <= 7680:
                    updates["window_width"] = w
            except (TypeError, ValueError):
                pass
        if height is not None and not isinstance(height, bool):
            try:
                h = int(height)
                if 600 <= h <= 4320:
                    updates["window_height"] = h
            except (TypeError, ValueError):
                pass
        if x is not None and not isinstance(x, bool):
            try:
                xi = int(x)
                if -10000 <= xi <= 20000:
                    updates["window_x"] = xi
            except (TypeError, ValueError):
                pass
        if y is not None and not isinstance(y, bool):
            try:
                yi = int(y)
                if -10000 <= yi <= 20000:
                    updates["window_y"] = yi
            except (TypeError, ValueError):
                pass
        if updates:
            with self.lock:
                self.settings.update(updates)
            self._save_settings()

    def get_settings(self) -> dict[str, Any]:
        """Returns a thread-safe snapshot of current app settings."""
        with self.lock:
            out = dict(self.settings)
            out["recent_folders"] = list(self.settings.get("recent_folders") or [])
            out["sidecar_extensions"] = list(
                self.settings.get("sidecar_extensions")
                if self.settings.get("sidecar_extensions") is not None
                else [".xmp", ".dop", ".pp3", ".cos"]
            )
            out["vlm_benchmarks"] = {
                str(k): dict(v)
                for k, v in (self.settings.get("vlm_benchmarks") or {}).items()
                if isinstance(k, str) and isinstance(v, dict)
            }
            out["active_ai_model"] = self.active_ai_model
            out["compute_device"] = self.compute_device
            return out

    def record_recent_folders(self, folders: list[str]) -> None:
        """Prepends newly scanned folders to persisted recent_folders (max 10, deduped)."""
        if not folders:
            return
        with self.lock:
            existing = list(self.settings.get("recent_folders") or [])
            merged = _normalize_recent_folders([*folders, *existing], limit=10)
            self.settings["recent_folders"] = merged
        self._save_settings()

    def _save_settings(self) -> None:
        """Atomically persists current app settings to SETTINGS_FILE (serialized & PID/thread-safe)."""
        try:
            with self._settings_io_lock:
                with self.lock:
                    extra = dict(self._extra_settings)
                payload = {**extra, **self.get_settings()}
                parent = os.path.dirname(SETTINGS_FILE)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                tmp_path = f"{SETTINGS_FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
                try:
                    with open(tmp_path, "w", encoding="utf-8") as f:
                        json.dump(payload, f, indent=2)
                    os.replace(tmp_path, SETTINGS_FILE)
                finally:
                    if os.path.exists(tmp_path):
                        try:
                            os.remove(tmp_path)
                        except OSError:
                            pass
        except (OSError, TypeError, ValueError) as e:
            logger.warning("Failed to persist settings to %s: %s", SETTINGS_FILE, e)

    _MAX_SSE_SUBSCRIBERS = 64

    def subscribe_sse(self) -> queue.Queue:
        sub_q: queue.Queue = queue.Queue(maxsize=256)
        evicted: list[queue.Queue] = []
        with self._sse_lock:
            while len(self._sse_subscribers) >= self._MAX_SSE_SUBSCRIBERS:
                evicted.append(self._sse_subscribers.pop(0))
            self._sse_subscribers.append(sub_q)
        for old_q in evicted:
            try:
                old_q.put_nowait(("shutdown", {}))
            except queue.Full:
                try:
                    old_q.get_nowait()
                    old_q.put_nowait(("shutdown", {}))
                except (queue.Empty, queue.Full):
                    pass
        return sub_q

    def unsubscribe_sse(self, sub_q: queue.Queue) -> None:
        with self._sse_lock:
            if sub_q in self._sse_subscribers:
                self._sse_subscribers.remove(sub_q)

    def broadcast(self, event_type: str, data: dict[str, Any]) -> None:
        with self._sse_lock:
            subscribers = list(self._sse_subscribers)
        for sub_q in subscribers:
            try:
                sub_q.put_nowait((event_type, data))
            except queue.Full:
                try:
                    sub_q.get_nowait()
                    sub_q.put_nowait((event_type, data))
                except (queue.Empty, queue.Full):
                    pass

    def get_thumb_bytes(self, key: tuple) -> Optional[bytes]:
        with self._thumb_bytes_lock:
            if key in self._thumb_bytes_cache:
                self._thumb_bytes_cache.move_to_end(key)
                return self._thumb_bytes_cache[key]
            return None

    def put_thumb_bytes(self, key: tuple, data: bytes) -> None:
        with self._thumb_bytes_lock:
            existing = self._thumb_bytes_cache.get(key)
            if existing is not None:
                self._thumb_bytes_total = max(0, self._thumb_bytes_total - len(existing))
            self._thumb_bytes_cache[key] = data
            self._thumb_bytes_total += len(data)
            self._thumb_bytes_cache.move_to_end(key)
            while self._thumb_bytes_cache and (
                len(self._thumb_bytes_cache) > self._thumb_bytes_max
                or self._thumb_bytes_total > self._thumb_bytes_max_bytes
            ):
                _evicted_key, evicted_data = self._thumb_bytes_cache.popitem(last=False)
                self._thumb_bytes_total = max(0, self._thumb_bytes_total - len(evicted_data))

    def clear_thumb_bytes(self) -> None:
        with self._thumb_bytes_lock:
            self._thumb_bytes_cache.clear()
            self._thumb_bytes_total = 0

    def get_preview_bytes(self, key: tuple) -> Optional[bytes]:
        with self._preview_bytes_lock:
            if key in self._preview_bytes_cache:
                self._preview_bytes_cache.move_to_end(key)
                return self._preview_bytes_cache[key]
            return None

    def put_preview_bytes(self, key: tuple, data: bytes) -> None:
        with self._preview_bytes_lock:
            existing = self._preview_bytes_cache.get(key)
            if existing is not None:
                self._preview_bytes_total = max(0, self._preview_bytes_total - len(existing))
            self._preview_bytes_cache[key] = data
            self._preview_bytes_total += len(data)
            self._preview_bytes_cache.move_to_end(key)
            while self._preview_bytes_cache and (
                len(self._preview_bytes_cache) > self._preview_bytes_max
                or self._preview_bytes_total > self._preview_bytes_max_bytes
            ):
                _evicted_key, evicted_data = self._preview_bytes_cache.popitem(last=False)
                self._preview_bytes_total = max(0, self._preview_bytes_total - len(evicted_data))

    def clear_preview_bytes(self) -> None:
        with self._preview_bytes_lock:
            self._preview_bytes_cache.clear()
            self._preview_bytes_total = 0

    def get_avatar_cached(self, key: tuple[str, int, str, int]) -> Optional[bytes]:
        with self._avatar_cache_lock:
            data = self._avatar_cache.get(key)
            if data is not None:
                self._avatar_cache.move_to_end(key)
            return data

    def put_avatar_cached(self, key: tuple[str, int, str, int], data: bytes) -> None:
        if not data or len(data) > self._avatar_cache_max_bytes:
            return
        with self._avatar_cache_lock:
            prev = self._avatar_cache.get(key)
            if prev is not None:
                self._avatar_cache_bytes = max(0, self._avatar_cache_bytes - len(prev))
            self._avatar_cache[key] = data
            self._avatar_cache_bytes += len(data)
            self._avatar_cache.move_to_end(key)
            while self._avatar_cache and self._avatar_cache_bytes > self._avatar_cache_max_bytes:
                _, evicted = self._avatar_cache.popitem(last=False)
                self._avatar_cache_bytes = max(0, self._avatar_cache_bytes - len(evicted))

    def invalidate_avatar_cache(self, person_id: Optional[str] = None) -> None:
        with self._avatar_cache_lock:
            if person_id is None:
                self._avatar_cache.clear()
                self._avatar_cache_bytes = 0
            else:
                to_del = [k for k in self._avatar_cache if k[0] == person_id]
                for k in to_del:
                    evicted = self._avatar_cache.pop(k, b"")
                    self._avatar_cache_bytes = max(0, self._avatar_cache_bytes - len(evicted))

    def get_survey_tile_cached(self, key: tuple) -> Optional[bytes]:
        with self._survey_tile_cache_lock:
            data = self._survey_tile_cache.get(key)
            if data is not None:
                self._survey_tile_cache.move_to_end(key)
            return data

    def put_survey_tile_cached(self, key: tuple, data: bytes) -> None:
        if not data or len(data) > self._survey_tile_cache_max_bytes:
            return
        with self._survey_tile_cache_lock:
            prev = self._survey_tile_cache.get(key)
            if prev is not None:
                self._survey_tile_cache_bytes = max(0, self._survey_tile_cache_bytes - len(prev))
            self._survey_tile_cache[key] = data
            self._survey_tile_cache_bytes += len(data)
            self._survey_tile_cache.move_to_end(key)
            while (
                self._survey_tile_cache
                and self._survey_tile_cache_bytes > self._survey_tile_cache_max_bytes
            ):
                _, evicted = self._survey_tile_cache.popitem(last=False)
                self._survey_tile_cache_bytes = max(0, self._survey_tile_cache_bytes - len(evicted))

    def clear_survey_tile_cache(self) -> None:
        with self._survey_tile_cache_lock:
            self._survey_tile_cache.clear()
            self._survey_tile_cache_bytes = 0

    def clear_thumb_caches(self) -> None:
        """Clears encoded thumbnail bytes, preview bytes, decoded PIL thumbnail caches, avatar LRU, survey tile LRU, and gear cache."""
        self.clear_thumb_bytes()
        self.clear_preview_bytes()
        self.invalidate_allowed_roots_cache()
        self.invalidate_avatar_cache(None)
        self.clear_survey_tile_cache()
        with self._gear_cache_lock:
            self._gear_cache_key = None
            self._gear_cache_payload = None
        clear_fn = getattr(self.thumbnail_loader, "clear_cache", None) or getattr(
            self.thumbnail_loader, "clear", None
        )
        if callable(clear_fn):
            try:
                clear_fn()
            except Exception as e:
                logger.debug("Failed to clear thumbnail_loader cache: %s", e)

    def compute_timing(self) -> tuple[float, Optional[float]]:
        """Returns `(elapsed_sec, eta_sec)` for the current or most recent scan."""
        with self.lock:
            started = self.scan_started_at
            elapsed_final = self.scan_elapsed_final
            scanning = self.scanning
            progress = self.progress
        if started is None:
            return 0.0, None
        if scanning:
            elapsed = max(0.0, time.monotonic() - started)
        elif elapsed_final is not None:
            elapsed = max(0.0, elapsed_final)
        else:
            elapsed = max(0.0, time.monotonic() - started)
        eta: Optional[float] = None
        if scanning and 0.02 < progress < 0.99:
            eta = round(elapsed * (1.0 - progress) / progress, 1)
        return round(elapsed, 2), eta

    def get_catalog_provider(self, provider: Optional[str] = None) -> str:
        """Resolves and validates a catalog provider name ('lightroom' | 'darktable')."""
        if provider is not None and str(provider).strip():
            norm = str(provider).strip().lower()
            if norm not in _VALID_CATALOG_PROVIDERS:
                raise ValueError(
                    f"Unsupported catalog provider '{provider}'. Expected one of: {', '.join(_VALID_CATALOG_PROVIDERS)}"
                )
            return norm
        with self.lock:
            configured = str(self.settings.get("catalog_provider") or "lightroom").strip().lower()
        return configured if configured in _VALID_CATALOG_PROVIDERS else "lightroom"

    def get_catalog_adapter(self, provider: Optional[str] = None) -> BaseCatalogAdapter:
        """Returns the catalog adapter for `provider` (or the configured default provider)."""
        prov = self.get_catalog_provider(provider)
        return self.catalog_adapters[prov]

    def get_active_catalog_adapter(self, refresh: bool = True) -> Optional[BaseCatalogAdapter]:
        """Returns the currently connected catalog adapter, preferring `catalog_provider`."""
        preferred = self.get_catalog_provider(None)
        preferred_adapter = self.catalog_adapters.get(preferred)
        if preferred_adapter is not None and preferred_adapter.is_connected():
            if refresh:
                preferred_adapter.refresh_if_changed()
            return preferred_adapter
        for prov, adapter in self.catalog_adapters.items():
            if prov != preferred and adapter.is_connected():
                if refresh:
                    adapter.refresh_if_changed()
                return adapter
        return None

    def build_active_sets(
        self, q: str = "", sort: str = "default"
    ) -> tuple[list[dict], int, dict[str, Any], list[str]]:
        """Builds active (unprocessed) duplicate sets, wasted space, stats, and empty folders."""
        with self.lock:
            mode = self.mode
            raw_dups = list(self.duplicates)
            raw_empty = list(self.empty_folders)
            processed = set(self.state.processed_paths)
            query_path = self.query_image_path
            blink_ear_threshold = float(
                self.settings.get("blink_ear_threshold", DEFAULT_BLINK_EAR_THRESHOLD)
            )
            ignore_companion_pairs = bool(self.settings.get("ignore_raw_jpeg_pairs", False))
            protect_derivative_copies = bool(
                self.settings.get("protect_derivative_copies", False)
            )
            xmp_sidecar_naming = normalize_xmp_naming(
                self.settings.get("xmp_sidecar_naming", "filename")
            )
            face_identity_enabled = bool(self.settings.get("face_identity_enabled", False))
            clutter_flags_snap = dict(self.clutter_flags)

        query_norm = (
            os.path.normcase(os.path.abspath(query_path))
            if (mode == "reverse" and isinstance(query_path, str) and query_path)
            else None
        )
        cache = get_hash_cache()
        query_lower = q.strip().lower()
        active_sets: list[dict] = []
        total_wasted = 0
        space_by_folder: dict[str, int] = defaultdict(int)
        space_by_type: dict[str, int] = defaultdict(int)
        active_adapter = self.get_active_catalog_adapter()

        people_by_norm: dict[str, list[dict[str, Any]]] = {}
        if face_identity_enabled and raw_dups:
            all_scan_paths = [
                m["path"]
                for ds in raw_dups
                for m in ds.get("metas", [])
                if isinstance(m.get("path"), str) and m["path"]
            ]
            if all_scan_paths:
                try:
                    people_by_norm = get_people_store(PEOPLE_DB).get_people_for_files(all_scan_paths)
                except Exception as e:
                    logger.debug("PeopleStore lookup skipped in build_active_sets: %s", e)

        # Optional batch hydration of Personal Taste scores when a trained model exists
        taste_by_norm: dict[str, float] = {}
        if raw_dups and mode not in ("audio", "videos", "empty"):
            try:
                from backend.personal_taste import get_personal_taste_path

                pref_sem = str(self.settings.get("semantic_encoder", "auto") or "auto")
                sem_model_id = str(get_semantic_encoder_info(pref_sem, models_dir=MODELS_DIR).get("active_model_id") or "clip-vit-b32")
                if os.path.isfile(win_long_path(get_personal_taste_path(sem_model_id, app_dir=APP_DIR))):
                    all_paths = [
                        m["path"]
                        for ds in raw_dups
                        for m in ds.get("metas", [])
                        if isinstance(m.get("path"), str) and m["path"]
                    ]
                    if all_paths:
                        taste_by_norm = self.get_library_store().get_taste_scores_by_paths(all_paths)
            except Exception as e:
                logger.debug("Personal taste score hydration skipped: %s", e)

        # Single batch cache-only lookup for exif:v1, face:v3 & aesthetic:v1 (zero extra disk I/O)
        exif_by_key: dict[tuple[str, int, int], dict[str, Any]] = {}
        face_by_key: dict[tuple[str, int, int], dict[str, Any]] = {}
        aes_by_key: dict[tuple[str, int, int], float] = {}
        if raw_dups and mode not in ("audio", "videos", "empty"):
            exif_keys = [
                (m["path"], int(m.get("size", 0)), int(m.get("mtime_ns", 0)))
                for ds in raw_dups
                for m in ds.get("metas", [])
                if isinstance(m.get("path"), str)
                and m["path"]
                and int(m.get("mtime_ns", 0)) > 0
            ]
            if exif_keys:
                raw_exif_map = cache.get_many(EXIF_CACHE_ALGO, exif_keys)
                for k, raw_val in raw_exif_map.items():
                    if isinstance(raw_val, str) and raw_val.startswith("{"):
                        try:
                            parsed_ex = json.loads(raw_val)
                            if isinstance(parsed_ex, dict):
                                exif_by_key[k] = parsed_ex
                        except ValueError:
                            pass
                raw_face_map = cache.get_many(FACE_CACHE_ALGO, exif_keys)
                for k, raw_val in raw_face_map.items():
                    if isinstance(raw_val, str) and raw_val.startswith("{"):
                        try:
                            parsed_fc = json.loads(raw_val)
                            if isinstance(parsed_fc, dict):
                                face_by_key[k] = parsed_fc
                        except ValueError:
                            pass
                raw_aes_map = cache.get_many(AESTHETIC_CACHE_ALGO, exif_keys)
                for k, raw_val in raw_aes_map.items():
                    if raw_val is not None:
                        try:
                            av = float(raw_val)
                            if math.isfinite(av):
                                aes_by_key[k] = round(max(0.0, min(100.0, av)), 1)
                        except (ValueError, TypeError):
                            pass

        for orig_idx, dup_set in enumerate(raw_dups):
            orig_metas = dup_set.get("metas", [])
            orig_scores = dup_set.get("similarity_scores") or [100.0] * len(orig_metas)

            paired = [
                (meta, orig_scores[i] if i < len(orig_scores) else 100.0)
                for i, meta in enumerate(orig_metas)
                if meta["path"] not in processed
            ]
            if (
                (ignore_companion_pairs or protect_derivative_copies)
                and mode not in ("keywords", "highlights", "all_photos")
                and len(paired) >= 2
            ):
                kept_metas, kept_scores = filter_companion_pairs_in_set(
                    [m for m, _ in paired],
                    [s for _, s in paired],
                    protect_companions=ignore_companion_pairs,
                    protect_derivatives=protect_derivative_copies,
                )
                paired = list(zip(kept_metas, kept_scores))
            min_items = 1 if mode in ("keywords", "highlights", "all_photos") else 2
            if len(paired) < min_items:
                continue

            if cache.is_set_ignored([meta["path"] for meta, _ in paired]):
                continue

            # Fast O(1) XMP presence lookup: scan each unique parent folder once via os.scandir()
            # instead of calling 2x os.path.isfile() per photo (huge speedup on OneDrive/NAS).
            xmp_names_by_dir: dict[str, set[str]] = {}
            for _m, _ in paired:
                _d = os.path.dirname(_m["path"])
                _dk = os.path.normcase(os.path.normpath(_d))
                if _dk not in xmp_names_by_dir:
                    _names: set[str] = set()
                    try:
                        with os.scandir(win_long_path(_d)) as _it:
                            for _ent in _it:
                                if _ent.name.lower().endswith(".xmp"):
                                    _names.add(_ent.name.lower())
                    except OSError:
                        pass
                    xmp_names_by_dir[_dk] = _names

            paired_xmp_tags: list[list[str]] = []
            for meta, _ in paired:
                _p = meta["path"]
                _dk = os.path.normcase(os.path.normpath(os.path.dirname(_p)))
                _dir_xmps = xmp_names_by_dir.get(_dk)
                if _dir_xmps:
                    _base = os.path.basename(_p).lower()
                    _stem = os.path.splitext(_base)[0]
                    if f"{_stem}.xmp" in _dir_xmps or f"{_base}.xmp" in _dir_xmps:
                        paired_xmp_tags.append(
                            read_xmp_tags(_p, use_cache=True, preferred_naming=xmp_sidecar_naming)
                        )
                        continue
                paired_xmp_tags.append([])

            if query_lower:
                if not any(
                    query_lower in meta["path"].lower()
                    or query_lower in os.path.basename(meta["path"]).lower()
                    or any(query_lower in t.lower() for t in xmp_t)
                    for (meta, _), xmp_t in zip(paired, paired_xmp_tags)
                ):
                    continue

            rem_metas: list[dict[str, Any]] = []
            for (m, _), xmp_t in zip(paired, paired_xmp_tags):
                is_q = bool(m.get("is_query")) or (
                    query_norm is not None
                    and os.path.normcase(os.path.abspath(m["path"])) == query_norm
                )
                fname = os.path.basename(m["path"])
                is_copy_name = is_copy_like_filename(fname)
                cat_meta: Optional[CatalogPhotoMeta] = (
                    active_adapter.lookup(m["path"]) if active_adapter is not None else None
                )
                catalog_source = cat_meta.source if cat_meta is not None else None
                catalog_rejected = bool(cat_meta.rejected) if cat_meta is not None else False
                lr_in_catalog = cat_meta is not None
                lr_rating = int(cat_meta.rating) if cat_meta is not None else 0
                lr_pick = int(cat_meta.pick) if cat_meta is not None else 0
                lr_edited = bool(cat_meta.edited) if cat_meta is not None else False
                lr_label = str(cat_meta.label) if cat_meta is not None else ""
                lr_collections = int(cat_meta.collections) if cat_meta is not None else 0
                lr_virtual_copy = bool(cat_meta.virtual_copy) if cat_meta is not None else False
                lr_published = bool(cat_meta.is_published) if cat_meta is not None else False
                lr_stack_leader = (
                    bool(cat_meta.is_stack_leader) if cat_meta is not None else False
                )
                m_face_src = m
                if not m.get("faces") and int(m.get("face_count") or 0) == 0:
                    cached_fc = face_by_key.get(
                        (m["path"], int(m.get("size", 0)), int(m.get("mtime_ns", 0)))
                    )
                    if cached_fc is not None:
                        m_face_src = {**m, **cached_fc}
                face_info = apply_blink_threshold_to_face_dict(m_face_src, blink_ear_threshold)
                m_aes = m.get("aesthetic_score")
                if m_aes is None:
                    m_aes = aes_by_key.get(
                        (m["path"], int(m.get("size", 0)), int(m.get("mtime_ns", 0)))
                    )
                m_taste = m.get("taste_score")
                if m_taste is None and taste_by_norm:
                    m_taste = taste_by_norm.get(
                        os.path.normcase(os.path.normpath(os.path.abspath(m["path"])))
                    )
                rem_metas.append(
                    {
                        **m,
                        **face_info,
                        "aesthetic_score": m_aes,
                        "taste_score": m_taste,
                        "name": fname,
                        "is_query": is_q,
                        "is_protected": self.is_path_protected(m["path"]) or is_q,
                        "is_copy_name": is_copy_name,
                        "catalog_source": catalog_source,
                        "catalog_rejected": catalog_rejected,
                        "lr_in_catalog": lr_in_catalog,
                        "lr_rating": lr_rating,
                        "lr_pick": lr_pick,
                        "lr_edited": lr_edited,
                        "lr_label": lr_label,
                        "lr_collections": lr_collections,
                        "lr_virtual_copy": lr_virtual_copy,
                        "lr_published": lr_published,
                        "is_published": lr_published,
                        "lr_stack_leader": lr_stack_leader,
                        "is_stack_leader": lr_stack_leader,
                        "xmp_tags": xmp_t,
                        "people": people_by_norm.get(
                            os.path.normcase(os.path.normpath(m["path"])), []
                        ),
                    }
                )
            best_idx = _choose_best_index(rem_metas, mode)
            best_reason = explain_best_reason(rem_metas, best_idx, mode)
            if mode in ("highlights", "keywords", "reverse", "all_photos", "exact"):
                # Search/Highlight sets contain diverse scenes, and Exact sets contain
                # byte-identical copies (same sharpness), so relative set comparison never
                # triggers. Flag intrinsically soft shots below BLUR_ABSOLUTE_FLOOR.
                blurry_flags = [
                    isinstance(rm.get("sharpness"), (int, float))
                    and not isinstance(rm.get("sharpness"), bool)
                    and 0.0 < float(rm["sharpness"]) < BLUR_ABSOLUTE_FLOOR
                    for rm in rem_metas
                ]
            else:
                blurry_flags = flag_blurry_metas(rem_metas, best_idx)
            if mode == "exact":
                blink_flags = [bool(rm.get("any_eyes_closed")) for rm in rem_metas]
            else:
                blink_flags = flag_blink_metas(rem_metas, best_idx)
            eye_focus_flags = flag_eye_focus_metas(rem_metas, best_idx)

            wasted = 0
            formatted_metas = []
            max_non_best_sim = 0.0
            for idx, (meta, score) in enumerate(paired):
                rm = rem_metas[idx]
                is_query = bool(rm["is_query"])
                is_best = (idx == best_idx) or is_query
                is_protected = bool(rm["is_protected"]) or is_query
                size = int(meta.get("size", 0))
                if not is_best and mode not in ("all_photos", "highlights", "keywords"):
                    wasted += size
                    ext = os.path.splitext(meta["path"])[1].lower() or ".none"
                    space_by_type[ext] += size
                    space_by_folder[os.path.dirname(meta["path"])] += size
                    if float(score) > max_non_best_sim:
                        max_non_best_sim = float(score)

                is_blurry = blurry_flags[idx]
                is_blink = blink_flags[idx]
                is_eye_focus = eye_focus_flags[idx]

                res = meta.get("resolution")
                res_list = [int(res[0]), int(res[1])] if (isinstance(res, (tuple, list)) and len(res) == 2) else None
                cached_exif = exif_by_key.get(
                    (meta["path"], int(meta.get("size", 0)), int(meta.get("mtime_ns", 0)))
                )
                camera_model_label = (
                    normalize_camera_name(cached_exif.get("camera"))
                    if cached_exif is not None
                    else ""
                )
                lens_model_label = (
                    normalize_lens_name(cached_exif.get("lens_model"))
                    if cached_exif is not None
                    else ""
                )
                c_info = clutter_flags_snap.get(
                    os.path.normcase(os.path.normpath(meta["path"]))
                )
                formatted_metas.append(
                    {
                        "path": meta["path"],
                        "name": rm["name"],
                        "dir": os.path.dirname(meta["path"]),
                        "size": size,
                        "mtime": float(meta.get("mtime", 0.0)),
                        "resolution": res_list,
                        "camera_model": camera_model_label,
                        "lens_model": lens_model_label,
                        "duration": meta.get("duration"),
                        "codec": meta.get("codec"),
                        "bitrate": meta.get("bitrate"),
                        "sample_rate": meta.get("sample_rate"),
                        "lossless": meta.get("lossless"),
                        "similarity": 100.0 if is_query else round(float(score), 1),
                        "quality_score": meta.get("quality_score"),
                        "aesthetic_score": rm.get("aesthetic_score"),
                        "taste_score": rm.get("taste_score"),
                        "sharpness": meta.get("sharpness"),
                        "has_exif": meta.get("has_exif"),
                        "exposure_status": str(meta.get("exposure_status") or "balanced"),
                        "horizon_tilt_deg": float(meta.get("horizon_tilt_deg") or 0.0),
                        "is_tilted_horizon": bool(meta.get("is_tilted_horizon", False)),
                        "clutter_type": str(c_info["clutter_type"]) if c_info else "",
                        "clutter_confidence": float(c_info["clutter_confidence"]) if c_info else 0.0,
                        "is_best": is_best,
                        "best_reason": best_reason if is_best else "",
                        "pick_reason": str(meta.get("pick_reason") or ""),
                        "is_protected": is_protected,
                        "is_query": is_query,
                        "is_copy_name": bool(rm["is_copy_name"]),
                        "is_blurry": is_blurry,
                        "face_count": int(rm["face_count"]),
                        "primary_eye_sharpness": float(rm["primary_eye_sharpness"]),
                        "any_eyes_closed": bool(rm["any_eyes_closed"]),
                        "all_eyes_closed": bool(rm["all_eyes_closed"]),
                        "any_smiling": bool(rm.get("any_smiling")),
                        "any_looking_at_camera": bool(rm.get("any_looking_at_camera")),
                        "any_looking_away": bool(rm.get("any_looking_away")),
                        "any_mouth_open": bool(rm.get("any_mouth_open")),
                        "any_wink": bool(rm.get("any_wink")),
                        "portrait_type": str(rm.get("portrait_type") or ""),
                        "head_pose": str(rm.get("head_pose") or ""),
                        "is_blink": is_blink,
                        "is_eye_focus": is_eye_focus,
                        "faces": list(rm["faces"]),
                        "people": list(rm.get("people") or []),
                        "catalog_source": rm["catalog_source"],
                        "catalog_rejected": bool(rm["catalog_rejected"]),
                        "lr_in_catalog": bool(rm["lr_in_catalog"]),
                        "lr_rating": int(rm["lr_rating"]),
                        "lr_pick": int(rm["lr_pick"]),
                        "lr_edited": bool(rm["lr_edited"]),
                        "lr_label": str(rm["lr_label"]),
                        "lr_collections": int(rm["lr_collections"]),
                        "lr_virtual_copy": bool(rm["lr_virtual_copy"]),
                        "lr_published": bool(rm["lr_published"]),
                        "is_published": bool(rm["is_published"]),
                        "lr_stack_leader": bool(rm["lr_stack_leader"]),
                        "is_stack_leader": bool(rm["is_stack_leader"]),
                        "xmp_tags": list(rm["xmp_tags"]),
                    }
                )

            total_wasted += wasted
            active_sets.append(
                {
                    "id": orig_idx,
                    "size": int(dup_set.get("size", formatted_metas[0]["size"])),
                    "wasted_space": wasted,
                    "best_index": best_idx,
                    "is_burst": bool(dup_set.get("is_burst", False)),
                    "is_highlights": bool(dup_set.get("is_highlights", False)),
                    "is_all_photos": bool(dup_set.get("is_all_photos", False)),
                    "metas": formatted_metas,
                    "_sort_sim": max_non_best_sim,
                }
            )

        if sort == "savings":
            active_sets.sort(key=lambda s: s["wasted_space"], reverse=True)
        elif sort == "count":
            active_sets.sort(key=lambda s: len(s["metas"]), reverse=True)
        elif sort == "similarity":
            active_sets.sort(key=lambda s: s["_sort_sim"], reverse=True)

        for s in active_sets:
            s.pop("_sort_sim", None)

        # Duplicate Folder Detector: identify cloned/redundant folder pairs (duplicate modes only)
        cloned_folders: list[dict[str, Any]] = []
        if mode not in ("all_photos", "highlights", "keywords", "reverse"):
            folder_all_dup_files: dict[str, set[str]] = defaultdict(set)
            pair_files: dict[tuple[str, str], dict[str, dict[str, dict[str, Any]]]] = {}
            for s in active_sets:
                metas = s.get("metas", [])
                by_dir: dict[str, list[dict[str, Any]]] = defaultdict(list)
                for m in metas:
                    d = m.get("dir", "")
                    if d:
                        folder_all_dup_files[d].add(m["path"])
                        by_dir[d].append(m)
                dirs = sorted(by_dir.keys())
                if len(dirs) < 2:
                    continue
                for i in range(len(dirs)):
                    fa = dirs[i]
                    for j in range(i + 1, len(dirs)):
                        fb = dirs[j]
                        key = (fa, fb)
                        entry = pair_files.get(key)
                        if entry is None:
                            entry = {fa: {}, fb: {}}
                            pair_files[key] = entry
                        for m in by_dir[fa]:
                            entry[fa][m["path"]] = m
                        for m in by_dir[fb]:
                            entry[fb][m["path"]] = m

            for (fa, fb), sides in pair_files.items():
                files_a = sides[fa]
                files_b = sides[fb]
                prot_a = self.is_path_protected(fa) or (
                    bool(files_a) and all(m.get("is_protected") for m in files_a.values())
                )
                prot_b = self.is_path_protected(fb) or (
                    bool(files_b) and all(m.get("is_protected") for m in files_b.values())
                )
                if prot_a and prot_b:
                    continue

                total_a = len(folder_all_dup_files[fa])
                total_b = len(folder_all_dup_files[fb])
                ov_a = (len(files_a) / total_a * 100.0) if total_a > 0 else 0.0
                ov_b = (len(files_b) / total_b * 100.0) if total_b > 0 else 0.0

                if prot_a and not prot_b:
                    redundant_folder, reference_folder = fb, fa
                elif prot_b and not prot_a:
                    redundant_folder, reference_folder = fa, fb
                else:
                    a_qualifies = len(files_a) >= 2 and ov_a >= 80.0
                    b_qualifies = len(files_b) >= 2 and ov_b >= 80.0
                    if b_qualifies and not a_qualifies:
                        redundant_folder, reference_folder = fb, fa
                    elif a_qualifies and not b_qualifies:
                        redundant_folder, reference_folder = fa, fb
                    else:
                        best_a = sum(1 for m in files_a.values() if m.get("is_best"))
                        best_b = sum(1 for m in files_b.values() if m.get("is_best"))
                        if best_a != best_b:
                            if best_a > best_b:
                                redundant_folder, reference_folder = fb, fa
                            else:
                                redundant_folder, reference_folder = fa, fb
                        elif ov_b != ov_a:
                            if ov_b > ov_a:
                                redundant_folder, reference_folder = fb, fa
                            else:
                                redundant_folder, reference_folder = fa, fb
                        else:
                            redundant_folder, reference_folder = fb, fa

                shared_red = sides[redundant_folder]
                dup_count = len(shared_red)
                total_red = len(folder_all_dup_files[redundant_folder])
                overlap_pct = round((dup_count / total_red) * 100.0, 1) if total_red > 0 else 0.0
                redundant_paths = sorted(
                    p for p, m in shared_red.items() if not m.get("is_protected")
                )
                if dup_count >= 2 and overlap_pct >= 80.0 and redundant_paths:
                    wasted_bytes = sum(int(shared_red[p].get("size", 0)) for p in redundant_paths)
                    cloned_folders.append(
                        {
                            "redundant_folder": redundant_folder,
                            "reference_folder": reference_folder,
                            "duplicate_count": dup_count,
                            "overlap_pct": overlap_pct,
                            "wasted_bytes": wasted_bytes,
                            "redundant_paths": redundant_paths,
                        }
                    )

            cloned_folders.sort(
                key=lambda item: (item["wasted_bytes"], item["duplicate_count"]),
                reverse=True,
            )
            cloned_folders = cloned_folders[:15]

        active_empty = [
            p for p in raw_empty
            if p not in processed and (not query_lower or query_lower in p.lower())
        ]
        stats: dict[str, Any] = {
            "space_by_folder": dict(space_by_folder),
            "space_by_type": dict(space_by_type),
            "cloned_folders": cloned_folders,
        }
        return active_sets, total_wasted, stats, active_empty

    def register_reference_path(self, path: str) -> str:
        """Registers a single reference image path for read-only preview access."""
        norm = os.path.normpath(os.path.abspath(path))
        key = os.path.normcase(norm)
        with self.lock:
            self.allowed_reference_paths.add(key)
        return norm

    def is_path_protected(self, path: str) -> bool:
        """Returns True if `path` resides inside any configured protected reference folder or is the active query image."""
        if not path or not isinstance(path, str):
            return False
        with self.lock:
            protected_roots = list(self.protected_folders)
            active_mode = self.mode
            query_path = self.query_image_path
        try:
            real_target = os.path.realpath(path)
        except OSError:
            return False

        if active_mode == "reverse" and query_path:
            try:
                if (
                    os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(query_path))
                    or os.path.normcase(real_target) == os.path.normcase(os.path.realpath(query_path))
                ):
                    return True
            except OSError:
                pass

        if not protected_roots:
            return False

        for root in protected_roots:
            if not root:
                continue
            try:
                real_root = os.path.realpath(root)
                if os.path.commonpath([real_target, real_root]) == real_root:
                    return True
            except (ValueError, OSError):
                continue
        return False

    def _hook_library_store_invalidation(self, store: Any) -> None:
        if store is None or getattr(store, "_path_guard_hooked", False):
            return
        try:
            for meth_name in ("add_root", "remove_root", "delete_root", "clear_all", "clear"):
                orig = getattr(store, meth_name, None)
                if callable(orig):
                    def _make_wrapper(fn: Callable[..., Any]) -> Callable[..., Any]:
                        @functools.wraps(fn)
                        def _wrapped(*args: Any, **kwargs: Any) -> Any:
                            try:
                                return fn(*args, **kwargs)
                            finally:
                                self.invalidate_allowed_roots_cache()

                        return _wrapped

                    setattr(store, meth_name, _make_wrapper(orig))
            setattr(store, "_path_guard_hooked", True)
        except Exception:
            pass

    def invalidate_allowed_roots_cache(self) -> None:
        """Invalidates cached resolved roots and session known-paths for `is_path_allowed`."""
        with self._path_guard_lock:
            self._path_guard_gen += 1
            self._session_roots_cache = None
            self._lib_roots_cache = None
            self._known_paths_cache = None

    def get_library_store(self) -> LibraryStore:
        """Lazily initializes and returns the shared persistent `LibraryStore`."""
        with self._library_store_lock:
            if self._library_store is None:
                self._library_store = LibraryStore()
            store = self._library_store
        self._hook_library_store_invalidation(store)
        return store

    def _get_resolved_lib_roots(self, force_refresh: bool = False) -> tuple[tuple[str, ...], bool]:
        now = time.monotonic()
        with self._library_store_lock:
            current_store = self._library_store
        if not force_refresh and current_store is not None:
            with self._path_guard_lock:
                lib_cached = self._lib_roots_cache
            if (
                lib_cached is not None
                and lib_cached[1] == id(current_store)
                and (now - lib_cached[0]) <= 1.0
            ):
                return lib_cached[3], True

        try:
            store = self.get_library_store()
            raw_roots = tuple(r for r in store.get_root_paths() if r)
            store_id = id(store)
        except Exception:
            return (), False

        with self._path_guard_lock:
            prev = self._lib_roots_cache
        if prev is not None and prev[1] == store_id and prev[2] == raw_roots:
            resolved_nc = prev[3]
        else:
            r_list: list[str] = []
            for root in raw_roots:
                try:
                    r_list.append(os.path.normcase(os.path.realpath(root)))
                except (ValueError, OSError):
                    continue
            resolved_nc = tuple(r_list)

        with self._path_guard_lock:
            self._lib_roots_cache = (time.monotonic(), store_id, raw_roots, resolved_nc)
        return resolved_nc, False

    def _get_resolved_known_paths(self) -> frozenset[str]:
        with self._path_guard_lock:
            gen = self._path_guard_gen
            kp_cached = self._known_paths_cache
        with self.lock:
            dups_ref = self.duplicates
            empty_ref = self.empty_folders
            if not dups_ref and not empty_ref:
                return frozenset()
            first_m = dups_ref[0].get("metas", ()) if dups_ref else ()
            last_m = dups_ref[-1].get("metas", ()) if dups_ref else ()
            kp_sig = (
                gen,
                id(dups_ref),
                len(dups_ref),
                len(first_m),
                first_m[0].get("path") if first_m else None,
                first_m[-1].get("path") if first_m else None,
                len(last_m),
                last_m[0].get("path") if last_m else None,
                last_m[-1].get("path") if last_m else None,
                id(empty_ref),
                len(empty_ref),
                empty_ref[0] if empty_ref else None,
                empty_ref[-1] if empty_ref else None,
            )
            if kp_cached is not None and kp_cached[0] == kp_sig:
                return kp_cached[3]
            raw_known = {
                meta["path"]
                for dup_set in dups_ref
                for meta in dup_set.get("metas", [])
                if "path" in meta and not meta.get("is_query")
            }
            raw_known.update(empty_ref)

        resolved_set: set[str] = set()
        for kp in raw_known:
            if not kp or not isinstance(kp, str):
                continue
            try:
                resolved_set.add(os.path.normcase(os.path.realpath(kp)))
            except (OSError, ValueError):
                continue
        frozen = frozenset(resolved_set)
        with self._path_guard_lock:
            self._known_paths_cache = (kp_sig, dups_ref, empty_ref, frozen)
        return frozen

    def is_path_allowed(
        self,
        path: str,
        allow_vault: bool = True,
        allow_reference: bool = False,
        allow_exports: bool = False,
    ) -> bool:
        """Verifies via realpath + commonpath that `path` stays strictly inside allowed roots."""
        if not path or not isinstance(path, str):
            return False
        try:
            abs_target = os.path.abspath(path)
            real_target = os.path.realpath(path)
        except (OSError, ValueError):
            return False

        real_target_nc = os.path.normcase(real_target)

        with self.lock:
            folders_tuple = tuple(self.folders)
            reference_paths = (
                set(self.allowed_reference_paths)
                if (allow_reference and self.allowed_reference_paths)
                else None
            )

        if reference_paths:
            abs_key = os.path.normcase(abs_target)
            if abs_key in reference_paths or real_target_nc in reference_paths:
                return True

        vault_raw = VAULT_DIR or ""
        exports_raw = EXPORTS_DIR or ""
        with self._path_guard_lock:
            sess_cached = self._session_roots_cache
        if (
            sess_cached is not None
            and sess_cached[0] == folders_tuple
            and sess_cached[1] == vault_raw
            and sess_cached[2] == exports_raw
        ):
            resolved_folders_nc, resolved_vault_nc, resolved_exports_nc = (
                sess_cached[3],
                sess_cached[4],
                sess_cached[5],
            )
        else:
            f_list: list[str] = []
            for root in folders_tuple:
                if not root:
                    continue
                try:
                    f_list.append(os.path.normcase(os.path.realpath(root)))
                except (ValueError, OSError):
                    continue
            resolved_folders_nc = tuple(f_list)
            resolved_vault_nc = None
            if vault_raw:
                try:
                    resolved_vault_nc = os.path.normcase(os.path.realpath(vault_raw))
                except (ValueError, OSError):
                    resolved_vault_nc = None
            resolved_exports_nc = None
            if exports_raw:
                try:
                    resolved_exports_nc = os.path.normcase(os.path.realpath(exports_raw))
                except (ValueError, OSError):
                    resolved_exports_nc = None
            with self._path_guard_lock:
                self._session_roots_cache = (
                    folders_tuple,
                    vault_raw,
                    exports_raw,
                    resolved_folders_nc,
                    resolved_vault_nc,
                    resolved_exports_nc,
                )

        for root_nc in resolved_folders_nc:
            try:
                if os.path.commonpath([real_target_nc, root_nc]) == root_nc:
                    return True
            except ValueError:
                continue
        if allow_vault and resolved_vault_nc:
            try:
                if os.path.commonpath([real_target_nc, resolved_vault_nc]) == resolved_vault_nc:
                    return True
            except ValueError:
                pass
        if allow_exports and resolved_exports_nc:
            try:
                if os.path.commonpath([real_target_nc, resolved_exports_nc]) == resolved_exports_nc:
                    return True
            except ValueError:
                pass

        # Authorize paths strictly inside registered persistent library_roots BEFORE scanning known_paths
        lib_roots_nc, lib_from_cache = self._get_resolved_lib_roots(force_refresh=False)
        for root_nc in lib_roots_nc:
            try:
                if os.path.commonpath([real_target_nc, root_nc]) == root_nc:
                    return True
            except ValueError:
                continue

        if lib_from_cache:
            fresh_roots_nc, _ = self._get_resolved_lib_roots(force_refresh=True)
            if fresh_roots_nc != lib_roots_nc:
                for root_nc in fresh_roots_nc:
                    try:
                        if os.path.commonpath([real_target_nc, root_nc]) == root_nc:
                            return True
                    except ValueError:
                        continue

        if real_target_nc in self._get_resolved_known_paths():
            return True

        return False

    def save_session(self) -> None:
        """Atomically persists the current scan session to DupFinderPro/sessions/last_session.json."""
        try:
            with self.lock:
                payload = {
                    "version": APP_VERSION,
                    "saved_at": datetime.now().isoformat(),
                    "mode": self.mode,
                    "folders": list(self.folders),
                    "protected_folders": list(self.protected_folders),
                    "query_image_path": self.query_image_path,
                    "query_image_meta": dict(self.query_image_meta) if isinstance(self.query_image_meta, dict) else None,
                    "keyword_search_info": dict(self.keyword_search_info) if isinstance(self.keyword_search_info, dict) else None,
                    "exclude_patterns": self.exclude_patterns,
                    "duplicates": list(self.duplicates),
                    "total_wasted_space": int(self.total_wasted_space),
                    "dashboard_stats": dict(self.dashboard_stats),
                    "empty_folders": list(self.empty_folders),
                    "health_issues": list(self.health_issues),
                    "processed_paths": sorted(self.state.processed_paths),
                }
            os.makedirs(SESSIONS_DIR, exist_ok=True)
            tmp_path = f"{LAST_SESSION_FILE}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            os.replace(tmp_path, LAST_SESSION_FILE)
        except OSError as e:
            logger.warning("Failed to persist scan session: %s", e)

    def mark_closing(self) -> None:
        with self.lock:
            self._closing = True
        self.broadcast("shutdown", {})

    def is_closing(self) -> bool:
        with self.lock:
            return self._closing

    def get_mobile_companion(self) -> Any:
        with self.lock:
            if self._mobile_companion is None:
                from backend.mobile_companion import MobileCompanionManager

                self._mobile_companion = MobileCompanionManager(self, web_ui_dir=WEB_UI_DIR)
            return self._mobile_companion

    def get_active_write_jobs(self, *, exclude: str = "") -> list[str]:
        """Returns names of currently running heavy background write jobs."""
        active: list[str] = []
        excl = str(exclude or "").strip().lower()
        if excl != "library_sync":
            with self._library_sync_lock:
                if self._library_sync_status.get("running"):
                    active.append("Library Sync")
        if excl != "card_ingest":
            with self._ingest_lock:
                if self._ingest_state.get("running"):
                    active.append("SD-Card Ingest")
        if excl != "backup_sync":
            with self._backup_sync_lock:
                if self._backup_sync_status.get("running"):
                    active.append("3-2-1 Backup Sync")
        if excl != "integrity_scrub":
            with self._integrity_lock:
                if self._integrity_status.get("running"):
                    active.append("Integrity Scrub")
        return active

    def trigger_library_sync_if_idle(self) -> bool:
        """Starts an incremental Library sync in the background if no conflicting write job is running."""
        if self.get_active_write_jobs(exclude="library_sync"):
            return False
        with self._library_sync_lock:
            if self._library_sync_status.get("running"):
                return False
            self._library_sync_cancel.clear()
            self._library_sync_status = {
                "running": True,
                "phase": "starting",
                "processed": 0,
                "total": 0,
                "last_summary": self._library_sync_status.get("last_summary"),
                "error": None,
                "started_at": time.time(),
                "finished_at": 0.0,
            }

        def _on_progress(info: dict[str, Any]) -> None:
            with self._library_sync_lock:
                self._library_sync_status["phase"] = str(info.get("phase") or "indexing")
                if "processed" in info:
                    self._library_sync_status["processed"] = int(info["processed"])
                if "total" in info:
                    self._library_sync_status["total"] = int(info["total"])

        def _run_sync() -> None:
            try:
                store = self.get_library_store()
                with self.lock:
                    pref_sem = str(self.settings.get("semantic_encoder") or "auto")
                target_model_id = resolve_active_library_vector_model(pref_sem, models_dir=MODELS_DIR)
                worker = LibrarySyncWorker(
                    store=store,
                    hash_cache=get_hash_cache(),
                    people_store=get_people_store(PEOPLE_DB),
                )
                summary = worker.sync(
                    root_id=None,
                    force_reindex=False,
                    compute_clip=False,
                    model_id=target_model_id,
                    models_dir=MODELS_DIR,
                    cancel_event=self._library_sync_cancel,
                    progress_cb=_on_progress,
                )
                with self._library_sync_lock:
                    self._library_sync_status["running"] = False
                    self._library_sync_status["phase"] = "cancelled" if summary.get("cancelled") else "done"
                    self._library_sync_status["last_summary"] = summary
                    self._library_sync_status["finished_at"] = time.time()
            except Exception as e:
                logger.warning("Watcher-triggered library sync error: %s", e)
                with self._library_sync_lock:
                    self._library_sync_status["running"] = False
                    self._library_sync_status["phase"] = "error"
                    self._library_sync_status["error"] = "Library sync failed"
                    self._library_sync_status["finished_at"] = time.time()

        t = threading.Thread(target=_run_sync, daemon=True, name="dupfinder-watcher-sync")
        with self._library_sync_lock:
            self._library_sync_thread = t
        t.start()
        return True

    def get_folder_watcher(self) -> Any:
        with self.lock:
            if self._folder_watcher is None:
                from backend.folder_watcher import LibraryFolderWatcher

                self._folder_watcher = LibraryFolderWatcher(
                    get_roots=lambda: self.get_library_store().list_roots(),
                    on_change_callback=self.trigger_library_sync_if_idle,
                )
            return self._folder_watcher

    def shutdown(self) -> None:
        with self.lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
        self.mark_closing()
        if self._folder_watcher is not None:
            try:
                self._folder_watcher.stop()
            except Exception:
                pass
        if self._mobile_companion is not None:
            try:
                self._mobile_companion.stop()
            except Exception:
                pass
        self.cancel_event.set()
        self._library_sync_cancel.set()
        self._ocr_cancel.set()
        self._video_index_cancel.set()
        self._integrity_cancel.set()
        self._vlm_job_cancel.set()
        self._backup_sync_cancel.set()
        self._ingest_cancel.set()
        if self._vlm_pull_manager is not None:
            try:
                self._vlm_pull_manager.cancel()
            except Exception:
                pass
        if self._vlm_ollama_installer is not None:
            try:
                self._vlm_ollama_installer.cancel()
            except Exception:
                pass
        self.thumbnail_loader.shutdown()
        self.clear_thumb_caches()
        try:
            invalidate_catalog_preview_caches()
        except Exception:
            pass
        if self._library_store is not None:
            try:
                self._library_store.checkpoint_wal("PASSIVE")
            except Exception:
                pass
        try:
            if os.path.isfile(PEOPLE_DB):
                get_people_store(PEOPLE_DB).checkpoint_wal("PASSIVE")
        except Exception:
            pass
        try:
            hc = get_hash_cache()
            hc.checkpoint_wal("PASSIVE")
            hc.close()
        except Exception:
            pass
        try:
            release_face_sessions()
        except Exception:
            pass
        try:
            release_face_identity_session()
        except Exception:
            pass
        try:
            release_auto_tagger_memory()
        except Exception:
            pass
        try:
            release_text_encoder()
        except Exception:
            pass
        try:
            release_geo_index()
        except Exception:
            pass
        try:
            release_ocr_sessions()
        except Exception:
            pass
        try:
            release_aesthetic_cache()
        except Exception:
            pass
        try:
            from backend.personal_taste import release_personal_taste_cache

            release_personal_taste_cache()
        except Exception:
            pass
        gc.collect()


def _resolve_catalog_and_xmp_edit_meta(
    ctx: Any,
    path: str,
    *,
    naming: str = "filename",
    active_adapter: Optional[BaseCatalogAdapter] = None,
    check_xmp: bool = True,
) -> dict[str, Any]:
    """Resolves read-only catalog metadata and XMP develop-edit flags for `path`."""
    cat_meta: Optional[CatalogPhotoMeta] = None
    resolved_adapter = active_adapter
    if resolved_adapter is None and hasattr(ctx, "get_active_catalog_adapter"):
        try:
            resolved_adapter = ctx.get_active_catalog_adapter()
        except Exception:
            resolved_adapter = None

    if path and resolved_adapter is not None:
        try:
            cat_meta = resolved_adapter.lookup(path)
        except Exception:
            cat_meta = None

    if path and cat_meta is None:
        for attr in ("lightroom_adapter", "darktable_adapter"):
            adapter = getattr(ctx, attr, None)
            if adapter is None or adapter is resolved_adapter:
                continue
            try:
                if adapter.is_connected():
                    cand = adapter.lookup(path)
                    if cand is not None:
                        cat_meta = cand
                        break
            except Exception:
                continue

    lr_edited = bool(getattr(cat_meta, "edited", False)) if cat_meta is not None else False
    lr_pick = int(getattr(cat_meta, "pick", 0) or 0) if cat_meta is not None else 0
    lr_rating = int(getattr(cat_meta, "rating", 0) or 0) if cat_meta is not None else 0
    lr_published = bool(getattr(cat_meta, "is_published", False)) if cat_meta is not None else False
    catalog_provider = (
        str(getattr(cat_meta, "source", "") or "").strip().lower()
        if cat_meta is not None
        else ""
    )

    xmp_edited = False
    xmp_edit_source = ""
    if check_xmp and path:
        try:
            xmp_res = detect_xmp_develop_edits(path, preferred_naming=naming)
            xmp_edited = bool(xmp_res.get("xmp_edited", False))
            xmp_edit_source = str(xmp_res.get("edit_source") or "")
        except Exception:
            xmp_edited = False
            xmp_edit_source = ""

    if lr_edited:
        eff_prov = catalog_provider
        if not eff_prov and hasattr(ctx, "get_catalog_provider"):
            try:
                eff_prov = str(ctx.get_catalog_provider() or "").strip().lower()
            except Exception:
                eff_prov = ""
        edit_source = "darktable History" if eff_prov == "darktable" else "Lightroom Catalog"
    elif xmp_edited and xmp_edit_source:
        edit_source = xmp_edit_source
    else:
        edit_source = ""

    return {
        "lr_edited": lr_edited,
        "lr_pick": lr_pick,
        "lr_rating": lr_rating,
        "lr_published": lr_published,
        "catalog_provider": catalog_provider,
        "xmp_edited": xmp_edited,
        "edit_source": edit_source,
    }


# ---------------------------------------------------------------------------
# FastAPI App Factory
# ---------------------------------------------------------------------------

def create_app(
    initial_folders: Optional[list[str]] = None,
    initial_reverse_image: Optional[str] = None,
    instance_token: Optional[str] = None,
) -> FastAPI:
    ctx = AppContext(
        initial_folders=initial_folders,
        initial_reverse_image=initial_reverse_image,
        instance_token=instance_token,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            with ctx.lock:
                auto_watch = bool(ctx.settings.get("library_auto_watch", False))
            if auto_watch:
                roots = ctx.get_library_store().list_roots()
                if roots:
                    ctx.get_folder_watcher().start()
        except Exception as exc:
            logger.debug("Library auto-watch startup skipped: %s", exc)
        yield
        ctx.shutdown()

    app = FastAPI(title=f"{APP_NAME} API", version=APP_VERSION, lifespan=lifespan)
    app.state.ctx = ctx

    def _require_allowed_path(
        path: str,
        allow_vault: bool = True,
        allow_reference: bool = False,
        allow_exports: bool = False,
    ) -> None:
        if not isinstance(path, str) or "\x00" in path:
            raise HTTPException(
                status_code=403,
                detail="Access denied: invalid path",
            )
        if not ctx.is_path_allowed(
            path,
            allow_vault=allow_vault,
            allow_reference=allow_reference,
            allow_exports=allow_exports,
        ):
            raise HTTPException(
                status_code=403,
                detail="Access denied: path outside allowed scope",
            )

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        if request.method in ("POST", "DELETE", "PUT", "PATCH"):
            origin = request.headers.get("origin")
            if origin and not _is_localhost_origin(origin):
                return Response(content="Forbidden", status_code=403)

        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            req_path = request.url.path
            logger.exception("Unhandled error in %s %s", request.method, req_path)
            if req_path.startswith("/api/"):
                response = JSONResponse(
                    status_code=500,
                    content={"detail": "Internal server error"},
                )
            else:
                response = Response(content="Internal server error", status_code=500)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        req_path = request.url.path
        if req_path.startswith("/api/") and req_path != "/api/scan/events":
            if response.status_code >= 400 or elapsed_ms >= 1500.0:
                entry = {
                    "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "method": request.method,
                    "path": req_path,
                    "status": int(response.status_code),
                    "elapsed_ms": elapsed_ms,
                }
                with ctx.lock:
                    buf = getattr(ctx, "api_diagnostics", None)
                    if not isinstance(buf, list):
                        buf = []
                        setattr(ctx, "api_diagnostics", buf)
                    buf.append(entry)
                    if len(buf) > 25:
                        del buf[:-25]
                if response.status_code >= 500 or elapsed_ms >= 3000.0:
                    logger.warning(
                        "[API %s] %s %s -> %d (%.1f ms)",
                        "SLOW" if response.status_code < 400 else "ERR",
                        request.method,
                        req_path,
                        response.status_code,
                        elapsed_ms,
                    )

        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'"
        )
        if request.url.path in ("/", "/survey.html", "/inspector.html") or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.mount("/static", StaticFiles(directory=WEB_UI_DIR, check_dir=False), name="static")

    # -- Frontend Entry -----------------------------------------------------

    @app.get("/")
    def serve_index() -> FileResponse:
        index_path = os.path.join(WEB_UI_DIR, "index.html")
        if not os.path.isfile(index_path):
            raise HTTPException(status_code=404, detail="web_ui/index.html not found")
        return FileResponse(index_path)

    @app.get("/survey.html")
    def serve_survey() -> FileResponse:
        survey_path = os.path.join(WEB_UI_DIR, "survey.html")
        if not os.path.isfile(survey_path):
            raise HTTPException(status_code=404, detail="web_ui/survey.html not found")
        return FileResponse(survey_path)

    @app.get("/inspector.html")
    def serve_inspector() -> FileResponse:
        insp_path = os.path.join(WEB_UI_DIR, "inspector.html")
        if not os.path.isfile(insp_path):
            raise HTTPException(status_code=404, detail="web_ui/inspector.html not found")
        return FileResponse(insp_path)

    # -- Version, Capabilities & Diagnostics --------------------------------

    def _build_capabilities(
        vid_info: Optional[dict[str, Any]] = None,
        audio_info: Optional[dict[str, Any]] = None,
        ai_info: Optional[dict[str, Any]] = None,
        active_model: Optional[str] = None,
        compute_device: Optional[str] = None,
    ) -> dict[str, Any]:
        if active_model is None or compute_device is None:
            with ctx.lock:
                if active_model is None:
                    active_model = ctx.active_ai_model
                if compute_device is None:
                    compute_device = ctx.compute_device
        if vid_info is None:
            vid_info = get_video_backend_info()
        if audio_info is None:
            audio_info = get_audio_backend_info()
        if ai_info is None:
            ai_info = get_ai_engine_info(model_name=active_model, compute_device=compute_device)
        return {
            "schema_version": 2,
            "heic": bool(HEIC_SUPPORTED),
            "raw": bool(RAW_SUPPORTED),
            "raw_extensions": list(SUPPORTED_RAW_EXTENSIONS),
            "video": bool(vid_info.get("supported")),
            "audio": bool(audio_info.get("supported")),
            "ai_available": bool(ai_info.get("onnx_active")),
            "active_model": active_model,
            "compute_device": ai_info.get("compute_device", compute_device),
            "frozen": bool(getattr(sys, "frozen", False)),
            "v8_ready": True,
            "v8_phase": 4,
            "companion_pair_protection": True,
            "derivative_pair_protection": True,
            "xmp_sidecar_sync": True,
            "health_check": True,
            "reverse_image_search": True,
            "grid_view": True,
            "keyword_search": True,
            "text_encoder_ready": is_text_search_ready(),
            "multilingual_ready": True,
            "model_manager": True,
            "lightroom_bridge": True,
            "darktable_bridge": True,
            "catalog_bridge": True,
            "catalog_actions_v2": True,
            "catalog_audit": True,
            "gear_analytics": True,
            "optical_lab": True,
            "face_identity": True,
            "face_identity_ready": is_face_identity_ready(),
            "catalog_stack_leaders": True,
            "darktable_lua_installer": True,
            "lightroom_published_protection": True,
            "blurry_detection": True,
            "gps_map_link": True,
            "rgb_histogram": True,
            "clean_name_tiebreaker": True,
            "focus_peaking": True,
            "center_weighted_sharpness": True,
            "fix_exif_date": True,
            "lightroom_collections": True,
            "reverse_image_cli": True,
            "face_culling": True,
            "face_culling_ready": bool(get_face_culling_status()["ready"]),
            "smart_ai_culling": True,
            "clutter_detection": True,
            "auto_tagging": True,
            "xmp_sidecar_writer": True,
            "memory_release_hooks": True,
            "compound_keyword_queries": True,
            "offline_geo_tagging": True,
            "highlight_picker": True,
            "copy_to_folder": True,
            "survey_view": True,
            "library_mode": True,
            "ocr_engine": True,
            "ocr_fts5": True,
            "ocr_backend": get_ocr_backend_info()["engine"],
            "face_multi_prototype": True,
            "world_map": True,
            "video_scene_search": True,
            "video_frame_grab": True,
            "siglip2_support": True,
            "siglip2_ready": is_siglip2_ready(),
            "vector_model_isolation": True,
            "reverse_face_search": True,
            "unified_jobs_status": True,
            "smart_albums": True,
            "xmp_metadata_editor": True,
            "integrity_scrub": True,
            "time_travel": True,
            "personal_taste": True,
            "photobook_sequencer": True,
            "vlm_copilot": True,
            "library_compound_search": True,
            "library_highlights": True,
            "library_dashboard": True,
            "aesthetic_scorer": True,
            "backup_auditor": True,
            "mobile_companion": True,
            "batch_rename": True,
            "folder_watcher": True,
            "gallery_export": True,
        }

    @app.get("/api/capabilities")
    def get_capabilities() -> dict[str, Any]:
        return _build_capabilities()

    @app.get("/api/version")
    def get_version() -> dict[str, Any]:
        vid_info = get_video_backend_info()
        audio_info = get_audio_backend_info()
        with ctx.lock:
            active_model = ctx.active_ai_model
            compute_device = ctx.compute_device
        ai_info = get_ai_engine_info(model_name=active_model, compute_device=compute_device)
        capabilities = _build_capabilities(
            vid_info=vid_info,
            audio_info=audio_info,
            ai_info=ai_info,
            active_model=active_model,
            compute_device=compute_device,
        )
        return {
            "version": APP_VERSION,
            "app_name": APP_NAME,
            "heic_supported": HEIC_SUPPORTED,
            "raw_supported": RAW_SUPPORTED,
            "video_supported": bool(vid_info.get("supported")),
            "video_backend": vid_info.get("backend"),
            "audio_supported": bool(audio_info.get("supported")),
            "audio_backend": audio_info.get("backend"),
            "active_ai_model": active_model,
            "compute_device": ai_info.get("compute_device", compute_device),
            "gpu_available": bool(ai_info.get("gpu_available", False)),
            "active_provider": ai_info.get("active_provider", "CPUExecutionProvider"),
            "ai_backend": ai_info,
            "capabilities": capabilities,
        }

    @app.get("/api/system/update-check")
    def get_system_update_check() -> dict[str, Any]:
        """Manual on-demand GitHub latest release check (zero telemetry, never auto-run)."""
        return check_github_latest_release(current_version=APP_VERSION)

    @app.post("/api/system/open-release-url")
    def post_system_open_release_url(
        payload: Optional[OpenReleaseUrlRequest] = None,
    ) -> dict[str, Any]:
        """Opens a strictly validated GlassBox Photo GitHub Releases URL in the system browser."""
        target_url = payload.url if payload is not None else None
        try:
            clean_url = open_release_url_in_browser(target_url)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"ok": True, "url": clean_url}

    @app.get("/api/bootstrap")
    def get_bootstrap() -> dict[str, Any]:
        with ctx.lock:
            active_model = ctx.active_ai_model
            compute_device = ctx.compute_device
            init_folders = list(ctx.initial_folders)
            init_reverse_image = ctx.initial_reverse_image
        ai_info = get_ai_engine_info(model_name=active_model, compute_device=compute_device)
        capabilities = _build_capabilities(
            ai_info=ai_info,
            active_model=active_model,
            compute_device=compute_device,
        )
        return {
            "initial_folders": init_folders,
            "initial_reverse_image": init_reverse_image,
            "version": APP_VERSION,
            "active_ai_model": active_model,
            "compute_device": ai_info.get("compute_device", compute_device),
            "gpu_available": bool(ai_info.get("gpu_available", False)),
            "active_provider": ai_info.get("active_provider", "CPUExecutionProvider"),
            "ai_backend": ai_info,
            "capabilities": capabilities,
            "can_undo": ctx.state.can_undo(),
            "can_redo": ctx.state.can_redo(),
            "undo_label": ctx.state.undo_label,
            "redo_label": ctx.state.redo_label,
            "explorer_menu": {
                "supported": is_explorer_menu_supported(),
                "enabled": is_explorer_menu_enabled(),
            },
            "settings": ctx.get_settings(),
        }

    @app.get("/api/analytics/gear")
    def get_gear_analytics(
        source: str = "session",
        diagnose_blur: bool = False,
        max_blur_samples: int = 120,
        force: bool = False,
    ) -> dict[str, Any]:
        """Aggregates per-lens/camera performance, histograms, storage, and Optical Lab diagnostics.

        Supports `source="session"` (active scan) and `source="library"` (entire persistent Library).
        When `diagnose_blur=True`, runs the pure-NumPy 2D-FFT directional blur classifier on up to
        `max_blur_samples` blurry photos lacking a cached `blurtype:v1` entry.
        """
        source_mode = "library" if str(source or "").strip().lower() == "library" else "session"
        blur_cap = max(1, min(250, int(max_blur_samples or 120)))

        lib_available = False
        lib_item_count = 0
        try:
            lib_stats = ctx.get_library_store().get_stats()
            lib_item_count = int(lib_stats.get("total_items") or 0)
            lib_available = lib_item_count > 0
        except Exception:
            lib_available = False

        if source_mode == "library":
            cache_key = ("library", lib_item_count, bool(diagnose_blur))
            if not diagnose_blur and not force:
                with ctx._gear_cache_lock:
                    if ctx._gear_cache_key == cache_key and ctx._gear_cache_payload is not None:
                        return ctx._gear_cache_payload
            try:
                raw_lib_items = ctx.get_library_store().get_gear_analytics_items(
                    include_offline=False,
                    limit=50000,
                )
            except Exception as e:
                logger.warning("Library gear analytics fetch failed: %s", e)
                raw_lib_items = []

            if not raw_lib_items:
                return {
                    "ok": True,
                    "has_data": False,
                    "source": "library",
                    "library_available": lib_available,
                    **aggregate_gear_analytics([], duplicate_waste_bytes=0),
                }

            enriched_items: list[dict[str, Any]] = []
            blurry_candidates: list[tuple[dict[str, Any], str, int, int]] = []
            cold_shutter_items: list[tuple[dict[str, Any], str, int, int]] = []
            cache = get_hash_cache()

            for item in raw_lib_items:
                sh = item.get("sharpness")
                is_blurry = bool(
                    isinstance(sh, (int, float))
                    and not isinstance(sh, bool)
                    and 0.0 < float(sh) < BLUR_ABSOLUTE_FLOOR
                )
                item["is_blurry"] = is_blurry
                item["is_best"] = (
                    not is_blurry
                    and not bool(item.get("is_blink"))
                    and not bool(item.get("clutter_type"))
                    and str(item.get("exposure_status") or "") not in ("overexposed", "underexposed")
                )
                p = str(item.get("path") or "")
                ext = os.path.splitext(p)[1].lower()
                is_image = ext not in SUPPORTED_VIDEO_EXTENSIONS and ext not in SUPPORTED_AUDIO_EXTENSIONS
                if is_image and p and (is_blurry or (item.get("exposure_time_sec") is None and len(cold_shutter_items) < 250)):
                    try:
                        st = os.stat(win_long_path(p))
                        sz_s, mt_ns_s = int(st.st_size), int(st.st_mtime_ns)
                    except OSError:
                        sz_s, mt_ns_s = 0, 0
                    if sz_s > 0 and mt_ns_s > 0:
                        if is_blurry and len(blurry_candidates) < 600:
                            blurry_candidates.append((item, p, sz_s, mt_ns_s))
                        if item.get("exposure_time_sec") is None and len(cold_shutter_items) < 250:
                            cold_shutter_items.append((item, p, sz_s, mt_ns_s))
                enriched_items.append(item)

            if cold_shutter_items:
                sh_keys = [(p, sz, mt_ns) for _, p, sz, mt_ns in cold_shutter_items]
                exif_cached = cache.get_many(EXIF_CACHE_ALGO, sh_keys)
                need_hdr: list[tuple[dict[str, Any], str, int, int]] = []
                for item, p, sz, mt_ns in cold_shutter_items:
                    raw_e = exif_cached.get((p, sz, mt_ns))
                    parsed_e = None
                    if isinstance(raw_e, str) and raw_e.startswith("{"):
                        try:
                            obj = json.loads(raw_e)
                            if isinstance(obj, dict) and "exposure_time_sec" in obj:
                                parsed_e = obj
                        except ValueError:
                            parsed_e = None
                    if parsed_e is not None:
                        if parsed_e.get("exposure_time_sec") is not None:
                            item["exposure_time_sec"] = parsed_e["exposure_time_sec"]
                    else:
                        need_hdr.append((item, p, sz, mt_ns))
                if need_hdr:
                    to_cache_e: list[tuple[str, int, int, str, str]] = []
                    with ThreadPoolExecutor(max_workers=4) as pool:
                        fmap = {pool.submit(extract_gear_exif_fast, p): (it, p, sz, mt) for it, p, sz, mt in need_hdr}
                        for fut in as_completed(fmap):
                            it, p, sz, mt = fmap[fut]
                            try:
                                ed = fut.result()
                            except Exception:
                                ed = None
                            if isinstance(ed, dict):
                                if ed.get("exposure_time_sec") is not None:
                                    it["exposure_time_sec"] = ed["exposure_time_sec"]
                                to_cache_e.append((p, sz, mt, EXIF_CACHE_ALGO, json.dumps(ed)))
                    if to_cache_e:
                        try:
                            cache.set_many(to_cache_e)
                        except Exception:
                            pass

            if blurry_candidates:
                bkeys = [(p, sz, mt_ns) for _, p, sz, mt_ns in blurry_candidates]
                bmap = cache.get_many(BLUR_TYPE_CACHE_ALGO, bkeys)
                cold_blur: list[tuple[dict[str, Any], str, int, int]] = []
                for item, p, sz, mt_ns in blurry_candidates:
                    raw_b = bmap.get((p, sz, mt_ns))
                    parsed_b = None
                    if isinstance(raw_b, str) and raw_b.startswith("{"):
                        try:
                            obj = json.loads(raw_b)
                            if isinstance(obj, dict) and obj.get("blur_type"):
                                parsed_b = obj
                        except ValueError:
                            parsed_b = None
                    if parsed_b is not None:
                        item["blur_type"] = parsed_b.get("blur_type")
                        item["blur_angle_deg"] = parsed_b.get("angle_deg")
                        item["blur_anisotropy"] = parsed_b.get("anisotropy")
                        item["blur_confidence"] = parsed_b.get("confidence")
                    elif diagnose_blur and len(cold_blur) < blur_cap:
                        cold_blur.append((item, p, sz, mt_ns))
                if cold_blur:
                    to_cache_b: list[tuple[str, int, int, str, str]] = []
                    with ThreadPoolExecutor(max_workers=4) as pool:
                        fmap = {pool.submit(classify_blur_type, p): (it, p, sz, mt) for it, p, sz, mt in cold_blur}
                        for fut in as_completed(fmap):
                            it, p, sz, mt = fmap[fut]
                            try:
                                bd = fut.result()
                            except Exception:
                                bd = None
                            if isinstance(bd, dict) and bd.get("blur_type"):
                                it["blur_type"] = bd.get("blur_type")
                                it["blur_angle_deg"] = bd.get("angle_deg")
                                it["blur_anisotropy"] = bd.get("anisotropy")
                                it["blur_confidence"] = bd.get("confidence")
                                to_cache_b.append((p, sz, mt, BLUR_TYPE_CACHE_ALGO, json.dumps(bd)))
                    if to_cache_b:
                        try:
                            cache.set_many(to_cache_b)
                        except Exception:
                            pass

            analytics = aggregate_gear_analytics(enriched_items, duplicate_waste_bytes=0)
            payload: dict[str, Any] = {
                "ok": True,
                "has_data": bool(enriched_items),
                "source": "library",
                "library_available": lib_available,
                **analytics,
            }
            with ctx._gear_cache_lock:
                ctx._gear_cache_key = ("library", lib_item_count, False)
                ctx._gear_cache_payload = payload
            return payload

        with ctx.lock:
            raw_dups = list(ctx.duplicates)
            processed = set(ctx.state.processed_paths)
            mode = ctx.mode
            total_wasted_raw = int(ctx.total_wasted_space or 0)
            clutter_map = dict(ctx.clutter_flags)

        if not raw_dups:
            return {
                "ok": True,
                "has_data": False,
                "source": "session",
                "library_available": lib_available,
                **aggregate_gear_analytics([], duplicate_waste_bytes=0),
            }

        cache_key = (
            "session",
            id(ctx.duplicates),
            len(raw_dups),
            len(processed),
            mode,
            total_wasted_raw,
            len(clutter_map),
        )
        if not diagnose_blur and not force:
            with ctx._gear_cache_lock:
                if ctx._gear_cache_key == cache_key and ctx._gear_cache_payload is not None:
                    return ctx._gear_cache_payload

        is_dup_mode = mode not in ("all_photos", "highlights", "keywords", "reverse")
        unique_by_key: dict[str, dict[str, Any]] = {}
        total_wasted = 0
        min_items = 1 if not is_dup_mode else 2

        for dup_set in raw_dups:
            rem = [
                m for m in dup_set.get("metas", [])
                if isinstance(m.get("path"), str) and m["path"] and m["path"] not in processed
            ]
            if len(rem) < min_items:
                continue
            best_idx = _choose_best_index(rem, mode) if is_dup_mode else 0
            if is_dup_mode:
                rel_blurry = flag_blurry_metas(rem, best_idx)
                blurry_flags = [
                    bool(rel_blurry[i])
                    or (
                        isinstance(rm.get("sharpness"), (int, float))
                        and not isinstance(rm.get("sharpness"), bool)
                        and 0.0 < float(rm["sharpness"]) < BLUR_ABSOLUTE_FLOOR
                    )
                    for i, rm in enumerate(rem)
                ]
                rel_blinks = flag_blink_metas(rem, best_idx)
                blink_flags = [
                    bool(rel_blinks[i]) or bool(rm.get("any_eyes_closed"))
                    for i, rm in enumerate(rem)
                ]
            else:
                blurry_flags = [
                    isinstance(rm.get("sharpness"), (int, float))
                    and not isinstance(rm.get("sharpness"), bool)
                    and 0.0 < float(rm["sharpness"]) < BLUR_ABSOLUTE_FLOOR
                    for rm in rem
                ]
                blink_flags = [bool(rm.get("any_eyes_closed")) for rm in rem]

            for idx, meta in enumerate(rem):
                p = meta["path"]
                key = os.path.normcase(os.path.normpath(p))
                is_blurry = bool(blurry_flags[idx]) if idx < len(blurry_flags) else False
                is_blink = bool(blink_flags[idx]) if idx < len(blink_flags) else False
                if is_dup_mode:
                    is_best = (idx == best_idx) or bool(meta.get("is_query"))
                else:
                    clutter_info = clutter_map.get(key) or {}
                    exp_status = str(meta.get("exposure_status") or "")
                    is_best = (
                        not is_blurry
                        and not is_blink
                        and not bool(clutter_info.get("clutter_type"))
                        and exp_status not in ("overexposed", "underexposed")
                    )
                if is_dup_mode and not is_best:
                    total_wasted += int(meta.get("size", 0))
                existing = unique_by_key.get(key)
                c_info = clutter_map.get(key) or {}
                c_type = str(c_info.get("clutter_type") or "")
                if existing is None:
                    entry = dict(meta)
                    entry["is_best"] = is_best
                    entry["is_blurry"] = is_blurry
                    entry["is_blink"] = is_blink
                    entry["clutter_type"] = c_type
                    unique_by_key[key] = entry
                else:
                    if is_best and not bool(existing.get("is_best")):
                        existing["is_best"] = True
                    if is_blurry and not bool(existing.get("is_blurry")):
                        existing["is_blurry"] = True
                    if is_blink and not bool(existing.get("is_blink")):
                        existing["is_blink"] = True
                    if c_type and not existing.get("clutter_type"):
                        existing["clutter_type"] = c_type

        if not unique_by_key:
            return {
                "ok": True,
                "has_data": False,
                "source": "session",
                "library_available": lib_available,
                **aggregate_gear_analytics([], duplicate_waste_bytes=0),
            }

        # Batch-attach PeopleStore assignments for Top People Insights (1 SQLite query)
        try:
            if os.path.isfile(PEOPLE_DB):
                p_store = get_people_store(PEOPLE_DB)
                p_by_norm = p_store.get_people_for_files([str(it.get("path") or "") for it in unique_by_key.values()])
                if p_by_norm:
                    for nk, it in unique_by_key.items():
                        it["people"] = p_by_norm.get(nk, [])
        except Exception as e:
            logger.debug("Gear analytics People lookup skipped: %s", e)

        cache = get_hash_cache()
        image_items: list[tuple[dict[str, Any], str, int, int]] = []
        enriched_items: list[dict[str, Any]] = []

        for item in unique_by_key.values():
            p = str(item.get("path") or "")
            ext = os.path.splitext(p)[1].lower()
            is_image = ext not in SUPPORTED_VIDEO_EXTENSIONS and ext not in SUPPORTED_AUDIO_EXTENSIONS
            if is_image and p:
                sz = int(item.get("size") or 0)
                mt_ns = int(item.get("mtime_ns") or 0)
                if sz <= 0 or mt_ns <= 0:
                    try:
                        st = os.stat(win_long_path(p))
                        sz = int(st.st_size)
                        mt_ns = int(st.st_mtime_ns)
                    except OSError:
                        sz, mt_ns = 0, 0
                if sz > 0 and mt_ns > 0:
                    image_items.append((item, p, sz, mt_ns))
            enriched_items.append(item)

        if image_items:
            file_keys = [(p, sz, mt_ns) for _, p, sz, mt_ns in image_items]
            cached_map = cache.get_many(EXIF_CACHE_ALGO, file_keys)
            face_cached_map = cache.get_many(FACE_CACHE_ALGO, file_keys)
            qual_cached_map = cache.get_many(QUALITY_CACHE_ALGO, file_keys)
            blur_cached_map = cache.get_many(BLUR_TYPE_CACHE_ALGO, file_keys)
            cold_items: list[tuple[dict[str, Any], str, int, int]] = []
            cold_blur_items: list[tuple[dict[str, Any], str, int, int]] = []
            for item, p, sz, mt_ns in image_items:
                fkey = (p, sz, mt_ns)
                raw_val = cached_map.get(fkey)
                parsed: Optional[dict[str, Any]] = None
                if isinstance(raw_val, str) and raw_val.startswith("{"):
                    try:
                        obj = json.loads(raw_val)
                        if isinstance(obj, dict) and "exposure_time_sec" in obj:
                            parsed = obj
                    except ValueError:
                        parsed = None
                if parsed is not None:
                    item.update(parsed)
                else:
                    cold_items.append((item, p, sz, mt_ns))

                # Hydrate cached quality:v5 if sharpness/exposure missing (e.g. cold Exact/Search scans)
                raw_q = qual_cached_map.get(fkey)
                if isinstance(raw_q, str) and "|" in raw_q:
                    qparts = raw_q.split("|")
                    if len(qparts) >= 3:
                        try:
                            if item.get("quality_score") is None:
                                item["quality_score"] = float(qparts[0])
                            if item.get("sharpness") is None:
                                item["sharpness"] = float(qparts[1])
                            if not item.get("exposure_status") and len(qparts) >= 4 and qparts[3]:
                                item["exposure_status"] = qparts[3]
                        except (ValueError, TypeError):
                            pass
                sh_val = item.get("sharpness")
                if (
                    not item.get("is_blurry")
                    and isinstance(sh_val, (int, float))
                    and not isinstance(sh_val, bool)
                    and 0.0 < float(sh_val) < BLUR_ABSOLUTE_FLOOR
                ):
                    item["is_blurry"] = True

                # Hydrate cached FFT blur diagnosis (blurtype:v1) for blurry photos
                if item.get("is_blurry"):
                    raw_b = blur_cached_map.get(fkey)
                    parsed_b: Optional[dict[str, Any]] = None
                    if isinstance(raw_b, str) and raw_b.startswith("{"):
                        try:
                            bobj = json.loads(raw_b)
                            if isinstance(bobj, dict) and bobj.get("blur_type"):
                                parsed_b = bobj
                        except ValueError:
                            parsed_b = None
                    if parsed_b is not None:
                        item["blur_type"] = parsed_b.get("blur_type")
                        item["blur_angle_deg"] = parsed_b.get("angle_deg")
                        item["blur_anisotropy"] = parsed_b.get("anisotropy")
                        item["blur_confidence"] = parsed_b.get("confidence")
                    elif diagnose_blur and len(cold_blur_items) < blur_cap:
                        cold_blur_items.append((item, p, sz, mt_ns))

                # Hydrate cached face:v3 signals (Smile, Eye Contact, Blinks) so Exact/All Photos
                # Dashboard analytics immediately reflect previously analyzed faces.
                if int(item.get("face_count") or 0) == 0 and not item.get("faces"):
                    raw_f = face_cached_map.get(fkey)
                    if isinstance(raw_f, str) and raw_f.startswith("{"):
                        try:
                            fobj = json.loads(raw_f)
                            if isinstance(fobj, dict):
                                item["face_count"] = int(fobj.get("face_count") or 0)
                                item["any_eyes_closed"] = bool(fobj.get("any_eyes_closed", False))
                                item["any_smiling"] = bool(fobj.get("any_smiling", False))
                                item["any_looking_at_camera"] = bool(fobj.get("any_looking_at_camera", False))
                                item["any_mouth_open"] = bool(fobj.get("any_mouth_open", False))
                                if item["any_eyes_closed"]:
                                    item["is_blink"] = True
                        except ValueError:
                            pass

            if cold_items:
                to_cache: list[tuple[str, int, int, str, str]] = []
                if len(cold_items) <= 8:
                    for item, p, sz, mt_ns in cold_items:
                        exif_data = extract_gear_exif_fast(p)
                        if isinstance(exif_data, dict):
                            item.update(exif_data)
                            to_cache.append((p, sz, mt_ns, EXIF_CACHE_ALGO, json.dumps(exif_data)))
                else:
                    with ThreadPoolExecutor(max_workers=4) as pool:
                        fut_map = {
                            pool.submit(extract_gear_exif_fast, p): (item, p, sz, mt_ns)
                            for item, p, sz, mt_ns in cold_items
                        }
                        for fut in as_completed(fut_map):
                            item, p, sz, mt_ns = fut_map[fut]
                            try:
                                exif_data = fut.result()
                            except Exception:
                                exif_data = None
                            if isinstance(exif_data, dict):
                                item.update(exif_data)
                                to_cache.append((p, sz, mt_ns, EXIF_CACHE_ALGO, json.dumps(exif_data)))
                if to_cache:
                    try:
                        cache.set_many(to_cache)
                    except Exception as e:
                        logger.debug("Failed to batch-cache gear EXIF headers: %s", e)

            if cold_blur_items:
                to_cache_blur: list[tuple[str, int, int, str, str]] = []
                with ThreadPoolExecutor(max_workers=4) as pool:
                    fut_map_b = {
                        pool.submit(classify_blur_type, p): (item, p, sz, mt_ns)
                        for item, p, sz, mt_ns in cold_blur_items
                    }
                    for fut in as_completed(fut_map_b):
                        item, p, sz, mt_ns = fut_map_b[fut]
                        try:
                            bdata = fut.result()
                        except Exception:
                            bdata = None
                        if isinstance(bdata, dict) and bdata.get("blur_type"):
                            item["blur_type"] = bdata.get("blur_type")
                            item["blur_angle_deg"] = bdata.get("angle_deg")
                            item["blur_anisotropy"] = bdata.get("anisotropy")
                            item["blur_confidence"] = bdata.get("confidence")
                            to_cache_blur.append((p, sz, mt_ns, BLUR_TYPE_CACHE_ALGO, json.dumps(bdata)))
                if to_cache_blur:
                    try:
                        cache.set_many(to_cache_blur)
                    except Exception as e:
                        logger.debug("Failed to batch-cache FFT blur types: %s", e)

        analytics = aggregate_gear_analytics(enriched_items, duplicate_waste_bytes=total_wasted)
        payload = {
            "ok": True,
            "has_data": bool(enriched_items),
            "source": "session",
            "library_available": lib_available,
            **analytics,
        }
        with ctx._gear_cache_lock:
            ctx._gear_cache_key = cache_key
            ctx._gear_cache_payload = payload
        return payload

    @app.get("/api/diagnostics")
    def get_diagnostics() -> dict[str, Any]:
        vid_info = get_video_backend_info()
        audio_info = get_audio_backend_info()
        with ctx.lock:
            active_model = ctx.active_ai_model
            compute_device = ctx.compute_device
        ai_info = get_ai_engine_info(model_name=active_model, compute_device=compute_device)

        avail_models = list_available_models()
        avail_by_id = {m["name"]: m for m in avail_models if isinstance(m, dict) and m.get("name")}
        installed_models: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for mid, default_label in _KNOWN_ONNX_MODELS:
            seen_ids.add(mid)
            if mid in avail_by_id:
                info = avail_by_id[mid]
                installed_models.append(
                    {
                        "id": mid,
                        "name": str(info.get("label") or default_label),
                        "size_mb": float(info.get("size_mb", 0.0)),
                        "installed": True,
                    }
                )
            else:
                installed_models.append(
                    {
                        "id": mid,
                        "name": default_label,
                        "size_mb": 0.0,
                        "installed": False,
                    }
                )
        for mid, info in avail_by_id.items():
            if mid not in seen_ids:
                installed_models.append(
                    {
                        "id": mid,
                        "name": str(info.get("label") or mid),
                        "size_mb": float(info.get("size_mb", 0.0)),
                        "installed": True,
                    }
                )

        cache_entries = 0
        cache_db_mb = 0.0
        try:
            cache_stats = get_hash_cache().get_stats()
            cache_entries = int(cache_stats.get("entry_count", 0))
            cache_db_mb = round(int(cache_stats.get("size_bytes", 0)) / (1024 * 1024), 2)
        except Exception as e:
            logger.debug("Diagnostics cache stats unavailable: %s", e)

        vault_count = 0
        vault_bytes = 0
        try:
            vault_data = _load_vault_metadata()
            vault_count = len(vault_data)
            for vaulted_name in vault_data.keys():
                safe_name = os.path.basename(str(vaulted_name))
                vpath = os.path.join(VAULT_DIR, safe_name)
                if os.path.isfile(vpath):
                    vault_bytes += int(os.path.getsize(vpath))
        except OSError as e:
            logger.debug("Diagnostics vault stats unavailable: %s", e)

        frozen = bool(getattr(sys, "frozen", False))
        py_ver = platform.python_version()
        plat_str = platform.platform()
        active_provider = str(ai_info.get("active_provider", "CPUExecutionProvider"))
        raw_providers = ai_info.get("providers")
        available_providers = list(raw_providers) if isinstance(raw_providers, list) else []
        ai_available = bool(ai_info.get("onnx_active"))

        engines = {
            "heic": bool(HEIC_SUPPORTED),
            "raw": bool(RAW_SUPPORTED),
            "raw_extensions": list(SUPPORTED_RAW_EXTENSIONS),
            "video": bool(vid_info.get("supported")),
            "audio": bool(audio_info.get("supported")),
            "ai_available": ai_available,
            "active_model": active_model,
            "compute_device": str(ai_info.get("compute_device", compute_device)),
            "active_provider": active_provider,
            "available_providers": available_providers,
            "installed_models": installed_models,
        }
        storage = {
            "cache_entries": cache_entries,
            "cache_db_mb": cache_db_mb,
            "vault_count": vault_count,
            "vault_bytes": vault_bytes,
        }
        licenses = [dict(item) for item in _THIRD_PARTY_LICENSES]
        recent_logs = _read_recent_logs(40)

        vault_mb = round(vault_bytes / (1024 * 1024), 2)
        model_lines = [
            f"  - {m['id']} ({m['name']}): {'installed' if m['installed'] else 'not installed'}"
            + (f" ({m['size_mb']:.2f} MB)" if m["installed"] else "")
            for m in installed_models
        ]
        summary_lines = [
            f"{APP_NAME} v{APP_VERSION} Diagnostics",
            f"Runtime: {'Frozen EXE' if frozen else 'Source'} | Python {py_ver} | {plat_str}",
            f"Engines: HEIC={'yes' if engines['heic'] else 'no'}, RAW={'yes' if engines['raw'] else 'no'} ({len(SUPPORTED_RAW_EXTENSIONS)} exts), Video={'yes' if engines['video'] else 'no'}, Audio={'yes' if engines['audio'] else 'no'}",
            f"AI: available={'yes' if ai_available else 'no'} | model={active_model or 'none'} | device={engines['compute_device']} | provider={active_provider}",
            f"Providers: {', '.join(available_providers) if available_providers else 'none'}",
            "Models:",
            *model_lines,
            f"Storage: HashCache={cache_entries} entries ({cache_db_mb:.2f} MB) | Vault={vault_count} files ({vault_mb:.2f} MB)",
        ]
        if recent_logs:
            summary_lines.append(f"Recent Logs (last {len(recent_logs)} lines, paths redacted):")
            summary_lines.extend(f"  {line}" for line in recent_logs)
        else:
            summary_lines.append("Recent Logs: (none)")

        with ctx.lock:
            recent_client_errors = list(getattr(ctx, "client_errors", []))
            recent_api_issues = list(getattr(ctx, "api_diagnostics", []))
        verbose_logging = logging.getLogger().getEffectiveLevel() <= logging.DEBUG
        if recent_api_issues:
            summary_lines.append(f"Recent API Errors / Slow Requests ({len(recent_api_issues)}):")
            for ai in recent_api_issues[-10:]:
                summary_lines.append(
                    f"  [{ai.get('ts', '')}] {ai.get('method', '')} {ai.get('path', '')} -> {ai.get('status', '')} ({ai.get('elapsed_ms', 0)} ms)"
                )
        if recent_client_errors:
            summary_lines.append(f"Recent UI Errors ({len(recent_client_errors)}):")
            for ce in recent_client_errors[-10:]:
                summary_lines.append(
                    f"  [{ce.get('kind', 'error')}] {ce.get('message', '')} ({ce.get('source', '')})"
                )

        return {
            "app_version": APP_VERSION,
            "frozen": frozen,
            "python_version": py_ver,
            "platform": plat_str,
            "verbose_logging": verbose_logging,
            "engines": engines,
            "storage": storage,
            "licenses": licenses,
            "recent_logs": recent_logs,
            "recent_api_issues": recent_api_issues,
            "recent_client_errors": recent_client_errors,
            "text": "\n".join(summary_lines),
        }

    _NOISY_THIRD_PARTY_LOGGERS = (
        "PIL",
        "PIL.TiffImagePlugin",
        "PIL.PngImagePlugin",
        "PIL.JpegImagePlugin",
        "urllib3",
        "httpcore",
        "httpx",
        "multipart",
        "asyncio",
    )

    @app.post("/api/diagnostics/log-level")
    def set_diagnostics_log_level(payload: dict[str, Any]) -> dict[str, Any]:
        """Toggles runtime verbose DEBUG logging for app loggers while keeping noisy third-party libraries quiet."""
        verbose = bool(payload.get("verbose", False))
        target_level = logging.DEBUG if verbose else logging.INFO
        root_logger = logging.getLogger()
        root_logger.setLevel(target_level)
        for handler in root_logger.handlers:
            handler.setLevel(target_level)
        for noisy_name in _NOISY_THIRD_PARTY_LOGGERS:
            logging.getLogger(noisy_name).setLevel(logging.WARNING)
        logger.info("Runtime log level set to %s", "DEBUG" if verbose else "INFO")
        return {
            "ok": True,
            "verbose": verbose,
            "level": "DEBUG" if verbose else "INFO",
        }

    def _build_diagnostics_export_text() -> str:
        diag = get_diagnostics()
        deep_logs = _read_recent_logs(200)
        # Strip the 40-line preview tail from diag["text"] so logs are not duplicated in the bundle
        base_lines = str(diag.get("text") or "").splitlines()
        trimmed_base: list[str] = []
        skip_tail = False
        for ln in base_lines:
            if ln.startswith("Recent Logs (") or ln.startswith("Recent Logs:"):
                skip_tail = True
                continue
            if skip_tail and ln.startswith("  "):
                continue
            skip_tail = False
            trimmed_base.append(ln)
        lines = [
            *trimmed_base,
            f"Verbose Logging: {'ON (DEBUG)' if diag.get('verbose_logging') else 'OFF (INFO)'}",
            "",
            f"Full Redacted Log Tail (last {len(deep_logs)} lines):",
            *[f"  {ln}" for ln in deep_logs],
        ]
        return "\n".join(lines) + "\n"

    @app.get("/api/diagnostics/export")
    def export_diagnostics_bundle() -> Response:
        """Downloads a path-redacted deep diagnostics bundle (up to 200 log lines + API/UI errors)."""
        body = _build_diagnostics_export_text()
        return Response(
            content=body.encode("utf-8"),
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="GlassBoxPhoto_diagnostics.txt"',
                "Cache-Control": "no-store",
            },
        )

    @app.post("/api/diagnostics/export")
    def save_diagnostics_bundle() -> dict[str, Any]:
        """Writes the deep diagnostics bundle directly to EXPORTS_DIR (PyWebView-safe) and returns its path."""
        os.makedirs(EXPORTS_DIR, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(EXPORTS_DIR, f"glassbox_diagnostics_{timestamp}.txt")
        body = _build_diagnostics_export_text()
        try:
            with open(out_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(body)
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"Failed to write diagnostics bundle: {e}") from e
        return {
            "ok": True,
            "path": out_path,
            "size_bytes": len(body.encode("utf-8")),
        }

    @app.post("/api/diagnostics/client-error")
    def report_client_error(payload: dict[str, Any]) -> dict[str, Any]:
        """Records bounded, sanitized frontend JS runtime errors into server logs & diagnostics."""
        kind = str(payload.get("kind") or "error")[:32]
        message = str(payload.get("message") or "").strip()[:400]
        source = str(payload.get("source") or "").strip()[:160]
        line = payload.get("line")
        col = payload.get("col")
        if not message:
            return {"ok": True, "recorded": False}

        loc = source
        if isinstance(line, int) and line > 0:
            loc = f"{source}:{line}" + (f":{col}" if isinstance(col, int) and col > 0 else "")

        entry = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "kind": kind,
            "message": message,
            "source": loc,
        }
        with ctx.lock:
            buf = getattr(ctx, "client_errors", None)
            if not isinstance(buf, list):
                buf = []
                setattr(ctx, "client_errors", buf)
            buf.append(entry)
            if len(buf) > 25:
                del buf[:-25]

        logger.warning("[WebUI %s] %s (%s)", kind, message, loc or "unknown")
        return {"ok": True, "recorded": True}

    @app.post("/api/instance/focus")
    def focus_instance(payload: InstanceFocusRequest) -> dict[str, Any]:
        if ctx.is_closing():
            raise HTTPException(status_code=503, detail="Instance is shutting down")
        if (
            not ctx.instance_token
            or not payload.token
            or not secrets.compare_digest(payload.token, ctx.instance_token)
        ):
            raise HTTPException(status_code=403, detail="Invalid instance token")

        valid_folders: list[str] = []
        seen: set[str] = set()
        for raw_folder in payload.folders:
            if not isinstance(raw_folder, str) or not raw_folder.strip():
                continue
            cleaned = raw_folder.strip().strip('"').strip("'")
            if not cleaned:
                continue
            norm = os.path.normpath(os.path.abspath(cleaned))
            if os.path.isdir(norm) and norm not in seen:
                seen.add(norm)
                valid_folders.append(norm)

        if valid_folders:
            with ctx.lock:
                existing = set(ctx.initial_folders)
                for folder in valid_folders:
                    if folder not in existing:
                        ctx.initial_folders.append(folder)
                        existing.add(folder)

        ctx.broadcast("external_folders", {"folders": valid_folders})

        valid_reverse_image: Optional[str] = None
        if isinstance(payload.reverse_image, str) and payload.reverse_image.strip():
            cleaned_rev = payload.reverse_image.strip().strip('"').strip("'")
            if cleaned_rev:
                norm_rev = os.path.normpath(os.path.abspath(cleaned_rev))
                if os.path.isfile(norm_rev):
                    valid_reverse_image = norm_rev
                    with ctx.lock:
                        ctx.initial_reverse_image = norm_rev
                        ctx.allowed_reference_paths.add(os.path.normcase(norm_rev))
                    ctx.broadcast("external_reverse_image", {"path": norm_rev})

        win = ctx.webview_window
        focused = False
        if win is not None:
            for method_name in ("restore", "show"):
                fn = getattr(win, method_name, None)
                if callable(fn):
                    try:
                        fn()
                        focused = True
                    except Exception as e:
                        logger.debug("webview_window.%s() failed: %s", method_name, e)

        return {
            "ok": True,
            "focused": focused,
            "added": len(valid_folders),
            "reverse_image": valid_reverse_image,
        }

    # -- AI Model Management ------------------------------------------------

    @app.get("/api/models")
    def get_models() -> dict[str, Any]:
        with ctx.lock:
            active_model = ctx.active_ai_model
            compute_device = ctx.compute_device
        info = get_ai_engine_info(model_name=active_model, compute_device=compute_device)
        gpu_info = get_gpu_acceleration_info()
        return {
            "active_model": active_model,
            "models": list_available_models(),
            "providers": info.get("providers", ["numpy"]),
            "compute_device": info.get("compute_device", compute_device),
            "gpu_available": bool(info.get("gpu_available", False)),
            "active_provider": info.get("active_provider", "CPUExecutionProvider"),
            "directml_available": bool(gpu_info["directml_available"]),
            "gpu_hint": str(gpu_info["gpu_hint"]),
            "gpu_info": gpu_info,
        }

    @app.post("/api/models/select")
    def select_model(payload: ModelSelectRequest) -> dict[str, Any]:
        candidate = payload.model_name.strip() if isinstance(payload.model_name, str) else ""
        if not is_valid_model_name(candidate):
            raise HTTPException(
                status_code=400,
                detail="Invalid model_name: must be a plain .onnx filename without path separators.",
            )
        resolved = resolve_model_path(candidate)
        if not resolved:
            raise HTTPException(status_code=404, detail="Model file not found in models directory.")
        selected_name = os.path.basename(resolved)
        with ctx.lock:
            ctx.active_ai_model = selected_name
            ctx.settings["active_ai_model"] = selected_name
            compute_device = ctx.compute_device
        ctx._save_settings()
        return {
            "ok": True,
            "active_model": selected_name,
            "ai_backend": get_ai_engine_info(model_name=selected_name, compute_device=compute_device),
        }

    @app.post("/api/models/device")
    def select_compute_device(payload: DeviceSelectRequest) -> dict[str, Any]:
        candidate = payload.device.strip().lower() if isinstance(payload.device, str) else ""
        if candidate not in ("auto", "cpu"):
            raise HTTPException(
                status_code=400,
                detail="Invalid device: must be 'auto' or 'cpu'.",
            )
        with ctx.lock:
            ctx.compute_device = candidate
            ctx.settings["compute_device"] = candidate
            active_model = ctx.active_ai_model
        ctx._save_settings()
        info = get_ai_engine_info(model_name=active_model, compute_device=candidate)
        return {
            "ok": True,
            "compute_device": info.get("compute_device", candidate),
            "active_provider": info.get("active_provider", "CPUExecutionProvider"),
            "gpu_available": bool(info.get("gpu_available", False)),
            "ai_backend": info,
        }

    @app.get("/api/models/catalog")
    def list_model_catalog() -> dict[str, Any]:
        with ctx.lock:
            pref_sem = str(ctx.settings.get("semantic_encoder") or "auto")
        return {
            "models": get_model_catalog(),
            "ocr": get_ocr_backend_info(),
            "semantic": get_semantic_encoder_info(pref_sem),
            "gpu_info": get_gpu_acceleration_info(),
        }

    @app.post("/api/models/semantic-encoder")
    def select_semantic_encoder(req: SemanticEncoderSelectRequest) -> dict[str, Any]:
        enc = str(req.encoder or "").strip().lower()
        if enc not in ("auto", "clip", "siglip2"):
            raise HTTPException(
                status_code=400,
                detail="encoder must be one of 'auto', 'clip', or 'siglip2'",
            )
        if enc == "siglip2" and not is_siglip2_ready():
            raise HTTPException(
                status_code=400,
                detail="SigLIP 2 multilingual pack is not installed. Download it in Model Manager first.",
            )
        with ctx.lock:
            ctx.settings["semantic_encoder"] = enc
        ctx._save_settings()
        return {"ok": True, **get_semantic_encoder_info(enc)}

    @app.post("/api/models/download")
    def download_model(payload: ModelCatalogActionRequest) -> dict[str, Any]:
        model_id = payload.model_id.strip() if isinstance(payload.model_id, str) else ""
        if not model_id:
            raise HTTPException(status_code=400, detail="model_id is required.")

        catalog_by_id = {m["id"]: m for m in get_model_catalog()}
        entry = catalog_by_id.get(model_id)
        if entry is None:
            raise HTTPException(status_code=400, detail=f"Unknown model_id: {model_id}")
        if not entry.get("downloadable"):
            raise HTTPException(
                status_code=400,
                detail=f"Model '{model_id}' is not currently downloadable.",
            )

        action_label = f"model_download:{model_id}"
        total_files = max(1, len(entry.get("files") or []))

        def _on_dl_progress(done: int, total: int, filename: str) -> None:
            ctx.broadcast(
                "action_progress",
                {
                    "action": action_label,
                    "model_id": model_id,
                    "done": done,
                    "total": total,
                    "pct": round(done / max(1, total) * 100.0, 1),
                    "file": filename,
                },
            )

        try:
            result = download_catalog_model(model_id, progress_cb=_on_dl_progress)
        except ValueError as e:
            ctx.broadcast(
                "action_complete",
                {"action": action_label, "model_id": model_id, "total": total_files, "ok": False},
            )
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            logger.error("Model download failed for %s: %s", model_id, e, exc_info=True)
            ctx.broadcast(
                "action_complete",
                {"action": action_label, "model_id": model_id, "total": total_files, "ok": False},
            )
            raise HTTPException(status_code=502, detail=f"Model download failed: {e}")

        with ctx.lock:
            if not ctx.active_ai_model:
                resolved = resolve_model_path(None)
                if resolved:
                    ctx.active_ai_model = os.path.basename(resolved)
                    ctx.settings["active_ai_model"] = ctx.active_ai_model

        ctx.broadcast(
            "action_complete",
            {"action": action_label, "model_id": model_id, "total": total_files, "ok": True},
        )
        return {
            "ok": True,
            "model_id": model_id,
            "files": result.get("files", []),
            "models": get_model_catalog(),
            "text_encoder_ready": is_text_search_ready(),
            "face_culling_ready": bool(get_face_culling_status()["ready"]),
        }

    @app.post("/api/models/delete")
    def delete_model(payload: ModelCatalogActionRequest) -> dict[str, Any]:
        model_id = payload.model_id.strip() if isinstance(payload.model_id, str) else ""
        if not model_id:
            raise HTTPException(status_code=400, detail="model_id is required.")

        try:
            result = delete_catalog_model(model_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except OSError as e:
            logger.error("Failed to delete model %s: %s", model_id, e)
            raise HTTPException(status_code=500, detail=f"Failed to delete model: {e}")

        deleted_set = {f.lower() for f in result.get("deleted_files", [])}
        updated_active = False
        with ctx.lock:
            if ctx.active_ai_model and ctx.active_ai_model.lower() in deleted_set:
                fallback = resolve_model_path(None)
                ctx.active_ai_model = os.path.basename(fallback) if fallback else None
                ctx.settings["active_ai_model"] = ctx.active_ai_model
                updated_active = True
        if updated_active:
            ctx._save_settings()

        return {
            "ok": True,
            "model_id": model_id,
            "deleted_files": result.get("deleted_files", []),
            "models": get_model_catalog(),
            "text_encoder_ready": is_text_search_ready(),
            "face_culling_ready": bool(get_face_culling_status()["ready"]),
        }

    # -- Hash Cache Maintenance & Explorer Settings -------------------------

    @app.get("/api/cache/stats")
    def get_cache_stats() -> dict[str, Any]:
        return get_hash_cache().get_stats()

    @app.post("/api/cache/prune")
    def prune_cache() -> dict[str, Any]:
        return get_hash_cache().prune_missing()

    @app.post("/api/cache/clear")
    def clear_cache() -> dict[str, Any]:
        return get_hash_cache().clear()

    @app.post("/api/cache/compact")
    def compact_cache() -> dict[str, Any]:
        hc_res = get_hash_cache().compact_and_check()
        lib_res: dict[str, Any] = {"ok": True, "integrity": "skipped", "reclaimed_bytes": 0}
        try:
            lib_res = ctx.get_library_store().compact_and_check()
        except Exception as e:
            logger.debug("Library DB compact skipped: %s", e)
            lib_res = {"ok": False, "integrity": "error", "reclaimed_bytes": 0}

        ppl_res: dict[str, Any] = {"ok": True, "integrity": "skipped", "reclaimed_bytes": 0}
        try:
            if PEOPLE_DB and os.path.isfile(PEOPLE_DB):
                ppl_res = get_people_store(PEOPLE_DB).compact_and_check()
        except Exception as e:
            logger.debug("People DB compact skipped: %s", e)
            ppl_res = {"ok": False, "integrity": "error", "reclaimed_bytes": 0}

        total_reclaimed = (
            int(hc_res.get("reclaimed_bytes", 0))
            + int(lib_res.get("reclaimed_bytes", 0))
            + int(ppl_res.get("reclaimed_bytes", 0))
        )
        return {
            **hc_res,
            "databases": {
                "hash_cache": hc_res,
                "library": lib_res,
                "people": ppl_res,
            },
            "total_reclaimed_bytes": total_reclaimed,
        }

    @app.get("/api/cache/offline-thumbs/stats")
    def get_offline_thumb_cache_stats() -> dict[str, Any]:
        return {"ok": True, **ctx.offline_thumb_cache.get_stats()}

    @app.post("/api/cache/offline-thumbs/clear")
    def clear_offline_thumb_cache() -> dict[str, Any]:
        cleared = ctx.offline_thumb_cache.clear()
        return {"ok": True, **cleared, **ctx.offline_thumb_cache.get_stats()}

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        return ctx.get_settings()

    @app.patch("/api/settings")
    def patch_settings(payload: SettingsPatchRequest) -> dict[str, Any]:
        updates: dict[str, Any] = {}

        if payload.active_ai_model is not None:
            candidate_model = payload.active_ai_model.strip()
            if not is_valid_model_name(candidate_model):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid active_ai_model: must be a plain .onnx filename without path separators.",
                )
            resolved = resolve_model_path(candidate_model)
            if not resolved:
                raise HTTPException(
                    status_code=404,
                    detail="Model file not found in models directory.",
                )
            updates["active_ai_model"] = os.path.basename(resolved)

        if payload.compute_device is not None:
            candidate_dev = payload.compute_device.strip().lower()
            if candidate_dev not in ("auto", "cpu"):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid compute_device: must be 'auto' or 'cpu'.",
                )
            updates["compute_device"] = candidate_dev

        if payload.quarantine_path is not None:
            qpath = payload.quarantine_path.strip()
            if not _is_valid_quarantine_path(qpath):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid quarantine_path: '..' path segments are not allowed.",
                )
            updates["quarantine_path"] = qpath

        if payload.default_exclude_patterns is not None:
            updates["default_exclude_patterns"] = payload.default_exclude_patterns.strip()

        if payload.preserve_earliest_date is not None:
            updates["preserve_earliest_date"] = bool(payload.preserve_earliest_date)

        if payload.default_cleanup_action is not None:
            action = payload.default_cleanup_action.strip().lower()
            if action not in _VALID_CLEANUP_ACTIONS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid default_cleanup_action: must be one of {', '.join(_VALID_CLEANUP_ACTIONS)}.",
                )
            updates["default_cleanup_action"] = action

        fields_set = payload.model_fields_set if hasattr(payload, "model_fields_set") else set()

        if payload.window_width is not None:
            if isinstance(payload.window_width, bool) or not (800 <= payload.window_width <= 7680):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid window_width: must be between 800 and 7680.",
                )
            updates["window_width"] = int(payload.window_width)

        if payload.window_height is not None:
            if isinstance(payload.window_height, bool) or not (600 <= payload.window_height <= 4320):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid window_height: must be between 600 and 4320.",
                )
            updates["window_height"] = int(payload.window_height)

        if "window_x" in fields_set:
            if payload.window_x is None:
                updates["window_x"] = None
            elif isinstance(payload.window_x, bool) or not (-10000 <= payload.window_x <= 20000):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid window_x: must be between -10000 and 20000.",
                )
            else:
                updates["window_x"] = int(payload.window_x)

        if "window_y" in fields_set:
            if payload.window_y is None:
                updates["window_y"] = None
            elif isinstance(payload.window_y, bool) or not (-10000 <= payload.window_y <= 20000):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid window_y: must be between -10000 and 20000.",
                )
            else:
                updates["window_y"] = int(payload.window_y)

        if payload.theme is not None:
            theme_val = payload.theme.strip().lower()
            if theme_val not in _VALID_THEMES:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid theme: must be 'dark' or 'light'.",
                )
            updates["theme"] = theme_val

        if payload.inspector_width is not None:
            if isinstance(payload.inspector_width, bool) or not (260 <= payload.inspector_width <= 1200):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid inspector_width: must be between 260 and 1200.",
                )
            updates["inspector_width"] = int(payload.inspector_width)

        if payload.sidebar_collapsed is not None:
            updates["sidebar_collapsed"] = bool(payload.sidebar_collapsed)

        if payload.density is not None:
            density_val = payload.density.strip().lower()
            if density_val not in _VALID_DENSITIES:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid density: must be 'comfortable' or 'compact'.",
                )
            updates["density"] = density_val

        if payload.ignore_raw_jpeg_pairs is not None:
            updates["ignore_raw_jpeg_pairs"] = bool(payload.ignore_raw_jpeg_pairs)

        if payload.protect_derivative_copies is not None:
            updates["protect_derivative_copies"] = bool(payload.protect_derivative_copies)

        if payload.sync_xmp_sidecars is not None:
            updates["sync_xmp_sidecars"] = bool(payload.sync_xmp_sidecars)

        if payload.sidecar_extensions is not None:
            try:
                updates["sidecar_extensions"] = _normalize_sidecar_extensions(
                    payload.sidecar_extensions, strict=True
                )
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))

        if payload.recent_folders is not None:
            updates["recent_folders"] = _normalize_recent_folders(payload.recent_folders, limit=10)

        if payload.catalog_provider is not None:
            prov_val = payload.catalog_provider.strip().lower()
            if prov_val not in _VALID_CATALOG_PROVIDERS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid catalog_provider: must be one of {_VALID_CATALOG_PROVIDERS}",
                )
            updates["catalog_provider"] = prov_val

        if "lightroom_catalog_path" in fields_set:
            if payload.lightroom_catalog_path is None or not str(payload.lightroom_catalog_path).strip():
                updates["lightroom_catalog_path"] = None
            else:
                cleaned_lr = str(payload.lightroom_catalog_path).strip()
                if "\x00" in cleaned_lr or not cleaned_lr.lower().endswith(".lrcat"):
                    raise HTTPException(
                        status_code=400,
                        detail="Invalid lightroom_catalog_path: must be a .lrcat file path.",
                    )
                updates["lightroom_catalog_path"] = os.path.normpath(cleaned_lr)

        if "darktable_catalog_path" in fields_set:
            if payload.darktable_catalog_path is None or not str(payload.darktable_catalog_path).strip():
                updates["darktable_catalog_path"] = None
            else:
                cleaned_dt = str(payload.darktable_catalog_path).strip()
                if "\x00" in cleaned_dt or not cleaned_dt.lower().endswith(".db"):
                    raise HTTPException(
                        status_code=400,
                        detail="Invalid darktable_catalog_path: must be a .db file path.",
                    )
                updates["darktable_catalog_path"] = os.path.normpath(cleaned_dt)

        if payload.face_culling_enabled is not None:
            updates["face_culling_enabled"] = bool(payload.face_culling_enabled)

        if payload.blink_ear_threshold is not None:
            if (
                isinstance(payload.blink_ear_threshold, bool)
                or not (0.10 <= float(payload.blink_ear_threshold) <= 0.35)
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid blink_ear_threshold: must be between 0.10 and 0.35.",
                )
            updates["blink_ear_threshold"] = round(float(payload.blink_ear_threshold), 3)

        if payload.auto_tag_threshold is not None:
            if (
                isinstance(payload.auto_tag_threshold, bool)
                or not (0.15 <= float(payload.auto_tag_threshold) <= 0.45)
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid auto_tag_threshold: must be between 0.15 and 0.45.",
                )
            updates["auto_tag_threshold"] = round(float(payload.auto_tag_threshold), 3)

        if payload.auto_tag_suggest_threshold is not None:
            if (
                isinstance(payload.auto_tag_suggest_threshold, bool)
                or not (0.10 <= float(payload.auto_tag_suggest_threshold) <= 0.40)
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid auto_tag_suggest_threshold: must be between 0.10 and 0.40.",
                )
            updates["auto_tag_suggest_threshold"] = round(
                float(payload.auto_tag_suggest_threshold), 3
            )

        if payload.auto_tag_max_per_photo is not None:
            if (
                isinstance(payload.auto_tag_max_per_photo, bool)
                or not (1 <= int(payload.auto_tag_max_per_photo) <= 15)
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid auto_tag_max_per_photo: must be between 1 and 15.",
                )
            updates["auto_tag_max_per_photo"] = int(payload.auto_tag_max_per_photo)

        if payload.auto_tag_include_season is not None:
            updates["auto_tag_include_season"] = bool(payload.auto_tag_include_season)

        if payload.auto_tag_include_location is not None:
            updates["auto_tag_include_location"] = bool(payload.auto_tag_include_location)

        if payload.auto_tag_include_people is not None:
            updates["auto_tag_include_people"] = bool(payload.auto_tag_include_people)

        if payload.face_identity_enabled is not None:
            updates["face_identity_enabled"] = bool(payload.face_identity_enabled)

        if payload.face_cluster_threshold is not None:
            f_thresh = float(payload.face_cluster_threshold)
            if not (0.30 <= f_thresh <= 0.70):
                raise HTTPException(
                    status_code=400,
                    detail="face_cluster_threshold must be between 0.30 and 0.70",
                )
            updates["face_cluster_threshold"] = round(f_thresh, 3)

        if payload.auto_tag_language is not None:
            lang_clean = str(payload.auto_tag_language).strip().lower()
            if lang_clean not in _VALID_AUTO_TAG_LANGUAGES:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid auto_tag_language: must be 'en' or 'de'.",
                )
            updates["auto_tag_language"] = lang_clean

        if payload.xmp_sidecar_naming is not None:
            naming_clean = str(payload.xmp_sidecar_naming).strip().lower()
            if naming_clean not in _VALID_XMP_NAMINGS:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid xmp_sidecar_naming: must be 'filename' or 'stem'.",
                )
            updates["xmp_sidecar_naming"] = naming_clean

        if payload.vlm_enabled is not None:
            updates["vlm_enabled"] = bool(payload.vlm_enabled)

        if payload.vlm_provider is not None:
            prov_clean = str(payload.vlm_provider).strip().lower()
            if prov_clean not in ("ollama", "openai_compat"):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid vlm_provider: must be 'ollama' or 'openai_compat'.",
                )
            updates["vlm_provider"] = prov_clean

        if payload.vlm_base_url is not None:
            from backend.vlm_copilot import validate_loopback_base_url

            try:
                updates["vlm_base_url"] = validate_loopback_base_url(payload.vlm_base_url)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e)) from e

        if payload.vlm_model is not None:
            from backend.vlm_copilot import validate_vlm_model_name

            try:
                updates["vlm_model"] = validate_vlm_model_name(payload.vlm_model)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e)) from e

        if payload.vlm_language is not None:
            vlang_clean = str(payload.vlm_language).strip().lower()
            if vlang_clean not in ("auto", "en", "de"):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid vlm_language: must be 'auto', 'en', or 'de'.",
                )
            updates["vlm_language"] = vlang_clean

        clear_thumbs_after_save = False
        if payload.show_catalog_edited_previews is not None:
            new_show_prev = bool(payload.show_catalog_edited_previews)
            with ctx.lock:
                prev_show_prev = bool(ctx.settings.get("show_catalog_edited_previews", True))
            updates["show_catalog_edited_previews"] = new_show_prev
            if prev_show_prev != new_show_prev:
                clear_thumbs_after_save = True

        if payload.last_workspace is not None:
            ws_norm = str(payload.last_workspace).strip().lower()
            if ws_norm in ("session", "library"):
                updates["last_workspace"] = ws_norm

        if payload.library_ai_search is not None:
            updates["library_ai_search"] = bool(payload.library_ai_search)

        if payload.library_auto_watch is not None:
            updates["library_auto_watch"] = bool(payload.library_auto_watch)

        if payload.library_include_offline is not None:
            updates["library_include_offline"] = bool(payload.library_include_offline)

        if payload.library_show_all is not None:
            updates["library_show_all"] = bool(payload.library_show_all)

        if payload.library_show_edited is not None:
            updates["library_show_edited"] = bool(payload.library_show_edited)

        if payload.library_sort is not None:
            sort_norm = str(payload.library_sort).strip().lower()
            if sort_norm not in _VALID_LIBRARY_SORTS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid library_sort: must be one of {', '.join(_VALID_LIBRARY_SORTS)}.",
                )
            updates["library_sort"] = sort_norm

        if payload.library_inspector_collapsed is not None:
            updates["library_inspector_collapsed"] = bool(payload.library_inspector_collapsed)

        if payload.library_stack_similar is not None:
            updates["library_stack_similar"] = bool(payload.library_stack_similar)

        if payload.library_stack_mode is not None:
            updates["library_stack_mode"] = str(payload.library_stack_mode).strip().lower()

        if payload.library_stack_sensitivity is not None:
            updates["library_stack_sensitivity"] = str(payload.library_stack_sensitivity).strip().lower()

        if payload.library_stack_window is not None:
            updates["library_stack_window"] = max(5, min(86400, int(payload.library_stack_window)))

        if payload.library_stack_only is not None:
            updates["library_stack_only"] = bool(payload.library_stack_only)

        if payload.session_show_all is not None:
            updates["session_show_all"] = bool(payload.session_show_all)

        if payload.show_help_hints is not None:
            updates["show_help_hints"] = bool(payload.show_help_hints)

        if payload.dismissed_ai_setup_banner is not None:
            updates["dismissed_ai_setup_banner"] = bool(payload.dismissed_ai_setup_banner)

        if payload.loupe_auto_advance is not None:
            updates["loupe_auto_advance"] = bool(payload.loupe_auto_advance)

        if payload.pair_raw_jpeg is not None:
            updates["pair_raw_jpeg"] = bool(payload.pair_raw_jpeg)

        if payload.offline_thumb_cache_mb is not None:
            updates["offline_thumb_cache_mb"] = max(0, min(4096, int(payload.offline_thumb_cache_mb)))

        if payload.map_online_tiles is not None:
            updates["map_online_tiles"] = bool(payload.map_online_tiles)

        if payload.map_tile_style is not None:
            style_norm = str(payload.map_tile_style).strip().lower()
            if style_norm in ("dark", "light", "osm"):
                updates["map_tile_style"] = style_norm

        if payload.semantic_encoder is not None:
            enc_norm = str(payload.semantic_encoder).strip().lower()
            if enc_norm in ("auto", "clip", "siglip2"):
                updates["semantic_encoder"] = enc_norm

        if updates:
            with ctx.lock:
                ctx.settings.update(updates)
                if "active_ai_model" in updates:
                    ctx.active_ai_model = updates["active_ai_model"]
                if "compute_device" in updates:
                    ctx.compute_device = updates["compute_device"]
            ctx._save_settings()
            if "offline_thumb_cache_mb" in updates:
                ctx.offline_thumb_cache.set_max_bytes(
                    int(updates["offline_thumb_cache_mb"]) * 1024 * 1024
                )
            if clear_thumbs_after_save:
                ctx.clear_thumb_caches()
            if "ocr_engine" in updates:
                import backend.ocr_engine as _ocr_mod

                _inv_ocr = getattr(_ocr_mod, "invalidate_ocr_backend_cache", None)
                if callable(_inv_ocr):
                    _inv_ocr()

        return ctx.get_settings()

    @app.get("/api/settings/explorer-menu")
    def get_explorer_menu_status() -> dict[str, bool]:
        return {
            "supported": is_explorer_menu_supported(),
            "enabled": is_explorer_menu_enabled(),
        }

    @app.post("/api/settings/explorer-menu")
    def update_explorer_menu(payload: ExplorerMenuRequest) -> dict[str, Any]:
        return set_explorer_menu_enabled(payload.enabled)

    @app.post("/api/dialog/folder")
    async def open_folder_dialog() -> dict[str, str]:
        if ctx.webview_window is not None:
            try:
                import webview  # type: ignore

                dialog_type = (
                    webview.FileDialog.FOLDER
                    if hasattr(webview, "FileDialog") and hasattr(webview.FileDialog, "FOLDER")
                    else webview.FOLDER_DIALOG
                )
                result = await asyncio.to_thread(
                    ctx.webview_window.create_file_dialog, dialog_type
                )
                if result and len(result) > 0:
                    return {"path": str(result[0])}
                return {"path": ""}
            except Exception as e:
                logger.warning("pywebview folder dialog failed (%s); falling back to tkinter.", e)

        selected = await asyncio.to_thread(_open_folder_dialog_subprocess)
        return {"path": selected}

    @app.post("/api/dialog/image")
    async def open_image_dialog() -> dict[str, Optional[str]]:
        chosen: Optional[str] = None
        if ctx.webview_window is not None:
            try:
                import webview  # type: ignore

                dialog_type = (
                    webview.FileDialog.OPEN
                    if hasattr(webview, "FileDialog") and hasattr(webview.FileDialog, "OPEN")
                    else webview.OPEN_DIALOG
                )
                patterns = ";".join(f"*{ext}" for ext in SUPPORTED_IMAGE_EXTENSIONS)
                file_types = (f"Image Files ({patterns})", "All Files (*.*)")
                result = await asyncio.to_thread(
                    ctx.webview_window.create_file_dialog,
                    dialog_type,
                    allow_multiple=False,
                    file_types=file_types,
                )
                if result and len(result) > 0:
                    chosen = str(result[0]).strip()
            except Exception as e:
                logger.warning("pywebview image dialog failed (%s); falling back to tkinter.", e)

        if chosen is None:
            selected = await asyncio.to_thread(_open_image_dialog_subprocess)
            chosen = selected.strip() if selected else None

        if chosen and os.path.isfile(chosen):
            norm = ctx.register_reference_path(chosen)
            return {"path": norm}
        return {"path": None}

    @app.post("/api/dialog/lrcat")
    async def open_lrcat_dialog() -> dict[str, Optional[str]]:
        chosen: Optional[str] = None
        if ctx.webview_window is not None:
            try:
                import webview  # type: ignore

                dialog_type = (
                    webview.FileDialog.OPEN
                    if hasattr(webview, "FileDialog") and hasattr(webview.FileDialog, "OPEN")
                    else webview.OPEN_DIALOG
                )
                file_types = ("Lightroom Classic Catalog (*.lrcat)", "All Files (*.*)")
                result = await asyncio.to_thread(
                    ctx.webview_window.create_file_dialog,
                    dialog_type,
                    allow_multiple=False,
                    file_types=file_types,
                )
                if result and len(result) > 0:
                    chosen = str(result[0]).strip()
            except Exception as e:
                logger.warning("pywebview lrcat dialog failed (%s); falling back to tkinter.", e)

        if chosen is None:
            selected = await asyncio.to_thread(_open_lrcat_dialog_subprocess)
            chosen = selected.strip() if selected else None

        if chosen and os.path.isfile(chosen) and chosen.lower().endswith(".lrcat"):
            return {"path": os.path.normpath(os.path.abspath(chosen))}
        return {"path": None}

    @app.post("/api/dialog/catalog")
    async def open_catalog_dialog(
        payload: Optional[CatalogDialogRequest] = None,
    ) -> dict[str, Optional[str]]:
        raw_provider = payload.provider if payload is not None else None
        try:
            provider = ctx.get_catalog_provider(raw_provider)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        expected_ext = ".db" if provider == "darktable" else ".lrcat"
        file_types = (
            ("darktable Library (*.db)", "All Files (*.*)")
            if provider == "darktable"
            else ("Lightroom Classic Catalog (*.lrcat)", "All Files (*.*)")
        )
        chosen: Optional[str] = None
        if ctx.webview_window is not None:
            try:
                import webview  # type: ignore

                dialog_type = (
                    webview.FileDialog.OPEN
                    if hasattr(webview, "FileDialog") and hasattr(webview.FileDialog, "OPEN")
                    else webview.OPEN_DIALOG
                )
                result = await asyncio.to_thread(
                    ctx.webview_window.create_file_dialog,
                    dialog_type,
                    allow_multiple=False,
                    file_types=file_types,
                )
                if result and len(result) > 0:
                    chosen = str(result[0]).strip()
            except Exception as e:
                logger.warning("pywebview catalog dialog failed (%s); falling back to tkinter.", e)

        if chosen is None:
            selected = await asyncio.to_thread(_open_catalog_dialog_subprocess, provider)
            chosen = selected.strip() if selected else None

        if chosen and os.path.isfile(chosen) and chosen.lower().endswith(expected_ext):
            return {"provider": provider, "path": os.path.normpath(os.path.abspath(chosen))}
        return {"provider": provider, "path": None}

    # -- Adobe Lightroom Classic Bridge (Read-Only) -------------------------

    @app.get("/api/lightroom/status")
    def get_lightroom_status() -> dict[str, Any]:
        adapter = ctx.get_catalog_adapter("lightroom")
        st = ctx.lightroom_index.get_status()
        st["photo_count"] = st.get("indexed_count", 0)
        st["pending_rejects"] = get_pending_rejects_count(LIGHTROOM_REJECTS_FILE)
        st["preview_cache"] = get_catalog_preview_cache_status(adapter)
        return st

    @app.get("/api/lightroom/detect")
    def detect_lightroom() -> dict[str, Any]:
        return {"catalogs": detect_lightroom_catalogs()}

    @app.delete("/api/lightroom/catalog")
    def disconnect_lightroom_catalog() -> dict[str, Any]:
        ctx.lightroom_index.disconnect()
        invalidate_catalog_preview_caches()
        ctx.clear_thumb_caches()
        with ctx.lock:
            ctx.settings["lightroom_catalog_path"] = None
        ctx._save_settings()
        adapter = ctx.get_catalog_adapter("lightroom")
        st = ctx.lightroom_index.get_status()
        st["photo_count"] = st.get("indexed_count", 0)
        st["preview_cache"] = get_catalog_preview_cache_status(adapter)
        return st

    @app.post("/api/lightroom/catalog")
    def set_lightroom_catalog(payload: LightroomCatalogRequest) -> dict[str, Any]:
        raw_val = payload.catalog_path if payload.catalog_path is not None else payload.path
        raw = raw_val if isinstance(raw_val, str) else ""
        cleaned = raw.strip()
        if not cleaned:
            ctx.lightroom_index.disconnect()
            invalidate_catalog_preview_caches()
            ctx.clear_thumb_caches()
            with ctx.lock:
                ctx.settings["lightroom_catalog_path"] = None
            ctx._save_settings()
            adapter = ctx.get_catalog_adapter("lightroom")
            st = ctx.lightroom_index.get_status()
            st["photo_count"] = st.get("indexed_count", 0)
            st["preview_cache"] = get_catalog_preview_cache_status(adapter)
            return st

        try:
            stats = ctx.lightroom_index.load_catalog_readonly(cleaned)
        except (ValueError, OSError, sqlite3.Error) as e:
            raise HTTPException(status_code=400, detail=str(e))

        invalidate_catalog_preview_caches()
        ctx.clear_thumb_caches()
        with ctx.lock:
            ctx.settings["lightroom_catalog_path"] = stats["catalog_path"]
        ctx._save_settings()
        adapter = ctx.get_catalog_adapter("lightroom")
        st = ctx.lightroom_index.get_status()
        st["photo_count"] = st.get("indexed_count", 0)
        st["preview_cache"] = get_catalog_preview_cache_status(adapter)
        return st

    @app.post("/api/lightroom/export-rejects")
    def lightroom_export_rejects(payload: LightroomExportRejectsRequest) -> dict[str, Any]:
        clean_paths = [p for p in payload.paths if isinstance(p, str) and p.strip()]
        for p in clean_paths:
            _require_allowed_path(p, allow_vault=False)
            if ctx.is_path_protected(p):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot export file inside a protected reference folder",
                )
        try:
            res = export_lightroom_rejects(clean_paths, output_file=LIGHTROOM_REJECTS_FILE)
        except OSError as e:
            logger.error("Failed to export Lightroom rejects: %s", e)
            raise HTTPException(status_code=500, detail=f"Failed to write rejects file: {e}")
        return {
            "ok": True,
            "exported": int(res["exported"]),
            "rejects_file": res["rejects_file"],
        }

    @app.post("/api/lightroom/open-plugin-folder")
    def lightroom_open_plugin_folder() -> dict[str, Any]:
        target_dir = LIGHTROOM_PLUGIN_DIR
        if not os.path.isdir(target_dir):
            parent_dir = os.path.dirname(target_dir)
            if os.path.isdir(parent_dir):
                target_dir = parent_dir
            else:
                raise HTTPException(status_code=404, detail="Lightroom plugin directory not found")

        norm = os.path.normpath(target_dir)
        if not open_path_in_os(norm):
            logger.error("Failed to open Lightroom plugin folder %s", norm)
            raise HTTPException(status_code=500, detail="Could not open plugin folder")
        return {"ok": True, "plugin_dir": norm}

    @app.post("/api/images/validate")
    def validate_image(payload: ValidateImageRequest) -> dict[str, Any]:
        raw = payload.path if isinstance(payload.path, str) else ""
        if "\x00" in raw:
            return {"valid": False, "path": None, "name": None, "error": "Invalid path"}
        cleaned = raw.strip().strip('"').strip("'").strip()
        if not cleaned:
            return {"valid": False, "path": None, "name": None, "error": "Image path is required"}

        try:
            expanded = os.path.expanduser(cleaned)
            norm = os.path.normpath(os.path.abspath(expanded))
        except (OSError, ValueError):
            return {"valid": False, "path": None, "name": None, "error": "Invalid image path"}

        if not os.path.isfile(norm):
            return {"valid": False, "path": None, "name": None, "error": "Image file not found"}
        if not norm.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
            return {
                "valid": False,
                "path": None,
                "name": None,
                "error": "Unsupported image format",
            }

        norm = ctx.register_reference_path(norm)
        return {
            "valid": True,
            "path": norm,
            "name": os.path.basename(norm),
            "error": None,
        }

    @app.post("/api/folders/validate")
    def validate_folders(payload: ValidateFoldersRequest) -> dict[str, list[str]]:
        valid: list[str] = []
        invalid: list[str] = []
        seen_valid: set[str] = set()
        seen_invalid: set[str] = set()

        for raw in payload.paths:
            if not isinstance(raw, str):
                continue
            if "\x00" in raw:
                sanitized = raw.replace("\x00", "").strip().strip('"').strip("'").strip() or raw
                inv_key = os.path.normcase(sanitized)
                if inv_key not in seen_invalid:
                    seen_invalid.add(inv_key)
                    invalid.append(sanitized)
                continue

            cleaned = raw.strip().strip('"').strip("'").strip()
            if not cleaned:
                continue

            try:
                expanded = os.path.expanduser(cleaned)
                norm = os.path.normpath(os.path.abspath(expanded))
                is_dir = os.path.isdir(norm)
            except (OSError, ValueError):
                inv_key = os.path.normcase(cleaned)
                if inv_key not in seen_invalid:
                    seen_invalid.add(inv_key)
                    invalid.append(cleaned)
                continue

            norm_key = os.path.normcase(norm)
            if is_dir:
                if norm_key not in seen_valid:
                    seen_valid.add(norm_key)
                    valid.append(norm)
            else:
                if norm_key not in seen_invalid:
                    seen_invalid.add(norm_key)
                    invalid.append(norm)

        return {"valid": valid, "invalid": invalid}

    # -- Scan Control & SSE -------------------------------------------------

    @app.post("/api/scan/start")
    def start_scan(payload: ScanStartRequest) -> dict[str, bool]:
        valid_folders = [os.path.normpath(f.strip()) for f in payload.folders if f and f.strip()]
        if not valid_folders:
            raise HTTPException(status_code=400, detail="At least one folder path is required.")
        protected_folders = [
            os.path.normpath(f.strip()) for f in payload.protected_folders if f and f.strip()
        ]

        mode = (
            payload.mode
            if payload.mode in ("exact", "similar", "empty", "videos", "audio", "reverse", "keywords", "highlights", "all_photos")
            else "exact"
        )

        cleaned_query_text: Optional[str] = None
        keyword_sensitivity = normalize_sensitivity(payload.keyword_sensitivity)
        if mode == "keywords":
            raw_kw = payload.query_text if isinstance(payload.query_text, str) else ""
            cleaned_query_text = raw_kw.strip()
            if not cleaned_query_text:
                raise HTTPException(
                    status_code=400,
                    detail="query_text is required for AI keyword search.",
                )
            try:
                parse_compound_query(cleaned_query_text)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))

        norm_query_image: Optional[str] = None
        initial_query_meta: Optional[dict[str, Any]] = None
        top_k = max(1, min(1000, int(payload.top_k or 200)))
        if mode == "reverse":
            raw_q = payload.query_image_path if isinstance(payload.query_image_path, str) else ""
            if "\x00" in raw_q:
                raise HTTPException(status_code=400, detail="Invalid query_image_path.")
            cleaned_q = raw_q.strip().strip('"').strip("'").strip()
            if not cleaned_q:
                raise HTTPException(
                    status_code=400,
                    detail="query_image_path is required for reverse image search.",
                )
            try:
                norm_q = os.path.normpath(os.path.abspath(os.path.expanduser(cleaned_q)))
            except (OSError, ValueError):
                raise HTTPException(status_code=400, detail="Invalid query_image_path.")
            if not os.path.isfile(norm_q):
                raise HTTPException(status_code=400, detail="Reference image file not found.")
            if not norm_q.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
                raise HTTPException(status_code=400, detail="Unsupported reference image format.")
            norm_query_image = ctx.register_reference_path(norm_q)
            try:
                q_size = int(os.path.getsize(norm_query_image))
            except OSError:
                q_size = 0
            initial_query_meta = {
                "path": norm_query_image,
                "name": os.path.basename(norm_query_image),
                "size": q_size,
                "resolution": None,
            }

        selected_ai_model: Optional[str]
        if payload.ai_model is not None and payload.ai_model.strip() != "":
            candidate_model = payload.ai_model.strip()
            if not is_valid_model_name(candidate_model):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid ai_model: must be a plain .onnx filename without path separators.",
                )
            resolved_model = resolve_model_path(candidate_model)
            if not resolved_model:
                raise HTTPException(status_code=404, detail="Selected AI model not found.")
            selected_ai_model = os.path.basename(resolved_model)
        else:
            with ctx.lock:
                selected_ai_model = ctx.active_ai_model

        selected_compute_device: str
        if payload.compute_device is not None and payload.compute_device.strip() != "":
            candidate_device = payload.compute_device.strip().lower()
            if candidate_device not in ("auto", "cpu"):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid compute_device: must be 'auto' or 'cpu'.",
                )
            selected_compute_device = candidate_device
        else:
            with ctx.lock:
                selected_compute_device = ctx.compute_device

        with ctx.lock:
            if ctx.scanning:
                raise HTTPException(status_code=409, detail="A scan is already in progress.")
            if payload.ignore_companion_pairs is not None:
                ignore_companion_pairs = bool(payload.ignore_companion_pairs)
            else:
                ignore_companion_pairs = bool(ctx.settings.get("ignore_raw_jpeg_pairs", False))
            if payload.protect_derivative_copies is not None:
                protect_derivative_copies = bool(payload.protect_derivative_copies)
            else:
                protect_derivative_copies = bool(
                    ctx.settings.get("protect_derivative_copies", False)
                )
            face_culling_enabled = bool(ctx.settings.get("face_culling_enabled", False))
            blink_ear_threshold = float(
                ctx.settings.get("blink_ear_threshold", DEFAULT_BLINK_EAR_THRESHOLD)
            )
            ctx.scanning = True
            ctx.status = "Starting scan..."
            ctx.progress = 0.0
            ctx.scan_started_at = time.monotonic()
            ctx.scan_elapsed_final = None
            ctx.mode = mode
            ctx.folders = valid_folders
            ctx.protected_folders = protected_folders
            ctx.query_image_path = norm_query_image
            ctx.query_image_meta = initial_query_meta
            ctx.keyword_search_info = None
            ctx.exclude_patterns = payload.exclude_patterns
            ctx.duplicates.clear()
            ctx.total_wasted_space = 0
            ctx.dashboard_stats = {"space_by_folder": {}, "space_by_type": {}, "cloned_folders": []}
            ctx.empty_folders = []
            ctx.health_issues = []
            ctx.error = None
            ctx.state.reset()
            ctx.cancel_event.clear()

        with ctx.lock:
            ctx.clutter_flags.clear()
        ctx.clear_thumb_caches()
        gc.collect()
        ctx.record_recent_folders(valid_folders)

        progress_q: queue.Queue = queue.Queue()
        date_after = _parse_min_date(payload.min_date)
        def _to_bytes(val: Any) -> int:
            if val is None or val == "":
                return 0
            if isinstance(val, (int, float)):
                return max(0, int(val))
            s = str(val).strip().upper()
            if not s:
                return 0
            import re
            m = re.match(r"^(\d+(?:\.\d+)?)\s*([KMGT]?B?)?$", s)
            if not m:
                return 0
            num = float(m.group(1))
            unit = (m.group(2) or "B").rstrip("B")
            mult = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}.get(unit, 1)
            return max(0, int(num * mult))

        backend = DuplicateFinderBackend(
            progress_queue=progress_q,
            cancel_event=ctx.cancel_event,
            scan_mode=mode,
            file_types=payload.file_types,
            similarity_threshold=payload.threshold,
            exact_hash_algo=payload.exact_algo,
            similar_hash_algo=payload.similar_algo,
            min_size=_to_bytes(payload.min_size),
            max_size=_to_bytes(payload.max_size),
            date_after=date_after,
            exclude_patterns=payload.exclude_patterns,
            ai_model=selected_ai_model,
            burst_mode=bool(payload.burst_mode),
            compute_device=selected_compute_device,
            ignore_companion_pairs=ignore_companion_pairs,
            protect_derivative_copies=protect_derivative_copies,
            face_culling_enabled=face_culling_enabled,
            blink_ear_threshold=blink_ear_threshold,
        )

        def _controller() -> None:
            if mode == "reverse":
                worker = threading.Thread(
                    target=backend.find_similar_to_image,
                    kwargs={
                        "query_image_path": norm_query_image,
                        "folders": valid_folders,
                        "algorithm": payload.similar_algo,
                        "threshold": payload.threshold,
                        "top_k": top_k,
                        "min_size": _to_bytes(payload.min_size),
                        "max_size": _to_bytes(payload.max_size) or None,
                        "exclude_patterns": payload.exclude_patterns,
                        "ai_model": selected_ai_model,
                        "compute_device": selected_compute_device,
                    },
                    daemon=True,
                    name="dupfinder-scan-worker",
                )
            elif mode == "keywords":
                with ctx.lock:
                    kw_clutter = dict(ctx.clutter_flags)
                worker = threading.Thread(
                    target=backend.find_by_keywords,
                    kwargs={
                        "query_text": cleaned_query_text,
                        "folders": valid_folders,
                        "sensitivity": keyword_sensitivity,
                        "top_k": top_k,
                        "min_size": _to_bytes(payload.min_size),
                        "max_size": _to_bytes(payload.max_size) or None,
                        "exclude_patterns": payload.exclude_patterns,
                        "compute_device": selected_compute_device,
                        "people_db_path": PEOPLE_DB,
                        "clutter_flags": kw_clutter,
                    },
                    daemon=True,
                    name="dupfinder-scan-worker",
                )
            elif mode == "highlights":
                active_adapter = ctx.get_active_catalog_adapter()
                hl_catalog_lookup = active_adapter.lookup if active_adapter is not None else None
                worker = threading.Thread(
                    target=backend.find_highlights,
                    kwargs={
                        "folders": valid_folders,
                        "count": max(1, min(500, int(payload.highlight_count or 25))),
                        "diversity": max(0.0, min(1.0, float(payload.highlight_diversity))),
                        "exclude_blinks": bool(payload.highlight_exclude_blinks),
                        "exclude_blurry": bool(payload.highlight_exclude_blurry),
                        "exclude_documents": bool(payload.highlight_exclude_documents),
                        "ai_model": payload.ai_model.strip() if (payload.ai_model and payload.ai_model.strip()) else None,
                        "compute_device": selected_compute_device,
                        "catalog_lookup": hl_catalog_lookup,
                    },
                    daemon=True,
                    name="dupfinder-scan-worker",
                )
            elif mode == "all_photos":
                active_adapter = ctx.get_active_catalog_adapter()
                ap_catalog_lookup = active_adapter.lookup if active_adapter is not None else None
                worker = threading.Thread(
                    target=backend.find_all_photos,
                    kwargs={
                        "folders": valid_folders,
                        "catalog_lookup": ap_catalog_lookup,
                    },
                    daemon=True,
                    name="dupfinder-scan-worker",
                )
            else:
                worker = threading.Thread(
                    target=backend.run_scan,
                    args=(valid_folders,),
                    daemon=True,
                    name="dupfinder-scan-worker",
                )
            worker.start()

            terminal_seen = False
            while not terminal_seen:
                try:
                    ev_type, ev_val = progress_q.get(timeout=0.25)
                except queue.Empty:
                    if not worker.is_alive():
                        break
                    continue

                if ev_type == "status":
                    with ctx.lock:
                        ctx.status = str(ev_val)
                    ctx.broadcast("status", {"status": str(ev_val)})
                elif ev_type == "progress":
                    val = float(ev_val)
                    with ctx.lock:
                        ctx.progress = val
                    elapsed_sec, eta_sec = ctx.compute_timing()
                    ctx.broadcast(
                        "progress",
                        {"progress": val, "elapsed_sec": elapsed_sec, "eta_sec": eta_sec},
                    )
                elif ev_type == "complete_duplicates":
                    dups, wasted, stats = ev_val
                    # Auto-match already-named people on newly scanned images (fast match-only pass)
                    with ctx.lock:
                        fi_enabled = bool(ctx.settings.get("face_identity_enabled", False))
                        fi_thresh = float(
                            ctx.settings.get("face_cluster_threshold", DEFAULT_FACE_CLUSTER_THRESHOLD)
                        )
                    if fi_enabled and dups and mode not in ("audio", "videos", "empty"):
                        try:
                            scan_img_paths = [
                                m["path"]
                                for ds in dups
                                for m in ds.get("metas", [])
                                if isinstance(m.get("path"), str)
                                and m["path"].lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)
                            ]
                            if scan_img_paths:
                                match_known_people_for_files(
                                    scan_img_paths,
                                    threshold=fi_thresh,
                                    db_path=PEOPLE_DB,
                                    cancel_event=getattr(backend, "cancel_event", None),
                                )
                        except Exception as e:
                            logger.debug("Auto-match known people skipped: %s", e)
                    health_issues = list(getattr(backend, "health_issues", []))
                    q_meta_raw = getattr(backend, "query_image_meta", None)
                    q_info_out: Optional[dict[str, Any]] = None
                    if mode == "reverse" and isinstance(q_meta_raw, dict) and q_meta_raw.get("path"):
                        q_res = q_meta_raw.get("resolution")
                        q_res_list = (
                            [int(q_res[0]), int(q_res[1])]
                            if isinstance(q_res, (tuple, list)) and len(q_res) == 2
                            else None
                        )
                        q_info_out = {
                            "path": q_meta_raw["path"],
                            "name": os.path.basename(q_meta_raw["path"]),
                            "size": int(q_meta_raw.get("size", 0)),
                            "resolution": q_res_list,
                        }
                    kw_info_raw = getattr(backend, "keyword_search_info", None)
                    kw_info_out = dict(kw_info_raw) if (mode == "keywords" and isinstance(kw_info_raw, dict)) else None
                    with ctx.lock:
                        ctx.duplicates = dups
                        ctx.total_wasted_space = wasted
                        ctx.dashboard_stats = stats
                        ctx.health_issues = health_issues
                        if q_info_out is not None:
                            ctx.query_image_meta = q_info_out
                        if kw_info_out is not None:
                            ctx.keyword_search_info = kw_info_out
                        ctx.progress = 1.0
                        if mode == "reverse":
                            match_count = max(0, len(dups[0].get("metas", [])) - 1) if dups else 0
                            ctx.status = f"Found {match_count} similar images"
                        elif mode == "keywords":
                            match_count = len(dups[0].get("metas", [])) if dups else 0
                            ctx.status = f"Found {match_count} matching photos"
                        elif mode == "highlights":
                            hl_count = len(dups[0].get("metas", [])) if dups else 0
                            ctx.status = f"Selected {hl_count} highlights"
                        elif mode == "all_photos":
                            ap_count = len(dups[0].get("metas", [])) if dups else 0
                            ctx.status = f"Loaded {ap_count} photos"
                        else:
                            ctx.status = f"Found {len(dups)} duplicate sets"
                        ctx.scanning = False
                        if ctx.scan_started_at is not None:
                            ctx.scan_elapsed_final = round(max(0.0, time.monotonic() - ctx.scan_started_at), 2)
                    ctx.save_session()
                    ctx.broadcast(
                        "complete",
                        {
                            "mode": mode,
                            "total_sets": len(dups),
                            "total_wasted_space": wasted,
                            "health_issue_count": len(health_issues),
                        },
                    )
                    terminal_seen = True
                elif ev_type == "complete_empty":
                    health_issues = list(getattr(backend, "health_issues", []))
                    with ctx.lock:
                        ctx.empty_folders = list(ev_val)
                        ctx.health_issues = health_issues
                        ctx.progress = 1.0
                        ctx.status = f"Found {len(ev_val)} empty folders"
                        ctx.scanning = False
                        if ctx.scan_started_at is not None:
                            ctx.scan_elapsed_final = round(max(0.0, time.monotonic() - ctx.scan_started_at), 2)
                    ctx.save_session()
                    ctx.broadcast(
                        "complete",
                        {
                            "mode": "empty",
                            "empty_count": len(ev_val),
                            "health_issue_count": len(health_issues),
                        },
                    )
                    terminal_seen = True
                elif ev_type == "cancelled":
                    health_issues = list(getattr(backend, "health_issues", []))
                    with ctx.lock:
                        ctx.health_issues = health_issues
                        ctx.status = "Scan cancelled"
                        ctx.scanning = False
                        if ctx.scan_started_at is not None:
                            ctx.scan_elapsed_final = round(max(0.0, time.monotonic() - ctx.scan_started_at), 2)
                    ctx.broadcast("cancelled", {"status": "Scan cancelled"})
                    terminal_seen = True
                elif ev_type == "error":
                    health_issues = list(getattr(backend, "health_issues", []))
                    with ctx.lock:
                        ctx.health_issues = health_issues
                        ctx.error = str(ev_val)
                        ctx.status = f"Error: {ev_val}"
                        ctx.scanning = False
                        if ctx.scan_started_at is not None:
                            ctx.scan_elapsed_final = round(max(0.0, time.monotonic() - ctx.scan_started_at), 2)
                    ctx.broadcast("error", {"error": str(ev_val)})
                    terminal_seen = True

            worker.join(timeout=2.0)
            with ctx.lock:
                if ctx.scanning:
                    ctx.scanning = False
                    if not terminal_seen:
                        ctx.status = "Scan stopped"

        ctx.scan_thread = threading.Thread(
            target=_controller, daemon=True, name="dupfinder-scan-controller"
        )
        ctx.scan_thread.start()
        return {"started": True}

    @app.post("/api/scan/cancel")
    def cancel_scan() -> dict[str, bool]:
        ctx.cancel_event.set()
        return {"cancelled": True}

    @app.get("/api/scan/status")
    @app.get("/api/status")
    def scan_status() -> dict[str, Any]:
        active_sets, total_wasted, _, active_empty = ctx.build_active_sets()
        elapsed_sec, eta_sec = ctx.compute_timing()
        can_undo = ctx.state.can_undo()
        can_redo = ctx.state.can_redo()
        undo_label = ctx.state.undo_label
        redo_label = ctx.state.redo_label
        with ctx.lock:
            return {
                "scanning": ctx.scanning,
                "status": ctx.status,
                "progress": ctx.progress,
                "elapsed_sec": elapsed_sec,
                "eta_sec": eta_sec,
                "mode": ctx.mode,
                "total_sets": len(active_sets),
                "total_wasted_space": total_wasted,
                "empty_count": len(active_empty),
                "health_issue_count": len(ctx.health_issues),
                "can_undo": can_undo,
                "can_redo": can_redo,
                "undo_label": undo_label,
                "redo_label": redo_label,
                "error": ctx.error,
            }

    @app.get("/api/dashboard")
    def get_dashboard() -> dict[str, Any]:
        active_sets, total_wasted, stats, active_empty = ctx.build_active_sets()
        with ctx.lock:
            mode = ctx.mode
            health_issues = list(ctx.health_issues)
        return {
            "mode": mode,
            "total_sets": len(active_sets),
            "total_wasted_space": total_wasted,
            "empty_count": len(active_empty),
            "dashboard_stats": stats,
            "space_by_folder": stats.get("space_by_folder", {}),
            "space_by_type": stats.get("space_by_type", {}),
            "cloned_folders": stats.get("cloned_folders", []),
            "health_issues": health_issues,
            "health_issue_count": len(health_issues),
        }

    @app.get("/api/scan/events")
    async def scan_events(request: Request) -> StreamingResponse:
        sub_q = ctx.subscribe_sse()

        async def event_generator():
            idle_ticks = 0
            try:
                while not ctx.is_closing():
                    if await request.is_disconnected():
                        break
                    try:
                        ev_type, ev_data = await asyncio.to_thread(sub_q.get, True, 1.0)
                        if ev_type == "shutdown" or ctx.is_closing():
                            break
                        idle_ticks = 0
                        payload = {"type": ev_type, **(ev_data if isinstance(ev_data, dict) else {})}
                        yield f"data: {json.dumps(payload)}\n\n"
                    except queue.Empty:
                        idle_ticks += 1
                        if idle_ticks >= 15:
                            idle_ticks = 0
                            yield f"data: {json.dumps({'type': 'heartbeat', 'ts': time.time()})}\n\n"
            finally:
                ctx.unsubscribe_sse(sub_q)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # -- Results ------------------------------------------------------------

    @app.get("/api/results")
    def get_results(
        q: str = Query(default=""),
        sort: str = Query(default="default"),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=50, ge=1, le=5000),
        all: bool = Query(default=False),
    ) -> dict[str, Any]:
        active_sets, total_wasted, stats, active_empty = ctx.build_active_sets(q=q, sort=sort)
        total_sets = len(active_sets)
        if all:
            safe_page = 1
            total_pages = 1
            effective_page_size = max(1, total_sets)
            result_sets = active_sets
        else:
            total_pages = max(1, (total_sets + page_size - 1) // page_size)
            safe_page = min(page, total_pages)
            effective_page_size = page_size
            start = (safe_page - 1) * page_size
            end = start + page_size
            result_sets = active_sets[start:end]

        with ctx.lock:
            mode = ctx.mode
            health_issues = list(ctx.health_issues)
            query_image = (
                dict(ctx.query_image_meta)
                if mode == "reverse" and isinstance(ctx.query_image_meta, dict)
                else None
            )
            keyword_search = (
                dict(ctx.keyword_search_info)
                if mode == "keywords" and isinstance(ctx.keyword_search_info, dict)
                else None
            )

        res_payload: dict[str, Any] = {
            "mode": mode,
            "page": safe_page,
            "page_size": effective_page_size,
            "total_sets": total_sets,
            "total_pages": total_pages,
            "total_wasted_space": total_wasted,
            "dashboard_stats": stats,
            "sets": result_sets,
            "empty_folders": active_empty,
            "health_issues": health_issues,
            "health_issue_count": len(health_issues),
        }
        if mode == "reverse":
            res_payload["query_image"] = query_image
        if mode == "keywords":
            res_payload["keyword_search"] = keyword_search
        return res_payload

    # -- Thumbnails & High-Res Image Preview --------------------------------

    def _try_catalog_preview_jpeg(path: str, max_dim: int, quality: int = 84) -> Optional[bytes]:
        with ctx.lock:
            show_edited = bool(ctx.settings.get("show_catalog_edited_previews", True))
        if not show_edited:
            return None
        adapter = ctx.get_active_catalog_adapter(refresh=False)
        if adapter is None:
            return None
        resolved = resolve_catalog_edited_preview(
            adapter, path, target_size=max_dim, enabled=True
        )
        if resolved is None:
            return None
        raw_jpeg, _provider = resolved
        try:
            with Image.open(BytesIO(raw_jpeg)) as img:
                if img.mode != "RGB":
                    img = img.convert("RGB")
                if max(img.size) <= max_dim:
                    return raw_jpeg
                img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS, reducing_gap=2.0)
                return _encode_jpeg_bytes(img, quality=quality)
        except Exception:
            return raw_jpeg

    def _get_preview_cache_context() -> tuple[bool, str]:
        with ctx.lock:
            show_edited = bool(ctx.settings.get("show_catalog_edited_previews", True))
            raw_prov = str(ctx.settings.get("catalog_provider") or "lightroom").strip().lower()
        cat_provider = raw_prov if raw_prov in _VALID_CATALOG_PROVIDERS else "lightroom"
        adapter = ctx.get_active_catalog_adapter(refresh=False)
        active_prov = (
            str(getattr(adapter, "provider", "") or cat_provider).strip().lower()
            if adapter is not None
            else cat_provider
        )
        if active_prov not in _VALID_CATALOG_PROVIDERS:
            active_prov = cat_provider
        cat_sig = f"{active_prov}{1 if adapter is not None else 0}"
        return show_edited, cat_sig

    def _stat_regular_file_or_404(target_path: str) -> os.stat_result:
        if not target_path:
            raise HTTPException(status_code=404, detail="File not found")
        try:
            st = os.stat(win_long_path(target_path))
        except (OSError, ValueError):
            raise HTTPException(status_code=404, detail="File not found")
        if not stat.S_ISREG(st.st_mode):
            raise HTTPException(status_code=404, detail="File not found")
        return st

    def _etag_matches(inm_header: Optional[str], etag: str) -> bool:
        if not inm_header:
            return False
        raw = inm_header.strip()
        if raw == "*" or raw == etag:
            return True
        target_opaque = etag[2:] if etag.startswith("W/") else etag
        for token in raw.split(","):
            tok = token.strip()
            if tok == etag or tok == "*":
                return True
            tok_opaque = tok[2:] if tok.startswith("W/") else tok
            if tok_opaque == target_opaque:
                return True
        return False

    @app.get("/api/thumbnail")
    async def get_thumbnail(
        request: Request,
        path: str = Query(...),
        size: int = Query(default=96, ge=16, le=512),
    ) -> Response:
        _require_allowed_path(path, allow_vault=True, allow_reference=True)
        try:
            st = _stat_regular_file_or_404(path)
        except HTTPException as exc:
            if exc.status_code == 404 and ctx.offline_thumb_cache.max_bytes > 0:
                offline_webp = await asyncio.to_thread(ctx.offline_thumb_cache.get_bytes, path)
                if offline_webp is not None:
                    return Response(
                        content=offline_webp,
                        media_type="image/webp",
                        headers={
                            "Cache-Control": "private, max-age=300",
                            "X-GlassBox-Thumb-Source": "offline-disk-cache",
                        },
                    )
            raise
        mtime_ns = int(st.st_mtime_ns)
        file_size = int(st.st_size)
        show_edited, cat_sig = _get_preview_cache_context()
        etag = f'W/"{mtime_ns:x}-{file_size:x}-{size}-{int(show_edited)}{cat_sig}"'
        resp_headers = {"ETag": etag, "Cache-Control": "public, max-age=3600"}

        if _etag_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=resp_headers)

        cache_key = (os.path.normcase(path), size, mtime_ns, file_size, show_edited, cat_sig)
        cached_bytes = ctx.get_thumb_bytes(cache_key)
        if cached_bytes is not None:
            return Response(
                content=cached_bytes,
                media_type="image/jpeg",
                headers=resp_headers,
            )

        if show_edited and cat_sig.endswith("1"):
            edited_preview = await asyncio.to_thread(_try_catalog_preview_jpeg, path, size, 82)
            if edited_preview is not None:
                ctx.put_thumb_bytes(cache_key, edited_preview)
                if size >= 160 and ctx.offline_thumb_cache.max_bytes > 0:
                    await asyncio.to_thread(
                        ctx.offline_thumb_cache.put_from_jpeg_bytes,
                        path,
                        edited_preview,
                        src_mtime_ns=mtime_ns,
                    )
                return Response(
                    content=edited_preview,
                    media_type="image/jpeg",
                    headers=resp_headers,
                )

        pil_img = ctx.thumbnail_loader.get_cached(path, (size, size))
        if pil_img is None:
            done_event = threading.Event()
            holder: list[Optional[Image.Image]] = [None]

            def _cb(_p: str, _s: tuple[int, int], img: Optional[Image.Image]) -> None:
                holder[0] = img
                done_event.set()

            ctx.thumbnail_loader.request(path, (size, size), _cb)
            await asyncio.to_thread(done_event.wait, 30.0)
            pil_img = holder[0]

        if pil_img is None:
            raise HTTPException(status_code=404, detail="Thumbnail unavailable")

        if size >= 160 and ctx.offline_thumb_cache.max_bytes > 0:
            await asyncio.to_thread(
                ctx.offline_thumb_cache.put_from_pil,
                path,
                pil_img,
                src_mtime_ns=mtime_ns,
            )

        jpeg_bytes = await asyncio.to_thread(_encode_jpeg_bytes, pil_img, 82)
        ctx.put_thumb_bytes(cache_key, jpeg_bytes)
        return Response(
            content=jpeg_bytes,
            media_type="image/jpeg",
            headers=resp_headers,
        )

    @app.get("/api/image")
    async def get_image(
        request: Request,
        path: str = Query(...),
        max_dim: int = Query(default=1400, ge=64, le=4096),
        raw_preview: bool = Query(default=False),
    ) -> Response:
        _require_allowed_path(path, allow_vault=True, allow_reference=True)
        try:
            st = _stat_regular_file_or_404(path)
        except HTTPException as exc:
            if exc.status_code == 404 and ctx.offline_thumb_cache.max_bytes > 0:
                offline_webp = await asyncio.to_thread(ctx.offline_thumb_cache.get_bytes, path)
                if offline_webp is not None:
                    return Response(
                        content=offline_webp,
                        media_type="image/webp",
                        headers={
                            "Cache-Control": "private, max-age=300",
                            "X-GlassBox-Thumb-Source": "offline-disk-cache",
                        },
                    )
            raise
        mtime_ns = int(st.st_mtime_ns)
        file_size = int(st.st_size)
        if raw_preview:
            eff_show_edited, eff_cat_sig = False, ""
            mode_tag = "raw"
        else:
            eff_show_edited, eff_cat_sig = _get_preview_cache_context()
            mode_tag = "ed"
        etag = f'W/"{mtime_ns:x}-{file_size:x}-{max_dim}-{int(eff_show_edited)}{eff_cat_sig}-{mode_tag}"'
        resp_headers = {"ETag": etag, "Cache-Control": "public, max-age=3600"}

        if _etag_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=resp_headers)

        cache_key = (os.path.normcase(path), max_dim, mtime_ns, file_size, eff_show_edited, eff_cat_sig)
        cached_bytes = ctx.get_preview_bytes(cache_key)
        if cached_bytes is not None:
            return Response(
                content=cached_bytes,
                media_type="image/jpeg",
                headers=resp_headers,
            )

        def _render() -> Optional[bytes]:
            if not raw_preview and eff_show_edited and eff_cat_sig.endswith("1"):
                edited_preview = _try_catalog_preview_jpeg(path, max_dim, 88)
                if edited_preview is not None:
                    return edited_preview
            try:
                if path.lower().endswith(SUPPORTED_VIDEO_EXTENSIONS):
                    frame = extract_video_thumbnail(path, (max_dim, max_dim))
                    if frame is None:
                        return None
                    return _encode_jpeg_bytes(frame, quality=88)
                with open_image_safe(win_long_path(path), max_dim=max_dim) as img:
                    exif = img.getexif()
                    orientation = int(exif.get(274, 1) or 1) if exif else 1
                    if img.format == "JPEG":
                        try:
                            img.draft("RGB", (max_dim * 2, max_dim * 2))
                        except Exception:
                            pass
                    img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS, reducing_gap=2.0)
                    if orientation != 1:
                        img = ImageOps.exif_transpose(img)
                    return _encode_jpeg_bytes(img, quality=88)
            except Exception as e:
                logger.debug("Failed to load preview image %s: %s", path, e)
                return None

        jpeg_bytes = await asyncio.to_thread(_render)
        if jpeg_bytes is None:
            raise HTTPException(status_code=404, detail="Image could not be decoded")

        ctx.put_preview_bytes(cache_key, jpeg_bytes)
        return Response(
            content=jpeg_bytes,
            media_type="image/jpeg",
            headers=resp_headers,
        )

    @app.get("/api/exif")
    async def get_exif(path: str = Query(...)) -> dict[str, Any]:
        _require_allowed_path(path, allow_vault=True, allow_reference=True)
        if not path or not os.path.isfile(win_long_path(path)):
            raise HTTPException(status_code=404, detail="File not found")
        with ctx.lock:
            naming = normalize_xmp_naming(ctx.settings.get("xmp_sidecar_naming", "filename"))

        def _read_exif_and_xmp() -> dict[str, Any]:
            summary = extract_exif_summary(path)
            try:
                summary["xmp_tags"] = read_xmp_tags(path, use_cache=False, preferred_naming=naming)
            except Exception:
                summary["xmp_tags"] = []
            try:
                xmeta = read_xmp_metadata(path, preferred_naming=naming)
                summary["xmp_rating"] = xmeta.get("rating")
                summary["xmp_label"] = str(xmeta.get("label") or "")
                summary["xmp_title"] = str(xmeta.get("title") or "")
                summary["xmp_description"] = str(xmeta.get("description") or "")
            except Exception:
                summary["xmp_rating"] = None
                summary["xmp_label"] = ""
                summary["xmp_title"] = ""
                summary["xmp_description"] = ""
            try:
                edit_meta = _resolve_catalog_and_xmp_edit_meta(ctx, path, naming=naming)
            except Exception:
                edit_meta = {}
            summary["lr_edited"] = bool(edit_meta.get("lr_edited", False))
            summary["xmp_edited"] = bool(edit_meta.get("xmp_edited", False))
            summary["edit_source"] = str(edit_meta.get("edit_source") or "")
            summary["lr_pick"] = int(edit_meta.get("lr_pick", 0) or 0)
            summary["catalog_provider"] = str(edit_meta.get("catalog_provider") or "")
            return summary

        return await asyncio.to_thread(_read_exif_and_xmp)

    @app.get("/api/media")
    def get_media(path: str = Query(...)) -> FileResponse:
        _require_allowed_path(path, allow_vault=True)
        if not path or not path.lower().endswith(_SUPPORTED_MEDIA_EXTENSIONS):
            raise HTTPException(status_code=400, detail="Unsupported media file extension")
        if not os.path.isfile(path):
            raise HTTPException(status_code=404, detail="File not found")
        return FileResponse(path)

    # -- Ignored Sets Whitelist ---------------------------------------------

    @app.post("/api/sets/ignore")
    def ignore_set(payload: IgnoreSetRequest) -> dict[str, Any]:
        paths = [p for p in payload.paths if isinstance(p, str) and p.strip()]
        if not paths:
            raise HTTPException(status_code=400, detail="At least one path is required.")
        for p in paths:
            _require_allowed_path(p, allow_vault=False)
        cache = get_hash_cache()
        cache.add_ignored_set(paths)
        return {"ok": True, "ignored_count": cache.get_ignored_count()}

    @app.get("/api/sets/ignored/stats")
    def get_ignored_sets_stats() -> dict[str, int]:
        return {"ignored_count": get_hash_cache().get_ignored_count()}

    @app.delete("/api/sets/ignored")
    def clear_ignored_sets() -> dict[str, Any]:
        removed = get_hash_cache().clear_ignored_sets()
        return {"ok": True, "removed": removed}

    # -- Scan Profiles CRUD -------------------------------------------------

    @app.get("/api/profiles")
    def list_profiles() -> dict[str, list[dict[str, Any]]]:
        profiles: list[dict[str, Any]] = []
        if os.path.isdir(PROFILES_DIR):
            for fname in sorted(os.listdir(PROFILES_DIR)):
                if not fname.endswith(".json"):
                    continue
                stem = fname[:-5]
                if not _PROFILE_NAME_RE.fullmatch(stem):
                    continue
                fpath = os.path.join(PROFILES_DIR, fname)
                try:
                    with open(fpath, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, dict):
                        data.setdefault("name", stem)
                        data.setdefault("protected_folders", [])
                        data.setdefault("burst_mode", False)
                        profiles.append(data)
                except (OSError, json.JSONDecodeError) as e:
                    logger.warning("Skipping invalid profile %s: %s", fname, e)
        return {"profiles": profiles}

    @app.post("/api/profiles")
    def save_profile(payload: ProfileSaveRequest) -> dict[str, Any]:
        safe_name = _sanitize_profile_name(payload.name)
        os.makedirs(PROFILES_DIR, exist_ok=True)
        profile_data = {
            "name": safe_name,
            "folders": [os.path.normpath(f.strip()) for f in payload.folders if f and f.strip()],
            "protected_folders": [
                os.path.normpath(f.strip()) for f in payload.protected_folders if f and f.strip()
            ],
            "mode": payload.mode if payload.mode in ("exact", "similar", "empty", "videos", "audio") else "exact",
            "exact_algo": payload.exact_algo,
            "similar_algo": payload.similar_algo,
            "threshold": max(0, min(20, int(payload.threshold))),
            "exclude_patterns": payload.exclude_patterns or "",
            "burst_mode": bool(payload.burst_mode),
        }
        target_path = os.path.join(PROFILES_DIR, f"{safe_name}.json")
        tmp_path = f"{target_path}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(profile_data, f, indent=2)
            os.replace(tmp_path, target_path)
        except OSError as e:
            logger.error("Failed to save profile %s: %s", safe_name, e)
            raise HTTPException(status_code=500, detail="Failed to save profile")
        return {"ok": True, "profile": profile_data}

    @app.delete("/api/profiles/{name}")
    def delete_profile(name: str) -> dict[str, Any]:
        safe_name = _sanitize_profile_name(name)
        target_path = os.path.join(PROFILES_DIR, f"{safe_name}.json")
        if not os.path.isfile(target_path):
            raise HTTPException(status_code=404, detail="Profile not found")
        try:
            os.remove(target_path)
        except OSError as e:
            logger.error("Failed to delete profile %s: %s", safe_name, e)
            raise HTTPException(status_code=500, detail="Failed to delete profile")
        return {"ok": True, "deleted": safe_name}

    # -- File Actions & Undo/Redo -------------------------------------------

    def _make_action_progress_cb(action_label: str) -> Callable[[int, int, str], None]:
        def _cb(done: int, total: int, filename: str) -> None:
            ctx.broadcast(
                "action_progress",
                {
                    "action": action_label,
                    "done": done,
                    "total": total,
                    "pct": round(done / max(1, total) * 100.0, 1),
                    "file": filename,
                },
            )

        return _cb

    @app.post("/api/actions/process")
    def process_files(payload: ProcessActionRequest) -> dict[str, Any]:
        if payload.mode not in ("trash", "quarantine", "vault"):
            raise HTTPException(status_code=400, detail=f"Unsupported mode: {payload.mode}")
        if payload.mode == "quarantine" and not payload.quarantine_path:
            raise HTTPException(status_code=400, detail="quarantine_path is required for quarantine mode")
        if payload.quarantine_path and not _is_valid_quarantine_path(payload.quarantine_path):
            raise HTTPException(
                status_code=400,
                detail="Invalid quarantine_path: '..' path segments are not allowed.",
            )

        unique_paths = set(payload.paths)
        for p in unique_paths:
            _require_allowed_path(p, allow_vault=False)
            if ctx.is_path_protected(p):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot modify file inside a protected reference folder",
                )
        if not unique_paths:
            return {
                "processed": 0,
                "requested": 0,
                "can_undo": ctx.state.can_undo(),
                "can_redo": ctx.state.can_redo(),
                "undo_label": ctx.state.undo_label,
                "redo_label": ctx.state.redo_label,
                "error": None,
            }

        if payload.preserve_earliest_date:
            active_sets, _, _, _ = ctx.build_active_sets()
            for s in active_sets:
                metas = s.get("metas", [])
                if not any(m["path"] in unique_paths for m in metas):
                    continue
                kept = [m for m in metas if m["path"] not in unique_paths]
                if not kept:
                    continue
                best_meta = next((m for m in kept if m.get("is_best")), kept[0])
                _rescue_earliest_mtime(
                    best_meta["path"],
                    [m["path"] for m in metas],
                    is_protected=bool(best_meta.get("is_protected")),
                )

        with ctx.lock:
            pair_raw_jpeg = bool(ctx.settings.get("pair_raw_jpeg", False))
            sync_xmp = (
                bool(payload.sync_xmp)
                if payload.sync_xmp is not None
                else bool(ctx.settings.get("sync_xmp_sidecars", False))
            )
            sidecar_extensions = ctx.settings.get("sidecar_extensions")
            if sidecar_extensions is not None:
                sidecar_extensions = list(sidecar_extensions)

        if pair_raw_jpeg:
            expanded_paths = expand_paths_with_pairs(
                list(unique_paths),
                enabled=True,
                allowed_fn=lambda p: (
                    ctx.is_path_allowed(p, allow_vault=False, allow_reference=False)
                    and not ctx.is_path_protected(p)
                ),
            )
            unique_paths = set(expanded_paths)

        action_label = payload.mode
        total_items = len(unique_paths)
        cmd = MoveFilesCommand(
            app_state=ctx.state,
            file_paths=unique_paths,
            mode=payload.mode,
            quarantine_path=payload.quarantine_path,
            vault_view=None,
            progress_cb=_make_action_progress_cb(action_label),
            sync_xmp=sync_xmp,
            sidecar_extensions=sidecar_extensions,
        )
        # System Recycle Bin (send2trash) cannot be programmatically restored,
        # so only reversible moves (vault/quarantine) are pushed onto the undo stack.
        if payload.mode == "trash":
            ok = cmd.execute()
        else:
            ok = ctx.state.execute_command(cmd)
        ctx.broadcast("action_complete", {"action": action_label, "total": total_items})
        if ok:
            ctx.save_session()
            if payload.quarantine_path and payload.quarantine_path.strip():
                with ctx.lock:
                    ctx.settings["quarantine_path"] = payload.quarantine_path.strip()
                ctx._save_settings()
        return {
            "processed": len(cmd._move_map),
            "requested": len(unique_paths),
            "undoable": payload.mode != "trash",
            "can_undo": ctx.state.can_undo(),
            "can_redo": ctx.state.can_redo(),
            "undo_label": ctx.state.undo_label,
            "redo_label": ctx.state.redo_label,
            "error": None if ok else "Failed to execute move command",
        }

    @app.post("/api/actions/hardlink")
    def hardlink_files(payload: HardlinkActionRequest) -> dict[str, Any]:
        with ctx.lock:
            current_mode = ctx.mode
        if current_mode != "exact":
            raise HTTPException(
                status_code=400,
                detail="Hardlink deduplication is only allowed in exact duplicate mode.",
            )

        selected_paths = set(payload.paths)
        for p in selected_paths:
            _require_allowed_path(p, allow_vault=False)
            if ctx.is_path_protected(p):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot modify file inside a protected reference folder",
                )

        if not selected_paths:
            return {
                "linked": 0,
                "skipped": 0,
                "bytes_saved": 0,
                "can_undo": ctx.state.can_undo(),
                "can_redo": ctx.state.can_redo(),
                "undo_label": ctx.state.undo_label,
                "redo_label": ctx.state.redo_label,
                "warnings": [],
            }

        active_sets, _, _, _ = ctx.build_active_sets()
        replacements: dict[str, str] = {}
        pre_skipped = 0
        warnings: list[str] = []

        for s in active_sets:
            metas = s.get("metas", [])
            set_selected = [m for m in metas if m["path"] in selected_paths]
            if not set_selected:
                continue
            unselected = [m for m in metas if m["path"] not in selected_paths]
            if not unselected:
                pre_skipped += len(set_selected)
                warnings.append(
                    f"Skipped set #{s['id']}: all files selected (at least one file must be kept)."
                )
                continue
            keep_meta = next(
                (m for m in unselected if m.get("is_protected") and m.get("is_best")),
                next(
                    (m for m in unselected if m.get("is_protected")),
                    next((m for m in unselected if m.get("is_best")), unselected[0]),
                ),
            )
            for dup_meta in set_selected:
                replacements[dup_meta["path"]] = keep_meta["path"]

        if not replacements:
            return {
                "linked": 0,
                "skipped": pre_skipped,
                "bytes_saved": 0,
                "can_undo": ctx.state.can_undo(),
                "can_redo": ctx.state.can_redo(),
                "undo_label": ctx.state.undo_label,
                "redo_label": ctx.state.redo_label,
                "warnings": warnings,
            }

        action_label = "hardlink"
        total_items = len(replacements)
        cmd = ReplaceWithHardlinkCommand(
            app_state=ctx.state,
            replacements=replacements,
            progress_cb=_make_action_progress_cb(action_label),
        )
        ok = ctx.state.execute_command(cmd)
        ctx.broadcast("action_complete", {"action": action_label, "total": total_items})
        if ok:
            ctx.save_session()

        return {
            "linked": len(cmd._linked_map),
            "skipped": pre_skipped + cmd.skipped,
            "bytes_saved": cmd.bytes_saved,
            "can_undo": ctx.state.can_undo(),
            "can_redo": ctx.state.can_redo(),
            "undo_label": ctx.state.undo_label,
            "redo_label": ctx.state.redo_label,
            "warnings": warnings + cmd.warnings,
        }

    @app.post("/api/actions/consolidate")
    def consolidate_best(payload: ConsolidateRequest) -> dict[str, Any]:
        if payload.action not in ("copy_best", "move_best_vault_dupes"):
            raise HTTPException(
                status_code=400,
                detail="action must be 'copy_best' or 'move_best_vault_dupes'",
            )

        raw_target = payload.target_dir.strip() if isinstance(payload.target_dir, str) else ""
        if not raw_target:
            raise HTTPException(status_code=400, detail="target_dir must be a non-empty absolute path")
        parts = re.split(r"[\\/]+", raw_target)
        if ".." in parts or not os.path.isabs(raw_target):
            raise HTTPException(
                status_code=400,
                detail="target_dir must be a valid absolute path without '..' components",
            )
        norm_target = os.path.normpath(raw_target)

        active_sets, _, _, _ = ctx.build_active_sets()
        plan: list[dict[str, Any]] = []
        protected_skipped = 0
        dupes_to_vault = 0
        bytes_to_save = 0

        for s in active_sets:
            metas = s.get("metas", [])
            if not metas:
                continue
            best_idx = int(s.get("best_index", 0))
            if best_idx < 0 or best_idx >= len(metas):
                best_idx = 0
            best = metas[best_idx]
            dupes = [
                m for i, m in enumerate(metas)
                if i != best_idx and not m.get("is_protected")
            ]
            protected_skipped += sum(
                1 for i, m in enumerate(metas)
                if i != best_idx and m.get("is_protected")
            )
            plan.append(
                {
                    "best_path": best["path"],
                    "best_protected": bool(best.get("is_protected")),
                    "dupe_paths": [m["path"] for m in dupes],
                    "all_paths": [m["path"] for m in metas],
                }
            )
            if payload.action == "move_best_vault_dupes":
                dupes_to_vault += len(dupes)
                bytes_to_save += sum(int(m.get("size", 0)) for m in dupes)

        if payload.dry_run:
            reserved: set[str] = set()
            sample_destinations: list[str] = []
            for item in plan[:5]:
                sample_destinations.append(
                    _resolve_consolidate_dest(
                        norm_target,
                        item["best_path"],
                        organize_by_date=payload.organize_by_date,
                        reserved=reserved,
                    )
                )
            return {
                "dry_run": True,
                "sets_count": len(plan),
                "best_count": len(plan),
                "dupes_to_vault": dupes_to_vault,
                "protected_skipped": protected_skipped,
                "bytes_to_save": bytes_to_save,
                "sample_destinations": sample_destinations,
            }

        if not plan:
            return {
                "dry_run": False,
                "consolidated": 0,
                "vaulted": 0,
                "protected_skipped": protected_skipped,
                "bytes_saved": 0,
                "target_dir": norm_target,
                "can_undo": ctx.state.can_undo(),
                "can_redo": ctx.state.can_redo(),
                "undo_label": ctx.state.undo_label,
                "redo_label": ctx.state.redo_label,
            }

        if payload.preserve_earliest_date:
            for item in plan:
                if not item.get("best_protected"):
                    _rescue_earliest_mtime(
                        item["best_path"],
                        item.get("all_paths") or [item["best_path"], *item.get("dupe_paths", [])],
                        is_protected=False,
                    )

        action_label = "consolidate"
        total_items = (
            sum(1 + len(item.get("dupe_paths") or []) for item in plan)
            if payload.action == "move_best_vault_dupes"
            else len(plan)
        )
        with ctx.lock:
            sync_xmp = (
                bool(payload.sync_xmp)
                if payload.sync_xmp is not None
                else bool(ctx.settings.get("sync_xmp_sidecars", False))
            )
            sidecar_extensions = ctx.settings.get("sidecar_extensions")
            if sidecar_extensions is not None:
                sidecar_extensions = list(sidecar_extensions)
        cmd = ConsolidateBestCommand(
            app_state=ctx.state,
            plan=plan,
            target_dir=norm_target,
            action=payload.action,
            organize_by_date=payload.organize_by_date,
            progress_cb=_make_action_progress_cb(action_label),
            sync_xmp=sync_xmp,
            sidecar_extensions=sidecar_extensions,
        )
        ok = ctx.state.execute_command(cmd)
        ctx.broadcast("action_complete", {"action": action_label, "total": total_items})
        if ok:
            ctx.save_session()

        return {
            "dry_run": False,
            "consolidated": cmd.consolidated_count,
            "vaulted": cmd.vaulted_count,
            "protected_skipped": protected_skipped,
            "bytes_saved": cmd.bytes_saved,
            "target_dir": norm_target,
            "can_undo": ctx.state.can_undo(),
            "can_redo": ctx.state.can_redo(),
            "undo_label": ctx.state.undo_label,
            "redo_label": ctx.state.redo_label,
        }

    @app.post("/api/actions/copy-to-folder")
    def copy_to_folder(payload: CopyToFolderRequest) -> dict[str, Any]:
        raw_target = payload.target_dir.strip() if isinstance(payload.target_dir, str) else ""
        if not raw_target or "\x00" in raw_target:
            raise HTTPException(
                status_code=400,
                detail="target_dir must be a non-empty path without null bytes",
            )
        if ".." in re.split(r"[\\/]+", raw_target):
            raise HTTPException(
                status_code=400,
                detail="target_dir must not contain '..' path segments",
            )

        clean_paths: list[str] = []
        seen: set[str] = set()
        for raw in payload.paths or []:
            if not isinstance(raw, str) or not raw.strip():
                continue
            p = raw.strip()
            _require_allowed_path(p, allow_vault=False, allow_reference=True)
            key = os.path.normcase(os.path.normpath(p))
            if key not in seen:
                seen.add(key)
                clean_paths.append(p)

        if not clean_paths:
            raise HTTPException(
                status_code=400,
                detail="paths must contain at least one non-empty file path",
            )

        norm_target = os.path.normpath(raw_target)
        with ctx.lock:
            pair_raw_jpeg = bool(ctx.settings.get("pair_raw_jpeg", False))
            sync_xmp = (
                bool(payload.sync_xmp)
                if payload.sync_xmp is not None
                else bool(ctx.settings.get("sync_xmp_sidecars", False))
            )
            raw_exts = ctx.settings.get("sidecar_extensions")
            sidecar_extensions = tuple(raw_exts) if raw_exts is not None else None

        if pair_raw_jpeg:
            clean_paths = expand_paths_with_pairs(
                clean_paths,
                enabled=True,
                allowed_fn=lambda p: ctx.is_path_allowed(p, allow_vault=False, allow_reference=True),
            )

        cmd = CopyFilesCommand(
            file_paths=clean_paths,
            target_dir=norm_target,
            organize_by_date=bool(payload.organize_by_date),
            sync_xmp=sync_xmp,
            sidecar_extensions=sidecar_extensions,
            numbered_prefix=bool(payload.numbered_prefix),
        )
        ok = ctx.state.execute_command(cmd)
        if ok:
            ctx.save_session()

        requested_count = len(clean_paths)
        skipped_count = max(0, requested_count - int(cmd.copied_count))
        return {
            "ok": bool(ok),
            "requested": requested_count,
            "copied": cmd.copied_count,
            "skipped": skipped_count,
            "sidecars_copied": cmd.sidecars_copied_count,
            "warnings": list(cmd.warnings),
            "target_dir": norm_target,
            "can_undo": ctx.state.can_undo(),
            "can_redo": ctx.state.can_redo(),
            "undo_label": ctx.state.undo_label,
            "redo_label": ctx.state.redo_label,
        }

    def _on_rename_complete(_action: str, src_p: str, dst_p: str) -> None:
        src_key = os.path.normcase(os.path.normpath(src_p))
        with ctx.lock:
            for dup_set in ctx.duplicates:
                for meta in dup_set.get("metas", []):
                    m_path = meta.get("path")
                    if isinstance(m_path, str) and os.path.normcase(os.path.normpath(m_path)) == src_key:
                        meta["path"] = dst_p
                        if "name" in meta:
                            meta["name"] = os.path.basename(dst_p)
        with ctx._thumb_bytes_lock:
            stale_keys = [
                k
                for k in ctx._thumb_bytes_cache.keys()
                if os.path.normcase(os.path.normpath(k[0])) == src_key
            ]
            for k in stale_keys:
                removed = ctx._thumb_bytes_cache.pop(k, None)
                if removed is not None:
                    ctx._thumb_bytes_total = max(0, ctx._thumb_bytes_total - len(removed))
        with ctx._preview_bytes_lock:
            stale_prev_keys = [
                k
                for k in ctx._preview_bytes_cache.keys()
                if os.path.normcase(os.path.normpath(k[0])) == src_key
            ]
            for k in stale_prev_keys:
                removed_prev = ctx._preview_bytes_cache.pop(k, None)
                if removed_prev is not None:
                    ctx._preview_bytes_total = max(0, ctx._preview_bytes_total - len(removed_prev))
        ctx.invalidate_allowed_roots_cache()
        matched_sel = [
            p
            for p in list(ctx.state.selection)
            if isinstance(p, str) and os.path.normcase(os.path.normpath(p)) == src_key
        ]
        if matched_sel:
            for p in matched_sel:
                ctx.state.selection.discard(p)
            ctx.state.selection.add(dst_p)

    @app.post("/api/actions/rename")
    def rename_file(payload: RenameActionRequest) -> dict[str, Any]:
        _require_allowed_path(payload.path, allow_vault=False)
        if ctx.is_path_protected(payload.path):
            raise HTTPException(
                status_code=403,
                detail="Cannot rename file inside a protected reference folder",
            )
        try:
            safe_name = validate_safe_filename(payload.new_name)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        if not payload.path or not os.path.isfile(payload.path):
            raise HTTPException(status_code=404, detail="File not found")

        with ctx.lock:
            sync_xmp = (
                bool(payload.sync_xmp)
                if payload.sync_xmp is not None
                else bool(ctx.settings.get("sync_xmp_sidecars", False))
            )
            sidecar_extensions = ctx.settings.get("sidecar_extensions")
            if sidecar_extensions is not None:
                sidecar_extensions = list(sidecar_extensions)

        try:
            cmd = RenameFileCommand(
                app_state=ctx.state,
                old_path=payload.path,
                new_name=safe_name,
                on_complete=_on_rename_complete,
                sync_xmp=sync_xmp,
                sidecar_extensions=sidecar_extensions,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        ok = ctx.state.execute_command(cmd)
        if not ok or not cmd.new_path:
            raise HTTPException(status_code=500, detail="Failed to rename file")

        ctx.save_session()
        return {
            "ok": True,
            "old_path": payload.path,
            "new_path": cmd.new_path,
            "new_name": os.path.basename(cmd.new_path),
            "can_undo": ctx.state.can_undo(),
            "can_redo": ctx.state.can_redo(),
            "undo_label": ctx.state.undo_label,
            "redo_label": ctx.state.redo_label,
        }

    def _on_fix_exif_date_complete(_action: str, affected_times: dict[str, float]) -> None:
        if not affected_times:
            return
        norm_map = {
            os.path.normcase(os.path.normpath(p)): ts for p, ts in affected_times.items()
        }
        with ctx.lock:
            for dup_set in ctx.duplicates:
                for meta in dup_set.get("metas", []):
                    m_path = meta.get("path")
                    if isinstance(m_path, str):
                        new_ts = norm_map.get(os.path.normcase(os.path.normpath(m_path)))
                        if new_ts is not None:
                            meta["mtime"] = float(new_ts)

    @app.post("/api/actions/fix-exif-date")
    def fix_exif_date(payload: FixExifDateRequest) -> dict[str, Any]:
        clean_paths: list[str] = []
        seen: set[str] = set()
        for raw in payload.paths:
            if not isinstance(raw, str) or not raw.strip():
                continue
            p = raw.strip()
            _require_allowed_path(p, allow_vault=False)
            if ctx.is_path_protected(p):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot modify file inside a protected reference folder",
                )
            key = os.path.normcase(os.path.normpath(p))
            if key not in seen:
                seen.add(key)
                clean_paths.append(p)

        if not clean_paths:
            return {
                "ok": True,
                "updated": 0,
                "skipped": 0,
                "can_undo": ctx.state.can_undo(),
                "can_redo": ctx.state.can_redo(),
                "undo_label": ctx.state.undo_label,
                "redo_label": ctx.state.redo_label,
            }

        cmd = FixExifDateCommand(
            paths=clean_paths,
            app_state=ctx.state,
            on_complete=_on_fix_exif_date_complete,
        )
        ok = ctx.state.execute_command(cmd)
        if ok:
            ctx.save_session()
        return {
            "ok": True,
            "updated": cmd.updated_count,
            "skipped": cmd.skipped_count,
            "can_undo": ctx.state.can_undo(),
            "can_redo": ctx.state.can_redo(),
            "undo_label": ctx.state.undo_label,
            "redo_label": ctx.state.redo_label,
        }

    @app.post("/api/actions/undo")
    def undo_action() -> dict[str, Any]:
        ok = ctx.state.undo()
        if ok:
            ctx.save_session()
        return {
            "ok": ok,
            "can_undo": ctx.state.can_undo(),
            "can_redo": ctx.state.can_redo(),
            "undo_label": ctx.state.undo_label,
            "redo_label": ctx.state.redo_label,
        }

    @app.post("/api/actions/redo")
    def redo_action() -> dict[str, Any]:
        ok = ctx.state.redo()
        if ok:
            ctx.save_session()
        return {
            "ok": ok,
            "can_undo": ctx.state.can_undo(),
            "can_redo": ctx.state.can_redo(),
            "undo_label": ctx.state.undo_label,
            "redo_label": ctx.state.redo_label,
        }

    # -- Zero-Clutter Auto-Tagging (v8.7.0) ---------------------------------

    @app.post("/api/autotag/suggest")
    def autotag_suggest(payload: AutoTagSuggestRequest) -> dict[str, Any]:
        for p in payload.paths:
            _require_allowed_path(p, allow_vault=False)

        with ctx.lock:
            settings_snap = dict(ctx.settings)
            compute_device = ctx.compute_device
            face_count_map: dict[str, int] = {}
            for dup_set in ctx.duplicates:
                for m in dup_set.get("metas", []):
                    mp = m.get("path")
                    fc = m.get("face_count")
                    if isinstance(mp, str) and isinstance(fc, int) and fc > 0:
                        face_count_map[os.path.normpath(mp)] = fc

        auto_thresh = (
            float(payload.auto_tag_threshold)
            if payload.auto_tag_threshold is not None
            else float(settings_snap.get("auto_tag_threshold", 0.26))
        )
        suggest_thresh = (
            float(payload.auto_tag_suggest_threshold)
            if payload.auto_tag_suggest_threshold is not None
            else float(settings_snap.get("auto_tag_suggest_threshold", 0.22))
        )
        max_per_photo = (
            int(payload.max_per_photo)
            if payload.max_per_photo is not None
            else int(settings_snap.get("auto_tag_max_per_photo", 5))
        )
        include_season = (
            bool(payload.include_season)
            if payload.include_season is not None
            else bool(settings_snap.get("auto_tag_include_season", False))
        )
        include_location = (
            bool(payload.include_location)
            if payload.include_location is not None
            else bool(settings_snap.get("auto_tag_include_location", True))
        )
        include_people = (
            bool(payload.include_people)
            if payload.include_people is not None
            else bool(settings_snap.get("auto_tag_include_people", True))
        )
        people_map: Optional[dict[str, list[dict[str, Any]]]] = None
        if include_people:
            try:
                people_map = get_people_store(PEOPLE_DB).get_people_for_files(payload.paths)
            except Exception as e:
                logger.debug("PeopleStore lookup skipped in autotag_suggest: %s", e)
        language = (
            str(payload.language).strip().lower()
            if payload.language is not None
            else str(settings_snap.get("auto_tag_language", "en")).strip().lower()
        )
        if language not in _VALID_AUTO_TAG_LANGUAGES:
            language = "en"
        xmp_naming = normalize_xmp_naming(settings_snap.get("xmp_sidecar_naming", "filename"))

        active_adapter = ctx.get_active_catalog_adapter()
        catalog_lookup = active_adapter.lookup if active_adapter is not None else None

        result = suggest_tags_batch(
            payload.paths,
            auto_tag_threshold=auto_thresh,
            auto_tag_suggest_threshold=suggest_thresh,
            max_per_photo=max_per_photo,
            include_season=include_season,
            include_location=include_location,
            include_people=include_people,
            language=language,
            xmp_naming=xmp_naming,
            compute_device=compute_device,
            catalog_lookup=catalog_lookup,
            face_count_map=face_count_map,
            people_map=people_map,
        )
        return {
            "ok": True,
            "clip_ready": bool(result.get("clip_ready", False)),
            "language": result.get("language", language),
            "items": result.get("items", []),
        }

    @app.post("/api/autotag/apply")
    def autotag_apply(payload: AutoTagApplyRequest) -> dict[str, Any]:
        if not payload.items:
            return {
                "ok": True,
                "bridge_provider": None,
                "bridge_files": 0,
                "bridge_tags": 0,
                "xmp_files": 0,
                "xmp_tags": 0,
                "actions_file": None,
                "can_undo": ctx.state.can_undo(),
                "undo_label": ctx.state.undo_label,
                "redo_label": ctx.state.redo_label,
            }

        # Validate ALL paths upfront before performing any write
        cleaned_items: list[tuple[str, list[str]]] = []
        for raw_path, raw_tags in payload.items.items():
            _require_allowed_path(raw_path, allow_vault=False)
            if ctx.is_path_protected(raw_path):
                raise HTTPException(
                    status_code=403,
                    detail="Access denied: path is in a protected folder",
                )
            norm_path = os.path.normpath(raw_path)
            clean_tags: list[str] = []
            seen_t: set[str] = set()
            for t in raw_tags or []:
                if not isinstance(t, str):
                    continue
                ct = t.strip()
                if ct and ct not in seen_t:
                    seen_t.add(ct)
                    clean_tags.append(ct)
            if clean_tags:
                cleaned_items.append((norm_path, clean_tags))

        active_adapter = ctx.get_active_catalog_adapter()
        bridge_tag_paths: dict[str, list[str]] = defaultdict(list)
        bridge_files_set: set[str] = set()
        bridge_tags_count = 0
        bridge_provider: Optional[str] = None
        xmp_tag_map: dict[str, list[str]] = {}

        for norm_path, clean_tags in cleaned_items:
            cat_meta = active_adapter.lookup(norm_path) if active_adapter is not None else None
            if cat_meta is not None:
                bridge_provider = str(cat_meta.source or ctx.get_catalog_provider()).strip().lower()
                bridge_files_set.add(norm_path)
                bridge_tags_count += len(clean_tags)
                for t in clean_tags:
                    bridge_tag_paths[t].append(norm_path)
            else:
                xmp_tag_map[norm_path] = clean_tags

        actions_file: Optional[str] = None
        if bridge_tag_paths:
            prov = bridge_provider or ctx.get_catalog_provider()
            tags_payload = [
                {"tag": tag_name, "paths": tag_paths}
                for tag_name, tag_paths in bridge_tag_paths.items()
            ]
            export_res = export_catalog_actions(
                provider=prov,
                tags=tags_payload,
                output_file=CATALOG_ACTIONS_FILE,
            )
            actions_file = export_res.get("actions_file")
            # Mirror queued bridge tags into library.db so Library Grid & Inspector reflect them immediately
            try:
                lib_store = ctx.get_library_store()
                per_path_bridge: dict[str, list[str]] = defaultdict(list)
                for tag_name, tag_paths in bridge_tag_paths.items():
                    for bp in tag_paths:
                        per_path_bridge[bp].append(tag_name)
                for img_p, new_tags in per_path_bridge.items():
                    existing_it = lib_store.get_item_by_path(img_p) if hasattr(lib_store, "get_item_by_path") else None
                    merged: list[str] = []
                    seen_m: set[str] = set()
                    for t in list((existing_it or {}).get("xmp_tags") or []) + list(new_tags):
                        ct = str(t or "").strip()
                        if ct and ct.lower() not in seen_m:
                            seen_m.add(ct.lower())
                            merged.append(ct)
                    lib_store.upsert_xmp_metadata_by_path(img_p, xmp_tags=merged)
            except Exception as exc:
                logger.debug("Library bridge tags mirror skipped: %s", exc)

        xmp_files_count = 0
        xmp_tags_count = 0
        if xmp_tag_map:
            with ctx.lock:
                default_naming = ctx.settings.get("xmp_sidecar_naming", "filename")
            naming = normalize_xmp_naming(payload.xmp_sidecar_naming or default_naming)
            touched_paths = list(xmp_tag_map.keys())

            def _sync_library_xmp_tags(_op: str, _sidecar_paths: list[str]) -> None:
                try:
                    lib_store = ctx.get_library_store()
                    for img_p in touched_paths:
                        fresh_tags = read_xmp_tags(img_p, use_cache=False, preferred_naming=naming)
                        lib_store.upsert_xmp_metadata_by_path(img_p, xmp_tags=fresh_tags)
                except Exception as exc:
                    logger.debug("Library XMP tags mirror skipped: %s", exc)

            cmd = WriteXmpTagsCommand(xmp_tag_map, naming=naming, on_complete=_sync_library_xmp_tags)
            ok = ctx.state.execute_command(cmd)
            if ok:
                xmp_files_count = cmd.files_written
                xmp_tags_count = cmd.tags_written
                ctx.save_session()

        return {
            "ok": True,
            "bridge_provider": bridge_provider if bridge_files_set else None,
            "bridge_files": len(bridge_files_set),
            "bridge_tags": bridge_tags_count,
            "xmp_files": xmp_files_count,
            "xmp_tags": xmp_tags_count,
            "actions_file": actions_file,
            "can_undo": ctx.state.can_undo(),
            "undo_label": ctx.state.undo_label,
            "redo_label": ctx.state.redo_label,
        }

    @app.post("/api/highlights/pick")
    def pick_highlights(payload: HighlightsPickRequest) -> dict[str, Any]:
        if not payload.paths:
            return {"ok": True, "count": 0, "items": []}

        # Strict path scoping upfront: every path must be within allowed scan scope (403 otherwise)
        clean_paths: list[str] = []
        seen_paths: set[str] = set()
        for raw_p in payload.paths:
            if not isinstance(raw_p, str) or not raw_p.strip():
                raise HTTPException(status_code=403, detail="Access denied: path outside allowed scope")
            _require_allowed_path(raw_p, allow_vault=False)
            norm = os.path.normpath(raw_p.strip())
            key = os.path.normcase(norm)
            if key in seen_paths:
                continue
            seen_paths.add(key)
            clean_paths.append(norm)

        cand_items: list[dict[str, Any]] = []
        for p in clean_paths:
            if not p.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
                continue
            lp = win_long_path(p)
            try:
                if not os.path.isfile(lp):
                    continue
                st = os.stat(lp)
                cand_items.append(
                    {
                        "path": p,
                        "name": os.path.basename(p),
                        "size": int(st.st_size),
                        "mtime": float(st.st_mtime),
                        "mtime_ns": int(st.st_mtime_ns),
                    }
                )
            except OSError:
                continue

        if not cand_items:
            return {"ok": True, "count": 0, "items": []}

        with ctx.lock:
            active_model = ctx.active_ai_model
            compute_device = ctx.compute_device
            blink_ear_threshold = float(
                ctx.settings.get("blink_ear_threshold", DEFAULT_BLINK_EAR_THRESHOLD)
            )

        eff_model = (
            ClipTextEncoder.paired_vision_model
            if resolve_model_path(ClipTextEncoder.paired_vision_model)
            else active_model
        )
        engine = AIEmbeddingEngine(model_name=eff_model, compute_device=compute_device)
        try:
            valid_metas, valid_vecs = engine.compute_embeddings_batch(cand_items, batch_size=24)
        finally:
            engine.close()

        if not valid_metas or not valid_vecs:
            return {"ok": True, "count": 0, "items": []}

        cache = get_hash_cache()
        active_adapter = ctx.get_active_catalog_adapter()
        for meta in valid_metas:
            p = meta["path"]
            sz = meta.get("size", 0)
            mt_ns = meta.get("mtime_ns", 0)
            cached_q = cache.get(p, sz, mt_ns, QUALITY_CACHE_ALGO)
            if cached_q is not None:
                try:
                    qs_s, sh_s, ex_s = cached_q.split("|", 2)
                    meta["quality_score"] = float(qs_s)
                    meta["sharpness"] = float(sh_s)
                    meta["has_exif"] = ex_s == "1"
                except (ValueError, TypeError):
                    cached_q = None
            if cached_q is None:
                q_res = compute_image_quality(p, sz, meta.get("resolution"))
                meta["quality_score"] = q_res["quality_score"]
                meta["sharpness"] = q_res["sharpness"]
                meta["has_exif"] = q_res["has_exif"]
                cache.set(
                    p,
                    sz,
                    mt_ns,
                    QUALITY_CACHE_ALGO,
                    f"{q_res['quality_score']}|{q_res['sharpness']}|{1 if q_res['has_exif'] else 0}",
                )

            cached_face = cache.get(p, sz, mt_ns, FACE_CACHE_ALGO)
            if cached_face:
                try:
                    fraw = json.loads(cached_face)
                    if isinstance(fraw, dict):
                        finfo = apply_blink_threshold_to_face_dict(fraw, blink_ear_threshold)
                        meta.update(finfo)
                except Exception:
                    pass

            if active_adapter is not None:
                try:
                    cat_meta = active_adapter.lookup(p)
                except Exception:
                    cat_meta = None
                if cat_meta is not None:
                    meta["lr_rating"] = int(cat_meta.rating)
                    meta["lr_pick"] = int(cat_meta.pick)
                    meta["lr_edited"] = bool(cat_meta.edited)
                    meta["is_published"] = bool(cat_meta.is_published)
                    meta["lr_published"] = bool(cat_meta.is_published)
                    meta["is_stack_leader"] = bool(cat_meta.is_stack_leader)
                    meta["lr_stack_leader"] = bool(cat_meta.is_stack_leader)
                    meta["catalog_rejected"] = bool(cat_meta.rejected)

        mat = np.vstack(valid_vecs).astype(np.float32)
        picked = select_highlights_mmr(
            valid_metas,
            mat,
            count=max(1, min(500, int(payload.count or 25))),
            diversity=max(0.0, min(1.0, float(payload.diversity))),
            exclude_blinks=bool(payload.exclude_blinks),
            exclude_blurry=bool(payload.exclude_blurry),
            exclude_documents=bool(payload.exclude_documents),
        )
        for item in picked:
            res = item.get("resolution")
            if isinstance(res, tuple) and len(res) == 2:
                item["resolution"] = [int(res[0]), int(res[1])]

        return {
            "ok": True,
            "count": len(picked),
            "items": picked,
        }

    @app.post("/api/actions/open")
    def open_path(payload: OpenActionRequest) -> dict[str, bool]:
        _require_allowed_path(payload.path, allow_vault=True, allow_reference=True, allow_exports=True)
        if not payload.path or not os.path.exists(payload.path):
            raise HTTPException(status_code=404, detail="Path does not exist")

        norm = os.path.normpath(payload.path)
        opened = (
            reveal_path_in_file_manager(norm)
            if payload.target == "folder"
            else open_path_in_os(norm)
        )
        if not opened:
            logger.error("Failed to open path %s (target=%s)", norm, payload.target)
            raise HTTPException(status_code=500, detail="Could not open path")
        return {"ok": True}

    @app.post("/api/actions/delete_empty")
    def delete_empty_folders(payload: DeleteEmptyRequest) -> dict[str, int]:
        for folder in payload.paths:
            _require_allowed_path(folder, allow_vault=False)
            if ctx.is_path_protected(folder):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot modify file inside a protected reference folder",
                )
        deleted = 0
        for folder in payload.paths:
            try:
                if os.path.isdir(folder) and not os.listdir(folder):
                    os.rmdir(folder)
                    ctx.state.processed_paths.add(folder)
                    deleted += 1
            except OSError as e:
                logger.warning("Could not delete empty folder %s: %s", folder, e)
        with ctx.lock:
            ctx.empty_folders = [p for p in ctx.empty_folders if p not in ctx.state.processed_paths]
        if deleted > 0:
            ctx.save_session()
        return {"deleted": deleted}

    # -- Persistent Scan Session --------------------------------------------

    @app.get("/api/session")
    def get_session() -> dict[str, Any]:
        if not os.path.isfile(LAST_SESSION_FILE):
            return {"has_session": False}
        try:
            with open(LAST_SESSION_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"has_session": False}
            processed = set(data.get("processed_paths") or [])
            raw_dups = data.get("duplicates") or []
            active_set_count = sum(
                1
                for s in raw_dups
                if sum(1 for m in s.get("metas", []) if m.get("path") not in processed) >= 2
            )
            raw_empty = [p for p in (data.get("empty_folders") or []) if p not in processed]
            return {
                "has_session": True,
                "saved_at": data.get("saved_at"),
                "mode": data.get("mode", "exact"),
                "folders": data.get("folders", []),
                "protected_folders": data.get("protected_folders", []),
                "exclude_patterns": data.get("exclude_patterns"),
                "total_sets": active_set_count,
                "total_wasted_space": int(data.get("total_wasted_space", 0)),
                "empty_count": len(raw_empty),
            }
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("Could not read saved session: %s", e)
            return {"has_session": False}

    @app.post("/api/session/restore")
    def restore_session() -> dict[str, Any]:
        if not os.path.isfile(LAST_SESSION_FILE):
            raise HTTPException(status_code=404, detail="No saved session available")
        with ctx.lock:
            if ctx.scanning:
                raise HTTPException(status_code=409, detail="Cannot restore session while scanning")
        try:
            with open(LAST_SESSION_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise HTTPException(status_code=404, detail="Saved session is invalid")
        except (OSError, json.JSONDecodeError) as e:
            raise HTTPException(status_code=500, detail=f"Failed to read saved session: {e}")

        with ctx.lock:
            ctx.mode = data.get("mode", "exact")
            ctx.folders = [os.path.normpath(p) for p in (data.get("folders") or []) if p]
            ctx.protected_folders = [
                os.path.normpath(p) for p in (data.get("protected_folders") or []) if p
            ]
            restored_query = data.get("query_image_path")
            ctx.query_image_path = (
                os.path.normpath(os.path.abspath(restored_query))
                if isinstance(restored_query, str) and restored_query.strip()
                else None
            )
            restored_qmeta = data.get("query_image_meta")
            ctx.query_image_meta = dict(restored_qmeta) if isinstance(restored_qmeta, dict) else None
            restored_kw = data.get("keyword_search_info")
            ctx.keyword_search_info = dict(restored_kw) if isinstance(restored_kw, dict) else None
            if ctx.mode == "reverse" and ctx.query_image_path:
                ctx.allowed_reference_paths.add(os.path.normcase(ctx.query_image_path))
            ctx.exclude_patterns = data.get("exclude_patterns")
            ctx.duplicates = list(data.get("duplicates") or [])
            ctx.total_wasted_space = int(data.get("total_wasted_space", 0))
            ctx.dashboard_stats = dict(data.get("dashboard_stats") or {"space_by_folder": {}, "space_by_type": {}})
            ctx.empty_folders = list(data.get("empty_folders") or [])
            ctx.health_issues = list(data.get("health_issues") or [])
            ctx.error = None
            ctx.progress = 1.0
            ctx.state.reset()
            ctx.state.processed_paths.update(data.get("processed_paths") or [])
            ctx.status = "Restored previous scan session"

        active_sets, total_wasted, _, active_empty = ctx.build_active_sets()
        return {
            "restored": True,
            "mode": ctx.mode,
            "folders": ctx.folders,
            "protected_folders": ctx.protected_folders,
            "exclude_patterns": ctx.exclude_patterns,
            "total_sets": len(active_sets),
            "total_wasted_space": total_wasted,
            "empty_count": len(active_empty),
        }

    @app.delete("/api/session")
    def delete_session() -> dict[str, bool]:
        try:
            if os.path.isfile(LAST_SESSION_FILE):
                os.remove(LAST_SESSION_FILE)
        except OSError as e:
            logger.warning("Could not delete saved session: %s", e)
            raise HTTPException(status_code=500, detail="Failed to delete saved session")
        return {"deleted": True}

    # -- Vault Management ---------------------------------------------------

    @app.get("/api/vault")
    def list_vault() -> dict[str, Any]:
        vault_data = _load_vault_metadata()
        media_exts = (*SUPPORTED_IMAGE_EXTENSIONS, *SUPPORTED_VIDEO_EXTENSIONS)
        items = []
        total_bytes = 0
        for vaulted_name, info in vault_data.items():
            safe_name = os.path.basename(vaulted_name)
            vault_path = os.path.normpath(os.path.join(VAULT_DIR, safe_name))
            exists = os.path.isfile(vault_path)
            size = int(os.path.getsize(vault_path)) if exists else 0
            total_bytes += size
            info_dict = info if isinstance(info, dict) else {}
            is_media = safe_name.lower().endswith(media_exts)
            items.append(
                {
                    "vaulted_name": safe_name,
                    "vault_path": vault_path,
                    "original_path": info_dict.get("original_path", ""),
                    "timestamp": info_dict.get("timestamp", ""),
                    "size": size,
                    "is_media": is_media,
                    "exists": exists,
                }
            )
        return {
            "items": items,
            "total_bytes": total_bytes,
            "count": len(items),
        }

    @app.post("/api/vault/empty")
    def empty_vault() -> dict[str, Any]:
        meta_basename_norm = os.path.normcase(os.path.basename(VAULT_METADATA))
        meta_tmp_norm = os.path.normcase(f"{os.path.basename(VAULT_METADATA)}.tmp")
        vault_files: list[str] = []
        if os.path.isdir(VAULT_DIR):
            try:
                real_vault = os.path.realpath(VAULT_DIR)
                for fname in sorted(os.listdir(VAULT_DIR)):
                    fn_norm = os.path.normcase(fname)
                    if fn_norm in (meta_basename_norm, meta_tmp_norm):
                        continue
                    fpath = os.path.join(VAULT_DIR, fname)
                    if os.path.islink(fpath):
                        continue
                    try:
                        real_f = os.path.realpath(fpath)
                        if os.path.commonpath([real_vault, real_f]) != real_vault:
                            continue
                    except (OSError, ValueError):
                        continue
                    if os.path.isfile(fpath):
                        vault_files.append(fpath)
            except OSError as e:
                logger.warning("Failed to list vault directory %s: %s", VAULT_DIR, e)

        deleted = 0
        freed_bytes = 0
        total = len(vault_files)
        progress_cb = _make_action_progress_cb("vault_empty")
        last_ts = 0.0

        for idx, fpath in enumerate(vault_files, start=1):
            try:
                fsize = os.path.getsize(fpath)
                os.remove(fpath)
                deleted += 1
                freed_bytes += int(fsize)
            except OSError as e:
                logger.warning("Failed to delete vault file %s: %s", fpath, e)
            finally:
                last_ts = _emit_throttled_progress(progress_cb, idx, total, fpath, last_ts)

        try:
            _save_vault_metadata({})
        except OSError as e:
            logger.error("Failed to reset vault metadata: %s", e)

        ctx.broadcast("action_complete", {"action": "vault_empty", "total": total})
        return {
            "ok": True,
            "deleted": deleted,
            "freed_bytes": freed_bytes,
        }

    @app.post("/api/vault/restore")
    def restore_vault_items(payload: VaultNamesRequest) -> dict[str, Any]:
        vault_data = _load_vault_metadata()
        restored = 0
        errors: list[str] = []

        for raw_name in payload.vaulted_names:
            name = os.path.basename(raw_name)
            info = vault_data.get(name)
            if not info:
                errors.append(f"{name}: not found in vault metadata")
                continue

            src = os.path.join(VAULT_DIR, name)
            dst = info.get("original_path", "")
            if not dst:
                errors.append(f"{name}: missing original_path")
                continue
            if not os.path.exists(src):
                errors.append(f"{name}: vaulted file missing")
                continue
            if os.path.exists(dst):
                errors.append(f"{name}: destination already exists ({dst})")
                continue

            try:
                parent = os.path.dirname(dst)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                shutil.move(src, dst)
                vault_data.pop(name, None)
                ctx.state.processed_paths.discard(dst)
                restored += 1
            except OSError as e:
                errors.append(f"{name}: {e}")

        _save_vault_metadata(vault_data)
        return {"restored": restored, "errors": errors}

    @app.post("/api/vault/delete")
    def delete_vault_items(payload: VaultNamesRequest) -> dict[str, Any]:
        vault_data = _load_vault_metadata()
        deleted = 0
        errors: list[str] = []

        for raw_name in payload.vaulted_names:
            name = os.path.basename(raw_name)
            src = os.path.join(VAULT_DIR, name)
            try:
                if os.path.isfile(src):
                    os.remove(src)
                if name in vault_data:
                    vault_data.pop(name, None)
                deleted += 1
            except OSError as e:
                errors.append(f"{name}: {e}")

        _save_vault_metadata(vault_data)
        return {"deleted": deleted, "errors": errors}

    # -- Export -------------------------------------------------------------

    # -- Local Face Identity Clustering & People Management (v8.10.0) -------

    def _format_person_row(p: dict[str, Any]) -> dict[str, Any]:
        return {
            "person_id": p["person_id"],
            "name": p["name"],
            "is_named": bool(p["is_named"]),
            "is_priority": bool(p["is_priority"]),
            "face_count": int(p["face_count"]),
            "file_count": int(p["file_count"]),
            "prototype_count": int(p.get("prototype_count", 1)),
            "avatar_url": f"/api/people/{p['person_id']}/avatar" if p.get("cover_path") else None,
        }

    @app.get("/api/people")
    def list_people() -> dict[str, Any]:
        with ctx.lock:
            enabled = bool(ctx.settings.get("face_identity_enabled", False))
            threshold = float(ctx.settings.get("face_cluster_threshold", DEFAULT_FACE_CLUSTER_THRESHOLD))
        status = get_face_identity_status()
        store = get_people_store(PEOPLE_DB)
        people = [_format_person_row(p) for p in store.list_people()]
        return {
            "ok": True,
            "enabled": enabled,
            "threshold": threshold,
            "ready": bool(status.get("ready")),
            "status": status,
            "people": people,
        }

    @app.get("/api/people/{person_id}/avatar")
    def get_person_avatar(person_id: str, size: int = 96) -> Response:
        eff_size = max(48, min(320, int(size or 96)))
        store = get_people_store(PEOPLE_DB)
        person = store.get_person(person_id)
        if person is None or not person.get("cover_path"):
            raise HTTPException(status_code=404, detail="Person avatar not found")
        cover_path = str(person["cover_path"])
        _require_allowed_path(cover_path, allow_vault=False, allow_reference=True)
        long_cover = win_long_path(cover_path)
        if not os.path.isfile(long_cover):
            raise HTTPException(status_code=404, detail="Cover image file not found")

        try:
            cover_mtime_ns = int(os.stat(long_cover).st_mtime_ns)
        except OSError:
            raise HTTPException(status_code=404, detail="Cover image file not found")

        cache_key = (person_id, eff_size, cover_path, cover_mtime_ns)
        cached_jpeg = ctx.get_avatar_cached(cache_key)
        if cached_jpeg is not None:
            return Response(
                content=cached_jpeg,
                media_type="image/jpeg",
                headers={"Cache-Control": "private, max-age=300"},
            )

        bbox = person.get("cover_bbox")
        try:
            import io as _io
            from PIL import Image as PILImage, ImageOps as PILImageOps

            with open_image_safe(long_cover, max_dim=1600) as raw_img:
                if getattr(raw_img, "format", None) == "JPEG":
                    try:
                        raw_img.draft("RGB", (1600, 1600))
                    except Exception:
                        pass
                exif = raw_img.getexif()
                if exif and exif.get(274, 1) != 1:
                    img = PILImageOps.exif_transpose(raw_img)
                else:
                    img = raw_img
                img_rgb = img if img.mode == "RGB" else img.convert("RGB")
                iw, ih = img_rgb.size
                if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                    bx, by, bw, bh = [float(v) for v in bbox]
                    cx = (bx + bw * 0.5) * iw
                    cy = (by + bh * 0.5) * ih
                    side = max(bw * iw, bh * ih) * 1.45
                    x0 = max(0, int(round(cx - side * 0.5)))
                    y0 = max(0, int(round(cy - side * 0.5)))
                    x1 = min(iw, int(round(cx + side * 0.5)))
                    y1 = min(ih, int(round(cy + side * 0.5)))
                    crop = img_rgb.crop((x0, y0, x1, y1)) if (x1 > x0 and y1 > y0) else img_rgb
                else:
                    crop = img_rgb
                crop = crop.resize((eff_size, eff_size), PILImage.Resampling.LANCZOS)
                buf = _io.BytesIO()
                crop.save(buf, format="JPEG", quality=88 if eff_size > 128 else 84)
                jpeg_bytes = buf.getvalue()
                ctx.put_avatar_cached(cache_key, jpeg_bytes)
                return Response(
                    content=jpeg_bytes,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=300"},
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("Avatar crop failed for person %s: %s", person_id, e)
            raise HTTPException(status_code=500, detail="Avatar crop failed") from e

    @app.post("/api/people/cluster")
    def cluster_people(payload: PeopleClusterRequest) -> dict[str, Any]:
        with ctx.lock:
            enabled = bool(ctx.settings.get("face_identity_enabled", False))
            default_thresh = float(
                ctx.settings.get("face_cluster_threshold", DEFAULT_FACE_CLUSTER_THRESHOLD)
            )
        if not enabled:
            raise HTTPException(
                status_code=400,
                detail="Face Identity Clustering is disabled. Enable it in Settings -> AI first.",
            )
        status = get_face_identity_status()
        if not status.get("ready"):
            raise HTTPException(
                status_code=400,
                detail="SFace or YuNet ONNX model is not installed. Download them in Model Manager.",
            )

        threshold = (
            float(payload.threshold)
            if payload.threshold is not None
            else default_thresh
        )
        if not (0.30 <= threshold <= 0.70):
            raise HTTPException(status_code=400, detail="threshold must be between 0.30 and 0.70")

        target_paths: list[str] = []
        seen: set[str] = set()
        if payload.paths:
            for raw in payload.paths:
                if not isinstance(raw, str) or not raw.strip():
                    continue
                p = raw.strip()
                _require_allowed_path(p, allow_vault=False, allow_reference=True)
                k = os.path.normcase(os.path.normpath(p))
                if k not in seen:
                    seen.add(k)
                    target_paths.append(p)
        else:
            active_sets, _, _, _ = ctx.build_active_sets()
            for ds in active_sets:
                for m in ds.get("metas", []):
                    p = m.get("path")
                    if isinstance(p, str) and p:
                        k = os.path.normcase(os.path.normpath(p))
                        if k not in seen:
                            seen.add(k)
                            target_paths.append(p)
            # Fallback: if no active scan results yet, scan image files in configured Scan Folders
            if not target_paths:
                with ctx.lock:
                    scan_folders = list(ctx.folders)
                for folder in scan_folders:
                    if not folder or not os.path.isdir(win_long_path(folder)):
                        continue
                    for root_dir, _, filenames in os.walk(win_long_path(folder)):
                        for fname in filenames:
                            if not fname.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
                                continue
                            full_p = os.path.normpath(os.path.join(root_dir, fname))
                            if full_p.startswith("\\\\?\\"):
                                full_p = full_p[4:]
                            if not ctx.is_path_allowed(full_p, allow_vault=False, allow_reference=True):
                                continue
                            k = os.path.normcase(full_p)
                            if k not in seen:
                                seen.add(k)
                                target_paths.append(full_p)

        if not target_paths:
            return {
                "ok": True,
                "scanned_files": 0,
                "people_count": 0,
                "assigned_faces": 0,
                "people": [],
            }

        records = extract_face_embeddings_batch(target_paths, use_cache=True)
        store = get_people_store(PEOPLE_DB)
        named_centroids = store.get_named_centroids()
        clusters = cluster_face_embeddings(
            records,
            existing_named_centroids=named_centroids,
            threshold=threshold,
        )
        summary = store.save_clusters(clusters)
        ctx.invalidate_avatar_cache(None)
        people = [_format_person_row(p) for p in store.list_people()]
        logger.info(
            "People clustering complete: scanned_files=%d, assigned_faces=%d, people_count=%d (threshold=%.2f)",
            len(target_paths),
            summary["assigned_faces"],
            summary["people_count"],
            threshold,
        )
        return {
            "ok": True,
            "scanned_files": len(target_paths),
            "people_count": summary["people_count"],
            "assigned_faces": summary["assigned_faces"],
            "people": people,
        }

    @app.post("/api/people/identify-photo")
    def identify_photo_faces(payload: PersonIdentifyPhotoRequest) -> dict[str, Any]:
        with ctx.lock:
            enabled = bool(ctx.settings.get("face_identity_enabled", False))
            default_thresh = float(
                ctx.settings.get("face_cluster_threshold", DEFAULT_FACE_CLUSTER_THRESHOLD)
            )
        if not enabled:
            raise HTTPException(
                status_code=400,
                detail="Face Identity Clustering is disabled. Enable it in Settings -> AI first.",
            )
        status = get_face_identity_status()
        if not status.get("ready"):
            raise HTTPException(
                status_code=400,
                detail="SFace or YuNet ONNX model is not installed. Download them in Model Manager.",
            )

        threshold = (
            float(payload.threshold)
            if payload.threshold is not None
            else default_thresh
        )
        if not (0.30 <= threshold <= 0.70):
            raise HTTPException(status_code=400, detail="threshold must be between 0.30 and 0.70")

        raw_path = payload.path.strip() if isinstance(payload.path, str) else ""
        if not raw_path:
            raise HTTPException(status_code=400, detail="path must be non-empty")
        _require_allowed_path(raw_path, allow_vault=False, allow_reference=True)
        if not os.path.isfile(win_long_path(raw_path)):
            raise HTTPException(status_code=404, detail="Photo file not found")

        result = identify_faces_in_photo(raw_path, threshold=threshold, db_path=PEOPLE_DB)
        ctx.invalidate_avatar_cache(None)
        result["people"] = [_format_person_row(p) for p in result.get("people", [])]
        return {"ok": True, **result}

    @app.patch("/api/people/{person_id}")
    def patch_person(person_id: str, payload: PersonPatchRequest) -> dict[str, Any]:
        store = get_people_store(PEOPLE_DB)
        person = store.get_person(person_id)
        if person is None:
            raise HTTPException(status_code=404, detail="Person not found")
        if payload.name is not None:
            try:
                person = store.rename_person(person_id, payload.name)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e)) from e
        if payload.is_priority is not None:
            person = store.set_priority(person_id, bool(payload.is_priority))
        if person is None:
            raise HTTPException(status_code=404, detail="Person not found")
        ctx.invalidate_avatar_cache(person_id)
        if payload.name is not None:
            _sync_library_people_names(store, paths=None)
        return {"ok": True, "person": _format_person_row(person)}

    def _sync_library_people_names(people_store: Any, paths: Optional[list[str]] = None) -> None:
        """Synchronizes updated PeopleStore assignments into library.db.people_names and clears gear cache."""
        with ctx._gear_cache_lock:
            ctx._gear_cache_key = None
            ctx._gear_cache_payload = None
        try:
            lib_store = ctx.get_library_store()
            if paths:
                target_paths = [str(p).strip() for p in paths if isinstance(p, str) and p.strip()]
            else:
                with lib_store._lock, lib_store._connect() as conn:
                    target_paths = [
                        str(r[0])
                        for r in conn.execute("SELECT canonical_path FROM media_items").fetchall()
                        if r and r[0]
                    ]
            if not target_paths:
                return
            people_map = people_store.get_people_for_files(target_paths)
            updates: dict[str, list[str]] = {}
            for p in target_paths:
                nk = os.path.normcase(os.path.normpath(os.path.abspath(p)))
                entries = people_map.get(nk) or people_map.get(p) or []
                updates[p] = [
                    str(pe.get("name") or "").strip()
                    for pe in entries
                    if isinstance(pe, dict) and str(pe.get("name") or "").strip()
                ]
            lib_store.update_people_names(updates)
        except Exception as exc:
            logger.debug("Library people_names sync skipped: %s", exc)

    @app.post("/api/people/merge")
    def merge_people_endpoint(payload: PeopleMergeRequest) -> dict[str, Any]:
        store = get_people_store(PEOPLE_DB)
        try:
            merged = store.merge_people(payload.source_person_id, payload.target_person_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if merged is None:
            raise HTTPException(status_code=404, detail="Source or target person not found")
        ctx.invalidate_avatar_cache(payload.source_person_id)
        ctx.invalidate_avatar_cache(payload.target_person_id)
        _sync_library_people_names(store, paths=None)
        return {"ok": True, "person": _format_person_row(merged)}

    @app.post("/api/people/unassign")
    def unassign_person_face(payload: PeopleUnassignRequest) -> dict[str, Any]:
        raw_p = payload.path.strip() if isinstance(payload.path, str) else ""
        if not raw_p:
            raise HTTPException(status_code=400, detail="path must be non-empty")
        _require_allowed_path(raw_p, allow_vault=False, allow_reference=True)
        store = get_people_store(PEOPLE_DB)
        eff_thresh = (
            float(payload.propagate_threshold)
            if payload.propagate_threshold is not None
            else 0.58
        )
        u_res = store.unassign_face_with_propagation(
            raw_p,
            int(payload.face_index),
            propagate_similar=bool(payload.propagate_similar),
            propagate_threshold=eff_thresh,
        )
        removed = bool(u_res.get("removed"))
        prop_cnt = int(u_res.get("propagated_count", 0))
        affected = list(u_res.get("affected_paths") or [raw_p])
        ctx.invalidate_avatar_cache(None)
        _sync_library_people_names(store, paths=affected)
        people_out = [
            {**p, "avatar_url": f"/api/people/{p['person_id']}/avatar"}
            for p in store.list_people()
        ]
        return {
            "ok": True,
            "removed": removed,
            "propagated_count": prop_cnt,
            "people": people_out,
        }

    @app.post("/api/people/assign")
    def assign_person_face(payload: PeopleAssignRequest) -> dict[str, Any]:
        clean_path = str(payload.path or "").strip()
        if not clean_path:
            raise HTTPException(status_code=400, detail="path is required")
        _require_allowed_path(clean_path, allow_vault=False, allow_reference=True)
        has_target = bool(str(payload.person_id or "").strip())
        has_new = bool(str(payload.new_person_name or "").strip())
        if not has_target and not has_new:
            raise HTTPException(status_code=400, detail="person_id or new_person_name is required")

        store = get_people_store(PEOPLE_DB)
        with ctx.lock:
            cfg_face_thresh = float(
                ctx.settings.get("face_cluster_threshold", DEFAULT_FACE_CLUSTER_THRESHOLD)
            )
        eff_prop_thresh = (
            float(payload.propagate_threshold)
            if payload.propagate_threshold is not None
            else cfg_face_thresh
        )
        res = store.assign_face(
            clean_path,
            int(payload.face_index),
            target_person_id=payload.person_id,
            new_person_name=payload.new_person_name,
            propagate_similar=bool(payload.propagate_similar),
            propagate_threshold=eff_prop_thresh,
        )
        if res is None or res.get("person") is None:
            raise HTTPException(status_code=404, detail="Face assignment or target person not found")
        ctx.invalidate_avatar_cache(None)
        prop_cnt = int(res.get("propagated_count", 0))
        _sync_library_people_names(store, paths=None if prop_cnt > 0 else [clean_path])
        person_out = {**res["person"], "avatar_url": f"/api/people/{res['person']['person_id']}/avatar"}
        people_out = [
            {**p, "avatar_url": f"/api/people/{p['person_id']}/avatar"}
            for p in store.list_people()
        ]
        return {
            "ok": True,
            "person": person_out,
            "people": people_out,
            "propagated_count": int(res.get("propagated_count", 0)),
        }

    @app.post("/api/people/rematch-unnamed")
    def rematch_unnamed_people(
        payload: PeopleRematchUnnamedRequest = Body(default_factory=PeopleRematchUnnamedRequest),
    ) -> dict[str, Any]:
        store = get_people_store(PEOPLE_DB)
        with ctx.lock:
            cfg_thresh = float(
                ctx.settings.get("face_cluster_threshold", DEFAULT_FACE_CLUSTER_THRESHOLD)
            )
        eff_thresh = (
            float(payload.threshold)
            if payload is not None and payload.threshold is not None
            else cfg_thresh
        )
        res = store.rematch_unnamed_faces(threshold=eff_thresh)
        if int(res.get("matched_faces", 0)) > 0:
            ctx.invalidate_avatar_cache(None)
            _sync_library_people_names(store, paths=res.get("affected_paths") or [])
        return {
            "ok": True,
            **res,
            "people": [_format_person_row(p) for p in store.list_people()],
        }

    @app.get("/api/people/face-crop")
    def get_face_crop(path: str, bbox: str = "", size: int = 144) -> Response:
        clean_path = str(path or "").strip()
        if not clean_path:
            raise HTTPException(status_code=400, detail="path is required")
        _require_allowed_path(clean_path, allow_vault=False, allow_reference=True)
        if not os.path.isfile(win_long_path(clean_path)):
            raise HTTPException(status_code=404, detail="Image file not found")
        eff_size = max(48, min(320, int(size or 144)))
        parsed_bbox: Optional[list[float]] = None
        if bbox:
            try:
                parts = [float(x) for x in bbox.split(",")]
                if len(parts) == 4:
                    parsed_bbox = parts
            except ValueError:
                parsed_bbox = None
        try:
            import io as _io
            from PIL import Image as PILImage, ImageOps

            with open_image_safe(win_long_path(clean_path), max_dim=1600) as img:
                if getattr(img, "format", None) == "JPEG":
                    try:
                        img.draft("RGB", (1600, 1600))
                    except Exception:
                        pass
                try:
                    exif = img.getexif()
                    if exif and exif.get(274, 1) != 1:
                        img = ImageOps.exif_transpose(img)
                except Exception:
                    pass
                img_rgb = img.convert("RGB")
                iw, ih = img_rgb.size
                if parsed_bbox is not None:
                    bx, by, bw, bh = parsed_bbox
                    cx = (bx + bw * 0.5) * iw
                    cy = (by + bh * 0.5) * ih
                    side = max(bw * iw, bh * ih) * 1.45
                    x0 = max(0, int(round(cx - side * 0.5)))
                    y0 = max(0, int(round(cy - side * 0.5)))
                    x1 = min(iw, int(round(cx + side * 0.5)))
                    y1 = min(ih, int(round(cy + side * 0.5)))
                    crop = img_rgb.crop((x0, y0, x1, y1)) if (x1 > x0 and y1 > y0) else img_rgb
                else:
                    crop = img_rgb
                crop = crop.resize((eff_size, eff_size), PILImage.Resampling.LANCZOS)
                buf = _io.BytesIO()
                crop.save(buf, format="JPEG", quality=86)
                return Response(
                    content=buf.getvalue(),
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=120"},
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("Face crop failed for %s: %s", clean_path, e)
            raise HTTPException(status_code=500, detail="Face crop failed") from e

    @app.post("/api/culling/analyze-clutter")
    def analyze_clutter(payload: ClutterAnalyzeRequest) -> dict[str, Any]:
        """Runs OpenCLIP zero-shot clutter detection (screenshots, documents, memes, pocket shots, motion blur)."""
        if not is_text_search_ready():
            raise HTTPException(
                status_code=400,
                detail="CLIP Text Encoder is not installed. Download CLIP ViT-B/32 in Settings -> AI -> Model Manager.",
            )
        vision_path = resolve_model_path(ClipTextEncoder.paired_vision_model)
        if not vision_path:
            raise HTTPException(
                status_code=400,
                detail="CLIP Vision model is not installed. Download CLIP ViT-B/32 in Settings -> AI -> Model Manager.",
            )

        target_paths: list[str] = []
        seen: set[str] = set()
        if payload.paths:
            for raw in payload.paths:
                if not isinstance(raw, str) or not raw.strip():
                    continue
                p = raw.strip()
                _require_allowed_path(p, allow_vault=False, allow_reference=True)
                nk = os.path.normcase(os.path.normpath(p))
                if nk not in seen:
                    seen.add(nk)
                    target_paths.append(p)
        else:
            with ctx.lock:
                raw_dups = list(ctx.duplicates)
                processed = set(ctx.state.processed_paths)
            for ds in raw_dups:
                for m in ds.get("metas", []):
                    p = m.get("path")
                    if (
                        isinstance(p, str)
                        and p
                        and p not in processed
                        and p.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)
                    ):
                        nk = os.path.normcase(os.path.normpath(p))
                        if nk not in seen:
                            seen.add(nk)
                            target_paths.append(p)

        if not target_paths:
            return {
                "ok": True,
                "scanned": 0,
                "scanned_files": 0,
                "flagged_count": 0,
                "counts": {},
                "counts_by_type": {},
                "flagged": {},
            }

        with ctx.lock:
            compute_device = ctx.compute_device

        flagged = detect_clutter_batch(
            target_paths,
            compute_device=compute_device,
        )
        with ctx.lock:
            if not payload.paths:
                ctx.clutter_flags = dict(flagged)
            else:
                # Update only analyzed paths
                for p in target_paths:
                    nk = os.path.normcase(os.path.normpath(p))
                    if nk in flagged:
                        ctx.clutter_flags[nk] = flagged[nk]
                    else:
                        ctx.clutter_flags.pop(nk, None)

        counts_by_type: dict[str, int] = {}
        for info in flagged.values():
            ctype = str(info.get("clutter_type") or "")
            if ctype:
                counts_by_type[ctype] = counts_by_type.get(ctype, 0) + 1

        logger.info(
            "Clutter analysis complete: scanned=%d, flagged=%d (%s)",
            len(target_paths),
            len(flagged),
            counts_by_type,
        )
        return {
            "ok": True,
            "scanned": len(target_paths),
            "scanned_files": len(target_paths),
            "flagged_count": len(flagged),
            "counts": counts_by_type,
            "counts_by_type": counts_by_type,
            "flagged": flagged,
        }

    # -- Knockout Survey View & Dual-Monitor Pop-Out (v9.0.0 Phase 1) -------

    def _parse_survey_crop(crop: Optional[str]) -> Optional[tuple[float, float, float, float]]:
        if crop is None or not str(crop).strip():
            return None
        parts = [p.strip() for p in str(crop).split(",")]
        if len(parts) != 4:
            raise HTTPException(
                status_code=400,
                detail="Invalid crop parameter; expected 'x,y,w,h' with 4 floats in [0.0, 1.0]",
            )
        try:
            vals = [float(p) for p in parts]
        except ValueError as e:
            raise HTTPException(
                status_code=400,
                detail="Invalid crop parameter; expected numeric 'x,y,w,h'",
            ) from e
        if not all(math.isfinite(v) for v in vals):
            raise HTTPException(status_code=400, detail="Invalid crop parameter; non-finite values")
        cx, cy, cw, ch = vals
        if cx < 0.0 or cx > 1.0 or cy < 0.0 or cy > 1.0 or cw <= 0.0 or cw > 1.0 or ch <= 0.0 or ch > 1.0:
            raise HTTPException(
                status_code=400,
                detail="Invalid crop parameter; x,y must be in [0,1] and w,h in (0,1]",
            )
        cx = max(0.0, min(1.0, cx))
        cy = max(0.0, min(1.0, cy))
        cw = max(1e-4, min(1.0 - cx, cw))
        ch = max(1e-4, min(1.0 - cy, ch))
        return (round(cx, 5), round(cy, 5), round(cw, 5), round(ch, 5))

    def _store_survey_session(req: SurveySessionRequest) -> tuple[list[str], list[str]]:
        valid_paths: list[str] = []
        norm_to_canon: dict[str, str] = {}
        for raw_p in req.paths:
            if not isinstance(raw_p, str) or not raw_p.strip():
                continue
            p = raw_p.strip()
            _require_allowed_path(p, allow_vault=False, allow_reference=True)
            nk = os.path.normcase(os.path.normpath(p))
            if nk not in norm_to_canon:
                norm_to_canon[nk] = p
                valid_paths.append(p)
                if len(valid_paths) >= 2000:
                    break
        if not valid_paths:
            raise HTTPException(status_code=400, detail="At least one valid path is required")

        valid_selected: list[str] = []
        seen_sel: set[str] = set()
        for raw_sel in req.selected_paths or []:
            if not isinstance(raw_sel, str) or not raw_sel.strip():
                continue
            nk = os.path.normcase(os.path.normpath(raw_sel.strip()))
            if nk in norm_to_canon and nk not in seen_sel:
                seen_sel.add(nk)
                valid_selected.append(norm_to_canon[nk])

        title = (req.title or "Survey View").strip() or "Survey View"
        with ctx._survey_lock:
            ctx.survey_session = {
                "title": title[:160],
                "paths": list(valid_paths),
                "knocked_out": list(valid_selected),
                "updated_at": time.time(),
            }
        return valid_paths, valid_selected

    @app.get("/api/survey/tile")
    def get_survey_tile(
        path: str,
        size: int = 640,
        crop: Optional[str] = None,
    ) -> Response:
        raw_p = path.strip() if isinstance(path, str) else ""
        if not raw_p:
            raise HTTPException(status_code=400, detail="path is required")
        _require_allowed_path(raw_p, allow_vault=False, allow_reference=True)
        long_p = win_long_path(raw_p)
        if not os.path.isfile(long_p):
            if crop is None and ctx.offline_thumb_cache.max_bytes > 0:
                offline_webp = ctx.offline_thumb_cache.get_bytes(raw_p)
                if offline_webp is not None:
                    return Response(
                        content=offline_webp,
                        media_type="image/webp",
                        headers={
                            "Cache-Control": "private, max-age=300",
                            "X-GlassBox-Thumb-Source": "offline-disk-cache",
                        },
                    )
            raise HTTPException(status_code=404, detail="Image file not found")

        eff_size = max(240, min(1200, int(size or 640)))
        crop_tuple = _parse_survey_crop(crop)

        try:
            tile_st = os.stat(long_p)
            mtime_ns = int(tile_st.st_mtime_ns)
            tile_fsize = int(tile_st.st_size)
        except OSError:
            raise HTTPException(status_code=404, detail="Image file not found")

        resolved_key = os.path.normcase(os.path.realpath(raw_p))
        cache_key = (resolved_key, mtime_ns, eff_size, crop_tuple)
        cached = ctx.get_survey_tile_cached(cache_key)
        if cached is not None:
            return Response(
                content=cached,
                media_type="image/jpeg",
                headers={"Cache-Control": "private, max-age=300"},
            )

        if crop_tuple is None and eff_size <= 320:
            show_ed, cat_s = _get_preview_cache_context()
            thumb_cached = ctx.get_thumb_bytes(
                (os.path.normcase(raw_p), eff_size, mtime_ns, tile_fsize, show_ed, cat_s)
            )
            if thumb_cached is None:
                thumb_cached = ctx.get_thumb_bytes((raw_p, eff_size))
            if thumb_cached is None and resolved_key != raw_p:
                thumb_cached = ctx.get_thumb_bytes((resolved_key, eff_size))
            if thumb_cached is not None:
                return Response(
                    content=thumb_cached,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=300"},
                )

        try:
            if crop_tuple is None:
                edited_tile = _try_catalog_preview_jpeg(raw_p, eff_size, 84)
                if edited_tile is not None:
                    ctx.put_survey_tile_cached(cache_key, edited_tile)
                    if ctx.offline_thumb_cache.max_bytes > 0:
                        ctx.offline_thumb_cache.put_from_jpeg_bytes(raw_p, edited_tile, src_mtime_ns=mtime_ns)
                    return Response(
                        content=edited_tile,
                        media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=300"},
                    )

            def _decode_tile(low_mem: bool = False) -> bytes:
                draft_mult = 1 if low_mem else 2
                resample = Image.Resampling.BILINEAR if low_mem else Image.Resampling.LANCZOS
                tile_max_dim = (eff_size * draft_mult) if crop_tuple is None else None
                with open_image_safe(long_p, max_dim=tile_max_dim) as raw_img:
                    exif = raw_img.getexif()
                    orientation = int(exif.get(274, 1)) if exif else 1
                    if crop_tuple is None and raw_img.format == "JPEG":
                        try:
                            raw_img.draft("RGB", (eff_size * draft_mult, eff_size * draft_mult))
                        except Exception:
                            pass
                    img = raw_img
                    created_imgs: list[Any] = []
                    try:
                        if crop_tuple is None:
                            # Shrink BEFORE exif_transpose so rotated high-MP JPEGs only allocate ~0.3 MB instead of ~72 MB
                            img.thumbnail((eff_size, eff_size), resample, reducing_gap=2.0)
                            if orientation != 1:
                                img = ImageOps.exif_transpose(img)
                                if img is not raw_img:
                                    created_imgs.append(img)
                        else:
                            if orientation != 1:
                                img = ImageOps.exif_transpose(img)
                                if img is not raw_img:
                                    created_imgs.append(img)
                            iw, ih = img.size
                            if iw > 0 and ih > 0:
                                cx, cy, cw, ch = crop_tuple
                                x0 = int(round(cx * iw))
                                y0 = int(round(cy * ih))
                                x1 = int(round((cx + cw) * iw))
                                y1 = int(round((cy + ch) * ih))
                                min_w = min(16, iw)
                                min_h = min(16, ih)
                                if x1 - x0 < min_w:
                                    mid_x = (x0 + x1) // 2
                                    x0 = max(0, min(iw - min_w, mid_x - min_w // 2))
                                    x1 = x0 + min_w
                                if y1 - y0 < min_h:
                                    mid_y = (y0 + y1) // 2
                                    y0 = max(0, min(ih - min_h, mid_y - min_h // 2))
                                    y1 = y0 + min_h
                                x0 = max(0, min(iw - 1, x0))
                                y0 = max(0, min(ih - 1, y0))
                                x1 = max(x0 + 1, min(iw, x1))
                                y1 = max(y0 + 1, min(ih, y1))
                                cropped = img.crop((x0, y0, x1, y1))
                                created_imgs.append(cropped)
                                img = cropped
                            img.thumbnail((eff_size, eff_size), resample, reducing_gap=2.0)

                        if img.mode != "RGB":
                            rgb = img.convert("RGB")
                            created_imgs.append(rgb)
                            img = rgb
                        buf = BytesIO()
                        img.save(buf, format="JPEG", quality=84)
                        return buf.getvalue()
                    finally:
                        for tmp_im in created_imgs:
                            try:
                                tmp_im.close()
                            except Exception:
                                pass

            def _decode_tile_cv2_fallback() -> Optional[bytes]:
                try:
                    import importlib

                    cv2: Any = importlib.import_module("cv2")
                    import numpy as np
                except Exception:
                    return None
                try:
                    raw_bytes = np.fromfile(long_p, dtype=np.uint8)
                    if raw_bytes.size == 0:
                        return None
                    flag = cv2.IMREAD_REDUCED_COLOR_4 if eff_size > 480 else cv2.IMREAD_REDUCED_COLOR_8
                    bgr = cv2.imdecode(raw_bytes, flag)
                    if bgr is None or bgr.size == 0:
                        return None
                    h, w = bgr.shape[:2]
                    scale = min(1.0, float(eff_size) / float(max(w, h, 1)))
                    if scale < 1.0:
                        bgr = cv2.resize(
                            bgr,
                            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                            interpolation=cv2.INTER_AREA,
                        )
                    ok_enc, enc_buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
                    if ok_enc:
                        return enc_buf.tobytes()
                except Exception:
                    return None
                return None

            with ctx._tile_decode_sem:
                try:
                    jpeg_bytes = _decode_tile(low_mem=False)
                except MemoryError:
                    gc.collect()
                    fb = _decode_tile_cv2_fallback() if crop_tuple is None else None
                    if fb is not None:
                        jpeg_bytes = fb
                    else:
                        jpeg_bytes = _decode_tile(low_mem=True)
            ctx.put_survey_tile_cached(cache_key, jpeg_bytes)
            if crop_tuple is None and ctx.offline_thumb_cache.max_bytes > 0:
                ctx.offline_thumb_cache.put_from_jpeg_bytes(raw_p, jpeg_bytes, src_mtime_ns=mtime_ns)
            return Response(
                content=jpeg_bytes,
                media_type="image/jpeg",
                headers={"Cache-Control": "private, max-age=300"},
            )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("Survey tile generation failed for %s: %s", raw_p, e)
            raise HTTPException(status_code=500, detail="Survey tile failed") from e

    @app.post("/api/survey/session")
    def post_survey_session(req: SurveySessionRequest) -> dict[str, Any]:
        valid_paths, _ = _store_survey_session(req)
        return {"ok": True, "url": "/survey.html", "count": len(valid_paths)}

    # Persistent Winner / Loser markers (Knockout Survey + VLM Compare).
    # Stored server-side in library.db because the WebView runs on a random
    # localhost port per launch, so browser localStorage does not survive restarts.
    @app.get("/api/survey/marks")
    def get_survey_marks() -> dict[str, Any]:
        marks = ctx.get_library_store().get_survey_marks()
        return {"ok": True, **marks}

    @app.put("/api/survey/marks")
    def put_survey_marks(req: SurveyMarksRequest) -> dict[str, Any]:
        counts = ctx.get_library_store().replace_survey_marks(req.winners, req.losers)
        return {"ok": True, **counts}

    @app.delete("/api/survey/marks")
    def delete_survey_marks() -> dict[str, Any]:
        removed = ctx.get_library_store().clear_survey_marks()
        return {"ok": True, "removed": removed}

    @app.get("/api/survey/session")
    def get_survey_session() -> dict[str, Any]:
        with ctx._survey_lock:
            title = str(ctx.survey_session.get("title") or "Survey View")
            paths = list(ctx.survey_session.get("paths") or [])
            knocked_out = list(ctx.survey_session.get("knocked_out") or [])
            updated_at = float(ctx.survey_session.get("updated_at") or 0.0)

        meta_by_norm: dict[str, dict[str, Any]] = {}
        if paths:
            active_sets, _, _, _ = ctx.build_active_sets()
            for ds in active_sets:
                for m in ds.get("metas", []):
                    mp = m.get("path")
                    if isinstance(mp, str) and mp:
                        nk = os.path.normcase(os.path.normpath(mp))
                        if nk not in meta_by_norm:
                            meta_by_norm[nk] = m

        lib_by_norm: dict[str, dict[str, Any]] = {}
        if paths:
            try:
                lib_by_norm = ctx.get_library_store().get_items_by_paths(paths)
            except Exception:
                lib_by_norm = {}
        with ctx.lock:
            survey_naming = normalize_xmp_naming(ctx.settings.get("xmp_sidecar_naming", "filename"))

        items: list[dict[str, Any]] = []
        for p in paths:
            nk = os.path.normcase(os.path.normpath(p))
            m = meta_by_norm.get(nk)
            lib_it = lib_by_norm.get(nk)
            if m is not None:
                res = m.get("resolution")
                w = int(res[0]) if isinstance(res, (list, tuple)) and len(res) == 2 else (lib_it.get("width") if lib_it else None)
                h = int(res[1]) if isinstance(res, (list, tuple)) and len(res) == 2 else (lib_it.get("height") if lib_it else None)
                faces = list(m.get("faces") or [])
                primary_eye_center: Optional[list[float]] = None
                if faces and isinstance(faces[0], dict):
                    le = faces[0].get("left_eye")
                    re_pt = faces[0].get("right_eye")
                    if (
                        isinstance(le, (list, tuple))
                        and len(le) == 2
                        and isinstance(re_pt, (list, tuple))
                        and len(re_pt) == 2
                    ):
                        primary_eye_center = [
                            round((float(le[0]) + float(re_pt[0])) * 0.5, 5),
                            round((float(le[1]) + float(re_pt[1])) * 0.5, 5),
                        ]
                people = list(m.get("people") or [])
                people_names = [
                    str(pe["name"])
                    for pe in people
                    if isinstance(pe, dict) and pe.get("name")
                ] or (list(lib_it.get("people_names") or []) if lib_it else [])
                dev_info = (
                    detect_xmp_develop_edits(p, preferred_naming=survey_naming)
                    if not m.get("xmp_edited") and os.path.isfile(win_long_path(p))
                    else {"xmp_edited": bool(m.get("xmp_edited")), "edit_source": str(m.get("edit_source") or "")}
                )
                xmp_edited = bool(m.get("xmp_edited") or dev_info.get("xmp_edited") or (lib_it and lib_it.get("has_develop_edits")))
                edit_source = str(m.get("edit_source") or dev_info.get("edit_source") or "")
                items.append(
                    {
                        "path": p,
                        "filename": os.path.basename(p),
                        "name": m.get("name") or os.path.basename(p),
                        "size": int(m.get("size") or (lib_it.get("size") if lib_it else 0) or 0),
                        "width": w,
                        "height": h,
                        "resolution": res,
                        "sharpness": m.get("sharpness") if m.get("sharpness") is not None else (lib_it.get("sharpness") if lib_it else None),
                        "quality_score": m.get("quality_score") if m.get("quality_score") is not None else (lib_it.get("quality_score") if lib_it else None),
                        "aesthetic_score": m.get("aesthetic_score") if m.get("aesthetic_score") is not None else (lib_it.get("aesthetic_score") if lib_it else None),
                        "taste_score": m.get("taste_score") if m.get("taste_score") is not None else (lib_it.get("taste_score") if lib_it else None),
                        "xmp_rating": m.get("xmp_rating") if m.get("xmp_rating") is not None else (lib_it.get("xmp_rating") if lib_it else None),
                        "xmp_label": str(m.get("xmp_label") or (lib_it.get("xmp_label") if lib_it else "") or ""),
                        "lr_edited": bool(m.get("lr_edited", False)),
                        "lr_rating": m.get("lr_rating"),
                        "lr_pick": m.get("lr_pick"),
                        "xmp_edited": xmp_edited,
                        "has_develop_edits": xmp_edited,
                        "edit_source": edit_source,
                        "is_best": bool(m.get("is_best", False)),
                        "is_blink": bool(m.get("is_blink", False)),
                        "any_smile": bool(m.get("any_smiling", False)),
                        "any_smiling": bool(m.get("any_smiling", False)),
                        "any_eye_contact": bool(m.get("any_looking_at_camera", False)),
                        "any_looking_at_camera": bool(m.get("any_looking_at_camera", False)),
                        "any_looking_away": bool(m.get("any_looking_away", False)),
                        "any_mouth_open": bool(m.get("any_mouth_open", False)),
                        "any_wink": bool(m.get("any_wink", False)),
                        "is_blurry": bool(m.get("is_blurry", False)),
                        "exposure_status": str(m.get("exposure_status") or (lib_it.get("exposure_status") if lib_it else "") or "balanced"),
                        "is_tilted_horizon": bool(m.get("is_tilted_horizon", False)),
                        "horizon_tilt_deg": float(m.get("horizon_tilt_deg") or 0.0),
                        "clutter_type": str(m.get("clutter_type") or ""),
                        "faces": faces,
                        "primary_eye_center": primary_eye_center,
                        "people": people,
                        "people_names": people_names,
                        "xmp_tags": list(m.get("xmp_tags") or (lib_it.get("xmp_tags") if lib_it else []) or []),
                        "camera_model": str(m.get("camera_model") or (lib_it.get("camera") if lib_it else "") or ""),
                        "lens_model": str(m.get("lens_model") or (lib_it.get("lens") if lib_it else "") or ""),
                    }
                )
            elif lib_it is not None:
                w = lib_it.get("width")
                h = lib_it.get("height")
                dev_info = (
                    detect_xmp_develop_edits(p, preferred_naming=survey_naming)
                    if os.path.isfile(win_long_path(p))
                    else {"xmp_edited": False, "edit_source": ""}
                )
                xmp_edited = bool(lib_it.get("has_develop_edits") or dev_info.get("xmp_edited"))
                sh_val = lib_it.get("sharpness")
                items.append(
                    {
                        "path": p,
                        "filename": str(lib_it.get("filename") or os.path.basename(p)),
                        "name": str(lib_it.get("filename") or os.path.basename(p)),
                        "size": int(lib_it.get("size") or 0),
                        "width": w,
                        "height": h,
                        "resolution": [int(w), int(h)] if w and h else None,
                        "sharpness": sh_val,
                        "quality_score": lib_it.get("quality_score"),
                        "aesthetic_score": lib_it.get("aesthetic_score"),
                        "taste_score": lib_it.get("taste_score"),
                        "xmp_rating": lib_it.get("xmp_rating"),
                        "xmp_label": str(lib_it.get("xmp_label") or ""),
                        "xmp_edited": xmp_edited,
                        "has_develop_edits": xmp_edited,
                        "edit_source": str(dev_info.get("edit_source") or ("XMP Develop" if xmp_edited else "")),
                        "is_best": False,
                        "is_blink": bool(lib_it.get("is_blink", False)),
                        "any_smile": bool(lib_it.get("any_smile", False)),
                        "any_eye_contact": bool(lib_it.get("any_eye_contact", False)),
                        "is_blurry": bool(sh_val is not None and 0 < float(sh_val) < 12.0),
                        "exposure_status": str(lib_it.get("exposure_status") or "balanced"),
                        "clutter_type": str(lib_it.get("clutter_type") or ""),
                        "faces": [],
                        "primary_eye_center": None,
                        "people": [],
                        "people_names": list(lib_it.get("people_names") or []),
                        "xmp_tags": list(lib_it.get("xmp_tags") or []),
                        "camera_model": str(lib_it.get("camera") or ""),
                        "lens_model": str(lib_it.get("lens") or ""),
                    }
                )
            else:
                try:
                    fsize = int(os.stat(win_long_path(p)).st_size)
                except OSError:
                    fsize = 0
                dev_info = (
                    detect_xmp_develop_edits(p, preferred_naming=survey_naming)
                    if os.path.isfile(win_long_path(p))
                    else {"xmp_edited": False, "edit_source": ""}
                )
                items.append(
                    {
                        "path": p,
                        "filename": os.path.basename(p),
                        "name": os.path.basename(p),
                        "size": fsize,
                        "width": None,
                        "height": None,
                        "sharpness": None,
                        "quality_score": None,
                        "xmp_edited": bool(dev_info.get("xmp_edited")),
                        "has_develop_edits": bool(dev_info.get("xmp_edited")),
                        "edit_source": str(dev_info.get("edit_source") or ""),
                        "is_best": False,
                        "is_blink": False,
                        "any_smile": False,
                        "any_eye_contact": False,
                        "is_blurry": False,
                        "faces": [],
                        "primary_eye_center": None,
                        "people": [],
                        "people_names": [],
                        "xmp_tags": [],
                    }
                )

        return {
            "ok": True,
            "title": title,
            "items": items,
            "knocked_out": knocked_out,
            "updated_at": updated_at,
        }

    @app.post("/api/survey/knockout")
    def post_survey_knockout(req: SurveyKnockoutRequest) -> dict[str, Any]:
        raw_p = req.path.strip()
        _require_allowed_path(raw_p, allow_vault=False, allow_reference=True)
        target_nk = os.path.normcase(os.path.normpath(raw_p))
        with ctx._survey_lock:
            current: list[str] = list(ctx.survey_session.get("knocked_out") or [])
            filtered = [p for p in current if os.path.normcase(os.path.normpath(p)) != target_nk]
            if req.knocked_out:
                filtered.append(raw_p)
            ctx.survey_session["knocked_out"] = filtered
            ctx.survey_session["updated_at"] = time.time()
            out_ko = list(filtered)
        return {"ok": True, "knocked_out": out_ko}

    def _open_popout_app_window(url: str, *, width: int = 960, height: int = 900) -> bool:
        """Opens a localhost pop-out URL in a standalone borderless Edge/Chrome --app window (no tabs/URL bar), falling back to webbrowser.open."""
        if not url.startswith("http://127.0.0.1:"):
            return False
        if os.name == "nt":
            candidates: list[str] = []
            for env_key in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
                base = os.environ.get(env_key, "")
                if not base:
                    continue
                candidates.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
                candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
            for name in ("msedge", "chrome"):
                found = shutil.which(name)
                if found:
                    candidates.append(found)
            for exe in candidates:
                if exe and os.path.isfile(exe):
                    try:
                        subprocess.Popen(  # nosec B603 - allowlisted local Edge/Chrome binary with localhost --app URL
                            [exe, f"--app={url}", f"--window-size={int(width)},{int(height)}"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                        return True
                    except OSError as exc:
                        logger.debug("App-mode pop-out launch failed via %s: %s", exe, exc)
        try:
            return bool(webbrowser.open(url))
        except Exception as exc:
            logger.warning("Failed to open pop-out window: %s", exc)
            return False

    @app.post("/api/window/survey")
    def post_window_survey(req: SurveySessionRequest, request: Request) -> dict[str, Any]:
        valid_paths, _ = _store_survey_session(req)
        survey_url = f"{str(request.base_url).rstrip('/')}/survey.html"
        opened = False
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            opened = _open_popout_app_window(survey_url, width=1280, height=880)
        return {"ok": True, "url": survey_url, "opened": opened, "count": len(valid_paths)}

    @app.post("/api/inspector/focus")
    def post_inspector_focus(payload: dict[str, Any]) -> dict[str, Any]:
        item = payload.get("item") if isinstance(payload, dict) else None
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]:
            with ctx.lock:
                seq = int(getattr(ctx, "_inspector_focus_seq", 0)) + 1
                ctx._inspector_focus_seq = seq
                ctx._inspector_focus_item = dict(item)
            return {"ok": True, "seq": seq}
        return {"ok": True, "seq": int(getattr(ctx, "_inspector_focus_seq", 0))}

    @app.get("/api/inspector/focus")
    def get_inspector_focus() -> dict[str, Any]:
        with ctx.lock:
            seq = int(getattr(ctx, "_inspector_focus_seq", 0))
            item = getattr(ctx, "_inspector_focus_item", None)
        return {"ok": True, "seq": seq, "item": dict(item) if isinstance(item, dict) else None}

    @app.post("/api/window/inspector")
    def post_window_inspector(payload: dict[str, Any], request: Request) -> dict[str, Any]:
        item = payload.get("item") if isinstance(payload, dict) else None
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]:
            with ctx.lock:
                ctx._inspector_focus_seq = int(getattr(ctx, "_inspector_focus_seq", 0)) + 1
                ctx._inspector_focus_item = dict(item)
        insp_url = f"{str(request.base_url).rstrip('/')}/inspector.html"
        opened = False
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            opened = _open_popout_app_window(insp_url, width=900, height=920)
        return {"ok": True, "url": insp_url, "opened": opened}

    # -- Non-Destructive XMP Metadata Editor (v9.5.0 Step 2) ----------------

    @app.get("/api/xmp/metadata")
    def get_xmp_metadata(path: str = Query(..., min_length=1)) -> dict[str, Any]:
        raw_p = path.strip()
        _require_allowed_path(raw_p, allow_vault=False, allow_reference=True)
        with ctx.lock:
            naming = normalize_xmp_naming(ctx.settings.get("xmp_sidecar_naming", "filename"))
        try:
            meta = read_xmp_metadata(raw_p, preferred_naming=naming)
            tags = read_xmp_tags(raw_p, use_cache=False, preferred_naming=naming)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        in_catalog = False
        try:
            if ctx.lightroom_index.is_connected() and ctx.lightroom_index.lookup(raw_p) is not None:
                in_catalog = True
            elif ctx.darktable_adapter.is_connected() and ctx.darktable_adapter.lookup(raw_p) is not None:
                in_catalog = True
        except Exception:
            in_catalog = False
        return {"ok": True, "path": raw_p, **meta, "tags": tags, "in_catalog": in_catalog}

    @app.post("/api/xmp/metadata")
    def post_xmp_metadata(req: XmpMetadataWriteRequest) -> dict[str, Any]:
        validated_paths: list[str] = []
        for raw_p in req.paths:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            _require_allowed_path(p_str, allow_vault=False, allow_reference=True)
            if ctx.is_path_protected(p_str):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot edit XMP metadata inside a protected reference folder",
                )
            validated_paths.append(p_str)
        if not validated_paths:
            raise HTTPException(status_code=400, detail="No valid paths provided")

        fields_set = set(req.model_fields_set)
        rating_arg = req.rating if "rating" in fields_set else _XMP_META_UNSET
        label_arg = req.label if "label" in fields_set else _XMP_META_UNSET
        title_arg = req.title if "title" in fields_set else _XMP_META_UNSET
        desc_arg = req.description if "description" in fields_set else _XMP_META_UNSET
        loc_arg = req.location if "location" in fields_set else _XMP_META_UNSET
        tags_arg = req.tags if "tags" in fields_set else _XMP_META_UNSET
        add_tags_arg = req.add_tags if "add_tags" in fields_set else _XMP_META_UNSET
        remove_tags_arg = req.remove_tags if "remove_tags" in fields_set else _XMP_META_UNSET
        if (
            rating_arg is _XMP_META_UNSET
            and label_arg is _XMP_META_UNSET
            and title_arg is _XMP_META_UNSET
            and desc_arg is _XMP_META_UNSET
            and loc_arg is _XMP_META_UNSET
            and tags_arg is _XMP_META_UNSET
            and add_tags_arg is _XMP_META_UNSET
            and remove_tags_arg is _XMP_META_UNSET
        ):
            raise HTTPException(
                status_code=400,
                detail="Specify at least one metadata field (rating, label, title, description, location, tags).",
            )

        with ctx.lock:
            naming = normalize_xmp_naming(ctx.settings.get("xmp_sidecar_naming", "filename"))
            pair_raw_jpeg = bool(ctx.settings.get("pair_raw_jpeg", False))

        if pair_raw_jpeg:
            validated_paths = expand_paths_with_pairs(
                validated_paths,
                enabled=True,
                allowed_fn=lambda p: (
                    ctx.is_path_allowed(p, allow_vault=False, allow_reference=True)
                    and not ctx.is_path_protected(p)
                ),
            )

        def _mirror_xmp_to_library(_action: str, _sidecars: list[str]) -> None:
            try:
                lib_store = ctx.get_library_store()
                for img_p in validated_paths:
                    cur = read_xmp_metadata(img_p, preferred_naming=naming)
                    cur_tags = read_xmp_tags(img_p, use_cache=False, preferred_naming=naming)
                    lib_store.upsert_xmp_metadata_by_path(
                        img_p,
                        rating=cur["rating"],
                        label=cur["label"],
                        title=cur["title"],
                        description=cur["description"],
                        xmp_tags=cur_tags,
                    )
            except Exception as exc:
                logger.debug("Library XMP metadata mirror skipped: %s", exc)

        cmd = WriteXmpMetadataCommand(
            target_paths=validated_paths,
            rating=rating_arg,
            label=label_arg,
            title=title_arg,
            description=desc_arg,
            location=loc_arg,
            tags=tags_arg,
            add_tags=add_tags_arg,
            remove_tags=remove_tags_arg,
            naming=naming,
            on_complete=_mirror_xmp_to_library,
        )
        ok = ctx.state.execute_command(cmd)
        if not ok:
            raise HTTPException(status_code=500, detail="Failed to write XMP metadata")

        return {
            "ok": True,
            "updated": int(cmd.files_written),
            "can_undo": ctx.state.can_undo(),
            "undo_label": ctx.state.undo_label or cmd.undo_label,
        }

    @app.post("/api/xmp/enrich")
    def post_xmp_enrich(req: XmpEnrichRequest) -> dict[str, Any]:
        validated_paths: list[str] = []
        cmd_items: list[dict[str, Any]] = []
        for item in req.items:
            p_str = str(item.path or "").strip()
            if not p_str:
                continue
            _require_allowed_path(p_str, allow_vault=False, allow_reference=True)
            if ctx.is_path_protected(p_str):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot edit XMP metadata inside a protected reference folder",
                )
            fields_set = set(item.model_fields_set)
            title_val = item.title if "title" in fields_set else None
            desc_val = item.description if "description" in fields_set else None
            rating_val = item.rating if "rating" in fields_set else None
            label_val = item.label if "label" in fields_set else None
            tags_val = list(item.tags or []) if ("tags" in fields_set and item.tags is not None) else []
            has_meta = any(v is not None for v in (title_val, desc_val, rating_val, label_val))
            has_tags = any(isinstance(t, str) and t.strip() for t in tags_val)
            if not has_meta and not has_tags:
                continue
            validated_paths.append(p_str)
            cmd_items.append(
                {
                    "path": p_str,
                    "title": title_val,
                    "description": desc_val,
                    "rating": rating_val,
                    "label": label_val,
                    "tags": tags_val,
                }
            )

        if not cmd_items:
            raise HTTPException(
                status_code=400,
                detail="Specify at least one valid item with metadata or tags to enrich.",
            )

        with ctx.lock:
            default_naming = ctx.settings.get("xmp_sidecar_naming", "filename")
        naming = normalize_xmp_naming(req.xmp_sidecar_naming or default_naming)

        def _mirror_xmp_enrich_to_library(_action: str, _sidecars: list[str]) -> None:
            try:
                lib_store = ctx.get_library_store()
                for img_p in validated_paths:
                    cur = read_xmp_metadata(img_p, preferred_naming=naming)
                    fresh_tags = read_xmp_tags(img_p, use_cache=False, preferred_naming=naming)
                    lib_store.upsert_xmp_metadata_by_path(
                        img_p,
                        rating=cur["rating"],
                        label=cur["label"],
                        title=cur["title"],
                        description=cur["description"],
                        xmp_tags=fresh_tags,
                    )
            except Exception as exc:
                logger.debug("Library XMP enrich mirror skipped: %s", exc)

        cmd = WriteXmpEnrichCommand(
            items=cmd_items,
            naming=naming,
            on_complete=_mirror_xmp_enrich_to_library,
        )
        ok = ctx.state.execute_command(cmd)
        if not ok:
            raise HTTPException(status_code=500, detail="Failed to write XMP enrich sidecar")
        ctx.save_session()

        return {
            "ok": True,
            "updated": int(cmd.files_written),
            "updated_count": int(cmd.files_written),
            "skipped_protected": 0,
            "errors": [],
            "can_undo": ctx.state.can_undo(),
            "can_redo": ctx.state.can_redo(),
            "undo_label": ctx.state.undo_label or cmd.undo_label,
            "redo_label": ctx.state.redo_label,
        }

    # -- Modular Routers (Creative Media, VLM Co-Pilot, Integrity & Backup) -
    router_deps: dict[str, Any] = {
        "require_allowed_path": _require_allowed_path,
        "get_exports_dir": lambda: EXPORTS_DIR,
        "get_app_dir": lambda: APP_DIR,
        "get_models_dir": lambda: MODELS_DIR,
        "get_people_db": lambda: PEOPLE_DB,
        "get_ocr_packages_dir": lambda: OCR_PACKAGES_DIR,
        "get_app_version": lambda: APP_VERSION,
        "extract_text_for_photo": lambda *a, **kw: extract_text_for_photo(*a, **kw),
        "extract_text_batch": lambda *a, **kw: extract_text_batch(*a, **kw),
        "grab_video_frame_as_jpg": lambda *a, **kw: grab_video_frame_as_jpg(*a, **kw),
        "reverse_search_faces_from_image": lambda *a, **kw: reverse_search_faces_from_image(*a, **kw),
        "get_ocr_backend_info": lambda *a, **kw: get_ocr_backend_info(*a, **kw),
        "set_preferred_ocr_engine": lambda *a, **kw: set_preferred_ocr_engine(*a, **kw),
        "ensure_ocr_packages_on_path": lambda *a, **kw: ensure_ocr_packages_on_path(*a, **kw),
        "group_similar_documents": lambda *a, **kw: group_similar_documents(*a, **kw),
        "get_people_store": lambda *a, **kw: get_people_store(*a, **kw),
        "index_video_scenes_batch": lambda *a, **kw: index_video_scenes_batch(*a, **kw),
        "get_semantic_encoder_info": lambda *a, **kw: get_semantic_encoder_info(*a, **kw),
        "get_hash_cache": lambda *a, **kw: get_hash_cache(*a, **kw),
        "on_rename_complete": _on_rename_complete,
        "get_catalog_actions_file": lambda: CATALOG_ACTIONS_FILE,
        "get_darktable_plugin_dir": lambda: DARKTABLE_PLUGIN_DIR,
        "get_lightroom_plugin_dir": lambda: LIGHTROOM_PLUGIN_DIR,
        "export_catalog_actions": lambda *a, **kw: export_catalog_actions(*a, **kw),
        "install_darktable_lua_bridge": lambda *a, **kw: install_darktable_lua_bridge(*a, **kw),
        "get_catalog_preview_cache_status": lambda *a, **kw: get_catalog_preview_cache_status(*a, **kw),
        "invalidate_catalog_preview_caches": lambda *a, **kw: invalidate_catalog_preview_caches(*a, **kw),
        "resolve_catalog_and_xmp_edit_meta": _resolve_catalog_and_xmp_edit_meta,
        "get_library_sync_worker_cls": lambda: LibrarySyncWorker,
        "get_clip_text_encoder_cls": lambda: ClipTextEncoder,
        "select_highlights_mmr": lambda *a, **kw: select_highlights_mmr(*a, **kw),
    }
    app.include_router(build_catalog_router(ctx, router_deps))
    app.include_router(build_library_router(ctx, router_deps))
    app.include_router(build_creative_media_router(ctx, router_deps))
    app.include_router(build_vlm_router(ctx, router_deps))
    app.include_router(build_integrity_backup_router(ctx, router_deps))
    app.include_router(build_mobile_companion_router(ctx, router_deps))
    app.include_router(build_workflow_tools_router(ctx, router_deps))

    @app.delete("/api/people")
    def clear_all_people() -> dict[str, Any]:
        store = get_people_store(PEOPLE_DB)
        wiped = store.clear_all(clear_hash_cache=True)
        ctx.invalidate_avatar_cache(None)
        return {"ok": True, **wiped}

    @app.post("/api/export")
    def export_results(payload: ExportRequest) -> dict[str, Any]:
        fmt = payload.format.lower().strip()
        if fmt not in ("html", "csv", "json"):
            raise HTTPException(status_code=400, detail="format must be 'html', 'csv', or 'json'")

        os.makedirs(EXPORTS_DIR, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(EXPORTS_DIR, f"glassbox_report_{timestamp}.{fmt}")

        active_sets, total_wasted, stats, active_empty = ctx.build_active_sets()
        with ctx.lock:
            mode = ctx.mode
            scan_path_str = ", ".join(ctx.folders) if ctx.folders else "N/A"

        try:
            if fmt == "html":
                report_dups = [
                    {
                        "size": s["size"],
                        "metas": s["metas"],
                        "similarity_scores": [m["similarity"] for m in s["metas"]],
                    }
                    for s in active_sets
                ]
                generate_enhanced_html_report(out_path, report_dups, total_wasted, scan_path_str)
            elif fmt == "csv":
                with open(out_path, "w", encoding="utf-8", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow(["set_id", "size", "path", "mtime", "resolution", "similarity", "is_best"])
                    for s in active_sets:
                        for m in s["metas"]:
                            res = f"{m['resolution'][0]}x{m['resolution'][1]}" if m["resolution"] else ""
                            writer.writerow([
                                s["id"],
                                m["size"],
                                m["path"],
                                m["mtime"],
                                res,
                                m["similarity"],
                                m["is_best"],
                            ])
            else:  # json
                export_payload = {
                    "version": APP_VERSION,
                    "generated_at": datetime.now().isoformat(),
                    "mode": mode,
                    "folders": ctx.folders,
                    "total_sets": len(active_sets),
                    "total_wasted_space": total_wasted,
                    "dashboard_stats": stats,
                    "sets": active_sets,
                    "empty_folders": active_empty,
                }
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump(export_payload, f, indent=2)
        except OSError as e:
            logger.error("Export failed: %s", e)
            raise HTTPException(status_code=500, detail=f"Export failed: {e}")

        return {"ok": True, "path": out_path}

    return app
