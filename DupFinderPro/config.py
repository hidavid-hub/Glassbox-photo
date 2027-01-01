from __future__ import annotations

import os
import shutil
import sys
from PIL import Image

# --- Application Info ---
APP_NAME = "GlassBox Photo"
APP_SLUG = "GlassBoxPhoto"
APP_VERSION = "9.30.13"
VERSION = APP_VERSION

# --- Constants ---
RESULTS_PER_PAGE = 1000  # Optimized for smooth scrolling with VirtualList
DEFAULT_SIMILARITY_THRESHOLD = 5
MAX_SIMILAR_SET_SIZE = 35

# --- Supported File Types ---
SUPPORTED_HEIC_EXTENSIONS = ('.heic', '.heif')
SUPPORTED_RAW_EXTENSIONS = (
    '.cr2', '.cr3', '.crw', '.nef', '.nrw', '.arw', '.srf', '.sr2',
    '.dng', '.orf', '.rw2', '.raf', '.pef',
)
SUPPORTED_VIDEO_EXTENSIONS = ('.mp4', '.mkv', '.avi', '.mov', '.wmv', '.webm', '.m4v', '.flv')
SUPPORTED_AUDIO_EXTENSIONS = ('.mp3', '.flac', '.m4a', '.wav', '.ogg', '.aac', '.wma', '.opus')
SUPPORTED_IMAGE_EXTENSIONS = (
    '.png', '.jpg', '.jpeg', '.bmp', '.webp',
    *SUPPORTED_HEIC_EXTENSIONS,
    *SUPPORTED_RAW_EXTENSIONS,
)

# Default extensions for exact duplicate scanning
DEFAULT_EXACT_EXTENSIONS = (
    # Documents
    '.pdf', '.doc', '.docx', '.txt', '.rtf', '.odt', '.xls', '.xlsx', '.ppt', '.pptx',
    # Archives
    '.zip', '.rar', '.7z', '.tar', '.gz', '.bz2',
    # Videos
    '.mp4', '.avi', '.mkv', '.mov', '.wmv', '.flv', '.webm',
    # Audio
    '.mp3', '.wav', '.flac', '.aac', '.ogg', '.m4a',
    # Images (for exact matching)
    '.png', '.jpg', '.jpeg', '.bmp', '.gif', '.webp', '.tiff',
    # Executables
    '.exe', '.dll', '.so', '.dylib',
    # Other
    '.iso', '.dmg', '.apk'
)

# --- Hashing Algorithms ---
EXACT_HASH_ALGORITHMS = {
    "xxHash": "xxHash (Fastest)",
    "SHA-256": "SHA-256 (Secure, Slower)"
}
SIMILAR_HASH_ALGORITHMS = {
    "dHash": "dHash (Fast & Robust)",
    "pHash": "pHash (Accurate)",
    "AI-Embedding": "AI Embedding (Visual Semantics)",
}

# --- Paths (PyInstaller frozen-safe) ---
RESOURCE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
BASE_DIR = (
    os.path.dirname(sys.executable)
    if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.abspath(__file__))
)
def resolve_app_dir(home_dir: str | None = None) -> str:
    """Resolves the user data directory (~/.GlassBoxPhoto), migrating ~/.DupFinderPro on first run."""
    base = home_dir if home_dir is not None else os.path.expanduser("~")
    new_dir = os.path.join(base, f".{APP_SLUG}")
    legacy_dir = os.path.join(base, ".DupFinderPro")
    if os.path.isdir(new_dir):
        return new_dir
    if os.path.isdir(legacy_dir):
        try:
            os.rename(legacy_dir, new_dir)
            return new_dir
        except OSError:
            return legacy_dir
    return new_dir


