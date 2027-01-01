"""Incremental Background Library Sync Worker for DupFinder Pro (Phase 2a).

Design invariants:
- Strictly read-only on user media files and external catalogs.
- Offline-drive safe: missing/unmounted roots are marked `is_offline = 1`, never deleted.
- Processes new/changed files in chunks (`chunk_size=64`), reusing cached `quality:v5`,
  `face:v3`, and `clutter:v1` entries from `HashCache` and releasing ONNX sessions cleanly.
"""

from __future__ import annotations

import base64
from datetime import datetime
import json
import logging
import math
import os
import re
import threading
import time
from typing import Any, Callable, Optional

import numpy as np

from backend.aesthetic_scorer import AESTHETIC_CACHE_ALGO
from backend.face_culling import FACE_CACHE_ALGO
from backend.gear_analytics import normalize_camera_name, normalize_lens_name
from backend.geo_tagger import reverse_geocode
from backend.library_store import LibraryStore
from backend.ocr_engine import OCR_CACHE_ALGO
from backend.quality_utils import (
    QUALITY_CACHE_ALGO,
    _collect_exif_dicts,
    _extract_gps_from_img,
    _to_clean_str,
    _to_float,
)
from backend.rt_art_adapter import read_rt_art_sidecar
from backend.xmp_writer import (
    detect_xmp_develop_edits,
    read_xmp_bundle,
    read_xmp_metadata,
    read_xmp_tags,
)
from config import (
    SUPPORTED_AUDIO_EXTENSIONS,
    SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
)
from utils.helpers import strip_win_long_path, win_long_path
from utils.image_io import open_image_header_safe, open_image_safe

logger = logging.getLogger(__name__)

CLUTTER_CACHE_ALGO = "clutter:v1"
_SKIP_DIR_NAMES = frozenset({
    ".git",
    "$recycle.bin",
    "system volume information",
    "@eadir",
    "__pycache__",
})
_IMAGE_EXT_SET = frozenset(e.lower() for e in SUPPORTED_IMAGE_EXTENSIONS)
_VIDEO_EXT_SET = frozenset(e.lower() for e in SUPPORTED_VIDEO_EXTENSIONS)
_AUDIO_EXT_SET = frozenset(e.lower() for e in SUPPORTED_AUDIO_EXTENSIONS)
_ALL_MEDIA_EXT_SET = _IMAGE_EXT_SET | _VIDEO_EXT_SET | _AUDIO_EXT_SET

_EXIF_DT_RE = re.compile(r"^\s*(\d{4})[:\-](\d{2})[:\-](\d{2})(?:[ T](\d{2}):(\d{2}):(\d{2}))?")
_TAG_MAKE = 271
_TAG_MODEL = 272
_TAG_DATETIME = 306
_TAG_EXPOSURE_TIME = 33434
_TAG_FNUMBER = 33437
_TAG_ISO = 34855
_TAG_DATETIME_ORIGINAL = 36867
_TAG_DATETIME_DIGITIZED = 36868
_TAG_FOCAL_LENGTH = 37386
_TAG_FOCAL_LENGTH_35MM = 41989
_TAG_LENS_MODEL = 42036


def _classify_media_type(ext: str) -> str:
    el = ext.lower()
    if el in _IMAGE_EXT_SET:
        return "image"
    if el in _VIDEO_EXT_SET:
        return "video"
    if el in _AUDIO_EXT_SET:
        return "audio"
    return "other"


def _parse_exif_timestamp(raw_dt: Any) -> Optional[float]:
    if raw_dt is None:
        return None
    text = raw_dt.decode("utf-8", errors="ignore") if isinstance(raw_dt, bytes) else str(raw_dt)
    m = _EXIF_DT_RE.match(text.strip("\x00 "))
    if not m:
        return None
    try:
        yr, mo, dy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4) or 0)
        mm = int(m.group(5) or 0)
        ss = int(m.group(6) or 0)
        if not (1970 <= yr <= 2100 and 1 <= mo <= 12 and 1 <= dy <= 31):
            return None
        return datetime(yr, mo, dy, hh, mm, ss).timestamp()
    except (ValueError, OSError, OverflowError):
        return None


