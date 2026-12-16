"""Centralized safe image opener with optional HEIC/HEIF (pillow-heif) and RAW (rawpy) support."""

from contextlib import contextmanager
import importlib.util
from io import BytesIO
import logging
import os
import threading
from typing import Any, Generator

from PIL import Image, ImageOps

try:
    from config import SUPPORTED_HEIC_EXTENSIONS, SUPPORTED_RAW_EXTENSIONS
except ImportError:
    SUPPORTED_HEIC_EXTENSIONS = (".heic", ".heif")
    SUPPORTED_RAW_EXTENSIONS = (
        ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2",
        ".dng", ".orf", ".rw2", ".raf", ".pef",
    )

logger = logging.getLogger(__name__)

# Fast startup probe (~0.1ms via find_spec instead of ~700ms eager imports).
# Actual libraries are imported lazily on first HEIC / RAW open.
HEIC_SUPPORTED = importlib.util.find_spec("pillow_heif") is not None
RAW_SUPPORTED = importlib.util.find_spec("rawpy") is not None

_heif_lock = threading.Lock()
_heif_registered = False
_rawpy_lock = threading.Lock()
_rawpy: Any = None
_rawpy_loaded = False


def _ensure_heif_registered() -> bool:
    global _heif_registered, HEIC_SUPPORTED
    if _heif_registered:
        return True
    if not HEIC_SUPPORTED:
        return False
    with _heif_lock:
        if _heif_registered:
            return True
        try:
            import pillow_heif  # type: ignore

            pillow_heif.register_heif_opener()
            _heif_registered = True
            return True
        except Exception:
            HEIC_SUPPORTED = False
            return False


def _get_rawpy() -> Any:
    global _rawpy, _rawpy_loaded, RAW_SUPPORTED
    if _rawpy_loaded:
        return _rawpy
    if not RAW_SUPPORTED:
        return None
    with _rawpy_lock:
        if _rawpy_loaded:
            return _rawpy
        try:
            import rawpy as _rawpy_mod  # type: ignore

            _rawpy = _rawpy_mod
            _rawpy_loaded = True
            return _rawpy
        except Exception:
            RAW_SUPPORTED = False
            _rawpy_loaded = True
            return None


_RAW_EXT_SET = frozenset(ext.lower() for ext in SUPPORTED_RAW_EXTENSIONS)
_HEIC_EXT_SET = frozenset(ext.lower() for ext in SUPPORTED_HEIC_EXTENSIONS)


def is_raw_path(path: str) -> bool:
    if not path or not isinstance(path, str):
        return False
    return os.path.splitext(path)[1].lower() in _RAW_EXT_SET


def is_heic_path(path: str) -> bool:
    if not path or not isinstance(path, str):
        return False
    return os.path.splitext(path)[1].lower() in _HEIC_EXT_SET


def _open_raw_as_pil(path: str) -> Image.Image:
    rawpy_mod = _get_rawpy()
    if not RAW_SUPPORTED or rawpy_mod is None:
        raise OSError("RAW support unavailable (rawpy not installed)")

    with rawpy_mod.imread(path) as raw:
        try:
            thumb = raw.extract_thumb()
            if thumb.format == rawpy_mod.ThumbFormat.JPEG:
                img = Image.open(BytesIO(thumb.data))
                img.load()
                try:
                    img = ImageOps.exif_transpose(img)
                except Exception as exif_err:
                    logger.debug("RAW EXIF transpose skipped for %s (%s).", path, exif_err)
                return img
            if thumb.format == rawpy_mod.ThumbFormat.BITMAP and not isinstance(thumb.data, bytes):
                return Image.fromarray(thumb.data)
        except Exception as e:
            logger.debug("RAW embedded thumb unavailable for %s (%s); using half-size postprocess.", path, e)

        rgb = raw.postprocess(half_size=True, use_camera_wb=True)
        return Image.fromarray(rgb)


@contextmanager
def open_image_safe(path: str) -> Generator[Image.Image, None, None]:
    """
    Context manager that opens standard images, HEIC/HEIF (via pillow-heif),
    and camera RAW files (via rawpy fast embedded thumbnail with postprocess fallback).
    """
    if is_raw_path(path):
        img = _open_raw_as_pil(path)
        try:
            yield img
        finally:
            try:
                img.close()
            except Exception:
                pass
    else:
        if is_heic_path(path):
            _ensure_heif_registered()
        with Image.open(path) as img:
            yield img