LEGACY_APP_DIR = os.path.join(os.path.expanduser("~"), ".DupFinderPro")
APP_DIR = resolve_app_dir()
VAULT_DIR = os.path.join(APP_DIR, "vault")
VAULT_METADATA = os.path.join(VAULT_DIR, "metadata.json")
FILTERS_FILE = os.path.join(APP_DIR, "filters.json")
SETTINGS_FILE = os.path.join(APP_DIR, "settings.json")
INSTANCE_LOCK_FILE = os.path.join(APP_DIR, "instance.json")
LOG_FILE = os.path.join(APP_DIR, 'scan_errors.log')
HASH_CACHE_DB = os.path.join(APP_DIR, "hash_cache.db")
PEOPLE_DB = os.path.join(APP_DIR, "people.db")
LIBRARY_DB = os.path.join(APP_DIR, "library.db")
LIGHTROOM_REJECTS_FILE = os.path.join(APP_DIR, "lightroom_rejects.json")
LIGHTROOM_PLUGIN_DIR = os.path.join(RESOURCE_DIR, "lightroom_plugin", "DupFinderPro.lrplugin")
DARKTABLE_REJECTS_FILE = os.path.join(APP_DIR, "darktable_rejects.json")
DARKTABLE_PLUGIN_DIR = os.path.join(RESOURCE_DIR, "darktable_plugin")
CATALOG_ACTIONS_FILE = os.path.join(APP_DIR, "catalog_actions.json")
def resolve_models_dir(
    app_dir: str,
    bundled_dir: str,
    is_frozen: bool | None = None,
) -> str:
    """Resolves the active ONNX/tokenizer directory.

    - Unfrozen dev/test runs use ``DupFinderPro/models`` directly.
    - Frozen ``.exe`` builds store models in ``~/.GlassBoxPhoto/models`` so user-downloaded
      AI packs survive ``.exe`` upgrades/rebuilds and work without Program Files write rights,
      seeding any missing bundled Lite assets from ``_internal/models`` on startup.
    """
    frozen = getattr(sys, "frozen", False) if is_frozen is None else bool(is_frozen)
    if not frozen:
        return bundled_dir
    user_models_dir = os.path.join(app_dir, "models")
    try:
        os.makedirs(user_models_dir, exist_ok=True)
        if os.path.isdir(bundled_dir):
            for fname in os.listdir(bundled_dir):
                src = os.path.join(bundled_dir, fname)
                dst = os.path.join(user_models_dir, fname)
                if os.path.isfile(src) and not os.path.isfile(dst):
                    shutil.copy2(src, dst)
        return user_models_dir
    except OSError:
        return bundled_dir


def resolve_user_data_subdir(
    app_dir: str,
    base_dir: str,
    subdir_name: str,
    is_frozen: bool | None = None,
) -> str:
    """Resolves a writable user directory (`profiles`, `sessions`, `exports`).

    - Unfrozen dev/test runs keep ``DupFinderPro/<subdir_name>`` for test isolation.
    - Frozen ``.exe`` runs store user data in ``~/.GlassBoxPhoto/<subdir_name>`` so saved
      profiles, last sessions, and exported reports survive ``.exe`` updates and never fail
      with ``PermissionError`` under ``C:\\Program Files``, migrating any legacy files from
      ``<exe_dir>/<subdir_name>`` once if present.
    """
    frozen = getattr(sys, "frozen", False) if is_frozen is None else bool(is_frozen)
    legacy_dir = os.path.join(base_dir, subdir_name)
    if not frozen:
        return legacy_dir
    user_dir = os.path.join(app_dir, subdir_name)
    try:
        os.makedirs(user_dir, exist_ok=True)
        if os.path.isdir(legacy_dir) and os.path.normcase(os.path.abspath(legacy_dir)) != os.path.normcase(
            os.path.abspath(user_dir)
        ):
            for fname in os.listdir(legacy_dir):
                src = os.path.join(legacy_dir, fname)
                dst = os.path.join(user_dir, fname)
                if os.path.isfile(src) and not os.path.isfile(dst):
                    shutil.copy2(src, dst)
        return user_dir
    except OSError:
        return legacy_dir


PROFILES_DIR = resolve_user_data_subdir(APP_DIR, BASE_DIR, "profiles")
BUNDLED_MODELS_DIR = os.path.join(RESOURCE_DIR, "models")
MODELS_DIR = resolve_models_dir(APP_DIR, BUNDLED_MODELS_DIR)
WEB_UI_DIR = os.path.join(RESOURCE_DIR, "web_ui")
GEO_CITIES_DB = os.path.join(RESOURCE_DIR, "data", "cities_offline.json.gz")
SESSIONS_DIR = resolve_user_data_subdir(APP_DIR, BASE_DIR, "sessions")
EXPORTS_DIR = resolve_user_data_subdir(APP_DIR, BASE_DIR, "exports")

# --- Performance ---
PARTIAL_HASH_CHUNK_SIZE = 65536
MAX_IO_WORKERS = min(16, (os.cpu_count() or 4) * 2)
MAX_CPU_WORKERS = max(1, min(8, os.cpu_count() or 4))
PROGRESS_UPDATE_INTERVAL_SEC = 0.1

# --- FIX: Address DecompressionBombWarning for very large images ---
Image.MAX_IMAGE_PIXELS = None