from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from datetime import datetime
import fnmatch
import json
import logging
import os
import re
import threading
import time
from collections import defaultdict
from typing import Any, Optional

import numpy as np

from .ai_embeddings import AIEmbeddingEngine, find_similar_by_embeddings, resolve_model_path
from .audio_utils import audio_hamming_distance, extract_audio_signature
from .face_culling import (
    DEFAULT_BLINK_EAR_THRESHOLD,
    FACE_CACHE_ALGO,
    FaceMetrics,
    analyze_faces_batch,
    get_face_culling_status,
    release_face_sessions,
)
from .hashing_utils import (
    get_hash_cache,
    hamming_distance,
    hash_full_file,
    partial_hash_file,
    perceptual_hash_image_fast,
)
from .highlight_picker import select_highlights_mmr
from .mih_matcher import find_similar_pairs_numpy
from .ocr_engine import OCR_CACHE_ALGO
from .quality_utils import QUALITY_CACHE_ALGO, compute_image_quality
from .text_search import (
    ClipTextEncoder,
    SENSITIVITY_THRESHOLDS,
    calibrate_clip_score,
    normalize_sensitivity,
    parse_compound_query,
    score_compound_query_embeddings,
)
from .video_utils import extract_video_signature, video_hamming_distance
from .vptree import VPTree
from config import (
    DEFAULT_SIMILARITY_THRESHOLD,
    MAX_CPU_WORKERS,
    MAX_IO_WORKERS,
    MAX_SIMILAR_SET_SIZE,
    PROGRESS_UPDATE_INTERVAL_SEC,
    SUPPORTED_AUDIO_EXTENSIONS,
    SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_RAW_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
)
from utils.helpers import win_long_path
from utils.image_io import open_image_header_safe, open_image_safe

logger = logging.getLogger(__name__)

_EXIF_DT_FULL_RE = re.compile(
    r"^(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})"
)
_BURST_MAX_DELTA_SEC = 3.0
_BURST_AI_MIN_COSINE = 0.72
_RAW_EXTENSIONS_SET = frozenset(ext.lower() for ext in SUPPORTED_RAW_EXTENSIONS)
_JPEG_EXTENSIONS_SET = frozenset({".jpg", ".jpeg", ".heic", ".heif", ".hif"})
_LIVE_PHOTO_STILL_SET = frozenset({".heic", ".heif", ".hif", ".jpg", ".jpeg"})
_LIVE_PHOTO_VIDEO_SET = frozenset({".mov"})
_DERIVATIVE_STEM_SUFFIX_RE = re.compile(
    r"(?i)(?:-enhanced-nr|-enhanced-sr|-enhanced|-hdr|-pano|-edit)(?:-\d+)?$"
)
_DERIVATIVE_ROUNDTRIP_EXTS = frozenset({".tif", ".tiff", ".psd", ".psb"})
_MAX_HEALTH_ISSUES = 500


def is_companion_pair_set(paths: list[str]) -> bool:
    """
    Returns True if `paths` (len >= 2) are all in the same directory, share the
    exact same filename stem (case-insensitive), and form either:
      - a RAW + JPEG/HEIF companion set (at least one RAW ext + at least one .jpg/.jpeg/.heic/.heif/.hif, no other exts), OR
      - an Apple Live-Photo companion set (at least one .heic/.heif/.hif/.jpg/.jpeg + at least one .mov, no other exts).
    """
    if not paths or len(paths) < 2:
        return False

    dirs: set[str] = set()
    stems: set[str] = set()
    exts: set[str] = set()

    for p in paths:
        if not isinstance(p, str) or not p:
            return False
        norm_p = os.path.normpath(p)
        dirs.add(os.path.normcase(os.path.dirname(norm_p)))
        if len(dirs) > 1:
            return False
        stem, ext = os.path.splitext(os.path.basename(norm_p))
        stem_low = stem.lower()
        if not stem_low:
            return False
        stems.add(stem_low)
        if len(stems) > 1:
            return False
        exts.add(ext.lower())

    # RAW + JPEG/HEIF pair
    if (
        exts.issubset(_RAW_EXTENSIONS_SET | _JPEG_EXTENSIONS_SET)
        and bool(exts & _RAW_EXTENSIONS_SET)
        and bool(exts & _JPEG_EXTENSIONS_SET)
    ):
        return True

    # Apple Live-Photo pair
    if (
        exts.issubset(_LIVE_PHOTO_STILL_SET | _LIVE_PHOTO_VIDEO_SET)
        and bool(exts & _LIVE_PHOTO_STILL_SET)
        and bool(exts & _LIVE_PHOTO_VIDEO_SET)
    ):
        return True

    return False


def filter_companion_pairs_in_set(
    metas: list[dict],
    scores: Optional[list[float]] = None,
    *,
    protect_companions: bool = True,
    protect_derivatives: bool = False,
) -> tuple[list[dict], list[float]]:
    """Collapses RAW+JPEG/HEIF, Live-Photo Still+MOV, and AI-derivative pairs within any set.

    When `protect_companions=True`, for each `(directory, stem)` bucket that contains
    both a RAW and a JPEG/HEIF companion (or a Live-Photo still and a `.mov` companion),
    the secondary companion (JPEG/HEIF or `.mov`) is hidden from the duplicate set so it
    is never flagged as a duplicate of its own RAW/still.

    When `protect_derivatives=True`, for each `(directory, base_stem)` bucket where
    `base_stem` strips known editing/AI derivative suffixes (`-Enhanced-NR`,
    `-Enhanced-SR`, `-Enhanced`, `-HDR`, `-Pano`, `-Edit`, optionally followed by `-N`),
    derivative copies alongside their base original — as well as same-stem
    `.tif`/`.tiff`/`.psd`/`.psb` roundtrip copies alongside a RAW — are hidden from the
    duplicate set so they remain protected.
    """
    if not metas:
        return [], []
    effective_scores = (
        list(scores) if (scores is not None and len(scores) == len(metas)) else [100.0] * len(metas)
    )
    if not protect_companions and not protect_derivatives:
        return list(metas), effective_scores

    buckets: dict[tuple[str, str], list[int]] = defaultdict(list)
    deriv_buckets: dict[tuple[str, str], list[int]] = defaultdict(list)
    exts_by_idx: list[str] = []
    stems_by_idx: list[str] = []
    has_deriv_suffix_by_idx: list[bool] = []
    for idx, meta in enumerate(metas):
        raw_p = meta.get("path") if isinstance(meta, dict) else ""
        if not isinstance(raw_p, str) or not raw_p:
            exts_by_idx.append("")
            stems_by_idx.append("")
            has_deriv_suffix_by_idx.append(False)
            continue
        norm_p = os.path.normpath(raw_p)
        dir_key = os.path.normcase(os.path.dirname(norm_p))
        stem, ext = os.path.splitext(os.path.basename(norm_p))
        ext_low = ext.lower()
        stem_low = stem.lower()
        exts_by_idx.append(ext_low)
        stems_by_idx.append(stem_low)
        has_suffix = bool(_DERIVATIVE_STEM_SUFFIX_RE.search(stem)) if stem else False
        has_deriv_suffix_by_idx.append(has_suffix)
        if stem_low:
            buckets[(dir_key, stem_low)].append(idx)
            if protect_derivatives:
                base_stem = _DERIVATIVE_STEM_SUFFIX_RE.sub("", stem).lower()
                if base_stem:
                    deriv_buckets[(dir_key, base_stem)].append(idx)

    drop_indices: set[int] = set()
    if protect_companions:
        for indices in buckets.values():
            if len(indices) < 2:
                continue
            bucket_exts = {exts_by_idx[i] for i in indices}
            has_raw = bool(bucket_exts & _RAW_EXTENSIONS_SET)
            has_jpeg = bool(bucket_exts & _JPEG_EXTENSIONS_SET)
            has_live_still = bool(bucket_exts & _LIVE_PHOTO_STILL_SET)
            has_live_mov = bool(bucket_exts & _LIVE_PHOTO_VIDEO_SET)

            if has_raw and has_jpeg:
                for i in indices:
                    if exts_by_idx[i] in _JPEG_EXTENSIONS_SET:
                        drop_indices.add(i)
            if has_live_still and has_live_mov:
                for i in indices:
                    if exts_by_idx[i] in _LIVE_PHOTO_VIDEO_SET:
                        drop_indices.add(i)

    if protect_derivatives:
        for indices in deriv_buckets.values():
            if len(indices) < 2:
                continue
            has_deriv = any(has_deriv_suffix_by_idx[i] for i in indices)
            has_base = any(not has_deriv_suffix_by_idx[i] for i in indices)
            if has_deriv and has_base:
                for i in indices:
                    if has_deriv_suffix_by_idx[i]:
                        drop_indices.add(i)

        for indices in buckets.values():
            if len(indices) < 2:
                continue
            bucket_exts = {exts_by_idx[i] for i in indices}
            if bool(bucket_exts & _RAW_EXTENSIONS_SET) and bool(
                bucket_exts & _DERIVATIVE_ROUNDTRIP_EXTS
            ):
                for i in indices:
                    if exts_by_idx[i] in _DERIVATIVE_ROUNDTRIP_EXTS:
                        drop_indices.add(i)

    if not drop_indices:
        return list(metas), effective_scores

    kept_metas: list[dict] = []
    kept_scores: list[float] = []
    for idx, meta in enumerate(metas):
        if idx not in drop_indices:
            kept_metas.append(meta)
            kept_scores.append(effective_scores[idx])
    return kept_metas, kept_scores


def _extract_capture_timestamp(meta: dict) -> float:
    """Extracts EXIF DateTimeOriginal (36867) or DateTime (306) as Unix timestamp, falling back to mtime."""
    path = meta.get("path", "")
    if path and path.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS) and os.path.isfile(win_long_path(path)):
        try:
            with open_image_header_safe(win_long_path(path)) as img:
                exif = img.getexif()
                if exif:
                    sub_exif = {}
                    try:
                        ifd = exif.get_ifd(0x8769)
                        if ifd:
                            sub_exif = dict(ifd)
                    except Exception as e:
                        logger.debug("EXIF IFD read skipped for %s: %s", path, e)

                    raw_dt = (
                        sub_exif.get(36867)
                        or exif.get(36867)
                        or sub_exif.get(306)
                        or exif.get(306)
                    )
                    if raw_dt is not None:
                        text = (
                            raw_dt.decode("utf-8", errors="ignore")
                            if isinstance(raw_dt, bytes)
                            else str(raw_dt)
                        ).strip("\x00 ").strip()
                        m = _EXIF_DT_FULL_RE.match(text)
                        if m:
                            dt = datetime(
                                int(m.group(1)),
                                int(m.group(2)),
                                int(m.group(3)),
                                int(m.group(4)),
                                int(m.group(5)),
                                int(m.group(6)),
                            )
                            ts = dt.timestamp()
                            raw_subsec = sub_exif.get(37521) or exif.get(37521)
                            if raw_subsec is not None:
                                sub_txt = (
                                    raw_subsec.decode("utf-8", errors="ignore")
                                    if isinstance(raw_subsec, bytes)
                                    else str(raw_subsec)
                                ).strip("\x00 ").strip()
                                if sub_txt.isdigit():
                                    ts += float(f"0.{sub_txt}")
                            return ts
        except Exception as e:
            logger.debug("EXIF timestamp read failed for %s: %s", path, e)

    return float(meta.get("mtime", 0.0))


def _parse_cached_perceptual(cached_value: str) -> tuple[int | None, tuple[int, int] | None]:
    """Parses cached perceptual hash string '<hex>' or '<hex>:<w>x<h>'."""
    try:
        parts = cached_value.split(":", 1)
        hash_int = int(parts[0], 16)
        resolution = None
        if len(parts) == 2 and "x" in parts[1]:
            w_str, h_str = parts[1].split("x", 1)
            resolution = (int(w_str), int(h_str))
        return hash_int, resolution
    except (ValueError, IndexError):
        return None, None