def _extract_basic_image_meta(filepath: str) -> dict[str, Any]:
    """Reads image dimensions, EXIF optics/timestamp, and offline GPS place safely."""
    out: dict[str, Any] = {
        "width": 0,
        "height": 0,
        "exif_ts": None,
        "camera": "",
        "lens": "",
        "focal_35mm": None,
        "aperture": None,
        "exposure_time_sec": None,
        "iso": None,
        "lat": None,
        "lon": None,
        "place_tag": "",
    }
    try:
        with open_image_header_safe(win_long_path(filepath)) as img:
            out["width"] = int(img.width)
            out["height"] = int(img.height)
            base_exif, sub_exif = _collect_exif_dicts(img)

            make = _to_clean_str(base_exif.get(_TAG_MAKE))
            model = _to_clean_str(base_exif.get(_TAG_MODEL))
            if model:
                raw_cam = model if (make and model.lower().startswith(make.lower())) else (f"{make} {model}" if make else model)
                cam_norm = normalize_camera_name(raw_cam)
                out["camera"] = "" if cam_norm == "Unknown Camera" else cam_norm

            raw_lens = _to_clean_str(sub_exif.get(_TAG_LENS_MODEL) or base_exif.get(_TAG_LENS_MODEL))
            if raw_lens:
                lens_norm = normalize_lens_name(raw_lens)
                out["lens"] = "" if lens_norm == "Unknown Lens" else lens_norm

            fl35 = _to_float(sub_exif.get(_TAG_FOCAL_LENGTH_35MM) or base_exif.get(_TAG_FOCAL_LENGTH_35MM))
            if fl35 is None or not math.isfinite(fl35) or fl35 <= 0:
                fl35 = _to_float(sub_exif.get(_TAG_FOCAL_LENGTH) or base_exif.get(_TAG_FOCAL_LENGTH))
            if fl35 is not None and math.isfinite(fl35) and 0 < fl35 <= 5000.0:
                out["focal_35mm"] = round(float(fl35), 1)

            ap = _to_float(sub_exif.get(_TAG_FNUMBER) or base_exif.get(_TAG_FNUMBER))
            if ap is not None and math.isfinite(ap) and 0 < ap <= 256.0:
                out["aperture"] = round(float(ap), 2)

            exp_t = _to_float(sub_exif.get(_TAG_EXPOSURE_TIME) or base_exif.get(_TAG_EXPOSURE_TIME))
            if exp_t is not None and math.isfinite(exp_t) and 1e-6 <= exp_t <= 3600.0:
                out["exposure_time_sec"] = round(float(exp_t), 6)

            raw_iso = sub_exif.get(_TAG_ISO) or base_exif.get(_TAG_ISO)
            if isinstance(raw_iso, (list, tuple)) and raw_iso:
                raw_iso = raw_iso[0]
            try:
                if raw_iso is not None:
                    iso_i = int(raw_iso)
                    if 0 < iso_i <= 10_000_000:
                        out["iso"] = iso_i
            except (TypeError, ValueError):
                pass

            raw_dt = (
                sub_exif.get(_TAG_DATETIME_ORIGINAL)
                or base_exif.get(_TAG_DATETIME_ORIGINAL)
                or sub_exif.get(_TAG_DATETIME_DIGITIZED)
                or base_exif.get(_TAG_DATETIME)
            )
            out["exif_ts"] = _parse_exif_timestamp(raw_dt)

            try:
                lat, lon, _ = _extract_gps_from_img(img)
                if (
                    lat is not None
                    and lon is not None
                    and math.isfinite(float(lat))
                    and math.isfinite(float(lon))
                    and -90.0 <= float(lat) <= 90.0
                    and -180.0 <= float(lon) <= 180.0
                ):
                    lat_f = round(float(lat), 6)
                    lon_f = round(float(lon), 6)
                    out["lat"] = lat_f
                    out["lon"] = lon_f
                    geo = reverse_geocode(lat_f, lon_f)
                    if isinstance(geo, dict) and geo.get("label"):
                        out["place_tag"] = str(geo["label"])
            except Exception:
                pass
    except Exception as e:
        logger.debug("Library sync EXIF read skipped for %s: %s", filepath, e)
    return out


def _read_xmp_if_present(filepath: str) -> tuple[list[str], dict[str, Any]]:
    """Fast existence check before reading sibling XMP sidecar tags & metadata."""
    bundle = read_xmp_bundle(filepath, use_cache=True)
    if not bundle.get("sidecar_path"):
        return [], {"rating": None, "label": "", "title": "", "description": ""}
    meta: dict[str, Any] = {
        "rating": bundle["rating"],
        "label": bundle["label"],
        "title": bundle["title"],
        "description": bundle["description"],
        "location": bundle["location"],
        "sidecar_path": bundle["sidecar_path"],
        "xmp_edited": bundle["xmp_edited"],
        "edit_source": bundle["edit_source"],
    }
    return bundle["tags"], meta


