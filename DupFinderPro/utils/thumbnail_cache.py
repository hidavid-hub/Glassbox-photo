from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import logging
import os
import threading
from typing import Callable, Optional

from PIL import Image, ImageOps

try:
    from config import SUPPORTED_IMAGE_EXTENSIONS, SUPPORTED_VIDEO_EXTENSIONS
except ImportError:
    SUPPORTED_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".webp")
    SUPPORTED_VIDEO_EXTENSIONS = (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".flv")

try:
    from utils.image_io import open_image_safe
except ImportError:
    from .image_io import open_image_safe

logger = logging.getLogger(__name__)

_VIDEO_EXTENSIONS = frozenset(ext.lower() for ext in SUPPORTED_VIDEO_EXTENSIONS)
_THUMBNAIL_EXTENSIONS = frozenset(
    ext.lower()
    for ext in (*SUPPORTED_IMAGE_EXTENSIONS, *SUPPORTED_VIDEO_EXTENSIONS, ".gif", ".tiff", ".tif", ".ico")
)


class ThumbnailLoader:
    """
    Thread-safe, asynchronous thumbnail loader with an in-memory LRU cache.

    Returns ``PIL.Image.Image | None`` without any GUI/Tkinter dependency so it
    can be used from worker threads and tested headlessly.
    """

    def __init__(self, max_cache_items: int = 500, max_workers: int = 4):
        self.max_cache_items = max(0, int(max_cache_items))
        self.max_workers = max(1, int(max_workers))
        self._lock = threading.Lock()
        self._cache: OrderedDict[tuple[str, tuple[int, int]], Optional[Image.Image]] = OrderedDict()
        self._in_flight: dict[
            tuple[str, tuple[int, int]],
            list[Callable[[str, tuple[int, int], Optional[Image.Image]], None]],
        ] = {}
        self._shutdown = False
        self._executor = ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix="thumbnail-loader",
        )

    @staticmethod
    def _normalize_size(size: tuple[int, int]) -> tuple[int, int]:
        return (max(1, int(size[0])), max(1, int(size[1])))

    @staticmethod
    def _is_supported_image_path(path: str) -> bool:
        if not path or not isinstance(path, str):
            return False
        _, ext = os.path.splitext(path)
        return ext.lower() in _THUMBNAIL_EXTENSIONS

    @staticmethod
    def _load_thumbnail(path: str, size: tuple[int, int]) -> Optional[Image.Image]:
        """Loads, orients, resizes, and normalizes an image or video frame into RGB/RGBA in memory."""
        _, ext = os.path.splitext(path)
        if ext.lower() in _VIDEO_EXTENSIONS:
            try:
                from backend.video_utils import extract_video_thumbnail

                return extract_video_thumbnail(path, size)
            except Exception as e:
                logger.debug("Failed to load video thumbnail for %s: %s", path, e)
                return None

        try:
            max_edge = max(int(size[0]), int(size[1]))
            with open_image_safe(path, max_dim=max_edge) as img:
                exif = img.getexif()
                orientation = int(exif.get(274, 1) or 1) if exif else 1
                if img.format == "JPEG":
                    img.draft("RGB", (max_edge * 2, max_edge * 2))

                thumb_target = (size[1], size[0]) if orientation in (5, 6, 7, 8) else size
                img.thumbnail(thumb_target, Image.Resampling.LANCZOS)
                if orientation != 1:
                    img = ImageOps.exif_transpose(img)

                if img.mode in ("RGBA", "LA") or (
                    img.mode == "P" and "transparency" in img.info
                ):
                    result = img.convert("RGBA")
                elif img.mode != "RGB":
                    result = img.convert("RGB")
                else:
                    result = img.copy()

                return result
        except Exception as e:
            logger.debug("Failed to load thumbnail for %s: %s", path, e)
            return None

    def _put_cache_locked(
        self, key: tuple[str, tuple[int, int]], value: Optional[Image.Image]
    ) -> None:
        if self.max_cache_items <= 0:
            return
        self._cache[key] = value
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_cache_items:
            self._cache.popitem(last=False)

    @staticmethod
    def _safe_invoke(
        callback: Callable[[str, tuple[int, int], Optional[Image.Image]], None],
        path: str,
        size: tuple[int, int],
        image: Optional[Image.Image],
    ) -> None:
        try:
            callback(path, size, image)
        except Exception as e:
            logger.error("Thumbnail callback error for %s: %s", path, e)

    def get_cached(
        self, path: str, size: tuple[int, int] = (48, 48)
    ) -> Optional[Image.Image]:
        """Returns the cached PIL Image for (path, size), or None if absent/negative."""
        if self.max_cache_items <= 0:
            return None
        norm_size = self._normalize_size(size)
        key = (path, norm_size)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            return None

    def request(
        self,
        path: str,
        size: tuple[int, int],
        callback: Callable[[str, tuple[int, int], Optional[Image.Image]], None],
    ) -> None:
        """
        Requests a thumbnail asynchronously.

        - Returns immediately via callback on cache hit (positive or negative) or non-image path.
        - Deduplicates concurrent in-flight requests for the same (path, size).
        - Safe no-op after shutdown().
        """
        norm_size = self._normalize_size(size)
        key = (path, norm_size)

        if not self._is_supported_image_path(path):
            with self._lock:
                if self._shutdown:
                    return
                if self.max_cache_items > 0:
                    self._put_cache_locked(key, None)
            self._safe_invoke(callback, path, norm_size, None)
            return

        cached_hit = False
        cached_value: Optional[Image.Image] = None
        should_submit = False

        with self._lock:
            if self._shutdown:
                return
            if self.max_cache_items > 0 and key in self._cache:
                self._cache.move_to_end(key)
                cached_value = self._cache[key]
                cached_hit = True
            elif key in self._in_flight:
                self._in_flight[key].append(callback)
                return
            else:
                self._in_flight[key] = [callback]
                should_submit = True

        if cached_hit:
            self._safe_invoke(callback, path, norm_size, cached_value)
            return

        if should_submit:
            try:
                self._executor.submit(self._worker, key)
            except RuntimeError:
                with self._lock:
                    self._in_flight.pop(key, None)

    def _worker(self, key: tuple[str, tuple[int, int]]) -> None:
        path, size = key
        with self._lock:
            if self._shutdown:
                self._in_flight.pop(key, None)
                return

        image = self._load_thumbnail(path, size)

        with self._lock:
            callbacks = self._in_flight.pop(key, [])
            is_shutdown = self._shutdown
            if not is_shutdown and self.max_cache_items > 0:
                self._put_cache_locked(key, image)

        if not is_shutdown:
            for cb in callbacks:
                self._safe_invoke(cb, path, size, image)

    def clear(self) -> None:
        """Clears all cached thumbnails."""
        with self._lock:
            self._cache.clear()

    def shutdown(self) -> None:
        """Stops the worker pool and prevents further requests from executing."""
        with self._lock:
            if self._shutdown:
                return
            self._shutdown = True
            self._in_flight.clear()
            self._cache.clear()
        try:
            self._executor.shutdown(wait=False, cancel_futures=True)
        except Exception as e:
            logger.error("Error shutting down ThumbnailLoader executor: %s", e)
