"""Thread-safe, bounded disk LRU cache for offline WebP thumbnails.

Stores compact WebP previews (default <= 320px) in 2-hex shard subdirectories
under the application data directory so photos on unplugged external USB drives
remain visible in the Library grid and Inspector.
"""

from __future__ import annotations

import hashlib
import io
import os
import stat
import threading
import time
from typing import Any, Optional

from PIL import Image

from utils.helpers import win_long_path

_ATIME_TOUCH_INTERVAL_SEC = 3600.0
_EVICT_TARGET_RATIO = 0.90


class OfflineThumbCache:
    """Bounded on-disk LRU cache storing WebP thumbnails keyed by normalized path."""

    def __init__(self, cache_dir: str, max_bytes: int = 500 * 1024 * 1024) -> None:
        self.cache_dir: str = os.path.normpath(os.path.abspath(cache_dir))
        self.max_bytes: int = max(0, int(max_bytes))
        self._lock = threading.RLock()
        self._scanned: bool = False
        self._total_bytes: int = 0
        self._file_count: int = 0
        self._known_mtime: dict[str, int] = {}

    @staticmethod
    def _key_for_path(path: str) -> str:
        norm = os.path.normcase(os.path.normpath(os.path.abspath(path)))
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]

    def _file_for_key(self, key: str) -> str:
        return os.path.join(self.cache_dir, key[:2], f"{key}.webp")

    def _iter_cache_files_locked(self) -> list[tuple[float, int, str, str]]:
        """Scans shard directories and returns (mtime, size, full_path, key)."""
        entries: list[tuple[float, int, str, str]] = []
        root_long = win_long_path(self.cache_dir)
        if not os.path.isdir(root_long):
            return entries
        try:
            with os.scandir(root_long) as root_it:
                for shard in root_it:
                    if shard.is_dir(follow_symlinks=False):
                        try:
                            with os.scandir(shard.path) as sub_it:
                                for entry in sub_it:
                                    if not entry.name.endswith(".webp"):
                                        continue
                                    try:
                                        st = entry.stat(follow_symlinks=False)
                                    except OSError:
                                        continue
                                    if stat.S_ISREG(st.st_mode):
                                        entries.append(
                                            (
                                                float(st.st_mtime),
                                                int(st.st_size),
                                                entry.path,
                                                entry.name[:-5],
                                            )
                                        )
                        except OSError:
                            continue
                    elif shard.name.endswith(".webp"):
                        try:
                            st = shard.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if stat.S_ISREG(st.st_mode):
                            entries.append(
                                (
                                    float(st.st_mtime),
                                    int(st.st_size),
                                    shard.path,
                                    shard.name[:-5],
                                )
                            )
        except OSError:
            pass
        return entries

    def _scan_stats_locked(self) -> None:
        if self._scanned:
            return
        entries = self._iter_cache_files_locked()
        self._total_bytes = sum(item[1] for item in entries)
        self._file_count = len(entries)
        self._scanned = True

    def set_max_bytes(self, max_bytes: int) -> None:
        with self._lock:
            self.max_bytes = max(0, int(max_bytes))
            if self.max_bytes > 0:
                self._evict_if_needed()

    def has_fresh(self, path: str, src_mtime_ns: int = 0) -> bool:
        key = self._key_for_path(path)
        with self._lock:
            known = self._known_mtime.get(key)
            if known is not None:
                return src_mtime_ns <= 0 or known >= src_mtime_ns

        fpath = self._file_for_key(key)
        try:
            st = os.stat(win_long_path(fpath))
        except OSError:
            return False
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0:
            return False

        cached_mtime_ns = int(st.st_mtime_ns)
        with self._lock:
            self._known_mtime[key] = cached_mtime_ns
        if src_mtime_ns > 0 and cached_mtime_ns < src_mtime_ns:
            return False
        return True

    def get_bytes(self, path: str) -> Optional[bytes]:
        if self.max_bytes <= 0:
            return None
        key = self._key_for_path(path)
        fpath = self._file_for_key(key)
        long_fpath = win_long_path(fpath)
        try:
            st = os.stat(long_fpath)
            if not stat.S_ISREG(st.st_mode) or st.st_size <= 0:
                return None
            with open(long_fpath, "rb") as fh:
                data = fh.read()
        except OSError:
            with self._lock:
                self._known_mtime.pop(key, None)
            return None

        if not data:
            return None

        try:
            if (time.time() - st.st_mtime) > _ATIME_TOUCH_INTERVAL_SEC:
                os.utime(long_fpath, None)
        except OSError:
            pass

        return data

    def put_from_pil(
        self,
        path: str,
        img: Image.Image,
        *,
        src_mtime_ns: int = 0,
        max_dim: int = 320,
        quality: int = 78,
    ) -> bool:
        if self.max_bytes <= 0 or img is None:
            return False
        if self.has_fresh(path, src_mtime_ns):
            return False

        try:
            work = img.copy()
            if work.width > max_dim or work.height > max_dim:
                work.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            if work.mode != "RGB":
                work = work.convert("RGB")
            buf = io.BytesIO()
            work.save(buf, format="WEBP", quality=quality, method=4)
            webp_bytes = buf.getvalue()
        except Exception:
            return False

        if not webp_bytes:
            return False

        key = self._key_for_path(path)
        fpath = self._file_for_key(key)
        shard_dir = os.path.dirname(fpath)
        tmp_path = f"{fpath}.{os.getpid()}.{threading.get_ident()}.tmp"
        long_fpath = win_long_path(fpath)
        long_tmp = win_long_path(tmp_path)

        try:
            with self._lock:
                if self.max_bytes <= 0:
                    return False
                self._scan_stats_locked()
                os.makedirs(win_long_path(shard_dir), exist_ok=True)

                old_size = 0
                existed = False
                try:
                    old_st = os.stat(long_fpath)
                    if stat.S_ISREG(old_st.st_mode):
                        old_size = int(old_st.st_size)
                        existed = True
                except OSError:
                    pass

                with open(long_tmp, "wb") as fh:
                    fh.write(webp_bytes)
                os.replace(long_tmp, long_fpath)

                new_size = len(webp_bytes)
                if existed:
                    self._total_bytes = max(0, self._total_bytes - old_size) + new_size
                else:
                    self._total_bytes += new_size
                    self._file_count += 1

                self._known_mtime[key] = int(src_mtime_ns) if src_mtime_ns > 0 else time.time_ns()

                if self._total_bytes > self.max_bytes:
                    self._evict_if_needed()
            return True
        except OSError:
            try:
                if os.path.exists(long_tmp):
                    os.unlink(long_tmp)
            except OSError:
                pass
            return False

    def put_from_jpeg_bytes(
        self,
        path: str,
        jpeg_bytes: bytes,
        *,
        src_mtime_ns: int = 0,
        max_dim: int = 320,
        quality: int = 78,
    ) -> bool:
        if self.max_bytes <= 0 or not jpeg_bytes:
            return False
        if self.has_fresh(path, src_mtime_ns):
            return False
        try:
            with Image.open(io.BytesIO(jpeg_bytes)) as img:
                return self.put_from_pil(
                    path,
                    img,
                    src_mtime_ns=src_mtime_ns,
                    max_dim=max_dim,
                    quality=quality,
                )
        except Exception:
            return False

    def _evict_if_needed(self) -> int:
        with self._lock:
            if self.max_bytes <= 0:
                return 0
            entries = self._iter_cache_files_locked()
            total_bytes = sum(item[1] for item in entries)
            file_count = len(entries)
            if total_bytes <= self.max_bytes:
                self._total_bytes = total_bytes
                self._file_count = file_count
                self._scanned = True
                return 0

            target_bytes = int(self.max_bytes * _EVICT_TARGET_RATIO)
            entries.sort(key=lambda item: item[0])
            evicted = 0
            for _mtime, fsize, fpath, key in entries:
                if total_bytes <= target_bytes:
                    break
                try:
                    os.unlink(win_long_path(fpath))
                    total_bytes = max(0, total_bytes - fsize)
                    file_count = max(0, file_count - 1)
                    self._known_mtime.pop(key, None)
                    evicted += 1
                except OSError:
                    continue

            self._total_bytes = total_bytes
            self._file_count = file_count
            self._scanned = True
            return evicted

    def get_stats(self) -> dict[str, Any]:
        with self._lock:
            self._scan_stats_locked()
            return {
                "enabled": self.max_bytes > 0,
                "cache_dir": self.cache_dir,
                "file_count": self._file_count,
                "total_bytes": self._total_bytes,
                "max_bytes": self.max_bytes,
                "max_mb": round(self.max_bytes / (1024 * 1024)),
            }

    def clear(self) -> dict[str, int]:
        with self._lock:
            removed = 0
            reclaimed = 0
            root_long = win_long_path(self.cache_dir)
            if os.path.isdir(root_long):
                for dirpath, _dirnames, filenames in os.walk(root_long):
                    for fname in filenames:
                        if not (fname.endswith(".webp") or fname.endswith(".tmp")):
                            continue
                        fpath = os.path.join(dirpath, fname)
                        try:
                            fsize = int(os.stat(fpath).st_size)
                        except OSError:
                            fsize = 0
                        try:
                            os.unlink(fpath)
                            if fname.endswith(".webp"):
                                removed += 1
                                reclaimed += fsize
                        except OSError:
                            continue
            self._total_bytes = 0
            self._file_count = 0
            self._scanned = True
            self._known_mtime.clear()
            return {
                "removed_files": removed,
                "reclaimed_bytes": reclaimed,
            }