def _decode_cached_clip_vec(raw_val: str) -> Optional[np.ndarray]:
    if not isinstance(raw_val, str) or "|" not in raw_val:
        return None
    try:
        _, b64_part = raw_val.split("|", 1)
        raw = base64.b64decode(b64_part.encode("ascii"))
        vec = np.frombuffer(raw, dtype=np.float16).astype(np.float32)
        if vec.size > 0:
            norm = float(np.linalg.norm(vec))
            if norm > 1e-12:
                return (vec / norm).astype(np.float32)
    except Exception:
        return None
    return None


def resolve_library_vision_model(model_id: str = "clip-vit-b32") -> str:
    """Maps a Library vector index `model_id` to its paired ONNX vision model filename."""
    clean = str(model_id or "clip-vit-b32").strip().lower()
    if clean == "siglip2-base-multilingual":
        return "siglip2-base-vision-int8.onnx"
    if clean == "mobilenetv2-12":
        return "mobilenetv2-12.onnx"
    if clean == "dinov2-small-int8":
        return "dinov2-small-int8.onnx"
    return "clip-vit-b32-vision-int8.onnx"


def resolve_active_library_vector_model(
    preferred_encoder: str = "auto",
    models_dir: Optional[str] = None,
) -> str:
    """Resolves the best available Library vector `model_id` (`siglip2` -> `clip` -> `mobilenetv2-12` lite fallback)."""
    from config import MODELS_DIR
    from backend.ai_embeddings import resolve_model_path

    eff_dir = models_dir or MODELS_DIR
    pref = str(preferred_encoder or "auto").strip().lower()
    try:
        from backend.text_search import get_semantic_encoder_info

        sem_info = get_semantic_encoder_info(pref, models_dir=eff_dir)
        active = str(sem_info.get("active") or "none")
    except Exception:
        active = "none"

    if active == "siglip2":
        return "siglip2-base-multilingual"
    if active == "clip":
        return "clip-vit-b32"
    if pref == "siglip2" and resolve_model_path("siglip2-base-vision-int8.onnx", eff_dir):
        return "siglip2-base-multilingual"
    if resolve_model_path("clip-vit-b32-vision-int8.onnx", eff_dir):
        return "clip-vit-b32"
    if resolve_model_path("siglip2-base-vision-int8.onnx", eff_dir):
        return "siglip2-base-multilingual"
    if resolve_model_path("mobilenetv2-12.onnx", eff_dir):
        return "mobilenetv2-12"
    return "clip-vit-b32"


