"""Lightweight opt-in polling watcher for DupFinder Pro Library folders (Phase 1).

Zero external dependencies: uses pure threading.Thread + threading.Event + os.scandir
to snapshot online library roots (file count + max directory/file mtime) and invoke
an incremental sync callback when changes are detected. OFF by default.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable, Optional

from utils.helpers import win_long_path

logger = logging.getLogger(__name__)

DEFAULT_WATCH_INTERVAL_SEC = 30
MIN_WATCH_INTERVAL_SEC = 1
MAX_WATCH_INTERVAL_SEC = 3600


def _snapshot_root(root_path: str, stop_event: Optional[threading.Event] = None) -> tuple[int, float]:
    """Computes a fast `(file_count, max_mtime)` snapshot for `root_path` using `os.scandir`."""
    lp_root = win_long_path(root_path)
    try:
        root_stat = os.stat(lp_root)
    except OSError:
        return (0, 0.0)

    file_count = 0
    max_mtime = float(root_stat.st_mtime)
    stack: list[str] = [root_path]

    while stack:
        if stop_event is not None and stop_event.is_set():
            break
        cur_dir = stack.pop()
        try:
            with os.scandir(win_long_path(cur_dir)) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            if st.st_mtime > max_mtime:
                                max_mtime = float(st.st_mtime)
                            stack.append(os.path.join(cur_dir, entry.name))
                        elif entry.is_file(follow_symlinks=False):
                            file_count += 1
                            st = entry.stat(follow_symlinks=False)
                            if st.st_mtime > max_mtime:
                                max_mtime = float(st.st_mtime)
                    except OSError:
                        continue
        except OSError:
            continue

    return (file_count, max_mtime)


class LibraryFolderWatcher:
    """Opt-in background polling watcher for online Library roots (OFF by default)."""

    def __init__(
        self,
        get_roots: Callable[[], list[dict[str, Any]]],
        on_change_callback: Callable[[], Any],
        interval_sec: int = DEFAULT_WATCH_INTERVAL_SEC,
    ) -> None:
        self._get_roots = get_roots
        self._on_change_callback = on_change_callback
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._enabled: bool = False
        self._running: bool = False
        self._interval_sec: int = self._clamp_interval(interval_sec)
        self._last_check_at: float = 0.0
        self._changes_detected: int = 0
        self._last_triggered_at: float = 0.0
        self._snapshots: dict[str, tuple[int, float]] = {}

    @staticmethod
    def _clamp_interval(interval_sec: int) -> int:
        try:
            val = int(interval_sec)
        except (TypeError, ValueError):
            val = DEFAULT_WATCH_INTERVAL_SEC
        return max(MIN_WATCH_INTERVAL_SEC, min(MAX_WATCH_INTERVAL_SEC, val))

    def _collect_online_snapshots(self) -> dict[str, tuple[int, float]]:
        try:
            roots = self._get_roots() or []
        except Exception as exc:
            logger.debug("Folder watcher failed to list roots: %s", exc)
            return {}

        current: dict[str, tuple[int, float]] = {}
        for root in roots:
            if not isinstance(root, dict):
                continue
            if root.get("is_offline"):
                continue
            rpath = str(root.get("path") or "").strip()
            if not rpath or not os.path.isdir(win_long_path(rpath)):
                continue
            key = os.path.normcase(os.path.normpath(rpath))
            current[key] = _snapshot_root(rpath, stop_event=self._stop_event)
        return current

    def check_once(self) -> bool:
        """Performs a single poll cycle; returns True if a change was detected and callback fired."""
        current = self._collect_online_snapshots()
        now = time.time()
        changed = False

        with self._lock:
            self._last_check_at = now
            if not self._snapshots:
                self._snapshots = current
                return False

            for key, snap in current.items():
                prev = self._snapshots.get(key)
                if prev is None or prev != snap:
                    changed = True
                    break

            self._snapshots = current
            if changed:
                self._changes_detected += 1
                self._last_triggered_at = now

        if changed:
            try:
                self._on_change_callback()
            except Exception as exc:
                logger.warning("Folder watcher on_change_callback error: %s", exc)
        return changed

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                wait_sec = self._interval_sec
            if self._stop_event.wait(timeout=wait_sec):
                break
            if self._stop_event.is_set():
                break
            self.check_once()

        with self._lock:
            self._running = False

    def start(self, interval_sec: int = DEFAULT_WATCH_INTERVAL_SEC) -> dict[str, Any]:
        """Starts the opt-in background polling watcher."""
        eff_interval = self._clamp_interval(interval_sec)
        with self._lock:
            self._interval_sec = eff_interval
            if self._running and self._thread is not None and self._thread.is_alive():
                self._enabled = True
                return self.get_status()

            self._stop_event.clear()
            self._enabled = True
            self._running = True
            self._snapshots = self._collect_online_snapshots()
            self._last_check_at = time.time()

            t = threading.Thread(
                target=self._run_loop,
                daemon=True,
                name="dupfinder-folder-watcher",
            )
            self._thread = t
            t.start()
            return self.get_status()

    def stop(self) -> dict[str, Any]:
        """Stops the background polling watcher cleanly."""
        with self._lock:
            self._enabled = False
            self._stop_event.set()
            thread = self._thread

        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

        with self._lock:
            self._running = False
            self._thread = None
            return self.get_status()

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            alive = bool(self._running and self._thread is not None and self._thread.is_alive())
            return {
                "enabled": bool(self._enabled),
                "running": alive,
                "interval_sec": int(self._interval_sec),
                "last_check_at": float(self._last_check_at),
                "changes_detected": int(self._changes_detected),
                "last_triggered_at": float(self._last_triggered_at),
            }