class DuplicateFinderBackend:
    """Handles all file scanning and processing in a background thread."""

    def __init__(self, progress_queue, cancel_event, scan_mode="exact", file_types=None,
                 similarity_threshold=DEFAULT_SIMILARITY_THRESHOLD, exact_hash_algo='xxHash',
                 similar_hash_algo='dHash', min_size=0, max_size=0, date_after=None,
                 exclude_patterns=None, ai_model: Optional[str] = None,
                 burst_mode: bool = False, compute_device: str = "auto",
                 ignore_companion_pairs: bool = False,
                 protect_derivative_copies: bool = False,
                 face_culling_enabled: bool = False,
                 blink_ear_threshold: float = DEFAULT_BLINK_EAR_THRESHOLD):
        self.progress_queue = progress_queue
        self.cancel_event = cancel_event
        self.scan_mode = scan_mode
        self.allowed_extensions = self._parse_file_types(file_types)
        self.exclude_patterns = self._parse_exclude_patterns(exclude_patterns)
        self.similarity_threshold = similarity_threshold
        self.exact_hash_algo = exact_hash_algo
        self.similar_hash_algo = similar_hash_algo
        self.ai_model = ai_model
        self.burst_mode = burst_mode
        self.ignore_companion_pairs = ignore_companion_pairs
        self.protect_derivative_copies = protect_derivative_copies
        self.face_culling_enabled = face_culling_enabled
        self.blink_ear_threshold = float(blink_ear_threshold)
        self.compute_device = (
            "cpu" if isinstance(compute_device, str) and compute_device.strip().lower() == "cpu" else "auto"
        )
        self.min_size = min_size
        self.max_size = max_size
        self.date_after = date_after
        self.duplicates = []
        self.empty_folders = []
        self.health_issues: list[dict] = []
        self._health_lock = threading.Lock()
        self.total_wasted_space = 0
        self.last_similarities: dict[str, float] = {}
        self.query_image_meta: Optional[dict] = None
        self.keyword_search_info: Optional[dict] = None
        self.executor = None
        self._last_progress_time = 0.0
        self._terminal_sent = False

    def _record_health_issue(self, path: str, reason: str, detail: str = "", size: int = 0) -> None:
        """Records an archive health issue (bounded to 500 entries, thread-safe)."""
        if not path:
            return
        with self._health_lock:
            if len(self.health_issues) >= _MAX_HEALTH_ISSUES:
                return
            self.health_issues.append({
                "path": path,
                "name": os.path.basename(path),
                "dir": os.path.dirname(path),
                "reason": reason,
                "detail": detail,
                "size": size or 0,
            })

    def _filter_companion_pairs(self) -> None:
        """Filters/collapses RAW+JPEG/HEIF, Live-Photo, and derivative pairs when protection is enabled."""
        if (not self.ignore_companion_pairs and not self.protect_derivative_copies) or not self.duplicates:
            return
        filtered = []
        total_wasted = 0
        for dup_set in self.duplicates:
            metas = dup_set.get("metas", [])
            orig_scores = dup_set.get("similarity_scores")
            kept_metas, kept_scores = filter_companion_pairs_in_set(
                metas,
                orig_scores,
                protect_companions=self.ignore_companion_pairs,
                protect_derivatives=self.protect_derivative_copies,
            )
            if len(kept_metas) < 2:
                continue
            updated = dict(dup_set)
            updated["metas"] = kept_metas
            if orig_scores is not None:
                updated["similarity_scores"] = kept_scores
            filtered.append(updated)
            total_wasted += sum(int(m.get("size", 0)) for m in kept_metas[1:])
        self.duplicates = filtered
        self.total_wasted_space = total_wasted

    def _parse_file_types(self, file_types_str):
        if not file_types_str:
            return None
        stripped = file_types_str.strip()
        if not stripped or stripped == "*":
            return None
        extensions = []
        for ext in re.split(r"[,;\s]+", stripped):
            cleaned = ext.strip().lstrip('.').lower()
            if cleaned == "*":
                return None
            if cleaned:
                extensions.append(f".{cleaned}")
        return tuple(extensions) if extensions else None

    def _parse_exclude_patterns(self, patterns):
        if not patterns:
            return ()
        if isinstance(patterns, str):
            raw_items = patterns.split(',')
        else:
            raw_items = list(patterns)
        cleaned = [str(p).strip().lower() for p in raw_items if str(p).strip()]
        return tuple(cleaned)

    def _is_excluded(self, name):
        if not self.exclude_patterns:
            return False
        lowered = name.lower()
        return any(fnmatch.fnmatch(lowered, pat) for pat in self.exclude_patterns)

    def _update_progress(self, message, value=0.0, force=False):
        if self.cancel_event.is_set():
            return
        now = time.monotonic()
        if not force and (now - self._last_progress_time) < PROGRESS_UPDATE_INTERVAL_SEC:
            return
        self._last_progress_time = now
        clamped = max(0.0, min(1.0, float(value)))
        status_text = message if message.endswith("...") else f"{message}..."
        self.progress_queue.put(("status", status_text))
        self.progress_queue.put(("progress", clamped))

    def _emit_terminal(self, event, payload):
        if not self._terminal_sent:
            self._terminal_sent = True
            self.progress_queue.put((event, payload))

    def run_scan(self, folder_paths):
        self.duplicates = []
        self.empty_folders = []
        self.health_issues = []
        self.total_wasted_space = 0
        self._terminal_sent = False
        self._last_progress_time = 0.0
        try:
            if self.scan_mode == "exact":
                self.find_exact_duplicates(folder_paths)
            elif self.scan_mode == "similar":
                self.find_similar_images(folder_paths)
            elif self.scan_mode == "videos":
                self.find_similar_videos(folder_paths)
            elif self.scan_mode == "audio":
                self.find_similar_audio(folder_paths)
            elif self.scan_mode == "empty":
                self.find_empty_folders(folder_paths)
        except Exception as e:
            logger.error("A critical error occurred during scan: %s", e, exc_info=True)
            self._emit_terminal("error", "A critical error occurred. See logs for details.")

    def _scan_single_directory(self, path):
        """Walks a single directory and returns a list of file metadata."""
        local_files = []
        try:
            stack = [path]
            while stack:
                if self.cancel_event.is_set():
                    return []
                current_dir = stack.pop()

                try:
                    with os.scandir(current_dir) as it:
                        for entry in it:
                            if self.cancel_event.is_set():
                                return []

                            try:
                                if self.exclude_patterns and self._is_excluded(entry.name):
                                    continue
                                if entry.is_dir(follow_symlinks=False):
                                    stack.append(entry.path)
                                elif entry.is_file(follow_symlinks=False):
                                    lower_name = entry.name.lower()
                                    if self.allowed_extensions:
                                        if not lower_name.endswith(self.allowed_extensions):
                                            continue
                                    elif lower_name.endswith((".xmp", ".aae", ".thm", ".dop")):
                                        continue

                                    stat = entry.stat()

                                    if stat.st_size <= 0:
                                        if stat.st_size == 0:
                                            self._record_health_issue(
                                                entry.path,
                                                "zero_byte",
                                                "Empty file (0 bytes)",
                                                size=0,
                                            )
                                        continue
                                    if self.min_size and stat.st_size < self.min_size:
                                        continue
                                    if self.max_size and stat.st_size > self.max_size:
                                        continue
                                    if self.date_after and stat.st_mtime < self.date_after:
                                        continue

                                    local_files.append({
                                        'path': entry.path,
                                        'size': stat.st_size,
                                        'mtime': stat.st_mtime,
                                        'mtime_ns': stat.st_mtime_ns,
                                        'dev': getattr(stat, 'st_dev', 0),
                                        'ino': getattr(stat, 'st_ino', 0),
                                        'resolution': None,
                                    })
                            except OSError as e:
                                self._record_health_issue(entry.path, "unreadable", str(e), size=0)
                                continue
                except OSError as e:
                    logger.warning("Could not access directory: %s. Reason: %s", current_dir, e)

        except Exception as e:
            logger.error("Error scanning directory %s: %s", path, e)

        return local_files

    def _get_all_files(self, folder_paths):
        """Discovers all files in the given paths in parallel."""
        all_files_meta = []

        dirs_to_scan = list(folder_paths)
        if not dirs_to_scan:
            return []

        self._update_progress("Step 1/3: Discovering files", 0.0, force=True)

        max_workers = max(1, min(MAX_IO_WORKERS, len(dirs_to_scan)))
        try:
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                self.executor = executor
                futures = {executor.submit(self._scan_single_directory, path): path for path in dirs_to_scan}

                total_dirs = len(futures)
                for i, future in enumerate(as_completed(futures)):
                    if self.cancel_event.is_set():
                        self._safe_executor_shutdown(executor, futures.keys())
                        return None

                    progress = (i + 1) / total_dirs
                    self._update_progress(
                        f"Step 1/3: Discovering files ({i + 1}/{total_dirs} main folders)",
                        progress * 0.1,
                    )

                    try:
                        result = future.result()
                        if result:
                            all_files_meta.extend(result)
                    except Exception as e:
                        path = futures[future]
                        logger.error("Fatal error processing directory %s: %s", path, e, exc_info=True)
        finally:
            self.executor = None

        if self.cancel_event.is_set():
            return None

        # Deduplicate files based on normalized path AND physical inode (skip already-hardlinked files)
        unique_files = {}
        seen_inodes = set()
        for meta in all_files_meta:
            path_key = os.path.normpath(meta['path']).lower() if os.name == 'nt' else meta['path']
            if path_key in unique_files:
                continue
            dev, ino = meta.get('dev', 0), meta.get('ino', 0)
            if dev and ino:
                inode_key = (dev, ino)
                if inode_key in seen_inodes:
                    continue
                seen_inodes.add(inode_key)
            unique_files[path_key] = meta

        logger.info("Total unique files discovered: %d", len(unique_files))
        return list(unique_files.values())

    def find_empty_folders(self, folder_paths):
        self.empty_folders = []
        self._update_progress("Scanning for empty folders", 0.0, force=True)
        total_roots = max(1, len(folder_paths))
        for idx, folder_path in enumerate(folder_paths):
            if self.cancel_event.is_set():
                self._emit_terminal("cancelled", None)
                return
            for root, dirs, files in os.walk(folder_path, topdown=False):
                if self.cancel_event.is_set():
                    self._emit_terminal("cancelled", None)
                    return
                if not dirs and not files:
                    self.empty_folders.append(root)
                self._update_progress(
                    f"Scanning for empty folders ({len(self.empty_folders)} found)",
                    (idx + 0.5) / total_roots,
                )
        if self.cancel_event.is_set():
            self._emit_terminal("cancelled", None)
            return
        self._update_progress("Empty folder scan complete", 1.0, force=True)
        self._emit_terminal("complete_empty", self.empty_folders)

    def _safe_executor_shutdown(self, executor, futures):
        """Safely shuts down executor and cancels pending futures."""
        try:
            for future in futures:
                future.cancel()
            executor.shutdown(wait=False, cancel_futures=True)
        except Exception as e:
            logger.error("Error during executor shutdown: %s", e)

    def find_exact_duplicates(self, folder_paths):
        """Find exact duplicate files."""
        self.duplicates = []
        self.health_issues = []
        self.total_wasted_space = 0

        all_files_meta = self._get_all_files(folder_paths)
        if self.cancel_event.is_set() or all_files_meta is None:
            self._emit_terminal("cancelled", None)
            return

        files_by_size = defaultdict(list)
        for meta in all_files_meta:
            files_by_size[meta['size']].append(meta)

        cache = get_hash_cache()
        potential_by_partial_hash = defaultdict(list)
        files_for_partial_hash = [meta for metas in files_by_size.values() if len(metas) > 1 for meta in metas]

        if files_for_partial_hash:
            self._update_progress(f"Step 2/3: Partial hashing (0/{len(files_for_partial_hash)})", 0.1, force=True)
            partial_chunk_size = 16384
            partial_algo_key = f"partial_head_tail:{self.exact_hash_algo}:{partial_chunk_size}"
            uncached_partial = []
            for meta in files_for_partial_hash:
                if self.cancel_event.is_set():
                    self._emit_terminal("cancelled", None)
                    return
                cached = cache.get(meta['path'], meta['size'], meta['mtime_ns'], partial_algo_key)
                if cached is not None:
                    potential_by_partial_hash[(meta['size'], cached)].append(meta)
                else:
                    uncached_partial.append(meta)

            if uncached_partial:
                new_partial_entries = []
                max_workers = max(1, min(MAX_IO_WORKERS, len(uncached_partial)))
                try:
                    with ThreadPoolExecutor(max_workers=max_workers) as executor:
                        self.executor = executor
                        futures = {
                            executor.submit(
                                partial_hash_file,
                                meta['path'],
                                partial_chunk_size,
                                self.exact_hash_algo,
                                False,
                                (meta['size'], meta['mtime_ns']),
                            ): meta
                            for meta in uncached_partial
                        }
                        total_files = len(uncached_partial)

                        for i, future in enumerate(as_completed(futures)):
                            if self.cancel_event.is_set():
                                self._safe_executor_shutdown(executor, futures.keys())
                                self._emit_terminal("cancelled", None)
                                return

                            progress_val = 0.1 + ((i + 1) / total_files * 0.5)
                            self._update_progress(
                                f"Step 2/3: Partial hashing ({i + 1}/{total_files})",
                                progress_val,
                            )

                            try:
                                _, partial_hash = future.result()
                                meta = futures[future]
                                if partial_hash:
                                    potential_by_partial_hash[(meta['size'], partial_hash)].append(meta)
                                    new_partial_entries.append(
                                        (meta['path'], meta['size'], meta['mtime_ns'], partial_algo_key, partial_hash)
                                    )
                                else:
                                    self._record_health_issue(
                                        meta['path'],
                                        "unreadable",
                                        "Partial hash failed",
                                        size=meta.get('size', 0),
                                    )
                            except Exception as e:
                                meta = futures[future]
                                logger.error("Error in partial hash for %s: %s", meta['path'], e)
                                self._record_health_issue(
                                    meta['path'],
                                    "unreadable",
                                    str(e),
                                    size=meta.get('size', 0),
                                )
                except Exception as e:
                    logger.error("Error in partial hashing pool: %s", e)
                    self._emit_terminal("error", f"Error during scanning: {e}")
                    return
                finally:
                    self.executor = None
                    if new_partial_entries:
                        cache.set_many(new_partial_entries)

        files_for_full_hash = [meta for metas in potential_by_partial_hash.values() if len(metas) > 1 for meta in metas]
        final_hashes = defaultdict(list)

        if files_for_full_hash:
            self._update_progress(f"Step 3/3: Full hashing (0/{len(files_for_full_hash)})", 0.6, force=True)
            full_algo_key = f"full:{self.exact_hash_algo}"
            uncached_full = []
            for meta in files_for_full_hash:
                if self.cancel_event.is_set():
                    self._emit_terminal("cancelled", None)
                    return
                cached = cache.get(meta['path'], meta['size'], meta['mtime_ns'], full_algo_key)
                if cached is not None:
                    final_hashes[cached].append(meta)
                else:
                    uncached_full.append(meta)

            if uncached_full:
                new_full_entries = []
                max_workers = max(1, min(MAX_IO_WORKERS, len(uncached_full)))
                try:
                    with ThreadPoolExecutor(max_workers=max_workers) as executor:
                        self.executor = executor
                        futures = {
                            executor.submit(hash_full_file, meta['path'], self.exact_hash_algo, False): meta
                            for meta in uncached_full
                        }
                        total_files = len(uncached_full)

                        for i, future in enumerate(as_completed(futures)):
                            if self.cancel_event.is_set():
                                self._safe_executor_shutdown(executor, futures.keys())
                                self._emit_terminal("cancelled", None)
                                return

                            progress_val = 0.6 + ((i + 1) / total_files * 0.4)
                            self._update_progress(
                                f"Step 3/3: Full hashing ({i + 1}/{total_files})",
                                progress_val,
                            )

                            try:
                                _, full_hash = future.result()
                                meta = futures[future]
                                if full_hash:
                                    final_hashes[full_hash].append(meta)
                                    new_full_entries.append(
                                        (meta['path'], meta['size'], meta['mtime_ns'], full_algo_key, full_hash)
                                    )
                                else:
                                    self._record_health_issue(
                                        meta['path'],
                                        "unreadable",
                                        "Full hash failed",
                                        size=meta.get('size', 0),
                                    )
                            except Exception as e:
                                meta = futures[future]
                                logger.error("Error in full hash for %s: %s", meta['path'], e)
                                self._record_health_issue(
                                    meta['path'],
                                    "unreadable",
                                    str(e),
                                    size=meta.get('size', 0),
                                )
                except Exception as e:
                    logger.error("Error in full hashing pool: %s", e)
                    self._emit_terminal("error", f"Error during final scan stage: {e}")
                    return
                finally:
                    self.executor = None
                    if new_full_entries:
                        cache.set_many(new_full_entries)

        if self.cancel_event.is_set():
            self._emit_terminal("cancelled", None)
            return

        for metas in final_hashes.values():
            if len(metas) > 1:
                metas.sort(key=lambda m: m.get('mtime', 0))
                self.duplicates.append({
                    'size': metas[0]['size'],
                    'metas': metas,
                    'similarity_scores': [100.0] * len(metas),
                    'is_burst': False,
                })
                self.total_wasted_space += metas[0]['size'] * (len(metas) - 1)

        self._filter_companion_pairs()
        self._enrich_image_quality(self.duplicates)

        logger.info(
            "Found %d exact duplicate sets, total wasted: %d bytes",
            len(self.duplicates),
            self.total_wasted_space,
        )

        if not self.cancel_event.is_set():
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal(
                "complete_duplicates",
                (self.duplicates, self.total_wasted_space, dashboard_stats),
            )
        else:
            self._emit_terminal("cancelled", None)

    def _run_perceptual_hashing(self, uncached_images, hashes_by_phash, new_cache_entries, algo_key):
        """Runs CPU-bound perceptual hashing in a bounded ProcessPoolExecutor with ThreadPool fallback."""
        total_images = len(uncached_images)
        if total_images == 0:
            return True

        def _execute_in_pool(pool_cls, max_workers):
            with pool_cls(max_workers=max_workers) as executor:
                self.executor = executor
                futures = {
                    executor.submit(perceptual_hash_image_fast, meta['path'], self.similar_hash_algo): meta
                    for meta in uncached_images
                }
                for i, future in enumerate(as_completed(futures)):
                    if self.cancel_event.is_set():
                        self._safe_executor_shutdown(executor, futures.keys())
                        return False

                    progress = 0.1 + (((i + 1) / total_images) * 0.5)
                    self._update_progress(
                        f"Step 1/2: Hashing images ({i + 1}/{total_images})",
                        progress,
                    )

                    try:
                        _, p_hash_int, resolution = future.result()
                        meta = futures[future]
                        if p_hash_int is not None:
                            meta['resolution'] = resolution
                            hashes_by_phash[p_hash_int].append(meta)
                            res_suffix = f":{resolution[0]}x{resolution[1]}" if resolution else ""
                            new_cache_entries.append((
                                meta['path'],
                                meta['size'],
                                meta['mtime_ns'],
                                algo_key,
                                f"{p_hash_int:016x}{res_suffix}",
                            ))
                        else:
                            self._record_health_issue(
                                meta['path'],
                                "corrupt_image",
                                "Could not decode or hash image",
                                size=meta.get('size', 0),
                            )
                    except Exception as e:
                        meta = futures[future]
                        logger.error("Error hashing image %s: %s", meta['path'], e)
                        self._record_health_issue(
                            meta['path'],
                            "corrupt_image",
                            str(e),
                            size=meta.get('size', 0),
                        )
            return True

        cpu_workers = max(1, min(MAX_CPU_WORKERS, total_images))
        try:
            return _execute_in_pool(ProcessPoolExecutor, cpu_workers)
        except (PermissionError, OSError, BrokenProcessPool, RuntimeError) as e:
            logger.warning("ProcessPoolExecutor unavailable (%s); falling back to ThreadPoolExecutor.", e)
            if self.cancel_event.is_set():
                return False
            io_workers = max(1, min(MAX_IO_WORKERS, total_images))
            return _execute_in_pool(ThreadPoolExecutor, io_workers)
        finally:
            self.executor = None

    def _enrich_image_quality(self, dup_sets, cache_only: bool = False):
        """Computes quality_score, sharpness, and has_exif in parallel with HashCache + live progress."""
        image_metas = [
            meta
            for dup_set in dup_sets
            for meta in dup_set.get('metas', [])
            if meta['path'].lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)
        ]
        total = len(image_metas)
        if total == 0:
            return

        cache = get_hash_cache()
        algo_key = QUALITY_CACHE_ALGO
        uncached = []
        done = 0

        self._update_progress(f"Analyzing image quality (0/{total})", 0.78, force=True)

        file_keys = [
            (meta['path'], int(meta.get('size', 0)), int(meta.get('mtime_ns', 0)))
            for meta in image_metas
        ]
        cached_map = cache.get_many(algo_key, file_keys)

        for meta, fkey in zip(image_metas, file_keys):
            if self.cancel_event.is_set():
                return
            cached = cached_map.get(fkey)
            if cached is not None:
                try:
                    parts = cached.split("|")
                    if len(parts) >= 3:
                        meta['quality_score'] = float(parts[0])
                        meta['sharpness'] = float(parts[1])
                        meta['has_exif'] = (parts[2] == "1")
                        meta['exposure_status'] = parts[3] if len(parts) >= 4 and parts[3] else "balanced"
                        meta['horizon_tilt_deg'] = float(parts[4]) if len(parts) >= 5 else 0.0
                        meta['is_tilted_horizon'] = (parts[5] == "1") if len(parts) >= 6 else (abs(meta['horizon_tilt_deg']) >= 1.5)
                        done += 1
                        continue
                except (ValueError, TypeError):
                    pass
            uncached.append(meta)

        if not uncached or cache_only:
            self._update_progress(f"Analyzing image quality ({done}/{total})", 0.98, force=True)
            return

        if done > 0:
            self._update_progress(
                f"Analyzing image quality ({done}/{total})",
                0.78 + (done / total) * 0.20,
                force=True,
            )

        max_workers = max(1, min(MAX_IO_WORKERS, len(uncached)))
        try:
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                self.executor = executor
                futures = {
                    executor.submit(
                        compute_image_quality,
                        meta['path'],
                        meta.get('size', 0),
                        meta.get('resolution'),
                    ): meta
                    for meta in uncached
                }
                for future in as_completed(futures):
                    if self.cancel_event.is_set():
                        self._safe_executor_shutdown(executor, futures.keys())
                        return
                    meta = futures[future]
                    try:
                        q = future.result()
                        meta['quality_score'] = q['quality_score']
                        meta['sharpness'] = q['sharpness']
                        meta['has_exif'] = q['has_exif']
                        meta['exposure_status'] = str(q.get('exposure_status') or "balanced")
                        meta['horizon_tilt_deg'] = float(q.get('horizon_tilt_deg') or 0.0)
                        meta['is_tilted_horizon'] = bool(q.get('is_tilted_horizon', False))
                        cache.set(
                            meta['path'],
                            meta.get('size', 0),
                            meta.get('mtime_ns', 0),
                            algo_key,
                            f"{q['quality_score']}|{q['sharpness']}|{1 if q['has_exif'] else 0}|{meta['exposure_status']}|{meta['horizon_tilt_deg']}|{1 if meta['is_tilted_horizon'] else 0}",
                        )
                    except Exception as e:
                        logger.debug("Quality scoring failed for %s: %s", meta['path'], e)
                    done += 1
                    self._update_progress(
                        f"Analyzing image quality ({done}/{total})",
                        0.78 + (done / total) * 0.20,
                    )
        finally:
            self.executor = None

    def _enrich_face_metrics(self, dup_sets, cache_only: bool = False) -> None:
        """Runs optional ONNX face & eye-focus culling on matched portrait sets (similar/AI/burst)."""
        if not self.face_culling_enabled or not dup_sets or self.cancel_event.is_set():
            return
        if not cache_only and not get_face_culling_status().get("ready"):
            return

        image_metas = [
            meta
            for dup_set in dup_sets
            for meta in dup_set.get('metas', [])
            if meta['path'].lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)
        ]
        total = len(image_metas)
        if total == 0:
            return

        if cache_only:
            cache = get_hash_cache()
            file_keys = [
                (meta['path'], int(meta.get('size', 0)), int(meta.get('mtime_ns', 0)))
                for meta in image_metas
            ]
            cached_map = cache.get_many(FACE_CACHE_ALGO, file_keys)
            for meta, fkey in zip(image_metas, file_keys):
                raw_val = cached_map.get(fkey)
                if not raw_val:
                    continue
                try:
                    parsed = json.loads(raw_val)
                    if isinstance(parsed, dict):
                        fdict = FaceMetrics.from_dict(
                            parsed,
                            blink_ear_threshold=self.blink_ear_threshold,
                        ).to_dict()
                        meta['face_count'] = fdict['face_count']
                        meta['primary_eye_sharpness'] = fdict['primary_eye_sharpness']
                        meta['any_eyes_closed'] = fdict['any_eyes_closed']
                        meta['all_eyes_closed'] = fdict['all_eyes_closed']
                        meta['any_smiling'] = fdict.get('any_smiling', False)
                        meta['any_looking_at_camera'] = fdict.get('any_looking_at_camera', False)
                        meta['any_looking_away'] = fdict.get('any_looking_away', False)
                        meta['any_mouth_open'] = fdict.get('any_mouth_open', False)
                        meta['any_wink'] = fdict.get('any_wink', False)
                        meta['portrait_type'] = fdict.get('portrait_type', '')
                        meta['head_pose'] = fdict.get('head_pose', '')
                        meta['faces'] = fdict['faces']
                except (ValueError, TypeError):
                    continue
            return

        filepaths = [meta['path'] for meta in image_metas]
        file_stats: dict[str, tuple[int, int]] = {}
        for meta in image_metas:
            size_val = meta.get('size')
            mtime_val = meta.get('mtime_ns')
            if isinstance(size_val, int) and isinstance(mtime_val, int) and size_val > 0 and mtime_val > 0:
                file_stats[meta['path']] = (size_val, mtime_val)

        self._update_progress(f"Analyzing faces & eye focus (0/{total})", 0.90, force=True)

        def _on_face_progress(done: int, count: int) -> None:
            self._update_progress(
                f"Analyzing faces & eye focus ({done}/{count})",
                0.90 + (done / max(1, count)) * 0.09,
            )

        try:
            metrics_map = analyze_faces_batch(
                filepaths,
                blink_ear_threshold=self.blink_ear_threshold,
                max_workers=max(1, min(MAX_CPU_WORKERS, 4)),
                cancel_event=self.cancel_event,
                use_cache=True,
                file_stats=file_stats,
                progress_callback=_on_face_progress,
            )

            if self.cancel_event.is_set():
                return

            for meta in image_metas:
                metrics = metrics_map.get(meta['path'])
                if metrics is None:
                    continue
                fdict = metrics.to_dict()
                meta['face_count'] = fdict['face_count']
                meta['primary_eye_sharpness'] = fdict['primary_eye_sharpness']
                meta['any_eyes_closed'] = fdict['any_eyes_closed']
                meta['all_eyes_closed'] = fdict['all_eyes_closed']
                meta['any_smiling'] = fdict.get('any_smiling', False)
                meta['any_looking_at_camera'] = fdict.get('any_looking_at_camera', False)
                meta['any_looking_away'] = fdict.get('any_looking_away', False)
                meta['any_mouth_open'] = fdict.get('any_mouth_open', False)
                meta['any_wink'] = fdict.get('any_wink', False)
                meta['portrait_type'] = fdict.get('portrait_type', '')
                meta['head_pose'] = fdict.get('head_pose', '')
                meta['faces'] = fdict['faces']
        finally:
            release_face_sessions()

    def _extract_timestamps_batch(self, metas: list[dict]) -> list[float]:
        """Extracts capture timestamps for a list of image metadata dicts."""
        if not metas:
            return []
        if len(metas) <= 16:
            return [_extract_capture_timestamp(m) for m in metas]
        timestamps = [0.0] * len(metas)
        max_workers = max(1, min(MAX_IO_WORKERS, len(metas)))
        try:
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                self.executor = executor
                futures = {
                    executor.submit(_extract_capture_timestamp, m): idx
                    for idx, m in enumerate(metas)
                }
                for future in as_completed(futures):
                    if self.cancel_event.is_set():
                        self._safe_executor_shutdown(executor, futures.keys())
                        return timestamps
                    idx = futures[future]
                    try:
                        timestamps[idx] = future.result()
                    except Exception as e:
                        logger.debug("Timestamp extraction failed: %s", e)
                        timestamps[idx] = float(metas[idx].get("mtime", 0.0))
        finally:
            self.executor = None
        return timestamps

    def _group_burst_perceptual(self, hashes_by_phash) -> None:
        """Groups ungrouped temporally close photos (<= 3.0s) with relaxed Hamming threshold as burst sets."""
        grouped_paths = {
            m["path"]
            for dup_set in self.duplicates
            for m in dup_set.get("metas", [])
        }
        ungrouped = [
            (meta, h)
            for h, metas in hashes_by_phash.items()
            for meta in metas
            if meta["path"] not in grouped_paths
        ]
        if len(ungrouped) < 2 or self.cancel_event.is_set():
            return

        self._update_progress("Detecting burst photo series", 0.74, force=True)
        timestamps = self._extract_timestamps_batch([m for m, _ in ungrouped])
        if self.cancel_event.is_set():
            return

        items = sorted(
            [(timestamps[i], ungrouped[i][0], ungrouped[i][1]) for i in range(len(ungrouped))],
            key=lambda x: (x[0], x[1]["path"]),
        )
        n = len(items)
        burst_thresh = min(24, int(self.similarity_threshold) + 6)

        parent = list(range(n))

        def _find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def _union(a: int, b: int) -> None:
            ra, rb = _find(a), _find(b)
            if ra != rb:
                if ra < rb:
                    parent[rb] = ra
                else:
                    parent[ra] = rb

        for i in range(n):
            if self.cancel_event.is_set():
                return
            ts_i, _, h_i = items[i]
            for j in range(i + 1, n):
                if items[j][0] - ts_i > _BURST_MAX_DELTA_SEC:
                    break
                if hamming_distance(h_i, items[j][2]) <= burst_thresh:
                    _union(i, j)

        components = defaultdict(list)
        for idx in range(n):
            components[_find(idx)].append(idx)

        for group_indices in components.values():
            if len(group_indices) < 2:
                continue
            candidates = [items[idx] for idx in group_indices][:MAX_SIMILAR_SET_SIZE]
            ref_hash = candidates[0][2]
            similar_metas = [m for _, m, _ in candidates]
            similarity_scores = [
                round(max(0.0, (64 - hamming_distance(ref_hash, h)) / 64.0 * 100.0), 1)
                for _, _, h in candidates
            ]
            self.duplicates.append({
                'size': similar_metas[0]['size'],
                'metas': similar_metas,
                'similarity_scores': similarity_scores,
                'is_burst': True,
            })
            self.total_wasted_space += sum(m['size'] for m in similar_metas[1:])

    def _group_burst_ai(self, valid_metas, valid_vecs) -> None:
        """Groups ungrouped temporally close photos (<= 3.0s) with cosine >= 0.72 as burst sets."""
        grouped_paths = {
            m["path"]
            for dup_set in self.duplicates
            for m in dup_set.get("metas", [])
        }
        ungrouped = [
            (meta, np.asarray(vec, dtype=np.float32).ravel())
            for meta, vec in zip(valid_metas, valid_vecs)
            if meta["path"] not in grouped_paths
        ]
        if len(ungrouped) < 2 or self.cancel_event.is_set():
            return

        self._update_progress("Detecting burst photo series (AI)", 0.74, force=True)
        timestamps = self._extract_timestamps_batch([m for m, _ in ungrouped])
        if self.cancel_event.is_set():
            return

        items = sorted(
            [(timestamps[i], ungrouped[i][0], ungrouped[i][1]) for i in range(len(ungrouped))],
            key=lambda x: (x[0], x[1]["path"]),
        )
        n = len(items)
        norms = [float(np.linalg.norm(v)) for _, _, v in items]

        parent = list(range(n))

        def _find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def _union(a: int, b: int) -> None:
            ra, rb = _find(a), _find(b)
            if ra != rb:
                if ra < rb:
                    parent[rb] = ra
                else:
                    parent[ra] = rb

        for i in range(n):
            if self.cancel_event.is_set():
                return
            ts_i, _, v_i = items[i]
            norm_i = norms[i]
            if norm_i <= 0.0:
                continue
            for j in range(i + 1, n):
                if items[j][0] - ts_i > _BURST_MAX_DELTA_SEC:
                    break
                norm_j = norms[j]
                if norm_j <= 0.0:
                    continue
                cos_sim = float(np.dot(v_i, items[j][2])) / (norm_i * norm_j)
                if cos_sim >= _BURST_AI_MIN_COSINE:
                    _union(i, j)

        components = defaultdict(list)
        for idx in range(n):
            components[_find(idx)].append(idx)

        for group_indices in components.values():
            if len(group_indices) < 2:
                continue
            candidates = [items[idx] for idx in group_indices][:MAX_SIMILAR_SET_SIZE]
            ref_vec = candidates[0][2]
            ref_norm = float(np.linalg.norm(ref_vec))
            similar_metas = [m for _, m, _ in candidates]
            similarity_scores = []
            for _, _, v in candidates:
                vn = float(np.linalg.norm(v))
                if ref_norm > 0.0 and vn > 0.0:
                    cos = float(np.dot(ref_vec, v)) / (ref_norm * vn)
                    similarity_scores.append(round(max(0.0, min(100.0, cos * 100.0)), 1))
                else:
                    similarity_scores.append(0.0)
            self.duplicates.append({
                'size': similar_metas[0]['size'],
                'metas': similar_metas,
                'similarity_scores': similarity_scores,
                'is_burst': True,
            })
            self.total_wasted_space += sum(m['size'] for m in similar_metas[1:])

    def _find_similar_images_ai(self, image_files):
        """Finds visually similar images using batched ONNX / NumPy visual embeddings + cosine similarity."""
        engine = AIEmbeddingEngine(model_name=self.ai_model, compute_device=self.compute_device)
        total_images = len(image_files)
        self._update_progress(
            f"Step 1/2: AI embeddings [{engine.backend_name}] (0/{total_images})", 0.1, force=True
        )

        def _on_progress(done: int, total: int) -> None:
            progress = 0.1 + ((done / max(1, total)) * 0.55)
            self._update_progress(
                f"Step 1/2: AI embeddings [{engine.backend_name}] ({done}/{total})",
                progress,
            )

        try:
            valid_metas, valid_vecs = engine.compute_embeddings_batch(
                image_files,
                batch_size=24,
                cancel_event=self.cancel_event,
                progress_cb=_on_progress,
            )
        except Exception as e:
            logger.error("Error in AI embedding computation: %s", e, exc_info=True)
            self._emit_terminal("error", f"Error during AI embedding computation: {e}")
            return
        finally:
            engine.close()

        if self.cancel_event.is_set():
            self._emit_terminal("cancelled", None)
            return

        valid_paths = {m.get("path") for m in valid_metas}
        for meta in image_files:
            if meta.get("path") not in valid_paths:
                self._record_health_issue(
                    meta["path"],
                    "corrupt_image",
                    "Could not decode or embed image",
                    size=meta.get("size", 0),
                )

        if len(valid_vecs) >= 2:
            self._update_progress("Step 2/2: Matching AI embeddings", 0.7, force=True)
            mat = np.vstack(valid_vecs)
            groups = find_similar_by_embeddings(
                mat, self.similarity_threshold, cancel_event=self.cancel_event
            )
            if self.cancel_event.is_set():
                self._emit_terminal("cancelled", None)
                return

            for group in groups:
                candidates = [(valid_metas[idx], score) for idx, score in group]
                candidates.sort(key=lambda item: item[0].get('mtime', 0))
                candidates = candidates[:MAX_SIMILAR_SET_SIZE]

                similar_metas = [m for m, _ in candidates]
                similarity_scores = [score for _, score in candidates]
                self.duplicates.append({
                    'size': similar_metas[0]['size'],
                    'metas': similar_metas,
                    'similarity_scores': similarity_scores,
                    'is_burst': False,
                })
                self.total_wasted_space += sum(m['size'] for m in similar_metas[1:])

            if self.burst_mode and not self.cancel_event.is_set():
                self._group_burst_ai(valid_metas, valid_vecs)

        self._filter_companion_pairs()
        self._enrich_image_quality(self.duplicates)
        self._enrich_face_metrics(self.duplicates)

        if not self.cancel_event.is_set():
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal(
                "complete_duplicates",
                (self.duplicates, self.total_wasted_space, dashboard_stats),
            )
        else:
            self._emit_terminal("cancelled", None)

    def find_similar_images(self, folder_paths):
        self.duplicates = []
        self.health_issues = []
        self.total_wasted_space = 0

        all_files_meta = self._get_all_files(folder_paths)
        if self.cancel_event.is_set() or all_files_meta is None:
            self._emit_terminal("cancelled", None)
            return

        image_files = [meta for meta in all_files_meta if meta['path'].lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)]
        if not image_files:
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal("complete_duplicates", (self.duplicates, 0, dashboard_stats))
            return

        if self.similar_hash_algo == "AI-Embedding":
            self._find_similar_images_ai(image_files)
            return

        cache = get_hash_cache()
        algo_key = f"perceptual:{self.similar_hash_algo}"
        hashes_by_phash = defaultdict(list)
        uncached_images = []

        self._update_progress(f"Step 1/2: Hashing images (0/{len(image_files)})", 0.1, force=True)
        for meta in image_files:
            if self.cancel_event.is_set():
                self._emit_terminal("cancelled", None)
                return
            cached = cache.get(meta['path'], meta['size'], meta['mtime_ns'], algo_key)
            if cached is not None:
                p_hash_int, resolution = _parse_cached_perceptual(cached)
                if p_hash_int is not None:
                    meta['resolution'] = resolution
                    hashes_by_phash[p_hash_int].append(meta)
                    continue
            uncached_images.append(meta)

        new_cache_entries = []
        try:
            completed = self._run_perceptual_hashing(
                uncached_images, hashes_by_phash, new_cache_entries, algo_key
            )
            if not completed or self.cancel_event.is_set():
                self._emit_terminal("cancelled", None)
                return
        except Exception as e:
            logger.error("Error in perceptual hashing pool: %s", e, exc_info=True)
            self._emit_terminal("error", f"Error during image hashing: {e}")
            return
        finally:
            if new_cache_entries:
                cache.set_many(new_cache_entries)

        unique_hashes = list(hashes_by_phash.keys())
        num_unique = len(unique_hashes)

        if num_unique == 0:
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal("complete_duplicates", (self.duplicates, 0, dashboard_stats))
            return

        if num_unique >= 250:
            self._update_progress("Step 2/2: Vectorized Hamming matching", 0.65, force=True)
            index_groups = find_similar_pairs_numpy(
                unique_hashes, self.similarity_threshold, cancel_event=self.cancel_event
            )
            if self.cancel_event.is_set():
                self._emit_terminal("cancelled", None)
                return

            seen_indices = {idx for grp in index_groups for idx in grp}
            for idx, h in enumerate(unique_hashes):
                if idx not in seen_indices and len(hashes_by_phash[h]) > 1:
                    index_groups.append([idx])

            for grp in index_groups:
                if self.cancel_event.is_set():
                    self._emit_terminal("cancelled", None)
                    return
                candidates = []
                for idx in grp:
                    h = unique_hashes[idx]
                    for meta in hashes_by_phash[h]:
                        candidates.append((meta, h))
                if len(candidates) > 1:
                    candidates.sort(key=lambda item: item[0].get('mtime', 0))
                    candidates = candidates[:MAX_SIMILAR_SET_SIZE]
                    ref_hash = candidates[0][1]
                    similar_metas = [meta for meta, _ in candidates]
                    similarity_scores = [
                        round(max(0.0, (64 - hamming_distance(ref_hash, h)) / 64.0 * 100.0), 1)
                        for _, h in candidates
                    ]
                    self.duplicates.append({
                        'size': similar_metas[0]['size'],
                        'metas': similar_metas,
                        'similarity_scores': similarity_scores,
                        'is_burst': False,
                    })
                    self.total_wasted_space += sum(m['size'] for m in similar_metas[1:])
        else:
            self._update_progress("Step 2/2: Building search tree", 0.6, force=True)
            tree = VPTree(unique_hashes, hamming_distance, cancel_event=self.cancel_event)

            if self.cancel_event.is_set():
                self._emit_terminal("cancelled", None)
                return

            processed_hashes = set()

            for i, start_hash in enumerate(unique_hashes):
                if self.cancel_event.is_set():
                    self._emit_terminal("cancelled", None)
                    return

                progress = 0.65 + (((i + 1) / num_unique) * 0.35)
                self._update_progress(f"Step 2/2: Comparing images ({i + 1}/{num_unique})", progress)

                if start_hash in processed_hashes:
                    continue

                raw_matches = tree.get_all_in_range(
                    start_hash, self.similarity_threshold, cancel_event=self.cancel_event
                )
                if self.cancel_event.is_set():
                    self._emit_terminal("cancelled", None)
                    return

                unprocessed_hashes = [h for h, _dist in raw_matches if h not in processed_hashes]

                candidates = []
                for h in unprocessed_hashes:
                    for meta in hashes_by_phash[h]:
                        candidates.append((meta, h))

                if len(candidates) > 1:
                    candidates.sort(key=lambda item: item[0].get('mtime', 0))
                    candidates = candidates[:MAX_SIMILAR_SET_SIZE]

                    ref_hash = candidates[0][1]
                    similar_metas = [meta for meta, _ in candidates]
                    similarity_scores = [
                        round(max(0.0, (64 - hamming_distance(ref_hash, h)) / 64.0 * 100.0), 1)
                        for _, h in candidates
                    ]

                    self.duplicates.append({
                        'size': similar_metas[0]['size'],
                        'metas': similar_metas,
                        'similarity_scores': similarity_scores,
                        'is_burst': False,
                    })
                    self.total_wasted_space += sum(m['size'] for m in similar_metas[1:])
                    processed_hashes.update(unprocessed_hashes)

        if self.burst_mode and not self.cancel_event.is_set():
            self._group_burst_perceptual(hashes_by_phash)

        self._filter_companion_pairs()
        self._enrich_image_quality(self.duplicates)
        self._enrich_face_metrics(self.duplicates)

        logger.info(
            "Found %d similar image sets, total wasted: %d bytes",
            len(self.duplicates),
            self.total_wasted_space,
        )

        if not self.cancel_event.is_set():
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal(
                "complete_duplicates",
                (self.duplicates, self.total_wasted_space, dashboard_stats),
            )
        else:
            self._emit_terminal("cancelled", None)

    def find_similar_to_image(
        self,
        query_image_path,
        folders,
        algorithm="AI-Embedding",
        threshold=5,
        top_k=200,
        min_size=0,
        max_size=None,
        exclude_patterns=None,
        ai_model=None,
        compute_device="auto",
    ):
        """1-to-N Reverse Image Search: finds images in `folders` visually similar to `query_image_path`."""
        self.duplicates = []
        self.empty_folders = []
        self.health_issues = []
        self.total_wasted_space = 0
        self.last_similarities = {}
        self.query_image_meta = None
        self._terminal_sent = False
        self._last_progress_time = 0.0

        if not isinstance(query_image_path, str) or not query_image_path.strip():
            self._emit_terminal("error", "Reference image path is required.")
            return []

        query_abs = os.path.normpath(os.path.abspath(query_image_path.strip()))
        if not os.path.isfile(query_abs) or not os.access(query_abs, os.R_OK):
            self._emit_terminal("error", f"Reference image is missing or unreadable: {query_abs}")
            return []

        try:
            q_stat = os.stat(query_abs)
        except OSError as e:
            self._emit_terminal("error", f"Could not access reference image: {e}")
            return []

        if q_stat.st_size <= 0:
            self._emit_terminal("error", "Reference image is empty (0 bytes).")
            return []

        query_norm = os.path.normcase(query_abs)
        query_dev = getattr(q_stat, "st_dev", 0)
        query_ino = getattr(q_stat, "st_ino", 0)
        query_meta: dict[str, Any] = {
            "path": query_abs,
            "size": q_stat.st_size,
            "mtime": q_stat.st_mtime,
            "mtime_ns": q_stat.st_mtime_ns,
            "dev": query_dev,
            "ino": query_ino,
            "resolution": None,
            "is_query": True,
            "is_protected": True,
            "is_best": True,
        }

        algo = algorithm if algorithm in ("AI-Embedding", "dHash", "pHash") else "AI-Embedding"
        self.similar_hash_algo = algo
        self.similarity_threshold = threshold
        self.min_size = max(0, min_size or 0)
        self.max_size = max(0, max_size or 0)
        if exclude_patterns is not None:
            self.exclude_patterns = self._parse_exclude_patterns(exclude_patterns)
        eff_ai_model = ai_model if ai_model is not None else self.ai_model
        eff_compute_device = (
            "cpu"
            if isinstance(compute_device, str) and compute_device.strip().lower() == "cpu"
            else "auto"
        )
        eff_top_k = max(1, min(1000, top_k or 200))

        all_files_meta = self._get_all_files(folders or [])
        if self.cancel_event.is_set() or all_files_meta is None:
            self._emit_terminal("cancelled", None)
            return []

        target_images = []
        for meta in all_files_meta:
            p = meta.get("path", "")
            if not p.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
                continue
            if os.path.normcase(os.path.abspath(p)) == query_norm:
                continue
            if query_dev and query_ino and meta.get("dev") == query_dev and meta.get("ino") == query_ino:
                continue
            target_images.append(meta)

        if not target_images:
            try:
                with open_image_header_safe(win_long_path(query_abs)) as q_img:
                    query_meta["resolution"] = (q_img.width, q_img.height)
            except Exception as e:
                logger.debug("Could not read reference image resolution for %s: %s", query_abs, e)
            self.query_image_meta = query_meta
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal("complete_duplicates", (self.duplicates, 0, dashboard_stats))
            return []

        matched: list[tuple[dict, float]] = []

        if algo == "AI-Embedding":
            engine = AIEmbeddingEngine(model_name=eff_ai_model, compute_device=eff_compute_device)
            all_items = [query_meta, *target_images]
            total_images = len(all_items)
            self._update_progress(
                f"Step 1/2: AI embeddings [{engine.backend_name}] (0/{total_images})",
                0.1,
                force=True,
            )

            def _on_progress(done: int, total: int) -> None:
                progress = 0.1 + ((done / max(1, total)) * 0.58)
                self._update_progress(
                    f"Step 1/2: AI embeddings [{engine.backend_name}] ({done}/{total})",
                    progress,
                )

            try:
                valid_metas, valid_vecs = engine.compute_embeddings_batch(
                    all_items,
                    batch_size=24,
                    cancel_event=self.cancel_event,
                    progress_cb=_on_progress,
                )
            except Exception as e:
                logger.error("Error in reverse search AI embedding computation: %s", e, exc_info=True)
                self._emit_terminal("error", f"Error during AI embedding computation: {e}")
                return []
            finally:
                engine.close()

            if self.cancel_event.is_set():
                self._emit_terminal("cancelled", None)
                return []

            query_vec = None
            cand_metas: list[dict] = []
            cand_vecs: list[np.ndarray] = []
            valid_paths: set[str] = set()

            for meta, vec in zip(valid_metas, valid_vecs):
                p = meta.get("path", "")
                valid_paths.add(p)
                if os.path.normcase(os.path.abspath(p)) == query_norm:
                    query_vec = vec
                    query_meta["resolution"] = meta.get("resolution")
                else:
                    cand_metas.append(meta)
                    cand_vecs.append(vec)

            for meta in target_images:
                if meta.get("path") not in valid_paths:
                    self._record_health_issue(
                        meta["path"],
                        "corrupt_image",
                        "Could not decode or embed image",
                        size=meta.get("size", 0),
                    )

            if query_vec is None:
                self._emit_terminal("error", "Could not decode or compute embedding for reference image.")
                return []

            if cand_vecs:
                self._update_progress("Step 2/2: Ranking similar images (AI)", 0.72, force=True)
                q_vec = np.asarray(query_vec, dtype=np.float32).ravel()
                q_norm = float(np.linalg.norm(q_vec))
                if q_norm > 1e-12:
                    q_vec = q_vec / q_norm

                mat = np.vstack(cand_vecs).astype(np.float32)
                row_norms = np.linalg.norm(mat, axis=1, keepdims=True)
                mat = np.divide(mat, np.where(row_norms > 1e-12, row_norms, 1.0))

                sims = np.dot(mat, q_vec)
                min_sim = max(0.35, min(0.99, 1.0 - float(threshold) * 0.025))
                hit_indices = np.where(sims >= min_sim)[0]

                scored = [
                    (cand_metas[int(idx)], round(max(0.0, min(100.0, float(sims[idx]) * 100.0)), 1), float(sims[idx]))
                    for idx in hit_indices
                ]
                scored.sort(key=lambda item: (-item[2], item[0]["path"]))
                matched = [(m, pct) for m, pct, _ in scored[:eff_top_k]]
        else:
            cache = get_hash_cache()
            algo_key = f"perceptual:{algo}"
            q_hash: Optional[int] = None
            q_res = None

            cached_q = cache.get(query_abs, query_meta["size"], query_meta["mtime_ns"], algo_key)
            if cached_q is not None:
                q_hash, q_res = _parse_cached_perceptual(cached_q)

            if q_hash is None:
                _, q_hash, q_res = perceptual_hash_image_fast(query_abs, algo)
                if q_hash is not None:
                    res_suffix = f":{q_res[0]}x{q_res[1]}" if q_res else ""
                    cache.set(
                        query_abs,
                        query_meta["size"],
                        query_meta["mtime_ns"],
                        algo_key,
                        f"{q_hash:016x}{res_suffix}",
                    )

            if q_hash is None:
                self._emit_terminal("error", "Could not decode or hash reference image.")
                return []

            query_meta["resolution"] = q_res

            hashes_by_phash = defaultdict(list)
            uncached_images = []
            self._update_progress(f"Step 1/2: Hashing images (0/{len(target_images)})", 0.1, force=True)
            for meta in target_images:
                if self.cancel_event.is_set():
                    self._emit_terminal("cancelled", None)
                    return []
                cached = cache.get(meta["path"], meta["size"], meta["mtime_ns"], algo_key)
                if cached is not None:
                    p_hash_int, resolution = _parse_cached_perceptual(cached)
                    if p_hash_int is not None:
                        meta["resolution"] = resolution
                        hashes_by_phash[p_hash_int].append(meta)
                        continue
                uncached_images.append(meta)

            new_cache_entries = []
            try:
                completed = self._run_perceptual_hashing(
                    uncached_images, hashes_by_phash, new_cache_entries, algo_key
                )
                if not completed or self.cancel_event.is_set():
                    self._emit_terminal("cancelled", None)
                    return []
            except Exception as e:
                logger.error("Error in reverse search perceptual hashing pool: %s", e, exc_info=True)
                self._emit_terminal("error", f"Error during image hashing: {e}")
                return []
            finally:
                if new_cache_entries:
                    cache.set_many(new_cache_entries)

            self._update_progress("Step 2/2: Ranking similar images", 0.72, force=True)
            max_dist = max(0, threshold)
            scored_phash: list[tuple[dict, float, int]] = []
            q_hash_int = q_hash
            for t_hash, metas in hashes_by_phash.items():
                if self.cancel_event.is_set():
                    self._emit_terminal("cancelled", None)
                    return []
                dist = (q_hash_int ^ int(t_hash)).bit_count()
                if dist <= max_dist:
                    sim_pct = round(max(0.0, (1.0 - dist / 64.0) * 100.0), 1)
                    for m in metas:
                        scored_phash.append((m, sim_pct, dist))

            scored_phash.sort(key=lambda item: (item[2], item[0]["path"]))
            matched = [(m, pct) for m, pct, _ in scored_phash[:eff_top_k]]

        self.query_image_meta = query_meta

        if matched:
            result_metas = [query_meta, *[m for m, _ in matched]]
            similarity_scores = [100.0, *[score for _, score in matched]]
            self.last_similarities = {query_meta["path"]: 100.0}
            for m, score in matched:
                self.last_similarities[m["path"]] = score
            self.duplicates = [{
                "size": query_meta["size"],
                "metas": result_metas,
                "similarity_scores": similarity_scores,
                "is_burst": False,
                "is_reverse": True,
            }]
            self.total_wasted_space = sum(int(m.get("size", 0)) for m, _ in matched)
            self._enrich_image_quality(self.duplicates)
            self._enrich_face_metrics(self.duplicates)

        logger.info(
            "Reverse image search (%s) found %d matches for %s",
            algo,
            len(matched),
            query_abs,
        )

        if not self.cancel_event.is_set():
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal(
                "complete_duplicates",
                (self.duplicates, self.total_wasted_space, dashboard_stats),
            )
        else:
            self._emit_terminal("cancelled", None)

        return list(self.duplicates)

    def find_by_keywords(
        self,
        query_text: str,
        folders: list[str],
        sensitivity: str = "balanced",
        top_k: int = 200,
        min_size: int = 0,
        max_size: Optional[int] = None,
        exclude_patterns=None,
        compute_device: str = "auto",
        people_db_path: Optional[str] = None,
        clutter_flags: Optional[dict[str, dict[str, Any]]] = None,
    ) -> list[dict]:
        """Hybrid AI keyword search over photos combining People DB, XMP Tags, and OpenCLIP Vision + Text."""
        self.duplicates = []
        self.health_issues = []
        self.total_wasted_space = 0
        self.last_similarities = {}
        self.keyword_search_info = None
        self._terminal_sent = False
        self._last_progress_time = 0.0

        cleaned_query = query_text.strip() if isinstance(query_text, str) else ""
        if not cleaned_query:
            self._emit_terminal("error", "Search query must not be empty.")
            return []

        try:
            parsed_q = parse_compound_query(cleaned_query)
            pos_terms = list(parsed_q.get("positive_terms") or [])
            neg_terms = list(parsed_q.get("negative_terms") or [])
        except ValueError as e:
            self._emit_terminal("error", str(e))
            return []

        sens = normalize_sensitivity(sensitivity)
        min_cosine = SENSITIVITY_THRESHOLDS[sens]
        eff_top_k = max(1, min(1000, top_k or 200))
        self.min_size = max(0, min_size or 0)
        self.max_size = max(0, max_size or 0)
        if exclude_patterns is not None:
            self.exclude_patterns = self._parse_exclude_patterns(exclude_patterns)
        eff_compute_device = (
            "cpu"
            if isinstance(compute_device, str) and compute_device.strip().lower() == "cpu"
            else "auto"
        )

        # Load known named people from PeopleStore so person names (exact or unambiguous prefix >= 3 chars)
        # match against the local face-identity DB instead of falling back to random CLIP matches.
        known_person_names: set[str] = set()
        people_store = None
        try:
            from config import PEOPLE_DB as _DEFAULT_PEOPLE_DB
            from .face_identity import get_people_store

            eff_people_db = people_db_path or _DEFAULT_PEOPLE_DB
            if eff_people_db and os.path.isfile(eff_people_db):
                people_store = get_people_store(eff_people_db)
                for p in people_store.list_people():
                    pname = str(p.get("name") or "").strip()
                    if pname and p.get("is_named"):
                        known_person_names.add(pname.lower())
        except Exception as e:
            logger.debug("PeopleStore lookup skipped during keyword search: %s", e)

        def _resolve_person_matches(term: str) -> set[str]:
            tl = term.strip().lower()
            if not tl or not known_person_names:
                return set()
            if tl in known_person_names:
                return {tl}
            if len(tl) >= 3:
                pref = {n for n in known_person_names if n.startswith(tl)}
                if pref:
                    return pref
            return set()

        person_pos_map: list[tuple[str, set[str]]] = []
        person_neg_map: list[tuple[str, set[str]]] = []
        rem_pos: list[str] = []
        rem_neg: list[str] = []
        for t in pos_terms:
            pm = _resolve_person_matches(t)
            if pm:
                person_pos_map.append((t, pm))
            else:
                rem_pos.append(t)
        for t in neg_terms:
            pm = _resolve_person_matches(t)
            if pm:
                person_neg_map.append((t, pm))
            else:
                rem_neg.append(t)
        person_pos = [t for t, _ in person_pos_map]
        person_neg = [t for t, _ in person_neg_map]

        all_files_meta = self._get_all_files(folders or [])
        if self.cancel_event.is_set() or all_files_meta is None:
            self._emit_terminal("cancelled", None)
            return []

        image_files = [
            meta
            for meta in all_files_meta
            if meta.get("path", "").lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)
        ]

        query_meta: dict[str, Any] = {
            "query": cleaned_query,
            "positive_terms": list(pos_terms),
            "negative_terms": list(neg_terms),
            "translated_query": "",
            "was_translated": False,
        }

        if not image_files:
            self.keyword_search_info = {
                **query_meta,
                "sensitivity": sens,
                "match_count": 0,
                "person_terms": person_pos,
                "xmp_tag_hits": 0,
                "person_hits": 0,
                "search_sources": [],
            }
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal("complete_duplicates", (self.duplicates, 0, dashboard_stats))
            return []

        # Batch-load People assignments, XMP tags, cached EXIF gear/year, and cached face:v3 signals
        def _norm(p: str) -> str:
            return os.path.normcase(os.path.normpath(p))

        people_by_norm: dict[str, list[dict[str, Any]]] = {}
        if people_store is not None:
            try:
                people_by_norm = people_store.get_people_for_files([m["path"] for m in image_files])
            except Exception as e:
                logger.debug("Batch people lookup failed during keyword search: %s", e)

        xmp_tags_by_norm: dict[str, list[str]] = {}
        try:
            from .xmp_writer import read_xmp_tags

            for meta in image_files:
                raw_tags = read_xmp_tags(meta["path"], use_cache=True)
                if raw_tags:
                    xmp_tags_by_norm[_norm(meta["path"])] = [str(t).strip() for t in raw_tags if str(t).strip()]
        except Exception as e:
            logger.debug("XMP tag lookup skipped during keyword search: %s", e)

        # Batch-load cached exif:v1 (camera/lens/year) & face:v3 (smile/eye_contact/blinks/talking/wink)
        exif_by_norm: dict[str, dict[str, Any]] = {}
        face_by_norm: dict[str, dict[str, Any]] = {}
        ocr_by_norm: dict[str, str] = {}
        gear_corpus: set[str] = set()
        try:
            from .face_culling import FACE_CACHE_ALGO as _FC_ALGO
            from .quality_utils import EXIF_CACHE_ALGO as _EXIF_ALGO

            cache = get_hash_cache()
            file_keys: list[tuple[str, int, int]] = []
            key_to_norm: dict[tuple[str, int, int], str] = {}
            for meta in image_files:
                sz = int(meta.get("size") or 0)
                mt_ns = int(meta.get("mtime_ns") or 0)
                if sz and mt_ns:
                    fk = (meta["path"], sz, mt_ns)
                    file_keys.append(fk)
                    key_to_norm[fk] = _norm(meta["path"])

            if file_keys:
                raw_exif_map = cache.get_many(_EXIF_ALGO, file_keys)
                for fk, raw_val in raw_exif_map.items():
                    try:
                        ex = json.loads(raw_val)
                    except Exception:
                        continue
                    if isinstance(ex, dict):
                        nk = key_to_norm[fk]
                        exif_by_norm[nk] = ex
                        for field in ("camera_make", "camera_model", "lens_model"):
                            val = str(ex.get(field) or "").strip().lower()
                            if val:
                                gear_corpus.add(val)

                raw_face_map = cache.get_many(_FC_ALGO, file_keys)
                for fk, raw_val in raw_face_map.items():
                    try:
                        fc_d = json.loads(raw_val)
                    except Exception:
                        continue
                    if isinstance(fc_d, dict):
                        face_by_norm[key_to_norm[fk]] = fc_d

                raw_ocr_map = cache.get_many(OCR_CACHE_ALGO, file_keys)
                for fk, raw_val in raw_ocr_map.items():
                    try:
                        oc_d = json.loads(raw_val)
                    except Exception:
                        continue
                    if isinstance(oc_d, dict):
                        otxt = str(oc_d.get("text") or "").strip().lower()
                        if otxt:
                            ocr_by_norm[key_to_norm[fk]] = otxt
        except Exception as e:
            logger.debug("Metadata cache lookup skipped during keyword search: %s", e)

        eff_clutter = clutter_flags if isinstance(clutter_flags, dict) else {}

        _EXPRESSION_SYNONYMS: dict[str, str] = {
            "smile": "smiling",
            "smiling": "smiling",
            "lächeln": "smiling",
            "lächelnd": "smiling",
            "lachen": "smiling",
            "eye contact": "eye_contact",
            "eyecontact": "eye_contact",
            "eye-contact": "eye_contact",
            "blickkontakt": "eye_contact",
            "augenkontakt": "eye_contact",
            "gaze": "eye_contact",
            "blink": "blink",
            "blinks": "blink",
            "augen zu": "blink",
            "eyes closed": "blink",
            "eyesclosed": "blink",
            "talking": "talking",
            "reden": "talking",
            "mouth open": "talking",
            "mouthopen": "talking",
            "wink": "wink",
            "zwinkern": "wink",
        }
        _CLUTTER_SYNONYMS: dict[str, str] = {
            "screenshot": "screenshot",
            "screenshots": "screenshot",
            "bildschirmfoto": "screenshot",
            "document": "document",
            "dokument": "document",
            "quittung": "document",
            "receipt": "document",
            "meme": "meme",
            "memes": "meme",
            "pocket shot": "pocket_shot",
            "taschenfoto": "pocket_shot",
            "clutter": "any",
        }

        _FOCAL_CMP_RE = re.compile(r"^(<=|>=|<|>|=)\s*(\d+(?:\.\d+)?)\s*mm$")
        _APERTURE_CMP_RE = re.compile(r"^f\s*(<=|>=|<|>|=)\s*(\d+(?:\.\d+)?)$")
        _ISO_CMP_RE = re.compile(r"^iso\s*(<=|>=|<|>|=)\s*(\d+)$")

        def _classify_structured_term(term: str) -> Optional[tuple[str, Any]]:
            tl = term.strip().lower()
            if not tl:
                return None
            # Explicit OCR prefix filter (`text:<word>` or `ocr:<word>`)
            if tl.startswith(("text:", "ocr:")):
                ocr_val = tl.split(":", 1)[1].strip()
                if ocr_val:
                    return ("ocr", ocr_val)
            # 4-digit year (1990..2035)
            if len(tl) == 4 and tl.isdigit():
                yr = int(tl)
                if 1990 <= yr <= 2035:
                    return ("year", yr)
            # EXIF numeric range filters (<50mm, >85mm, f<2.8, iso>800)
            m_fl = _FOCAL_CMP_RE.match(tl)
            if m_fl:
                return ("focal_cmp", (m_fl.group(1), float(m_fl.group(2))))
            m_ap = _APERTURE_CMP_RE.match(tl)
            if m_ap:
                return ("aperture_cmp", (m_ap.group(1), float(m_ap.group(2))))
            m_iso = _ISO_CMP_RE.match(tl)
            if m_iso:
                return ("iso_cmp", (m_iso.group(1), float(m_iso.group(2))))
            # Expression / face:v3 flag (only if cached face data exists in folder)
            if face_by_norm and tl in _EXPRESSION_SYNONYMS:
                return ("expression", _EXPRESSION_SYNONYMS[tl])
            # Clutter flag (only if clutter analysis has flagged items)
            if eff_clutter and tl in _CLUTTER_SYNONYMS:
                return ("clutter", _CLUTTER_SYNONYMS[tl])
            # Camera / Lens token present in folder's cached EXIF gear
            if len(tl) >= 3 and gear_corpus and any(tl in g for g in gear_corpus):
                return ("gear", tl)
            return None

        struct_pos: list[tuple[str, tuple[str, Any]]] = []
        struct_neg: list[tuple[str, tuple[str, Any]]] = []
        other_pos: list[str] = []
        other_neg: list[str] = []
        for t in rem_pos:
            st_cls = _classify_structured_term(t)
            if st_cls is not None:
                struct_pos.append((t, st_cls))
            else:
                other_pos.append(t)
        for t in rem_neg:
            st_cls = _classify_structured_term(t)
            if st_cls is not None:
                struct_neg.append((t, st_cls))
            else:
                other_neg.append(t)

        def _cmp_num(actual: float, op: str, target: float) -> bool:
            if op == "<":
                return actual < target
            if op == "<=":
                return actual <= target
            if op == ">":
                return actual > target
            if op == ">=":
                return actual >= target
            return abs(actual - target) <= 0.5

        def _photo_matches_structured(meta: dict[str, Any], nk: str, kind: str, val: Any) -> bool:
            if kind in ("focal_cmp", "aperture_cmp", "iso_cmp"):
                ex = exif_by_norm.get(nk)
                if not ex:
                    return False
                op, target = val
                if kind == "focal_cmp":
                    raw_num = ex.get("focal_length_35mm") or ex.get("focal_length_mm")
                elif kind == "aperture_cmp":
                    raw_num = ex.get("fnumber")
                else:
                    raw_num = ex.get("iso")
                if isinstance(raw_num, (int, float)) and not isinstance(raw_num, bool) and float(raw_num) > 0.0:
                    return _cmp_num(float(raw_num), op, float(target))
                return False
            if kind == "year":
                ex = exif_by_norm.get(nk)
                if ex and ex.get("capture_year"):
                    try:
                        return int(ex["capture_year"]) == int(val)
                    except Exception:
                        pass
                mt = float(meta.get("mtime") or 0.0)
                if mt > 0.0:
                    try:
                        from datetime import datetime
                        return datetime.fromtimestamp(mt).year == int(val)
                    except Exception:
                        pass
                return False
            if kind == "gear":
                ex = exif_by_norm.get(nk)
                if not ex:
                    return False
                hay = " ".join(
                    str(ex.get(f) or "").lower()
                    for f in ("camera_make", "camera_model", "lens_model")
                )
                return str(val) in hay
            if kind == "expression":
                fc_d = face_by_norm.get(nk)
                if not fc_d:
                    return False
                if val == "smiling":
                    return bool(fc_d.get("any_smiling"))
                if val == "eye_contact":
                    return bool(fc_d.get("any_looking_at_camera")) and not bool(fc_d.get("any_eyes_closed"))
                if val == "blink":
                    return bool(fc_d.get("any_eyes_closed"))
                if val == "talking":
                    return bool(fc_d.get("any_mouth_open"))
                if val == "wink":
                    return bool(fc_d.get("any_wink"))
                return False
            if kind == "clutter":
                cinfo = eff_clutter.get(nk) or {}
                ctype = str(cinfo.get("clutter_type") or "").strip().lower()
                if not ctype:
                    return False
                return True if val == "any" else (ctype == str(val))
            if kind == "ocr":
                otxt = ocr_by_norm.get(nk, "")
                return bool(otxt and str(val) in otxt)
            return False

        def _photo_has_person(nk: str, allowed_names: set[str]) -> bool:
            for p in people_by_norm.get(nk, ()):
                if str(p.get("name") or "").strip().lower() in allowed_names:
                    return True
            for tag in xmp_tags_by_norm.get(nk, ()):
                tl = tag.lower()
                for nm in allowed_names:
                    if tl == f"dupfinder|person|{nm}" or tl.endswith(f"|person|{nm}"):
                        return True
            return False

        def _photo_matches_xmp_term(nk: str, term_lower: str) -> bool:
            if not term_lower:
                return False
            for tag in xmp_tags_by_norm.get(nk, ()):
                tl = tag.lower()
                leaf = tl.split("|")[-1].strip()
                if tl == term_lower or leaf == term_lower:
                    return True
                if len(term_lower) >= 3 and (term_lower in leaf or term_lower in tl):
                    return True
            return False

        # Filter candidates by explicit person, structured metadata & negative XMP constraints
        candidate_files: list[dict] = []
        for meta in image_files:
            nk = _norm(meta["path"])
            if person_pos_map and not all(_photo_has_person(nk, names) for _, names in person_pos_map):
                continue
            if person_neg_map and any(_photo_has_person(nk, names) for _, names in person_neg_map):
                continue
            if struct_pos and not all(_photo_matches_structured(meta, nk, k, v) for _, (k, v) in struct_pos):
                continue
            if struct_neg and any(_photo_matches_structured(meta, nk, k, v) for _, (k, v) in struct_neg):
                continue
            if other_neg and any(_photo_matches_xmp_term(nk, t.lower()) for t in other_neg):
                continue
            candidate_files.append(meta)

        matched: list[tuple[dict, float]] = []
        xmp_tag_hits = 0
        person_hits = 0
        ocr_hits = 0
        search_sources: list[str] = []
        if person_pos_map or person_neg_map:
            search_sources.append("People")
        struct_kinds = {k for _, (k, _) in (*struct_pos, *struct_neg)}
        if struct_kinds & {"gear", "year", "focal_cmp", "aperture_cmp", "iso_cmp"}:
            search_sources.append("EXIF")
        if "expression" in struct_kinds:
            search_sources.append("Face AI")
        if "clutter" in struct_kinds:
            search_sources.append("Clutter")
        if "ocr" in struct_kinds:
            search_sources.append("OCR")

        # Fast-path: pure People / Structured Metadata query (no visual/XMP terms remaining)
        if not other_pos:
            if person_pos_map:
                person_hits = len(candidate_files)
            if "ocr" in struct_kinds:
                ocr_hits = len(candidate_files)
            scored_meta = sorted(
                candidate_files,
                key=lambda m: (-float(m.get("mtime") or 0.0), str(m.get("path") or "")),
            )
            matched = [(m, 100.0) for m in scored_meta[:eff_top_k]]
        else:
            # Evaluate XMP-tag and cached OCR matches on all remaining candidates
            xmp_full_norms: set[str] = set()
            xmp_partial_norms: set[str] = set()
            ocr_full_norms: set[str] = set()
            ocr_partial_norms: set[str] = set()
            for meta in candidate_files:
                nk = _norm(meta["path"])
                hits_for_photo = sum(1 for t in other_pos if _photo_matches_xmp_term(nk, t.lower()))
                if hits_for_photo == len(other_pos):
                    xmp_full_norms.add(nk)
                elif hits_for_photo > 0:
                    xmp_partial_norms.add(nk)
                otxt = ocr_by_norm.get(nk, "")
                if otxt:
                    ohits = sum(1 for t in other_pos if len(t.strip()) >= 2 and t.strip().lower() in otxt)
                    if ohits == len(other_pos):
                        ocr_full_norms.add(nk)
                    elif ohits > 0:
                        ocr_partial_norms.add(nk)

            vision_model_name = ClipTextEncoder.paired_vision_model
            vision_path = resolve_model_path(vision_model_name)
            text_encoder = ClipTextEncoder()
            clip_available = bool(vision_path and text_encoder.is_ready())

            if not clip_available:
                text_encoder.close()
                combined_full = xmp_full_norms | ocr_full_norms
                if combined_full:
                    if xmp_full_norms:
                        search_sources.append("XMP Tags")
                        xmp_tag_hits = len(xmp_full_norms)
                    if ocr_full_norms and "OCR" not in search_sources:
                        search_sources.append("OCR")
                        ocr_hits = len(ocr_full_norms)
                    if person_pos:
                        person_hits = len(combined_full)
                    tag_metas = [m for m in candidate_files if _norm(m["path"]) in combined_full]
                    tag_metas.sort(key=lambda m: (-float(m.get("mtime") or 0.0), str(m.get("path") or "")))
                    matched = [(m, 99.0 if person_pos else 98.0) for m in tag_metas[:eff_top_k]]
                else:
                    missing_parts = []
                    if not vision_path:
                        missing_parts.append(vision_model_name)
                    if not text_encoder.is_ready():
                        missing_parts.append(f"{ClipTextEncoder.MODEL_FILE} (+ tokenizer)")
                    self._emit_terminal(
                        "error",
                        f"CLIP keyword search requires missing model(s): {', '.join(missing_parts)}. "
                        "Please install them in the Model Manager.",
                    )
                    return []
            else:
                clip_query_parts = [other_pos[0], *(f"+{t}" for t in other_pos[1:]), *(f"-{t}" for t in other_neg)]
                clip_subquery = " ".join(clip_query_parts)
                try:
                    self._update_progress("Step 1/3: Encoding search query", 0.05, force=True)
                    pos_vecs, neg_vecs, clip_meta = text_encoder.encode_compound_query(clip_subquery)
                    query_meta["translated_query"] = clip_meta.get("translated_query", "")
                    query_meta["was_translated"] = bool(clip_meta.get("was_translated", False))
                except Exception as e:
                    logger.error("Failed to encode keyword query %r: %s", cleaned_query, e, exc_info=True)
                    self._emit_terminal("error", f"Could not encode search query: {e}")
                    return []
                finally:
                    text_encoder.close()

                if self.cancel_event.is_set():
                    self._emit_terminal("cancelled", None)
                    return []

                if candidate_files:
                    search_sources.append("CLIP")
                    if xmp_full_norms or xmp_partial_norms:
                        search_sources.append("XMP Tags")
                    if (ocr_full_norms or ocr_partial_norms) and "OCR" not in search_sources:
                        search_sources.append("OCR")

                    engine = AIEmbeddingEngine(model_name=vision_model_name, compute_device=eff_compute_device)
                    total_images = len(candidate_files)
                    self._update_progress(
                        f"Step 2/3: Indexing photos [{engine.backend_name}] (0/{total_images})",
                        0.12,
                        force=True,
                    )

                    def _on_progress(done: int, total: int) -> None:
                        progress = 0.12 + ((done / max(1, total)) * 0.68)
                        self._update_progress(
                            f"Step 2/3: Indexing photos [{engine.backend_name}] ({done}/{total})",
                            progress,
                        )

                    try:
                        valid_metas, valid_vecs = engine.compute_embeddings_batch(
                            candidate_files,
                            batch_size=24,
                            cancel_event=self.cancel_event,
                            progress_cb=_on_progress,
                        )
                    except Exception as e:
                        logger.error("Error in keyword search CLIP embedding computation: %s", e, exc_info=True)
                        self._emit_terminal("error", f"Error during AI image indexing: {e}")
                        return []
                    finally:
                        engine.close()

                    if self.cancel_event.is_set():
                        self._emit_terminal("cancelled", None)
                        return []

                    valid_paths = {m.get("path") for m in valid_metas}
                    for meta in candidate_files:
                        if meta.get("path") not in valid_paths:
                            self._record_health_issue(
                                meta["path"],
                                "corrupt_image",
                                "Could not decode or embed image",
                                size=meta.get("size", 0),
                            )

                    if valid_vecs:
                        self._update_progress("Step 3/3: Matching photos against query", 0.85, force=True)
                        mat = np.vstack(valid_vecs).astype(np.float32)
                        row_norms = np.linalg.norm(mat, axis=1, keepdims=True)
                        mat = np.divide(mat, np.where(row_norms > 1e-12, row_norms, 1.0))

                        sims = score_compound_query_embeddings(mat, pos_vecs, neg_vecs)
                        scored: list[tuple[dict, float, float]] = []
                        for idx, meta in enumerate(valid_metas):
                            nk = _norm(meta["path"])
                            sim_val = float(sims[idx])
                            is_xmp_full = nk in xmp_full_norms
                            is_xmp_part = nk in xmp_partial_norms
                            is_ocr_full = nk in ocr_full_norms
                            is_ocr_part = nk in ocr_partial_norms
                            if is_xmp_full or is_ocr_full:
                                if is_xmp_full:
                                    xmp_tag_hits += 1
                                if is_ocr_full:
                                    ocr_hits += 1
                                pct = min(100.0, max(96.0, calibrate_clip_score(sim_val) + 6.0))
                                scored.append((meta, round(pct, 1), 1.5 + sim_val))
                            elif sim_val >= min_cosine:
                                pct = calibrate_clip_score(sim_val)
                                boost = 0.0
                                if is_xmp_part:
                                    xmp_tag_hits += 1
                                    pct = min(99.5, pct + 4.0)
                                    boost += 0.08
                                if is_ocr_part:
                                    ocr_hits += 1
                                    pct = min(99.5, pct + 4.0)
                                    boost += 0.08
                                scored.append((meta, round(pct, 1), sim_val + boost))

                        scored.sort(key=lambda item: (-item[2], item[0]["path"]))
                        matched = [(m, pct) for m, pct, _ in scored[:eff_top_k]]
                        if person_pos:
                            person_hits = len(matched)

        self.keyword_search_info = {
            **query_meta,
            "sensitivity": sens,
            "match_count": len(matched),
            "person_terms": person_pos,
            "xmp_tag_hits": xmp_tag_hits,
            "person_hits": person_hits,
            "ocr_hits": ocr_hits,
            "search_sources": search_sources,
        }

        if matched:
            result_metas = [m for m, _ in matched]
            similarity_scores = [score for _, score in matched]
            for m, score in matched:
                self.last_similarities[m["path"]] = score
            self.duplicates = [{
                "size": result_metas[0].get("size", 0),
                "metas": result_metas,
                "similarity_scores": similarity_scores,
                "is_burst": False,
                "is_keyword_search": True,
            }]
            self.total_wasted_space = 0
            self._enrich_image_quality(self.duplicates)

        logger.info(
            "Hybrid keyword search (%r -> %r, sources=%s, sensitivity=%s) found %d matches (xmp=%d, people=%d)",
            cleaned_query,
            query_meta.get("translated_query"),
            ",".join(search_sources) or "CLIP",
            sens,
            len(matched),
            xmp_tag_hits,
            person_hits,
        )

        if not self.cancel_event.is_set():
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal(
                "complete_duplicates",
                (self.duplicates, self.total_wasted_space, dashboard_stats),
            )
        else:
            self._emit_terminal("cancelled", None)

        return list(self.duplicates)

    def find_highlights(
        self,
        folders: list[str],
        count: int = 25,
        diversity: float = 0.5,
        exclude_blinks: bool = True,
        exclude_blurry: bool = True,
        exclude_documents: bool = True,
        ai_model: Optional[str] = None,
        compute_device: str = "auto",
        catalog_lookup: Optional[Any] = None,
    ) -> list[dict]:
        """Selects the 'Best N' diverse highlight photos using CLIP embeddings + quality/face/catalog + MMR."""
        self.duplicates = []
        self.health_issues = []
        self.total_wasted_space = 0
        self.last_similarities = {}
        self._terminal_sent = False
        self._last_progress_time = 0.0

        eff_count = max(1, min(500, int(count or 25)))
        eff_diversity = max(0.0, min(1.0, float(diversity)))
        eff_compute_device = (
            "cpu"
            if isinstance(compute_device, str) and compute_device.strip().lower() == "cpu"
            else "auto"
        )
        if ai_model:
            eff_model = ai_model
        elif resolve_model_path(ClipTextEncoder.paired_vision_model):
            eff_model = ClipTextEncoder.paired_vision_model
        else:
            eff_model = self.ai_model

        all_files_meta = self._get_all_files(folders or [])
        if self.cancel_event.is_set() or all_files_meta is None:
            self._emit_terminal("cancelled", None)
            return []

        image_files = [
            meta
            for meta in all_files_meta
            if meta.get("path", "").lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)
        ]
        if not image_files:
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal("complete_duplicates", (self.duplicates, 0, dashboard_stats))
            return []

        engine = AIEmbeddingEngine(model_name=eff_model, compute_device=eff_compute_device)
        total_images = len(image_files)
        self._update_progress(
            f"Step 1/3: Embedding photos [{engine.backend_name}] (0/{total_images})",
            0.08,
            force=True,
        )

        def _on_progress(done: int, total: int) -> None:
            progress = 0.08 + ((done / max(1, total)) * 0.55)
            self._update_progress(
                f"Step 1/3: Embedding photos [{engine.backend_name}] ({done}/{total})",
                progress,
            )

        try:
            valid_metas, valid_vecs = engine.compute_embeddings_batch(
                image_files,
                batch_size=24,
                cancel_event=self.cancel_event,
                progress_cb=_on_progress,
            )
        except Exception as e:
            logger.error("Error in highlight picker AI embedding computation: %s", e, exc_info=True)
            self._emit_terminal("error", f"Error during highlight indexing: {e}")
            return []
        finally:
            engine.close()

        if self.cancel_event.is_set():
            self._emit_terminal("cancelled", None)
            return []

        valid_paths = {m.get("path") for m in valid_metas}
        for meta in image_files:
            if meta.get("path") not in valid_paths:
                self._record_health_issue(
                    meta["path"],
                    "corrupt_image",
                    "Could not decode or embed image",
                    size=meta.get("size", 0),
                )

        if not valid_metas or not valid_vecs:
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal("complete_duplicates", (self.duplicates, 0, dashboard_stats))
            return []

        # Step 2/3: Quality, optional Face Culling, Catalog signals & EXIF timestamps
        wrapper = [{"metas": valid_metas}]
        self._enrich_image_quality(wrapper)
        if self.cancel_event.is_set():
            self._emit_terminal("cancelled", None)
            return []

        self._enrich_face_metrics(wrapper)
        if self.cancel_event.is_set():
            self._emit_terminal("cancelled", None)
            return []

        if callable(catalog_lookup):
            for meta in valid_metas:
                try:
                    cat_meta = catalog_lookup(meta["path"])
                except Exception:
                    cat_meta = None
                if cat_meta is not None:
                    meta["lr_rating"] = int(getattr(cat_meta, "rating", 0) or 0)
                    meta["lr_pick"] = int(getattr(cat_meta, "pick", 0) or 0)
                    meta["lr_edited"] = bool(getattr(cat_meta, "edited", False))
                    meta["is_published"] = bool(getattr(cat_meta, "is_published", False))
                    meta["lr_published"] = meta["is_published"]
                    meta["is_stack_leader"] = bool(getattr(cat_meta, "is_stack_leader", False))
                    meta["lr_stack_leader"] = meta["is_stack_leader"]
                    meta["catalog_rejected"] = bool(getattr(cat_meta, "rejected", False))

        timestamps = self._extract_timestamps_batch(valid_metas)
        for meta, ts in zip(valid_metas, timestamps):
            meta["capture_ts"] = ts

        # Step 3/3: MMR selection
        self._update_progress("Step 3/3: Selecting diverse highlights (MMR)", 0.96, force=True)
        mat = np.vstack(valid_vecs).astype(np.float32)
        picked_metas = select_highlights_mmr(
            valid_metas,
            mat,
            count=eff_count,
            diversity=eff_diversity,
            exclude_blinks=bool(exclude_blinks),
            exclude_blurry=bool(exclude_blurry),
            exclude_documents=bool(exclude_documents),
        )

        if picked_metas:
            similarity_scores = [
                round(float(m.get("highlight_score", 100.0)), 1) for m in picked_metas
            ]
            for m, score in zip(picked_metas, similarity_scores):
                self.last_similarities[m["path"]] = score
            self.duplicates = [{
                "size": picked_metas[0].get("size", 0),
                "metas": picked_metas,
                "similarity_scores": similarity_scores,
                "is_burst": False,
                "is_highlights": True,
            }]
            self.total_wasted_space = 0

        logger.info(
            "Highlight picker selected %d/%d photos (diversity=%.2f, exclude_blinks=%s, exclude_blurry=%s)",
            len(picked_metas),
            len(valid_metas),
            eff_diversity,
            exclude_blinks,
            exclude_blurry,
        )

        if not self.cancel_event.is_set():
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal(
                "complete_duplicates",
                (self.duplicates, self.total_wasted_space, dashboard_stats),
            )
        else:
            self._emit_terminal("cancelled", None)

        return list(self.duplicates)

    def find_all_photos(
        self,
        folders: list[str],
        catalog_lookup: Optional[Any] = None,
    ) -> list[dict]:
        """Lists all photos in the selected folders without duplicate filtering (for browsing, Auto-Tagging, People & Gear Analytics)."""
        self.duplicates = []
        self.health_issues = []
        self.total_wasted_space = 0
        self.last_similarities = {}
        self._terminal_sent = False
        self._last_progress_time = 0.0

        all_files_meta = self._get_all_files(folders or [])
        if self.cancel_event.is_set() or all_files_meta is None:
            self._emit_terminal("cancelled", None)
            return []

        image_files = [
            meta
            for meta in all_files_meta
            if meta.get("path", "").lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)
        ]
        if not image_files:
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal("complete_duplicates", (self.duplicates, 0, dashboard_stats))
            return []

        fast_browse = len(image_files) > 2000
        self._update_progress(
            (
                f"Step 1/2: Fast-browse loading cached metrics ({len(image_files)} photos)"
                if fast_browse
                else f"Step 1/2: Analyzing photo quality & faces ({len(image_files)} photos)"
            ),
            0.25,
            force=True,
        )
        wrapper = [{"metas": image_files}]
        self._enrich_image_quality(wrapper, cache_only=fast_browse)
        if self.cancel_event.is_set():
            self._emit_terminal("cancelled", None)
            return []

        self._enrich_face_metrics(wrapper, cache_only=fast_browse)
        if self.cancel_event.is_set():
            self._emit_terminal("cancelled", None)
            return []

        if callable(catalog_lookup):
            for meta in image_files:
                try:
                    cat_meta = catalog_lookup(meta["path"])
                except Exception:
                    cat_meta = None
                if cat_meta is not None:
                    meta["lr_rating"] = int(getattr(cat_meta, "rating", 0) or 0)
                    meta["lr_pick"] = int(getattr(cat_meta, "pick", 0) or 0)
                    meta["lr_edited"] = bool(getattr(cat_meta, "edited", False))
                    meta["is_published"] = bool(getattr(cat_meta, "is_published", False))
                    meta["lr_published"] = meta["is_published"]
                    meta["is_stack_leader"] = bool(getattr(cat_meta, "is_stack_leader", False))
                    meta["lr_stack_leader"] = meta["is_stack_leader"]
                    meta["catalog_rejected"] = bool(getattr(cat_meta, "rejected", False))

        self._update_progress(
            f"Step 2/2: Reading capture dates ({len(image_files)} photos)",
            0.85,
            force=True,
        )
        timestamps = self._extract_timestamps_batch(image_files)
        for meta, ts in zip(image_files, timestamps):
            meta["capture_ts"] = ts

        image_files.sort(
            key=lambda m: (
                float(m.get("capture_ts") or m.get("mtime") or 0.0),
                str(m.get("path") or "").lower(),
            )
        )

        self.duplicates = [{
            "size": image_files[0].get("size", 0),
            "metas": image_files,
            "similarity_scores": [100.0] * len(image_files),
            "is_burst": False,
            "is_all_photos": True,
        }]
        self.total_wasted_space = 0

        logger.info("All Photos scan loaded %d photos across %d folder(s)", len(image_files), len(folders or []))

        if not self.cancel_event.is_set():
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal(
                "complete_duplicates",
                (self.duplicates, self.total_wasted_space, dashboard_stats),
            )
        else:
            self._emit_terminal("cancelled", None)

        return list(self.duplicates)

    def find_similar_videos(self, folder_paths):
        """Finds visually similar or duplicate videos using 3-keyframe 192-bit dHash signatures."""
        self.duplicates = []
        self.health_issues = []
        self.total_wasted_space = 0

        all_files_meta = self._get_all_files(folder_paths)
        if self.cancel_event.is_set() or all_files_meta is None:
            self._emit_terminal("cancelled", None)
            return

        video_files = [
            meta for meta in all_files_meta
            if meta['path'].lower().endswith(SUPPORTED_VIDEO_EXTENSIONS)
        ]
        if not video_files:
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal("complete_duplicates", (self.duplicates, 0, dashboard_stats))
            return

        total_videos = len(video_files)
        self._update_progress(f"Step 1/2: Extracting video signatures (0/{total_videos})", 0.1, force=True)

        valid_entries = []  # list of (meta, hashes_tuple)
        max_workers = max(1, min(4, MAX_IO_WORKERS, total_videos))
        try:
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                self.executor = executor
                futures = {
                    executor.submit(
                        extract_video_signature,
                        meta['path'],
                        meta.get('size'),
                        meta.get('mtime_ns'),
                    ): meta
                    for meta in video_files
                }
                for i, future in enumerate(as_completed(futures)):
                    if self.cancel_event.is_set():
                        self._safe_executor_shutdown(executor, futures.keys())
                        self._emit_terminal("cancelled", None)
                        return

                    progress = 0.1 + (((i + 1) / total_videos) * 0.65)
                    self._update_progress(
                        f"Step 1/2: Extracting video signatures ({i + 1}/{total_videos})",
                        progress,
                    )
                    meta = futures[future]
                    try:
                        sig = future.result()
                        if sig and sig.get('hashes'):
                            meta['resolution'] = sig.get('resolution')
                            meta['duration'] = sig.get('duration')
                            valid_entries.append((meta, sig['hashes']))
                        else:
                            self._record_health_issue(
                                meta['path'],
                                "corrupt_video",
                                "Could not decode video stream",
                                size=meta.get('size', 0),
                            )
                    except Exception as e:
                        logger.error("Error extracting video signature for %s: %s", meta['path'], e)
                        self._record_health_issue(
                            meta['path'],
                            "corrupt_video",
                            str(e),
                            size=meta.get('size', 0),
                        )
        except Exception as e:
            logger.error("Error in video signature pool: %s", e, exc_info=True)
            self._emit_terminal("error", f"Error during video scanning: {e}")
            return
        finally:
            self.executor = None

        if self.cancel_event.is_set():
            self._emit_terminal("cancelled", None)
            return

        n = len(valid_entries)
        if n >= 2:
            self._update_progress(f"Step 2/2: Comparing {n} video signatures", 0.78, force=True)
            max_hamming = max(0, min(192, int(self.similarity_threshold) * 3))

            parent = list(range(n))

            def _find(x: int) -> int:
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x

            def _union(a: int, b: int) -> None:
                ra, rb = _find(a), _find(b)
                if ra != rb:
                    if ra < rb:
                        parent[rb] = ra
                    else:
                        parent[ra] = rb

            for i in range(n):
                if self.cancel_event.is_set():
                    self._emit_terminal("cancelled", None)
                    return
                h_i = valid_entries[i][1]
                for j in range(i + 1, n):
                    if video_hamming_distance(h_i, valid_entries[j][1]) <= max_hamming:
                        _union(i, j)
                self._update_progress(
                    f"Step 2/2: Comparing video signatures ({i + 1}/{n})",
                    0.78 + (((i + 1) / n) * 0.20),
                )

            components = defaultdict(list)
            for idx in range(n):
                components[_find(idx)].append(idx)

            for group_indices in components.values():
                if len(group_indices) < 2:
                    continue
                candidates = [valid_entries[idx] for idx in group_indices]
                candidates.sort(key=lambda item: item[0].get('mtime', 0))
                candidates = candidates[:MAX_SIMILAR_SET_SIZE]

                ref_hashes = candidates[0][1]
                similar_metas = [m for m, _ in candidates]
                similarity_scores = [
                    round(max(0.0, (192 - video_hamming_distance(ref_hashes, h)) / 192.0 * 100.0), 1)
                    for _, h in candidates
                ]
                self.duplicates.append({
                    'size': similar_metas[0]['size'],
                    'metas': similar_metas,
                    'similarity_scores': similarity_scores,
                    'is_burst': False,
                })
                self.total_wasted_space += sum(m['size'] for m in similar_metas[1:])

        self._filter_companion_pairs()

        logger.info(
            "Found %d similar video sets, total wasted: %d bytes",
            len(self.duplicates),
            self.total_wasted_space,
        )

        if not self.cancel_event.is_set():
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal(
                "complete_duplicates",
                (self.duplicates, self.total_wasted_space, dashboard_stats),
            )
        else:
            self._emit_terminal("cancelled", None)

    def find_similar_audio(self, folder_paths):
        """Finds perceptually similar or duplicate audio tracks using 128-bit spectrogram fingerprints."""
        self.duplicates = []
        self.health_issues = []
        self.total_wasted_space = 0

        all_files_meta = self._get_all_files(folder_paths)
        if self.cancel_event.is_set() or all_files_meta is None:
            self._emit_terminal("cancelled", None)
            return

        audio_files = [
            meta for meta in all_files_meta
            if meta['path'].lower().endswith(SUPPORTED_AUDIO_EXTENSIONS)
        ]
        if not audio_files:
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal("complete_duplicates", (self.duplicates, 0, dashboard_stats))
            return

        total_audio = len(audio_files)
        self._update_progress(f"Step 1/2: Fingerprinting audio (0/{total_audio})", 0.1, force=True)

        valid_entries = []  # list of (meta, hashes_tuple)
        max_workers = max(1, min(MAX_CPU_WORKERS, MAX_IO_WORKERS, total_audio))
        try:
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                self.executor = executor
                futures = {
                    executor.submit(
                        extract_audio_signature,
                        meta['path'],
                        meta.get('size'),
                        meta.get('mtime_ns'),
                    ): meta
                    for meta in audio_files
                }
                for i, future in enumerate(as_completed(futures)):
                    if self.cancel_event.is_set():
                        self._safe_executor_shutdown(executor, futures.keys())
                        self._emit_terminal("cancelled", None)
                        return

                    progress = 0.1 + (((i + 1) / total_audio) * 0.65)
                    self._update_progress(
                        f"Step 1/2: Fingerprinting audio ({i + 1}/{total_audio})",
                        progress,
                    )
                    meta = futures[future]
                    try:
                        sig = future.result()
                        if sig and sig.get('hashes'):
                            meta['codec'] = sig.get('codec')
                            meta['bitrate'] = sig.get('bitrate')
                            meta['sample_rate'] = sig.get('sample_rate')
                            meta['duration'] = sig.get('duration')
                            meta['lossless'] = sig.get('lossless')
                            valid_entries.append((meta, sig['hashes']))
                        else:
                            self._record_health_issue(
                                meta['path'],
                                "corrupt_audio",
                                "Could not decode audio stream",
                                size=meta.get('size', 0),
                            )
                    except Exception as e:
                        logger.error("Error extracting audio signature for %s: %s", meta['path'], e)
                        self._record_health_issue(
                            meta['path'],
                            "corrupt_audio",
                            str(e),
                            size=meta.get('size', 0),
                        )
        except Exception as e:
            logger.error("Error in audio signature pool: %s", e, exc_info=True)
            self._emit_terminal("error", f"Error during audio scanning: {e}")
            return
        finally:
            self.executor = None

        if self.cancel_event.is_set():
            self._emit_terminal("cancelled", None)
            return

        n = len(valid_entries)
        if n >= 2:
            self._update_progress(f"Step 2/2: Comparing {n} audio fingerprints", 0.78, force=True)
            max_hamming = max(0, min(128, int(self.similarity_threshold) * 2))

            parent = list(range(n))

            def _find(x: int) -> int:
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x

            def _union(a: int, b: int) -> None:
                ra, rb = _find(a), _find(b)
                if ra != rb:
                    if ra < rb:
                        parent[rb] = ra
                    else:
                        parent[ra] = rb

            for i in range(n):
                if self.cancel_event.is_set():
                    self._emit_terminal("cancelled", None)
                    return
                h_i = valid_entries[i][1]
                for j in range(i + 1, n):
                    if audio_hamming_distance(h_i, valid_entries[j][1]) <= max_hamming:
                        _union(i, j)
                self._update_progress(
                    f"Step 2/2: Comparing audio fingerprints ({i + 1}/{n})",
                    0.78 + (((i + 1) / n) * 0.20),
                )

            components = defaultdict(list)
            for idx in range(n):
                components[_find(idx)].append(idx)

            for group_indices in components.values():
                if len(group_indices) < 2:
                    continue
                candidates = [valid_entries[idx] for idx in group_indices]
                candidates.sort(key=lambda item: item[0].get('mtime', 0))
                candidates = candidates[:MAX_SIMILAR_SET_SIZE]

                ref_hashes = candidates[0][1]
                similar_metas = [m for m, _ in candidates]
                similarity_scores = [
                    round(max(0.0, (128 - audio_hamming_distance(ref_hashes, h)) / 128.0 * 100.0), 1)
                    for _, h in candidates
                ]
                self.duplicates.append({
                    'size': similar_metas[0]['size'],
                    'metas': similar_metas,
                    'similarity_scores': similarity_scores,
                    'is_burst': False,
                })
                self.total_wasted_space += sum(m['size'] for m in similar_metas[1:])

        self._filter_companion_pairs()

        logger.info(
            "Found %d similar audio sets, total wasted: %d bytes",
            len(self.duplicates),
            self.total_wasted_space,
        )

        if not self.cancel_event.is_set():
            dashboard_stats = self._calculate_dashboard_stats()
            self._update_progress("Scan complete", 1.0, force=True)
            self._emit_terminal(
                "complete_duplicates",
                (self.duplicates, self.total_wasted_space, dashboard_stats),
            )
        else:
            self._emit_terminal("cancelled", None)

    def _calculate_dashboard_stats(self):
        space_by_folder, space_by_type = defaultdict(int), defaultdict(int)
        for dup_set in self.duplicates:
            metas = dup_set.get('metas', [])
            if len(metas) > 1:
                for meta in metas[1:]:
                    size = meta.get('size', 0)
                    ext = os.path.splitext(meta['path'])[1].lower() or ".none"
                    space_by_type[ext] += size
                    space_by_folder[os.path.dirname(meta['path'])] += size
        return {"space_by_folder": dict(space_by_folder), "space_by_type": dict(space_by_type)}