class LibrarySyncWorker:
    """Incremental filesystem-to-LibraryStore sync worker with offline-drive safety."""

    def __init__(
        self,
        store: LibraryStore,
        hash_cache: Any = None,
        people_store: Any = None,
    ) -> None:
        self.store = store
        self.hash_cache = hash_cache
        self.people_store = people_store

    def _emit_progress(
        self,
        progress_cb: Optional[Callable[[dict[str, Any]], None]],
        payload: dict[str, Any],
    ) -> None:
        if progress_cb is not None:
            try:
                progress_cb(payload)
            except Exception as e:
                logger.debug("Library sync progress callback error: %s", e)

    def _refresh_vector_index(
        self,
        *,
        compute_clip: bool = False,
        model_id: str = "clip-vit-b32",
        models_dir: Optional[str] = None,
        items_changed: bool = True,
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> int:
        """Rebuilds the model-isolated vector index from cached (or newly computed) embeddings."""
        from config import MODELS_DIR

        eff_models_dir = models_dir or MODELS_DIR
        vec_index = self.store.get_vector_index(model_id)
        if self.hash_cache is None:
            return vec_index.count()

        online_pairs = self.store.get_all_online_id_paths()
        if not online_pairs:
            return vec_index.save([], np.zeros((0, 0), dtype=np.float16))

        if not items_changed:
            existing_ids, existing_mat = vec_index.load_all()
            mat_valid = (
                existing_mat.ndim == 2
                and len(existing_ids) > 0
                and int(existing_mat.shape[0]) == len(existing_ids)
            )
            mmap_obj = getattr(existing_mat, "_mmap", None)
            del existing_mat
            if mmap_obj is not None:
                try:
                    mmap_obj.close()
                except Exception:
                    pass
            del mmap_obj

            if mat_valid:
                online_img_ids = [
                    mid
                    for mid, cp in online_pairs
                    if os.path.splitext(cp)[1].lower() in _IMAGE_EXT_SET
                ]
                if online_img_ids and set(existing_ids) == set(online_img_ids):
                    return len(existing_ids)

        vision_model = resolve_library_vision_model(model_id)
        embed_algo = f"embed:onnx:{vision_model}"

        stat_keys: list[tuple[str, int, int]] = []
        id_by_key: dict[tuple[str, int, int], int] = {}
        img_entries: list[tuple[int, str, int, int]] = []

        for mid, cpath in online_pairs:
            if cancel_event is not None and cancel_event.is_set():
                return vec_index.count()
            ext = os.path.splitext(cpath)[1].lower()
            if ext not in _IMAGE_EXT_SET:
                continue
            try:
                st = os.stat(win_long_path(cpath))
                fkey = (cpath, int(st.st_size), int(st.st_mtime_ns))
                stat_keys.append(fkey)
                id_by_key[fkey] = mid
                img_entries.append((mid, cpath, int(st.st_size), int(st.st_mtime_ns)))
            except OSError:
                continue

        if not stat_keys:
            return vec_index.save([], np.zeros((0, 0), dtype=np.float16))

        cached_map = self.hash_cache.get_many(embed_algo, stat_keys)
        media_ids: list[int] = []
        vecs: list[np.ndarray] = []
        missing_for_embed: list[tuple[int, dict[str, Any]]] = []

        for mid, cpath, sz, mt_ns in img_entries:
            raw_val = cached_map.get((cpath, sz, mt_ns))
            vec = _decode_cached_clip_vec(raw_val) if raw_val else None
            if vec is not None:
                media_ids.append(mid)
                vecs.append(vec)
            elif compute_clip:
                missing_for_embed.append((mid, {"path": cpath, "size": sz, "mtime_ns": mt_ns}))

        if compute_clip and missing_for_embed and not (cancel_event is not None and cancel_event.is_set()):
            try:
                from backend.ai_embeddings import AIEmbeddingEngine, resolve_model_path

                if resolve_model_path(vision_model, eff_models_dir):
                    chunk_sz = 32
                    engine = AIEmbeddingEngine(
                        model_name=vision_model,
                        models_dir=eff_models_dir,
                        compute_device="auto",
                    )
                    try:
                        for start in range(0, len(missing_for_embed), chunk_sz):
                            if cancel_event is not None and cancel_event.is_set():
                                break
                            chunk = missing_for_embed[start : start + chunk_sz]
                            mid_by_path = {
                                os.path.normcase(os.path.normpath(meta["path"])): mid
                                for mid, meta in chunk
                            }
                            valid_metas, valid_vecs = engine.compute_embeddings_batch(
                                [meta for _, meta in chunk],
                                cancel_event=cancel_event,
                            )
                            for vm, vv in zip(valid_metas, valid_vecs):
                                nk = os.path.normcase(os.path.normpath(str(vm["path"])))
                                matched_mid = mid_by_path.get(nk)
                                if matched_mid is not None and vv is not None and vv.size > 0:
                                    media_ids.append(matched_mid)
                                    vecs.append(np.asarray(vv, dtype=np.float32))
                            self._emit_progress(
                                progress_cb,
                                {
                                    "phase": "vectors",
                                    "processed": min(start + chunk_sz, len(missing_for_embed)),
                                    "total": len(missing_for_embed),
                                },
                            )
                    finally:
                        close_fn = getattr(engine, "release_onnx_session", None) or getattr(
                            engine, "close", None
                        )
                        if callable(close_fn):
                            close_fn()
            except Exception as e:
                logger.debug("Library vector compute (%s) skipped: %s", vision_model, e)

        if not media_ids or not vecs:
            return vec_index.save([], np.zeros((0, 0), dtype=np.float16))

        dim = vecs[0].shape[0]
        filtered_ids: list[int] = []
        filtered_vecs: list[np.ndarray] = []
        for mid, v in zip(media_ids, vecs):
            if v.ndim == 1 and v.shape[0] == dim:
                filtered_ids.append(mid)
                filtered_vecs.append(v)

        if not filtered_ids:
            return vec_index.save([], np.zeros((0, 0), dtype=np.float16))

        mat = np.stack(filtered_vecs, axis=0).astype(np.float32)
        return vec_index.save(filtered_ids, mat)

    def sync(
        self,
        root_id: Optional[int] = None,
        force_reindex: bool = False,
        compute_clip: bool = False,
        model_id: str = "clip-vit-b32",
        models_dir: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> dict[str, Any]:
        """Incrementally syncs registered library roots into `LibraryStore`."""
        t0 = time.monotonic()
        all_roots = self.store.list_roots()
        if root_id is not None:
            target_roots = [r for r in all_roots if int(r["id"]) == int(root_id)]
        else:
            target_roots = all_roots

        added = 0
        updated = 0
        skipped = 0
        removed = 0
        xmp_refreshed = 0
        offline_roots = 0
        cancelled = False
        chunk_size = 64

        for root in target_roots:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break

            rid = int(root["id"])
            rpath = str(root["path"])
            long_rpath = win_long_path(rpath)

            if not os.path.isdir(long_rpath):
                self.store.set_root_offline(rid, True)
                offline_roots += 1
                self._emit_progress(
                    progress_cb,
                    {"phase": "offline", "root_id": rid, "root_path": rpath},
                )
                continue

            self.store.set_root_offline(rid, False)
            if not str(root.get("volume_serial") or "").strip():
                try:
                    from backend.backup_auditor import get_windows_volume_serial

                    serial = get_windows_volume_serial(rpath)
                    if serial:
                        self.store.update_root_volume_serial(rid, serial)
                except Exception as exc:
                    logger.debug("Volume serial probe skipped for %s: %s", rpath, exc)
            get_sigs_fn = getattr(self.store, "get_existing_sync_signatures", None)
            if callable(get_sigs_fn):
                raw_sigs = get_sigs_fn(rid)
                existing_norm_map: dict[str, tuple[float, int, float]] = {
                    os.path.normcase(k): (
                        float(v[0]),
                        int(v[1]),
                        float(v[2]) if len(v) > 2 else 0.0,
                    )
                    for k, v in raw_sigs.items()
                }
            else:
                existing_map = self.store.get_existing_mtimes(rid)
                existing_norm_map = {
                    os.path.normcase(k): (float(v[0]), int(v[1]), 0.0)
                    for k, v in existing_map.items()
                }

            seen_paths: set[str] = set()
            # (cpath, mtime, mtime_ns, size, is_new, sidecar_path, xmp_mtime)
            to_process: list[tuple[str, float, int, int, bool, Optional[str], float]] = []
            root_went_offline = False

            dir_stack: list[str] = [long_rpath]
            while dir_stack:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                cur_dir = dir_stack.pop()
                subdirs: list[str] = []
                dir_media: list[tuple[str, str, str, str, float, int, int]] = []
                dir_xmps: dict[str, tuple[str, float]] = {}

                try:
                    scandir_it = os.scandir(cur_dir)
                except OSError:
                    if not os.path.isdir(long_rpath):
                        root_went_offline = True
                        break
                    continue

                with scandir_it:
                    for entry in scandir_it:
                        if cancel_event is not None and cancel_event.is_set():
                            cancelled = True
                            break
                        ename = entry.name
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if ename.lower() not in _SKIP_DIR_NAMES:
                                    subdirs.append(entry.path)
                                continue
                        except OSError:
                            continue

                        stem, ext = os.path.splitext(ename)
                        ext_low = ext.lower()
                        if ext_low == ".xmp":
                            try:
                                st_x = entry.stat()
                                raw_xp = strip_win_long_path(entry.path)
                                cxp = os.path.normpath(os.path.abspath(raw_xp))
                                dir_xmps[ename.lower()] = (cxp, float(st_x.st_mtime))
                            except OSError:
                                continue
                        elif ext_low in _ALL_MEDIA_EXT_SET:
                            raw_full = strip_win_long_path(entry.path)
                            cpath = os.path.normpath(os.path.abspath(raw_full))
                            seen_paths.add(cpath)
                            try:
                                st = entry.stat()
                                mtime = float(st.st_mtime)
                                mtime_ns = int(st.st_mtime_ns)
                                size = int(st.st_size)
                            except OSError:
                                continue
                            dir_media.append((ename, stem, ext_low, cpath, mtime, mtime_ns, size))

                if cancelled:
                    break

                if subdirs:
                    dir_stack.extend(reversed(subdirs))

                for ename, stem, ext_low, cpath, mtime, mtime_ns, size in dir_media:
                    sidecar_path: Optional[str] = None
                    xmp_mtime: float = 0.0
                    if dir_xmps:
                        xmp_hit = (
                            dir_xmps.get(f"{ename.lower()}.xmp")
                            or dir_xmps.get(f"{stem.lower()}.xmp")
                        )
                        if xmp_hit is not None:
                            sidecar_path, xmp_mtime = xmp_hit

                    prev = existing_norm_map.get(os.path.normcase(cpath))
                    media_same = (
                        prev is not None
                        and abs(prev[0] - mtime) < 1e-3
                        and prev[1] == size
                    )
                    xmp_presence_same = (
                        prev is not None and (prev[2] > 0.0) == (xmp_mtime > 0.0)
                    )
                    xmp_mtime_same = (
                        xmp_presence_same
                        and prev is not None
                        and abs(prev[2] - xmp_mtime) < 1e-6
                    )
                    if not force_reindex and media_same and xmp_mtime_same:
                        skipped += 1
                        continue
                    if not force_reindex and media_same and not xmp_mtime_same:
                        xmp_refreshed += 1
                    to_process.append(
                        (cpath, mtime, mtime_ns, size, prev is None, sidecar_path, xmp_mtime)
                    )

            if root_went_offline:
                logger.warning(
                    "Library root went offline mid-sync (%s); preserving indexed rows and skipping pruning.",
                    rpath,
                )
                self.store.set_root_offline(rid, True)
                offline_roots += 1
                self._emit_progress(
                    progress_cb,
                    {"phase": "offline", "root_id": rid, "root_path": rpath},
                )
                continue

            if cancelled:
                break

            total_work = len(to_process)
            for start in range(0, total_work, chunk_size):
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break

                chunk = to_process[start : start + chunk_size]
                file_keys = [(cp, sz, mt_ns) for cp, _, mt_ns, sz, _, _, _ in chunk]

                q_cache: dict[tuple[str, int, int], str] = {}
                f_cache: dict[tuple[str, int, int], str] = {}
                c_cache: dict[tuple[str, int, int], str] = {}
                ocr_cache: dict[tuple[str, int, int], str] = {}
                aes_cache: dict[tuple[str, int, int], str] = {}
                if self.hash_cache is not None and file_keys:
                    try:
                        q_cache = self.hash_cache.get_many(QUALITY_CACHE_ALGO, file_keys)
                        f_cache = self.hash_cache.get_many(FACE_CACHE_ALGO, file_keys)
                        c_cache = self.hash_cache.get_many(CLUTTER_CACHE_ALGO, file_keys)
                        ocr_cache = self.hash_cache.get_many(OCR_CACHE_ALGO, file_keys)
                        aes_cache = self.hash_cache.get_many(AESTHETIC_CACHE_ALGO, file_keys)
                    except Exception as e:
                        logger.debug("Library sync HashCache batch lookup skipped: %s", e)

                people_by_norm: dict[str, list[dict[str, Any]]] = {}
                if self.people_store is not None:
                    try:
                        people_by_norm = self.people_store.get_people_for_files(
                            [cp for cp, _, _, _, _, _, _ in chunk]
                        )
                    except Exception as e:
                        logger.debug("Library sync PeopleStore lookup skipped: %s", e)

                upsert_batch: list[dict[str, Any]] = []
                for cpath, mtime, mtime_ns, size, is_new, sidecar_path, xmp_mtime in chunk:
                    ext = os.path.splitext(cpath)[1].lower()
                    mtype = _classify_media_type(ext)
                    fkey = (cpath, size, mtime_ns)

                    img_meta = _extract_basic_image_meta(cpath) if mtype == "image" else {}
                    exif_ts = img_meta.get("exif_ts")
                    ref_ts = exif_ts if exif_ts is not None else mtime
                    yr: Optional[int] = None
                    mo: Optional[int] = None
                    if ref_ts and ref_ts > 0:
                        try:
                            dt_obj = datetime.fromtimestamp(float(ref_ts))
                            if 1970 <= dt_obj.year <= 2100:
                                yr = dt_obj.year
                                mo = dt_obj.month
                        except (OSError, OverflowError, ValueError):
                            pass

                    # Cached quality:v5
                    sharpness: Optional[float] = None
                    quality_score: Optional[float] = None
                    exposure_status = ""
                    horizon_tilt: Optional[float] = None
                    q_raw = q_cache.get(fkey)
                    if isinstance(q_raw, str) and "|" in q_raw:
                        parts = q_raw.split("|")
                        try:
                            quality_score = float(parts[0])
                            sharpness = float(parts[1])
                            if len(parts) >= 4:
                                exposure_status = str(parts[3] or "")
                            if len(parts) >= 5:
                                horizon_tilt = float(parts[4])
                        except (ValueError, TypeError):
                            pass

                    # Cached face:v3
                    is_blink = False
                    any_smile = False
                    any_eye_contact = False
                    any_talking = False
                    f_raw = f_cache.get(fkey)
                    if isinstance(f_raw, str) and f_raw.startswith("{"):
                        try:
                            fdata = json.loads(f_raw)
                            if isinstance(fdata, dict):
                                is_blink = bool(fdata.get("any_eyes_closed", False))
                                any_smile = bool(fdata.get("any_smiling", False))
                                any_eye_contact = bool(fdata.get("any_looking_at_camera", False))
                                any_talking = bool(fdata.get("any_mouth_open", False))
                        except ValueError:
                            pass

                    # Cached clutter:v1
                    clutter_type = ""
                    c_raw = c_cache.get(fkey)
                    if isinstance(c_raw, str) and c_raw:
                        if c_raw.startswith("{"):
                            try:
                                cdata = json.loads(c_raw)
                                if isinstance(cdata, dict):
                                    clutter_type = str(cdata.get("clutter_type") or "")
                            except ValueError:
                                pass
                        else:
                            clutter_type = c_raw.strip()

                    # Cached aesthetic:v1
                    aesthetic_score: Optional[float] = None
                    a_raw = aes_cache.get(fkey)
                    if a_raw is not None:
                        try:
                            av = float(a_raw)
                            if 0.0 <= av <= 100.0:
                                aesthetic_score = round(av, 1)
                        except (ValueError, TypeError):
                            pass

                    # Cached ocr:v1
                    ocr_text = ""
                    o_raw = ocr_cache.get(fkey)
                    if isinstance(o_raw, str) and o_raw.startswith("{"):
                        try:
                            odata = json.loads(o_raw)
                            if isinstance(odata, dict):
                                ocr_text = str(odata.get("text") or "").strip()
                        except ValueError:
                            pass

                    if sidecar_path is not None:
                        xmp_bundle = read_xmp_bundle(
                            cpath,
                            sidecar_path=sidecar_path,
                            use_cache=True,
                        )
                        xmp_tags = xmp_bundle["tags"]
                        xmp_meta: dict[str, Any] = xmp_bundle
                        has_develop_edits = bool(xmp_bundle["xmp_edited"])
                        eff_xmp_mtime = float(xmp_bundle["xmp_mtime"] or xmp_mtime)
                    else:
                        xmp_tags = []
                        xmp_meta = {
                            "rating": None,
                            "label": "",
                            "title": "",
                            "description": "",
                            "gps_lat": None,
                            "gps_lon": None,
                        }
                        has_develop_edits = False
                        eff_xmp_mtime = 0.0

                    # v9.20.0: Read-only RawTherapee (.pp3) & ART (.arp) sidecar fallback
                    rt_art = read_rt_art_sidecar(cpath)
                    if rt_art.get("has_sidecar"):
                        if rt_art.get("edited") and not has_develop_edits:
                            has_develop_edits = True
                            xmp_meta["edit_source"] = str(rt_art.get("edit_source") or "")
                        if xmp_meta.get("rating") is None and rt_art.get("rating") is not None:
                            xmp_meta["rating"] = rt_art["rating"]
                        if not xmp_meta.get("label") and rt_art.get("label"):
                            xmp_meta["label"] = rt_art["label"]

                    # Prefer XMP sidecar GPS (e.g. assigned via Map or darktable/LR) over missing/older EXIF GPS
                    eff_lat = img_meta.get("lat")
                    eff_lon = img_meta.get("lon")
                    eff_place_tag = str(img_meta.get("place_tag") or "")
                    xmp_lat = xmp_meta.get("gps_lat")
                    xmp_lon = xmp_meta.get("gps_lon")
                    if (
                        xmp_lat is not None
                        and xmp_lon is not None
                        and math.isfinite(float(xmp_lat))
                        and math.isfinite(float(xmp_lon))
                        and -90.0 <= float(xmp_lat) <= 90.0
                        and -180.0 <= float(xmp_lon) <= 180.0
                    ):
                        eff_lat = round(float(xmp_lat), 6)
                        eff_lon = round(float(xmp_lon), 6)
                        geo_xmp = reverse_geocode(eff_lat, eff_lon)
                        if geo_xmp and geo_xmp.get("display"):
                            eff_place_tag = str(geo_xmp["display"])

                    nk = os.path.normcase(os.path.normpath(cpath))
                    p_entries = people_by_norm.get(nk) or []
                    people_names: list[str] = []
                    seen_p: set[str] = set()
                    for pe in p_entries:
                        if isinstance(pe, dict) and pe.get("name"):
                            pname = str(pe["name"]).strip()
                            if pname and pname.lower() not in seen_p:
                                seen_p.add(pname.lower())
                                people_names.append(pname)

                    upsert_batch.append(
                        {
                            "canonical_path": cpath,
                            "root_id": rid,
                            "filename": os.path.basename(cpath),
                            "ext": ext,
                            "media_type": mtype,
                            "mtime": mtime,
                            "size": size,
                            "width": int(img_meta.get("width") or 0),
                            "height": int(img_meta.get("height") or 0),
                            "exif_ts": exif_ts,
                            "year": yr,
                            "month": mo,
                            "camera": str(img_meta.get("camera") or ""),
                            "lens": str(img_meta.get("lens") or ""),
                            "focal_35mm": img_meta.get("focal_35mm"),
                            "aperture": img_meta.get("aperture"),
                            "exposure_time_sec": img_meta.get("exposure_time_sec"),
                            "iso": img_meta.get("iso"),
                            "lat": eff_lat,
                            "lon": eff_lon,
                            "place_tag": eff_place_tag,
                            "sharpness": sharpness,
                            "quality_score": quality_score,
                            "aesthetic_score": aesthetic_score,
                            "exposure_status": exposure_status,
                            "horizon_tilt": horizon_tilt,
                            "is_blink": is_blink,
                            "any_smile": any_smile,
                            "any_eye_contact": any_eye_contact,
                            "any_talking": any_talking,
                            "clutter_type": clutter_type,
                            "xmp_tags": xmp_tags,
                            "xmp_rating": xmp_meta.get("rating"),
                            "xmp_label": str(xmp_meta.get("label") or ""),
                            "xmp_title": str(xmp_meta.get("title") or ""),
                            "xmp_description": str(xmp_meta.get("description") or ""),
                            "xmp_mtime": eff_xmp_mtime,
                            "xmp_synced": True,
                            "people_names": people_names,
                            "ocr_text": ocr_text,
                            "has_develop_edits": 1 if has_develop_edits else 0,
                            "is_offline": False,
                        }
                    )
                    if is_new:
                        added += 1
                    else:
                        updated += 1

                if upsert_batch:
                    self.store.upsert_items(upsert_batch)
                    # Periodically checkpoint WAL during massive syncs so `.wal` never balloons to GBs
                    if (added + updated) > 0 and ((added + updated) % 2000 < len(upsert_batch)):
                        try:
                            self.store.checkpoint_wal("PASSIVE")
                        except Exception as ck_err:
                            logger.debug("Periodic WAL checkpoint skipped: %s", ck_err)

                self._emit_progress(
                    progress_cb,
                    {
                        "phase": "indexing",
                        "root_id": rid,
                        "root_path": rpath,
                        "processed": min(start + chunk_size, total_work),
                        "total": total_work,
                        "added": added,
                        "updated": updated,
                        "skipped": skipped,
                    },
                )

            if not cancelled:
                if not os.path.isdir(long_rpath):
                    logger.warning(
                        "Library root disappeared before pruning (%s); marking offline and preserving indexed rows.",
                        rpath,
                    )
                    self.store.set_root_offline(rid, True)
                    offline_roots += 1
                    self._emit_progress(
                        progress_cb,
                        {"phase": "offline", "root_id": rid, "root_path": rpath},
                    )
                    continue
                removed += self.store.delete_missing_for_root(rid, seen_paths)
                self.store.update_root_sync_meta(rid, len(seen_paths), time.time())
                if (added + updated + removed) >= 500:
                    try:
                        self.store.checkpoint_wal("PASSIVE")
                    except Exception as ck_err:
                        logger.debug("Post-root WAL checkpoint skipped: %s", ck_err)

        vectors_indexed = self.store.get_vector_index(model_id).count()
        if not cancelled and self.hash_cache is not None:
            items_changed = bool(force_reindex or (added + updated + removed) > 0)
            vectors_indexed = self._refresh_vector_index(
                compute_clip=compute_clip,
                model_id=model_id,
                models_dir=models_dir,
                items_changed=items_changed,
                cancel_event=cancel_event,
                progress_cb=progress_cb,
            )

        duration_sec = round(max(0.0, time.monotonic() - t0), 3)
        summary = {
            "added": added,
            "updated": updated,
            "skipped": skipped,
            "removed": removed,
            "xmp_refreshed": xmp_refreshed,
            "offline_roots": offline_roots,
            "vectors_indexed": vectors_indexed,
            "model_id": model_id,
            "cancelled": cancelled,
            "duration_sec": duration_sec,
        }
        logger.info("Library sync finished: %s", summary)
        return summary


__all__ = [
    "CLUTTER_CACHE_ALGO",
    "LibrarySyncWorker",
    "resolve_active_library_vector_model",
    "resolve_library_vision_model",
]
