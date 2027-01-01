"""Low-Priority Post-Ingest Background WebP Thumbnail Prewarmer (v9.21.1).

Warms the persistent `OfflineThumbCache` (`320px` WebP) in the background after
SD-card ingest or Library Sync so newly imported shoots load instantaneously and
remain visible even when external USB drives are unplugged.

Invariants:
- Strictly read-only on original media files.
- Pauses immediately during active scans, write jobs, or interactive culling
  (`is_busy_fn` + `notify_user_activity` cooldown).
- Bounded queue (`max_queue`) and clean shutdown (`stop()`).
"""

from __future__ import annotations

from collections import deque
import logging
import os
import threading
import time
from typing import Any, Callable, Optional, Sequence

from config import SUPPORTED_IMAGE_EXTENSIONS
from utils.helpers import win_long_path
from utils.image_io import open_image_safe
from utils.offline_thumb_cache import OfflineThumbCache

logger = logging.getLogger(__name__)

_IMAGE_EXT_SET: frozenset[str] = frozenset(e.lower() for e in SUPPORTED_IMAGE_EXTENSIONS)


class ThumbPrewarmer:
    """Thread-safe, idle-yielding background prewarmer for `OfflineThumbCache`."""

    def __init__(
        self,
        cache: OfflineThumbCache,
        *,
        is_busy_fn: Optional[Callable[[], bool]] = None,
        max_edge: int = 320,
        idle_sleep_s: float = 0.25,
        step_sleep_s: float = 0.01,
        max_queue: int = 5000,
    ) -> None:
        self._cache = cache
        self._is_busy_fn = is_busy_fn
        self._max_edge = max(128, min(512, int(max_edge)))
        self._idle_sleep_s = max(0.02, float(idle_sleep_s))
        self._step_sleep_s = max(0.0, float(step_sleep_s))
        self._max_queue = max(1, int(max_queue))

        self._lock = threading.RLock()
        self._queue: deque[str] = deque()
        self._queued_keys: set[str] = set()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._paused: bool = False
        self._pause_until: float = 0.0
        self._warmed: int = 0
        self._skipped: int = 0
        self._failed: int = 0

    def enqueue(self, paths: Sequence[str]) -> int:
        """Queues image paths for idle background WebP prewarming. Returns added count."""
        if self._stop_event.is_set() or self._cache.max_bytes <= 0:
            return 0
        added = 0
        with self._lock:
            for raw in paths or ():
                if len(self._queue) >= self._max_queue:
                    break
                if not isinstance(raw, str):
                    continue
                p = os.path.normpath(raw.strip())
                if not p or "\x00" in p:
                    continue
                ext = os.path.splitext(p)[1].lower()
                if ext not in _IMAGE_EXT_SET:
                    continue
                key = os.path.normcase(os.path.abspath(p))
                if key in self._queued_keys:
                    continue
                self._queued_keys.add(key)
                self._queue.append(p)
                added += 1

            if added > 0:
                self._ensure_thread_locked()
                self._wake_event.set()
        return added

    def _ensure_thread_locked(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._worker_loop,
            name="GlassBox-ThumbPrewarmer",
            daemon=True,
        )
        self._thread.start()

    def notify_user_activity(self, cooldown_s: float = 1.2) -> None:
        """Temporarily yields the background prewarmer during active user culling."""
        until = time.monotonic() + max(0.0, float(cooldown_s))
        with self._lock:
            if until > self._pause_until:
                self._pause_until = until

    def pause(self) -> None:
        with self._lock:
            self._paused = True

    def resume(self) -> None:
        with self._lock:
            self._paused = False
            self._pause_until = 0.0
            self._wake_event.set()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        self._wake_event.set()
        with self._lock:
            t = self._thread
            self._queue.clear()
            self._queued_keys.clear()
        if t is not None and t.is_alive():
            t.join(timeout=max(0.1, float(timeout)))

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            alive = bool(self._thread is not None and self._thread.is_alive())
            queued = len(self._queue)
            return {
                "running": alive and queued > 0 and not self._paused,
                "paused": self._paused or (time.monotonic() < self._pause_until),
                "queued": queued,
                "warmed": self._warmed,
                "skipped": self._skipped,
                "failed": self._failed,
                "cache_enabled": self._cache.max_bytes > 0,
            }

    def _should_yield(self) -> bool:
        with self._lock:
            if self._paused:
                return True
            if time.monotonic() < self._pause_until:
                return True
        if self._cache.max_bytes <= 0:
            return True
        if self._is_busy_fn is not None:
            try:
                if self._is_busy_fn():
                    return True
            except Exception:
                pass
        return False

    def _warm_one(self, path: str) -> None:
        lp = win_long_path(path)
        try:
            st = os.stat(lp)
        except OSError:
            with self._lock:
                self._skipped += 1
            return

        mtime_ns = int(st.st_mtime_ns)
        if self._cache.has_fresh(path, src_mtime_ns=mtime_ns):
            with self._lock:
                self._skipped += 1
            return

        try:
            with open_image_safe(path, max_dim=self._max_edge) as pil_img:
                ok = self._cache.put_from_pil(
                    path,
                    pil_img,
                    src_mtime_ns=mtime_ns,
                    max_dim=self._max_edge,
                )
            with self._lock:
                if ok:
                    self._warmed += 1
                else:
                    self._skipped += 1
        except Exception as exc:
            logger.debug("ThumbPrewarmer failed for %s: %s", path, exc)
            with self._lock:
                self._failed += 1

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            if self._should_yield():
                self._stop_event.wait(self._idle_sleep_s)
                continue

            next_path: Optional[str] = None
            with self._lock:
                if self._queue:
                    next_path = self._queue.popleft()
                    self._queued_keys.discard(os.path.normcase(os.path.abspath(next_path)))
                else:
                    self._wake_event.clear()

            if next_path is None:
                self._wake_event.wait(timeout=1.0)
                continue

            self._warm_one(next_path)
            if self._step_sleep_s > 0.0 and not self._stop_event.is_set():
                self._stop_event.wait(self._step_sleep_s)
