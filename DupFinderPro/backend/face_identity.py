"""100% Local Face Identity Clustering & Persistent People Store (v8.10.0 Phase B).

- Optional ONNX model: OpenCV SFace (`face_recognition_sface_2021dec.onnx`, Apache-2.0)
- Alignment: Pure-NumPy Umeyama 2D similarity transform from YuNet 5-point landmarks
  to canonical 112x112 ArcFace/SFace coordinates (zero OpenCV dependency)
- Caching: `HashCache` (`algo="face_id:v1"`) with canonical unprefixed paths + `win_long_path()`
- Clustering: Pure-NumPy Greedy Centroid-Linkage (no sklearn/hdbscan, no single-linkage chaining)
- Storage: SQLite WAL `PeopleStore` (`config.PEOPLE_DB`) with Rename, Merge, Unassign,
  Priority Toggle, and one-click Clear All People Data.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from contextlib import contextmanager
import base64
import gc
import io
import json
import logging
import math
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Callable, Optional

import numpy as np
from PIL import Image, ImageOps

from backend.face_culling import (
    DEFAULT_BLINK_EAR_THRESHOLD,
    FACE_CACHE_ALGO,
    EyeLandmarkAnalyzer,
    FaceBox,
    FaceMetrics,
    YuNetDetector,
    _analyze_decoded_image,
    _decode_rgb_image,
    analyze_faces,
    get_face_culling_status,
    release_face_sessions,
)
from backend.hashing_utils import get_hash_cache
from config import MODELS_DIR, PEOPLE_DB
from utils.image_io import open_image_safe
from utils.helpers import win_long_path

logger = logging.getLogger(__name__)

SFACE_MODEL_FILENAME = "face_recognition_sface_2021dec.onnx"
FACE_ID_CACHE_ALGO = "face_id:v1"
DEFAULT_FACE_CLUSTER_THRESHOLD = 0.42
DEFAULT_FACE_MATCH_THRESHOLD = DEFAULT_FACE_CLUSTER_THRESHOLD
MIN_FACE_SIZE_PX = 28
MIN_FACE_CONF = 0.65
MAX_PERSON_PROTOTYPES = 5
PROTOTYPE_DIVERSITY_SIM = 0.78

# Canonical 112x112 ArcFace / SFace 5-point reference coordinates
# Order matches YuNet: right_eye, left_eye, nose, right_mouth, left_mouth
_ARCFACE_DST_112 = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float64,
)


def is_face_identity_ready(models_dir: str = MODELS_DIR) -> bool:
    """Returns True when both SFace and YuNet ONNX models are installed locally."""
    sface_path = os.path.join(models_dir, SFACE_MODEL_FILENAME)
    if not os.path.isfile(sface_path):
        return False
    cull_status = get_face_culling_status(models_dir)
    return bool(cull_status.get("yunet_installed"))


def get_face_identity_status(models_dir: str = MODELS_DIR) -> dict[str, Any]:
    """Reports local availability of SFace and prerequisite YuNet detector."""
    sface_path = os.path.join(models_dir, SFACE_MODEL_FILENAME)
    sface_ok = os.path.isfile(sface_path)
    cull_status = get_face_culling_status(models_dir)
    yunet_ok = bool(cull_status.get("yunet_installed"))
    onnx_ok = bool(cull_status.get("onnxruntime_available"))
    return {
        "ready": bool(onnx_ok and sface_ok and yunet_ok),
        "onnx_available": onnx_ok,
        "onnxruntime_available": onnx_ok,
        "sface_installed": sface_ok,
        "yunet_installed": yunet_ok,
        "sface_path": sface_path,
    }


def estimate_similarity_transform_2d(
    src_pts: np.ndarray,
    dst_pts: np.ndarray,
) -> Optional[np.ndarray]:
    """Computes the 2x3 Umeyama (1991) 2D similarity transform mapping `src_pts` -> `dst_pts`."""
    src = np.asarray(src_pts, dtype=np.float64)
    dst = np.asarray(dst_pts, dtype=np.float64)
    if src.shape != dst.shape or src.ndim != 2 or src.shape[1] != 2 or src.shape[0] < 2:
        return None

    src_mean = src.mean(axis=0)
    dst_mean = dst.mean(axis=0)
    src_demean = src - src_mean
    dst_demean = dst - dst_mean

    src_var = float(np.mean(np.sum(src_demean * src_demean, axis=1)))
    if src_var < 1e-12 or not math.isfinite(src_var):
        return None

    cov = (dst_demean.T @ src_demean) / float(src.shape[0])
    u, s_vals, vt = np.linalg.svd(cov)
    d = np.ones(2, dtype=np.float64)
    if np.linalg.det(cov) < 0.0:
        d[1] = -1.0
    rot = u @ np.diag(d) @ vt
    scale = float(np.sum(s_vals * d) / src_var)
    if not math.isfinite(scale) or scale <= 1e-6:
        return None

    t = dst_mean - scale * (rot @ src_mean)
    mat = np.zeros((2, 3), dtype=np.float64)
    mat[:, :2] = scale * rot
    mat[:, 2] = t
    return mat


def align_face_112(
    img_rgb: Image.Image,
    bbox_norm: tuple[float, float, float, float],
    kps5_norm: Optional[list[tuple[float, float]]] = None,
) -> Image.Image:
    """Aligns a face crop to canonical 112x112 RGB for SFace using 5-point Umeyama warp.

    Falls back to a square padded bbox crop resized to 112x112 when 5 keypoints are absent.
    """
    w, h = img_rgb.size
    if kps5_norm and len(kps5_norm) == 5:
        src_pts = np.array(
            [[pt[0] * w, pt[1] * h] for pt in kps5_norm],
            dtype=np.float64,
        )
        # PIL AFFINE transform expects the inverse mapping: output (dst) -> input (src)
        inv_mat = estimate_similarity_transform_2d(_ARCFACE_DST_112, src_pts)
        if inv_mat is not None:
            coeffs = (
                float(inv_mat[0, 0]),
                float(inv_mat[0, 1]),
                float(inv_mat[0, 2]),
                float(inv_mat[1, 0]),
                float(inv_mat[1, 1]),
                float(inv_mat[1, 2]),
            )
            return img_rgb.transform(
                (112, 112),
                Image.Transform.AFFINE,
                coeffs,
                resample=Image.Resampling.BILINEAR,
            )

    # Fallback: square padded crop around bbox
    bx, by, bw, bh = bbox_norm
    cx = (bx + bw * 0.5) * w
    cy = (by + bh * 0.5) * h
    side = max(bw * w, bh * h) * 1.25
    x0 = max(0, int(round(cx - side * 0.5)))
    y0 = max(0, int(round(cy - side * 0.5)))
    x1 = min(w, int(round(cx + side * 0.5)))
    y1 = min(h, int(round(cy + side * 0.5)))
    if x1 <= x0 or y1 <= y0:
        return img_rgb.resize((112, 112), Image.Resampling.BICUBIC)
    return img_rgb.crop((x0, y0, x1, y1)).resize((112, 112), Image.Resampling.BICUBIC)


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).ravel()
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12 and math.isfinite(norm):
        return (arr / norm).astype(np.float32)
    return np.zeros_like(arr, dtype=np.float32)


class SFaceRecognizer:
    """Thread-safe lazy-loaded ONNX Runtime CPU wrapper for OpenCV SFace (128-D embeddings)."""

    _lock = threading.Lock()
    _instances: dict[str, SFaceRecognizer] = {}

    def __init__(self, model_path: str) -> None:
        self.model_path = model_path
        self._session: Any = None
        self._input_name: str = ""
        self._output_name: str = ""
        self._sess_lock = threading.Lock()

    @classmethod
    def get_instance(cls, models_dir: str = MODELS_DIR) -> Optional[SFaceRecognizer]:
        model_path = os.path.normpath(os.path.join(models_dir, SFACE_MODEL_FILENAME))
        if not os.path.isfile(model_path):
            return None
        with cls._lock:
            inst = cls._instances.get(model_path)
            if inst is None:
                inst = cls(model_path)
                cls._instances[model_path] = inst
            return inst

    @classmethod
    def release_all(cls) -> None:
        with cls._lock:
            instances = list(cls._instances.values())
            cls._instances.clear()
        for inst in instances:
            inst.close()
        gc.collect()

    def _ensure_session(self) -> Any:
        with self._sess_lock:
            if self._session is not None:
                return self._session
            import onnxruntime as ort  # type: ignore[import-untyped]

            opts = ort.SessionOptions()
            opts.log_severity_level = 3  # Suppress benign OpenCV SFace initializer graph warnings
            opts.intra_op_num_threads = min(4, max(1, (os.cpu_count() or 2) // 2))
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            sess = ort.InferenceSession(
                self.model_path,
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            self._input_name = sess.get_inputs()[0].name
            self._output_name = sess.get_outputs()[0].name
            self._session = sess
            return sess

    def close(self) -> None:
        with self._sess_lock:
            self._session = None
            self._input_name = ""
            self._output_name = ""

    def embed_aligned_rgb(self, aligned_rgb_112: Image.Image) -> np.ndarray:
        """Runs SFace on a 112x112 RGB PIL image and returns an L2-normalized 128-D float32 vector."""
        if aligned_rgb_112.size != (112, 112):
            aligned_rgb_112 = aligned_rgb_112.resize((112, 112), Image.Resampling.BILINEAR)
        arr_rgb = np.asarray(aligned_rgb_112, dtype=np.float32)
        if arr_rgb.ndim == 2:
            arr_rgb = np.stack([arr_rgb, arr_rgb, arr_rgb], axis=-1)
        # OpenCV SFace expects BGR float32 in [0..255], NCHW (1, 3, 112, 112)
        arr_bgr = arr_rgb[:, :, ::-1]
        blob = np.transpose(arr_bgr, (2, 0, 1))[np.newaxis, ...].astype(np.float32)

        sess = self._ensure_session()
        out = sess.run([self._output_name], {self._input_name: blob})[0]
        return _l2_normalize(np.asarray(out, dtype=np.float32).ravel())


def release_face_identity_session() -> None:
    """Releases cached SFace ONNX session(s) to free RAM."""
    SFaceRecognizer.release_all()


def extract_face_embeddings_for_image(
    filepath: str,
    *,
    models_dir: str = MODELS_DIR,
    use_cache: bool = True,
    recognizer: Optional[SFaceRecognizer] = None,
    decoded_rgb: Optional[Image.Image] = None,
    file_stat: Optional[tuple[int, int]] = None,
) -> list[dict[str, Any]]:
    """Extracts L2-normalized 128-D SFace embeddings for qualifying faces in `filepath`.

    Returns a list of dicts:
      `{face_index, bbox, conf, eye_sharpness, embedding}` (embedding as list[float]).
    Results are cached in `HashCache` (`algo="face_id:v1"`) keyed by canonical `filepath`.
    When `decoded_rgb` (already EXIF-transposed RGB) is supplied, it is reused for both
    cold-cache face detection and 112x112 SFace alignment without double-decoding.
    """
    if not filepath or not isinstance(filepath, str):
        return []
    long_fp = win_long_path(filepath)
    if file_stat is not None and len(file_stat) == 2:
        file_size, file_mtime_ns = int(file_stat[0]), int(file_stat[1])
    else:
        if not os.path.isfile(long_fp):
            return []
        try:
            st = os.stat(long_fp)
            file_size = int(st.st_size)
            file_mtime_ns = int(st.st_mtime_ns)
        except OSError:
            return []

    cache = get_hash_cache() if use_cache else None
    if cache is not None and file_size > 0 and file_mtime_ns > 0:
        cached = cache.get(filepath, file_size, file_mtime_ns, FACE_ID_CACHE_ALGO)
        if isinstance(cached, str) and cached.startswith("["):
            try:
                parsed = json.loads(cached)
                if isinstance(parsed, list):
                    return parsed
            except ValueError:
                pass

    rec = recognizer or SFaceRecognizer.get_instance(models_dir=models_dir)
    if rec is None:
        return []

    # Resolve face_metrics from cache first; if cold and decoded_rgb is available,
    # run YuNet + MediaPipe directly on decoded_rgb to avoid double-decoding.
    face_metrics: Optional[FaceMetrics] = None
    if cache is not None and file_size > 0 and file_mtime_ns > 0:
        cached_face_raw = cache.get(filepath, file_size, file_mtime_ns, FACE_CACHE_ALGO)
        if isinstance(cached_face_raw, str) and cached_face_raw.startswith("{"):
            try:
                parsed_f = json.loads(cached_face_raw)
                if isinstance(parsed_f, dict):
                    face_metrics = FaceMetrics.from_dict(
                        parsed_f,
                        blink_ear_threshold=DEFAULT_BLINK_EAR_THRESHOLD,
                    )
            except (ValueError, TypeError):
                face_metrics = None

    owned_img: Optional[Image.Image] = None
    try:
        if face_metrics is None:
            if decoded_rgb is not None:
                img_rgb_for_det = decoded_rgb
            else:
                owned_img = _decode_rgb_image(filepath)
                img_rgb_for_det = owned_img

            if img_rgb_for_det is not None:
                cull_status = get_face_culling_status(models_dir=models_dir)
                detector = YuNetDetector.get_instance(models_dir=models_dir) if cull_status.get("ready") else None
                landmarker = EyeLandmarkAnalyzer.get_instance(models_dir=models_dir) if cull_status.get("ready") else None
                if detector is not None and landmarker is not None:
                    face_metrics = _analyze_decoded_image(
                        img_rgb_for_det,
                        detector=detector,
                        landmarker=landmarker,
                        blink_ear_threshold=DEFAULT_BLINK_EAR_THRESHOLD,
                        filepath=filepath,
                    )
                    if cache is not None and file_size > 0 and file_mtime_ns > 0:
                        try:
                            cache.set(
                                filepath,
                                file_size,
                                file_mtime_ns,
                                FACE_CACHE_ALGO,
                                json.dumps(face_metrics.to_dict(), separators=(",", ":")),
                            )
                        except Exception as e:
                            logger.debug("Cache write skipped for face:v2 %s: %s", filepath, e)
                else:
                    face_metrics = analyze_faces(
                        filepath,
                        blink_ear_threshold=DEFAULT_BLINK_EAR_THRESHOLD,
                        use_cache=use_cache,
                        file_stat=(file_size, file_mtime_ns),
                        models_dir=models_dir,
                    )
            else:
                face_metrics = FaceMetrics()

        if not face_metrics.faces:
            if cache is not None and file_size > 0 and file_mtime_ns > 0:
                try:
                    cache.set(filepath, file_size, file_mtime_ns, FACE_ID_CACHE_ALGO, "[]")
                except Exception as e:
                    logger.debug("Cache write skipped for empty face_id %s: %s", filepath, e)
            return []

        img_rgb = decoded_rgb if decoded_rgb is not None else owned_img
        if img_rgb is None:
            owned_img = _decode_rgb_image(filepath)
            img_rgb = owned_img
        if img_rgb is None:
            return []

        results: list[dict[str, Any]] = []
        img_w, img_h = img_rgb.size
        for f_idx, fb in enumerate(face_metrics.faces):
            if not isinstance(fb, FaceBox):
                continue
            if fb.conf < MIN_FACE_CONF:
                continue
            if fb.w * img_w < MIN_FACE_SIZE_PX or fb.h * img_h < MIN_FACE_SIZE_PX:
                continue
            bbox = (fb.x, fb.y, fb.w, fb.h)
            aligned = align_face_112(img_rgb, bbox, fb.kps5)
            vec = rec.embed_aligned_rgb(aligned)
            if float(np.linalg.norm(vec)) < 1e-6:
                continue
            results.append(
                {
                    "face_index": f_idx,
                    "bbox": [round(fb.x, 5), round(fb.y, 5), round(fb.w, 5), round(fb.h, 5)],
                    "conf": round(float(fb.conf), 4),
                    "eye_sharpness": round(float(fb.eye_sharpness), 2),
                    "embedding": [round(float(x), 6) for x in vec.tolist()],
                }
            )
    except Exception as e:
        logger.debug("Face identity embedding failed for %s: %s", filepath, e)
        return []
    finally:
        if owned_img is not None:
            try:
                owned_img.close()
            except Exception:
                pass

    if cache is not None and file_size > 0 and file_mtime_ns > 0:
        try:
            cache.set(
                filepath,
                file_size,
                file_mtime_ns,
                FACE_ID_CACHE_ALGO,
                json.dumps(results),
            )
        except Exception as e:
            logger.debug("Cache write skipped for face_id %s: %s", filepath, e)
    return results


def extract_face_embeddings_batch(
    filepaths: list[str],
    *,
    models_dir: str = MODELS_DIR,
    use_cache: bool = True,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> list[dict[str, Any]]:
    """Extracts face embeddings across `filepaths` with batch cache lookup and parallel image prefetch."""
    rec = SFaceRecognizer.get_instance(models_dir=models_dir)
    if rec is None:
        return []

    total = len(filepaths)
    if total == 0:
        return []

    records: list[dict[str, Any]] = []
    cache = get_hash_cache() if use_cache else None
    completed = 0

    # Fast batch cache lookup for face_id:v1
    stat_entries: list[tuple[str, int, int]] = []
    for fp in filepaths:
        if cancel_event is not None and cancel_event.is_set():
            break
        if not fp or not isinstance(fp, str):
            completed += 1
            continue
        try:
            st = os.stat(win_long_path(fp))
            stat_entries.append((fp, int(st.st_size), int(st.st_mtime_ns)))
        except OSError:
            completed += 1

    cached_map: dict[tuple[str, int, int], str] = {}
    if cache is not None and stat_entries:
        cached_map = cache.get_many(FACE_ID_CACHE_ALGO, stat_entries)

    misses: list[tuple[str, int, int]] = []
    for fp, fsize, fmtime in stat_entries:
        raw_val = cached_map.get((fp, fsize, fmtime))
        if isinstance(raw_val, str) and raw_val.startswith("["):
            try:
                parsed = json.loads(raw_val)
                if isinstance(parsed, list):
                    for face in parsed:
                        records.append({"file_path": fp, **face})
                    completed += 1
                    continue
            except ValueError:
                pass
        misses.append((fp, fsize, fmtime))

    if progress_cb is not None and completed > 0:
        progress_cb(completed, total)

    try:
        if misses and not (cancel_event is not None and cancel_event.is_set()):
            max_workers = max(1, min(4, os.cpu_count() or 2))
            chunk_size = 8
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                for start in range(0, len(misses), chunk_size):
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    chunk = misses[start : start + chunk_size]
                    future_map: dict[Future[Optional[Image.Image]], tuple[str, int, int]] = {
                        executor.submit(_decode_rgb_image, fp): (fp, fsize, fmtime)
                        for fp, fsize, fmtime in chunk
                    }
                    for fut in as_completed(future_map):
                        fp, fsize, fmtime = future_map[fut]
                        img_rgb: Optional[Image.Image] = None
                        try:
                            img_rgb = fut.result()
                        except Exception as dec_err:
                            logger.debug("Face identity prefetch failed for %s: %s", fp, dec_err)

                        if cancel_event is not None and cancel_event.is_set():
                            if img_rgb is not None:
                                try:
                                    img_rgb.close()
                                except Exception:
                                    pass
                            for pending in future_map:
                                pending.cancel()
                            break

                        try:
                            if img_rgb is not None:
                                faces = extract_face_embeddings_for_image(
                                    fp,
                                    models_dir=models_dir,
                                    use_cache=use_cache,
                                    recognizer=rec,
                                    decoded_rgb=img_rgb,
                                    file_stat=(fsize, fmtime),
                                )
                                for face in faces:
                                    records.append({"file_path": fp, **face})
                        finally:
                            if img_rgb is not None:
                                try:
                                    img_rgb.close()
                                except Exception:
                                    pass

                        completed += 1
                        if progress_cb is not None:
                            progress_cb(completed, total)
    finally:
        release_face_identity_session()
        release_face_sessions()

    logger.info(
        "Face identity batch complete: files=%d, faces_embedded=%d (cache_hits=%d, misses=%d)",
        total,
        len(records),
        len(stat_entries) - len(misses),
        len(misses),
    )
    return records


def compute_multi_prototypes(
    embeddings: list[np.ndarray],
    max_prototypes: int = MAX_PERSON_PROTOTYPES,
    min_diversity_sim: float = PROTOTYPE_DIVERSITY_SIM,
    n_iters: int = 6,
) -> list[tuple[np.ndarray, int]]:
    """Pure-NumPy spherical K-Means with deterministic farthest-point seeding.

    Splits a person's face embeddings into 1..`max_prototypes` L2-normalized sub-centroids
    (e.g. frontal, profile, glasses, age) while stopping early when all samples are already
    well-represented (`min(max_sim) >= min_diversity_sim`).
    Returns `[(proto_vec, cluster_count), ...]` sorted by `cluster_count` descending.
    """
    valid: list[np.ndarray] = []
    for raw in embeddings or []:
        if raw is None:
            continue
        vec = _l2_normalize(np.asarray(raw, dtype=np.float32))
        if vec.ndim == 1 and vec.size > 0 and float(np.linalg.norm(vec)) > 1e-6:
            valid.append(vec)
    n = len(valid)
    if n == 0:
        return []

    dim = valid[0].shape[0]
    valid = [v for v in valid if v.shape[0] == dim]
    n = len(valid)
    if n == 0:
        return []

    mat = np.vstack(valid).astype(np.float32)
    eff_max_k = max(1, min(MAX_PERSON_PROTOTYPES, int(max_prototypes or MAX_PERSON_PROTOTYPES)))
    if n <= 2 or eff_max_k == 1:
        return [(_l2_normalize(np.mean(mat, axis=0)), n)]

    target_k = min(
        eff_max_k,
        n,
        max(1, min(5, int(round(math.sqrt(n / 2.0))) + 1)),
    )

    # Deterministic farthest-point seeding anchored at the most canonical (mean-closest) face
    global_mean = _l2_normalize(np.mean(mat, axis=0))
    first_idx = int(np.argmax(mat @ global_mean))
    seeds: list[np.ndarray] = [mat[first_idx].copy()]
    chosen = {first_idx}

    while len(seeds) < target_k:
        seeds_mat = np.vstack(seeds).astype(np.float32)
        sims = mat @ seeds_mat.T
        max_sim_per_pt = np.max(sims, axis=1)
        # Mask already-chosen seeds from being picked again
        for idx_c in chosen:
            max_sim_per_pt[idx_c] = 2.0
        farthest_idx = int(np.argmin(max_sim_per_pt))
        if float(max_sim_per_pt[farthest_idx]) >= float(min_diversity_sim):
            break
        seeds.append(mat[farthest_idx].copy())
        chosen.add(farthest_idx)

    seeds_mat = np.vstack(seeds).astype(np.float32)
    k = seeds_mat.shape[0]
    if k == 1:
        return [(_l2_normalize(np.mean(mat, axis=0)), n)]

    prev_assign: Optional[np.ndarray] = None
    assign = np.argmax(mat @ seeds_mat.T, axis=1)
    for _ in range(max(1, int(n_iters))):
        if prev_assign is not None and np.array_equal(assign, prev_assign):
            break
        prev_assign = assign
        new_seeds = seeds_mat.copy()
        for c_idx in range(k):
            mask = assign == c_idx
            if np.any(mask):
                new_seeds[c_idx] = _l2_normalize(np.mean(mat[mask], axis=0))
        seeds_mat = new_seeds
        assign = np.argmax(mat @ seeds_mat.T, axis=1)

    results: list[tuple[np.ndarray, int]] = []
    for c_idx in range(k):
        cnt = int(np.sum(assign == c_idx))
        if cnt > 0:
            results.append((_l2_normalize(seeds_mat[c_idx]), cnt))
    results.sort(key=lambda item: (-item[1], float(np.dot(item[0], global_mean)) * -1.0))
    return results


def cluster_face_embeddings(
    face_records: list[dict[str, Any]],
    *,
    existing_named_centroids: Optional[list[dict[str, Any]]] = None,
    threshold: float = DEFAULT_FACE_CLUSTER_THRESHOLD,
) -> list[dict[str, Any]]:
    """Pure-NumPy Greedy Centroid-Linkage clustering with Multi-Prototype named matching.

    1. Matches faces against all stored sub-centroids (prototypes) of existing named persons
       using vectorized `max(dot(face, proto))` >= threshold.
    2. Clusters remaining faces sorted by quality (`conf * (1 + log1p(sharpness))`) using
       running L2-normalized centroids to prevent single-linkage chaining.
    Returns a list of cluster dicts:
      `{person_id, name, is_named, is_priority, centroid, members}`.
    """
    thresh = max(0.30, min(0.70, float(threshold)))
    clusters: list[dict[str, Any]] = []
    centroid_rows: list[np.ndarray] = []
    row_to_cluster_idx: list[int] = []

    # Seed with existing named persons (all their prototypes) so identities remain stable across scans
    for existing in existing_named_centroids or []:
        c_vec = _l2_normalize(np.asarray(existing["centroid"], dtype=np.float32))
        if float(np.linalg.norm(c_vec)) < 1e-6:
            continue
        cl_idx = len(clusters)
        raw_protos = existing.get("prototypes") or [c_vec]
        valid_protos = [
            _l2_normalize(np.asarray(pv, dtype=np.float32))
            for pv in raw_protos
            if pv is not None
        ]
        valid_protos = [pv for pv in valid_protos if float(np.linalg.norm(pv)) > 1e-6]
        if not valid_protos:
            valid_protos = [c_vec]
        clusters.append(
            {
                "person_id": str(existing["person_id"]),
                "name": str(existing["name"]),
                "is_named": True,
                "is_priority": bool(existing.get("is_priority", False)),
                "centroid": c_vec,
                "vec_sum": c_vec.copy(),
                "vec_count": 1,
                "row_idx": -1,
                "members": [],
            }
        )
        for pv in valid_protos:
            centroid_rows.append(pv)
            row_to_cluster_idx.append(cl_idx)

    # Pre-allocated contiguous float32 prototype/centroid matrix for vectorized BLAS dot products
    centroids_mat: Optional[np.ndarray] = None
    mat_count = len(centroid_rows)
    if mat_count > 0:
        dim = centroid_rows[0].shape[0]
        cap = max(64, mat_count * 2)
        centroids_mat = np.empty((cap, dim), dtype=np.float32)
        centroids_mat[:mat_count] = np.vstack(centroid_rows)

    # Sort candidate faces so crisp, high-confidence faces anchor new clusters first
    def _anchor_score(rec: dict[str, Any]) -> float:
        conf = float(rec.get("conf") or 0.5)
        sharp = float(rec.get("eye_sharpness") or 0.0)
        bbox = rec.get("bbox") or [0, 0, 0, 0]
        area = float(bbox[2]) * float(bbox[3]) if len(bbox) == 4 else 0.0
        return conf * (1.0 + math.log1p(max(0.0, sharp))) * (1.0 + area)

    ordered = sorted(face_records, key=_anchor_score, reverse=True)
    unnamed_counter = 1

    for rec in ordered:
        raw_emb = rec.get("embedding")
        if raw_emb is None:
            continue
        vec = _l2_normalize(np.asarray(raw_emb, dtype=np.float32))
        if float(np.linalg.norm(vec)) < 1e-6:
            continue

        best_idx = -1
        if centroids_mat is not None and mat_count > 0:
            sims = centroids_mat[:mat_count] @ vec
            cand_row = int(np.argmax(sims))
            if float(sims[cand_row]) >= thresh:
                best_idx = row_to_cluster_idx[cand_row]

        if best_idx >= 0:
            cl = clusters[best_idx]
            cl["members"].append(rec)
            cl["vec_sum"] = cl["vec_sum"] + vec
            cl["vec_count"] += 1
            new_c = _l2_normalize(cl["vec_sum"] / float(cl["vec_count"]))
            cl["centroid"] = new_c
            if not cl["is_named"] and centroids_mat is not None and cl["row_idx"] >= 0:
                centroids_mat[cl["row_idx"]] = new_c
        else:
            cl_idx = len(clusters)
            if centroids_mat is None:
                centroids_mat = np.empty((64, vec.shape[0]), dtype=np.float32)
            elif mat_count >= centroids_mat.shape[0]:
                grown = np.empty((centroids_mat.shape[0] * 2, centroids_mat.shape[1]), dtype=np.float32)
                grown[:mat_count] = centroids_mat[:mat_count]
                centroids_mat = grown
            centroids_mat[mat_count] = vec
            row_to_cluster_idx.append(cl_idx)
            clusters.append(
                {
                    "person_id": uuid.uuid4().hex[:12],
                    "name": f"Person {unnamed_counter}",
                    "is_named": False,
                    "is_priority": False,
                    "centroid": vec.copy(),
                    "vec_sum": vec.copy(),
                    "vec_count": 1,
                    "row_idx": mat_count,
                    "members": [rec],
                }
            )
            mat_count += 1
            unnamed_counter += 1

    # Return only clusters that received members (or were pre-existing named persons)
    result: list[dict[str, Any]] = []
    for cl in clusters:
        if not cl["members"] and not cl["is_named"]:
            continue
        result.append(
            {
                "person_id": cl["person_id"],
                "name": cl["name"],
                "is_named": cl["is_named"],
                "is_priority": cl["is_priority"],
                "centroid": cl["centroid"],
                "members": cl["members"],
            }
        )
    return result


class PeopleStore:
    """Thread-safe SQLite WAL store for local person profiles and face assignments."""

    def __init__(self, db_path: str = PEOPLE_DB) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        parent = os.path.dirname(self.db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=10000")
            conn.execute("PRAGMA synchronous=NORMAL")
        except Exception:
            try:
                conn.close()
            except sqlite3.Error:
                pass
            raise
        return conn

    @contextmanager
    def _connection(self):
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _quarantine_corrupt_db(self) -> None:
        if not self.db_path or self.db_path == ":memory:":
            return
        ts = int(time.time())
        corrupt_path = f"{self.db_path}.corrupt.{ts}"
        try:
            if os.path.isfile(self.db_path):
                os.replace(self.db_path, corrupt_path)
                logger.warning(
                    "Corrupt people DB moved to %s; initializing fresh people store.",
                    corrupt_path,
                )
        except OSError as move_err:
            logger.warning("Failed to rename corrupt people DB %s: %s", self.db_path, move_err)
        for suffix in ("-wal", "-shm"):
            sidecar = f"{self.db_path}{suffix}"
            try:
                if os.path.isfile(sidecar):
                    os.remove(sidecar)
            except OSError:
                pass

    def _init_schema(self, conn: sqlite3.Connection) -> None:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=1000")
        conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS persons (
                    person_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    is_named INTEGER NOT NULL DEFAULT 0,
                    is_priority INTEGER NOT NULL DEFAULT 0,
                    centroid BLOB NOT NULL,
                    cover_path TEXT,
                    cover_bbox TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS face_assignments (
                    assignment_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT NOT NULL,
                    norm_path TEXT NOT NULL,
                    face_index INTEGER NOT NULL,
                    person_id TEXT NOT NULL REFERENCES persons(person_id) ON DELETE CASCADE,
                    bbox TEXT NOT NULL,
                    embedding BLOB NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.0,
                    sharpness REAL NOT NULL DEFAULT 0.0,
                    UNIQUE(norm_path, face_index)
                );
                CREATE INDEX IF NOT EXISTS idx_face_assign_person ON face_assignments(person_id);
                CREATE INDEX IF NOT EXISTS idx_face_assign_path ON face_assignments(norm_path);
                CREATE TABLE IF NOT EXISTS ignored_faces (
                    norm_path TEXT NOT NULL,
                    face_index INTEGER NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (norm_path, face_index)
                );
                CREATE TABLE IF NOT EXISTS person_prototypes (
                    person_id TEXT NOT NULL,
                    proto_index INTEGER NOT NULL,
                    vector BLOB NOT NULL,
                    sample_count INTEGER NOT NULL DEFAULT 1,
                    source TEXT NOT NULL DEFAULT 'auto',
                    updated_at REAL NOT NULL DEFAULT 0.0,
                    PRIMARY KEY (person_id, proto_index),
                    FOREIGN KEY (person_id) REFERENCES persons(person_id) ON DELETE CASCADE
                );
                """
        )
        # Safe schema migration for legacy people.db missing face_assignments.embedding
        fa_cols = {
            str(r["name"])
            for r in conn.execute("PRAGMA table_info(face_assignments)").fetchall()
        }
        if "embedding" not in fa_cols:
            conn.execute("ALTER TABLE face_assignments ADD COLUMN embedding BLOB")

    def _init_db(self) -> None:
        with self._lock:
            conn: Optional[sqlite3.Connection] = None
            try:
                conn = self._connect()
                check_row = conn.execute("PRAGMA quick_check").fetchone()
                integrity = (
                    str(check_row[0]).strip().lower()
                    if check_row and check_row[0] is not None
                    else ""
                )
                if integrity != "ok":
                    raise sqlite3.DatabaseError(
                        f"PRAGMA quick_check returned '{integrity or 'unknown'}'"
                    )
                with conn:
                    self._init_schema(conn)
            except sqlite3.DatabaseError as db_err:
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass
                    conn = None
                logger.warning(
                    "People DB integrity check failed (%s); quarantining and rebuilding schema.",
                    db_err,
                )
                self._quarantine_corrupt_db()
                fresh = self._connect()
                try:
                    with fresh:
                        self._init_schema(fresh)
                finally:
                    fresh.close()
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass

    def checkpoint_wal(self, mode: str = "PASSIVE") -> tuple[int, int, int]:
        """Runs a safe WAL checkpoint and returns `(busy, log_frames, checkpointed_frames)`."""
        safe_mode = str(mode or "PASSIVE").strip().upper()
        if safe_mode not in {"PASSIVE", "FULL", "RESTART", "TRUNCATE"}:
            safe_mode = "PASSIVE"
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(f"PRAGMA wal_checkpoint({safe_mode})").fetchone()
                if row is not None and len(row) >= 3:
                    return (int(row[0]), int(row[1]), int(row[2]))
                return (0, 0, 0)
            finally:
                conn.close()

    @staticmethod
    def _norm_key(path: str) -> str:
        return os.path.normcase(os.path.normpath(path))

    @staticmethod
    def _vec_to_blob(vec: np.ndarray) -> bytes:
        return _l2_normalize(np.asarray(vec, dtype=np.float32)).tobytes()

    @staticmethod
    def _blob_to_vec(blob: bytes) -> np.ndarray:
        return np.frombuffer(blob, dtype=np.float32).copy()

    def _load_prototypes_map(
        self,
        conn: sqlite3.Connection,
        person_ids: Optional[list[str]] = None,
    ) -> dict[str, list[np.ndarray]]:
        if person_ids is not None and not person_ids:
            return {}
        if person_ids is None:
            rows = conn.execute(
                "SELECT person_id, vector FROM person_prototypes ORDER BY person_id ASC, proto_index ASC"
            ).fetchall()
        else:
            out_map: dict[str, list[np.ndarray]] = {}
            for start in range(0, len(person_ids), 400):
                chunk = person_ids[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT person_id, vector FROM person_prototypes WHERE person_id IN ({placeholders}) ORDER BY person_id ASC, proto_index ASC",  # nosec B608 - strictly '?' placeholders
                    chunk,
                ).fetchall()
                for r in rows:
                    if r["vector"]:
                        out_map.setdefault(str(r["person_id"]), []).append(self._blob_to_vec(bytes(r["vector"])))
            return out_map
        out: dict[str, list[np.ndarray]] = {}
        for r in rows:
            if r["vector"]:
                out.setdefault(str(r["person_id"]), []).append(self._blob_to_vec(bytes(r["vector"])))
        return out

    def get_person_prototypes(self, person_id: str) -> list[np.ndarray]:
        """Returns ordered L2-normalized prototype vectors for `person_id`, falling back to `[centroid]`."""
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT vector FROM person_prototypes WHERE person_id = ? ORDER BY proto_index ASC",
                (person_id,),
            ).fetchall()
            protos = [self._blob_to_vec(bytes(r["vector"])) for r in rows if r["vector"]]
            if protos:
                return protos
            c_row = conn.execute(
                "SELECT centroid FROM persons WHERE person_id = ?",
                (person_id,),
            ).fetchone()
            if c_row and c_row["centroid"]:
                return [self._blob_to_vec(bytes(c_row["centroid"]))]
            return []

    def save_person_prototypes(
        self,
        person_id: str,
        prototypes: list[tuple[np.ndarray, int]],
        source: str = "auto",
    ) -> int:
        """Atomically replaces all stored prototype rows for `person_id`."""
        now = time.time()
        clean_src = "manual" if str(source).strip().lower() == "manual" else "auto"
        with self._lock, self._connection() as conn:
            conn.execute("DELETE FROM person_prototypes WHERE person_id = ?", (person_id,))
            rows_to_insert = []
            for idx, (vec, cnt) in enumerate(prototypes[:MAX_PERSON_PROTOTYPES]):
                rows_to_insert.append(
                    (person_id, idx, self._vec_to_blob(vec), max(1, int(cnt)), clean_src, now)
                )
            if rows_to_insert:
                conn.executemany(
                    """
                    INSERT INTO person_prototypes (person_id, proto_index, vector, sample_count, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    rows_to_insert,
                )
            return len(rows_to_insert)

    def _rebuild_prototypes_in_conn(
        self,
        conn: sqlite3.Connection,
        person_id: str,
        max_prototypes: int = MAX_PERSON_PROTOTYPES,
    ) -> int:
        """Rebuilds global centroid + multi-prototypes for `person_id` inside an active connection."""
        rows = conn.execute(
            """
            SELECT fa.file_path, fa.norm_path, fa.face_index, fa.embedding
            FROM face_assignments fa
            LEFT JOIN ignored_faces ig
              ON ig.norm_path = fa.norm_path AND ig.face_index = fa.face_index
            WHERE fa.person_id = ? AND ig.norm_path IS NULL
            """,
            (person_id,),
        ).fetchall()

        vecs: list[np.ndarray] = []
        legacy_missing: list[tuple[str, int]] = []
        for r in rows:
            if r["embedding"]:
                v = _l2_normalize(self._blob_to_vec(bytes(r["embedding"])))
                if float(np.linalg.norm(v)) > 1e-6:
                    vecs.append(v)
            elif r["file_path"]:
                legacy_missing.append((str(r["file_path"]), int(r["face_index"])))

        # Optionally hydrate legacy NULL embeddings from HashCache (`face_id:v1`)
        if legacy_missing:
            try:
                cache = get_hash_cache()
                for fp, f_idx in legacy_missing:
                    lp = win_long_path(fp)
                    if not os.path.isfile(lp):
                        continue
                    st = os.stat(lp)
                    raw_c = cache.get(fp, int(st.st_size), int(st.st_mtime_ns), FACE_ID_CACHE_ALGO)
                    if isinstance(raw_c, str) and raw_c.startswith("["):
                        parsed = json.loads(raw_c)
                        for entry in parsed:
                            if int(entry.get("face_index", -1)) == f_idx and entry.get("embedding"):
                                v = _l2_normalize(np.asarray(entry["embedding"], dtype=np.float32))
                                if float(np.linalg.norm(v)) > 1e-6:
                                    vecs.append(v)
                                break
            except Exception as e:
                logger.debug("Legacy embedding hydration skipped for %s: %s", person_id, e)

        if not vecs:
            conn.execute("DELETE FROM person_prototypes WHERE person_id = ?", (person_id,))
            return 0

        now = time.time()
        mean_vec = _l2_normalize(np.mean(np.vstack(vecs), axis=0))
        conn.execute(
            "UPDATE persons SET centroid = ?, updated_at = ? WHERE person_id = ?",
            (self._vec_to_blob(mean_vec), now, person_id),
        )

        # Preserve up to 2 distinct existing manual prototypes
        manual_rows = conn.execute(
            """
            SELECT vector, sample_count FROM person_prototypes
            WHERE person_id = ? AND source = 'manual'
            ORDER BY updated_at DESC
            LIMIT 2
            """,
            (person_id,),
        ).fetchall()
        manual_protos: list[tuple[np.ndarray, int, str]] = [
            (_l2_normalize(self._blob_to_vec(bytes(mr["vector"]))), max(1, int(mr["sample_count"])), "manual")
            for mr in manual_rows
            if mr["vector"]
        ]

        eff_max = max(1, min(MAX_PERSON_PROTOTYPES, int(max_prototypes or MAX_PERSON_PROTOTYPES)))
        auto_protos = compute_multi_prototypes(vecs, max_prototypes=eff_max)

        final_protos: list[tuple[np.ndarray, int, str]] = [
            (pv, cnt, "auto") for pv, cnt in auto_protos
        ]
        for m_vec, m_cnt, m_src in manual_protos:
            if not final_protos:
                final_protos.append((m_vec, m_cnt, m_src))
                continue
            max_sim = max(float(np.dot(m_vec, pv)) for pv, _, _ in final_protos)
            if max_sim < PROTOTYPE_DIVERSITY_SIM:
                if len(final_protos) < eff_max:
                    final_protos.append((m_vec, m_cnt, m_src))
                else:
                    # Replace smallest auto prototype
                    auto_indices = [i for i, (_, _, s) in enumerate(final_protos) if s == "auto"]
                    if auto_indices:
                        smallest_i = min(auto_indices, key=lambda i: final_protos[i][1])
                        final_protos[smallest_i] = (m_vec, m_cnt, m_src)

        conn.execute("DELETE FROM person_prototypes WHERE person_id = ?", (person_id,))
        conn.executemany(
            """
            INSERT INTO person_prototypes (person_id, proto_index, vector, sample_count, source, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (person_id, idx, self._vec_to_blob(pv), cnt, src, now)
                for idx, (pv, cnt, src) in enumerate(final_protos[:eff_max])
            ],
        )
        return len(final_protos[:eff_max])

    def rebuild_prototypes_for_person(
        self,
        person_id: str,
        max_prototypes: int = MAX_PERSON_PROTOTYPES,
    ) -> int:
        with self._lock, self._connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM persons WHERE person_id = ?",
                (person_id,),
            ).fetchone()
            if exists is None:
                return 0
            return self._rebuild_prototypes_in_conn(conn, person_id, max_prototypes=max_prototypes)

    def rebuild_all_prototypes(
        self,
        named_only: bool = True,
        max_prototypes: int = MAX_PERSON_PROTOTYPES,
    ) -> dict[str, int]:
        with self._lock, self._connection() as conn:
            sql = "SELECT person_id FROM persons WHERE is_named = 1" if named_only else "SELECT person_id FROM persons"
            pids = [str(r["person_id"]) for r in conn.execute(sql).fetchall()]
            persons_updated = 0
            total_prototypes = 0
            for pid in pids:
                cnt = self._rebuild_prototypes_in_conn(conn, pid, max_prototypes=max_prototypes)
                if cnt > 0:
                    persons_updated += 1
                    total_prototypes += cnt
            return {"persons_updated": persons_updated, "total_prototypes": total_prototypes}

    def get_named_centroids(self) -> list[dict[str, Any]]:
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT person_id, name, is_priority, centroid FROM persons WHERE is_named = 1"
            ).fetchall()
            pids = [str(r["person_id"]) for r in rows]
            proto_map = self._load_prototypes_map(conn, pids)
            out: list[dict[str, Any]] = []
            for r in rows:
                pid = str(r["person_id"])
                c_vec = self._blob_to_vec(r["centroid"])
                protos = proto_map.get(pid) or [c_vec]
                out.append(
                    {
                        "person_id": pid,
                        "name": str(r["name"]),
                        "is_priority": bool(r["is_priority"]),
                        "centroid": c_vec,
                        "prototypes": protos,
                    }
                )
            return out

    def get_all_centroids(self) -> list[dict[str, Any]]:
        """Returns all stored persons (both named and unnamed) with their L2 centroids and prototypes."""
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT person_id, name, is_named, is_priority, centroid, cover_path, cover_bbox FROM persons"
            ).fetchall()
            proto_map = self._load_prototypes_map(conn)
            out: list[dict[str, Any]] = []
            for r in rows:
                pid = str(r["person_id"])
                c_vec = self._blob_to_vec(r["centroid"])
                protos = proto_map.get(pid) or [c_vec]
                out.append(
                    {
                        "person_id": pid,
                        "name": str(r["name"]),
                        "is_named": bool(r["is_named"]),
                        "is_priority": bool(r["is_priority"]),
                        "centroid": c_vec,
                        "prototypes": protos,
                        "cover_path": r["cover_path"],
                        "cover_bbox": r["cover_bbox"],
                    }
                )
            return out

    def get_all_face_embeddings(self) -> list[dict[str, Any]]:
        """Returns all face assignments joined with person metadata in a single SQLite query."""
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    fa.file_path,
                    fa.face_index,
                    fa.person_id,
                    fa.bbox,
                    fa.embedding,
                    p.name,
                    p.is_named
                FROM face_assignments fa
                LEFT JOIN persons p ON p.person_id = fa.person_id
                """
            ).fetchall()

        out: list[dict[str, Any]] = []
        for r in rows:
            bbox_val: list[float] = [0.0, 0.0, 0.0, 0.0]
            if r["bbox"]:
                try:
                    parsed = json.loads(r["bbox"])
                    if isinstance(parsed, (list, tuple)) and len(parsed) == 4:
                        bbox_val = [float(v) for v in parsed]
                except (ValueError, TypeError):
                    pass
            emb_vec: Optional[np.ndarray] = None
            if r["embedding"]:
                try:
                    vec = _l2_normalize(self._blob_to_vec(bytes(r["embedding"])))
                    if float(np.linalg.norm(vec)) > 1e-6:
                        emb_vec = vec
                except Exception:
                    emb_vec = None
            out.append(
                {
                    "path": str(r["file_path"] or ""),
                    "face_index": int(r["face_index"] or 0),
                    "person_id": str(r["person_id"]) if r["person_id"] else None,
                    "name": str(r["name"]) if r["name"] else None,
                    "is_named": bool(r["is_named"]) if r["is_named"] is not None else False,
                    "bbox": bbox_val,
                    "embedding": emb_vec,
                }
            )
        return out

    def get_all_person_prototypes(self) -> list[dict[str, Any]]:
        """Returns all persons (named and unnamed) with their L2-normalized prototypes."""
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                """
                SELECT person_id, name, is_named, is_priority, centroid
                FROM persons
                ORDER BY is_priority DESC, is_named DESC, name ASC
                """
            ).fetchall()
            proto_rows = conn.execute(
                """
                SELECT person_id, vector
                FROM person_prototypes
                ORDER BY person_id ASC, proto_index ASC
                """
            ).fetchall()

        proto_map: dict[str, list[np.ndarray]] = {}
        for pr in proto_rows:
            if not pr["vector"]:
                continue
            pid = str(pr["person_id"])
            vec = _l2_normalize(self._blob_to_vec(bytes(pr["vector"])))
            if float(np.linalg.norm(vec)) > 1e-6:
                proto_map.setdefault(pid, []).append(vec)

        out: list[dict[str, Any]] = []
        for r in rows:
            pid = str(r["person_id"])
            c_vec = _l2_normalize(self._blob_to_vec(bytes(r["centroid"]))) if r["centroid"] else None
            protos = proto_map.get(pid) or ([c_vec] if c_vec is not None and float(np.linalg.norm(c_vec)) > 1e-6 else [])
            if not protos:
                continue
            out.append(
                {
                    "person_id": pid,
                    "name": str(r["name"] or ""),
                    "is_named": bool(r["is_named"]),
                    "is_priority": bool(r["is_priority"]),
                    "prototypes": protos,
                }
            )
        return out

    def save_clusters(self, clusters: list[dict[str, Any]]) -> dict[str, Any]:
        """Persists clustered face assignments and creates/updates person records."""
        now = time.time()
        assigned_count = 0
        with self._lock, self._connection() as conn:
            # Remove stale unnamed persons before writing fresh unnamed clusters
            conn.execute("DELETE FROM persons WHERE is_named = 0")

            for cl in clusters:
                pid = str(cl["person_id"])
                name = str(cl["name"]).strip() or "Unknown Person"
                is_named = 1 if cl.get("is_named") else 0
                is_priority = 1 if cl.get("is_priority") else 0
                centroid_blob = self._vec_to_blob(cl["centroid"])
                members = cl.get("members") or []

                cover_path: Optional[str] = None
                cover_bbox: Optional[str] = None
                if members:
                    best_m = max(
                        members,
                        key=lambda m: float(m.get("conf") or 0.0) * (1.0 + float(m.get("eye_sharpness") or 0.0)),
                    )
                    cover_path = str(best_m.get("file_path") or "") or None
                    bbox = best_m.get("bbox")
                    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                        cover_bbox = json.dumps([float(v) for v in bbox])

                existing = conn.execute(
                    "SELECT person_id, cover_path, cover_bbox FROM persons WHERE person_id = ?",
                    (pid,),
                ).fetchone()
                if existing is not None:
                    existing_cover = existing["cover_path"]
                    keep_existing_cover = bool(
                        existing_cover
                        and isinstance(existing_cover, str)
                        and os.path.isfile(win_long_path(existing_cover))
                    )
                    final_cover_path = existing_cover if keep_existing_cover else cover_path
                    final_cover_bbox = existing["cover_bbox"] if keep_existing_cover else cover_bbox
                    conn.execute(
                        """
                        UPDATE persons
                        SET centroid = ?,
                            cover_path = ?,
                            cover_bbox = ?,
                            updated_at = ?
                        WHERE person_id = ?
                        """,
                        (centroid_blob, final_cover_path, final_cover_bbox, now, pid),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO persons (person_id, name, is_named, is_priority, centroid, cover_path, cover_bbox, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (pid, name, is_named, is_priority, centroid_blob, cover_path, cover_bbox, now, now),
                    )

                for m in members:
                    fp = str(m.get("file_path") or "")
                    if not fp:
                        continue
                    f_idx = int(m.get("face_index", 0))
                    bbox_json = json.dumps([float(v) for v in (m.get("bbox") or [0, 0, 0, 0])])
                    emb_blob = self._vec_to_blob(np.asarray(m["embedding"], dtype=np.float32))
                    conf = float(m.get("conf") or 0.0)
                    sharp = float(m.get("eye_sharpness") or 0.0)
                    conn.execute(
                        """
                        INSERT INTO face_assignments
                            (file_path, norm_path, face_index, person_id, bbox, embedding, confidence, sharpness)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(norm_path, face_index) DO UPDATE SET
                            file_path = excluded.file_path,
                            person_id = excluded.person_id,
                            bbox = excluded.bbox,
                            embedding = excluded.embedding,
                            confidence = excluded.confidence,
                            sharpness = excluded.sharpness
                        """,
                        (fp, self._norm_key(fp), f_idx, pid, bbox_json, emb_blob, conf, sharp),
                    )
                    assigned_count += 1
                if members:
                    self._rebuild_prototypes_in_conn(conn, pid)

        return {"people_count": len(clusters), "assigned_faces": assigned_count}

    def list_people(self) -> list[dict[str, Any]]:
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    p.person_id,
                    p.name,
                    p.is_named,
                    p.is_priority,
                    p.cover_path,
                    p.cover_bbox,
                    COUNT(fa.assignment_id) AS face_count,
                    COUNT(DISTINCT fa.norm_path) AS file_count,
                    (SELECT COUNT(*) FROM person_prototypes pp WHERE pp.person_id = p.person_id) AS proto_count
                FROM persons p
                LEFT JOIN face_assignments fa ON fa.person_id = p.person_id
                GROUP BY p.person_id
                ORDER BY p.is_priority DESC, p.is_named DESC, face_count DESC, p.name ASC
                """
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                bbox = None
                if r["cover_bbox"]:
                    try:
                        bbox = json.loads(r["cover_bbox"])
                    except ValueError:
                        bbox = None
                p_cnt = int(r["proto_count"] or 0)
                out.append(
                    {
                        "person_id": str(r["person_id"]),
                        "name": str(r["name"]),
                        "is_named": bool(r["is_named"]),
                        "is_priority": bool(r["is_priority"]),
                        "face_count": int(r["face_count"] or 0),
                        "file_count": int(r["file_count"] or 0),
                        "prototype_count": p_cnt if p_cnt > 0 else 1,
                        "cover_path": r["cover_path"],
                        "cover_bbox": bbox,
                    }
                )
            return out

    def get_person(self, person_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connection() as conn:
            r = conn.execute(
                """
                SELECT
                    p.person_id,
                    p.name,
                    p.is_named,
                    p.is_priority,
                    p.cover_path,
                    p.cover_bbox,
                    COUNT(fa.assignment_id) AS face_count,
                    COUNT(DISTINCT fa.norm_path) AS file_count,
                    (SELECT COUNT(*) FROM person_prototypes pp WHERE pp.person_id = p.person_id) AS proto_count
                FROM persons p
                LEFT JOIN face_assignments fa ON fa.person_id = p.person_id
                WHERE p.person_id = ?
                GROUP BY p.person_id
                """,
                (person_id,),
            ).fetchone()
            if r is None:
                return None
            bbox = None
            if r["cover_bbox"]:
                try:
                    bbox = json.loads(r["cover_bbox"])
                except ValueError:
                    bbox = None
            p_cnt = int(r["proto_count"] or 0)
            return {
                "person_id": str(r["person_id"]),
                "name": str(r["name"]),
                "is_named": bool(r["is_named"]),
                "is_priority": bool(r["is_priority"]),
                "face_count": int(r["face_count"] or 0),
                "file_count": int(r["file_count"] or 0),
                "prototype_count": p_cnt if p_cnt > 0 else 1,
                "cover_path": r["cover_path"],
                "cover_bbox": bbox,
            }

    def get_files_for_person(self, person_id: str) -> list[str]:
        """Returns distinct original file paths assigned to `person_id`."""
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT orig_path FROM face_assignments WHERE person_id = ? AND orig_path != ''",
                (str(person_id),),
            ).fetchall()
        return [str(r["orig_path"]) for r in rows if r["orig_path"]]

    def rename_person(self, person_id: str, new_name: str) -> Optional[dict[str, Any]]:
        cleaned = " ".join(str(new_name or "").strip().split())
        if not cleaned:
            raise ValueError("Person name must not be empty.")
        with self._lock, self._connection() as conn:
            cur = conn.execute(
                "UPDATE persons SET name = ?, is_named = 1, updated_at = ? WHERE person_id = ?",
                (cleaned[:80], time.time(), person_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_person(person_id)

    def set_priority(self, person_id: str, is_priority: bool) -> Optional[dict[str, Any]]:
        with self._lock, self._connection() as conn:
            cur = conn.execute(
                "UPDATE persons SET is_priority = ?, updated_at = ? WHERE person_id = ?",
                (1 if is_priority else 0, time.time(), person_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_person(person_id)

    def _recompute_centroid(self, conn: sqlite3.Connection, person_id: str) -> None:
        self._rebuild_prototypes_in_conn(conn, person_id)

    def merge_people(self, source_person_id: str, target_person_id: str) -> Optional[dict[str, Any]]:
        if not source_person_id or not target_person_id or source_person_id == target_person_id:
            raise ValueError("source_person_id and target_person_id must be distinct.")
        with self._lock, self._connection() as conn:
            src = conn.execute(
                "SELECT person_id, is_priority, cover_path, cover_bbox FROM persons WHERE person_id = ?",
                (source_person_id,),
            ).fetchone()
            dst = conn.execute(
                "SELECT person_id, is_priority, cover_path, cover_bbox FROM persons WHERE person_id = ?",
                (target_person_id,),
            ).fetchone()
            if src is None or dst is None:
                return None

            conn.execute(
                "UPDATE face_assignments SET person_id = ? WHERE person_id = ?",
                (target_person_id, source_person_id),
            )
            merged_priority = 1 if (src["is_priority"] or dst["is_priority"]) else 0
            conn.execute(
                """
                UPDATE persons
                SET is_priority = ?,
                    cover_path = COALESCE(cover_path, ?),
                    cover_bbox = COALESCE(cover_bbox, ?),
                    updated_at = ?
                WHERE person_id = ?
                """,
                (merged_priority, src["cover_path"], src["cover_bbox"], time.time(), target_person_id),
            )
            conn.execute("DELETE FROM persons WHERE person_id = ?", (source_person_id,))
            self._recompute_centroid(conn, target_person_id)

        return self.get_person(target_person_id)

    def unassign_face(self, file_path: str, face_index: int) -> bool:
        res = self.unassign_face_with_propagation(file_path, face_index, propagate_similar=False)
        return bool(res.get("removed"))

    def unassign_face_with_propagation(
        self,
        file_path: str,
        face_index: int,
        *,
        propagate_similar: bool = False,
        propagate_threshold: float = 0.58,
    ) -> dict[str, Any]:
        norm = self._norm_key(file_path)
        f_idx = int(face_index)
        now = time.time()
        propagated_count = 0
        affected_paths: list[str] = [file_path]
        with self._lock, self._connection() as conn:
            # Always record this face in ignored_faces so future scans & Identify Faces
            # do not automatically re-assign a person the user explicitly removed.
            conn.execute(
                "INSERT OR REPLACE INTO ignored_faces (norm_path, face_index, created_at) VALUES (?, ?, ?)",
                (norm, f_idx, now),
            )
            row = conn.execute(
                "SELECT person_id, embedding FROM face_assignments WHERE norm_path = ? AND face_index = ?",
                (norm, f_idx),
            ).fetchone()
            if row is None:
                return {"removed": False, "propagated_count": 0, "affected_paths": affected_paths}
            pid = str(row["person_id"])
            emb_blob = bytes(row["embedding"]) if row["embedding"] is not None else b""
            conn.execute(
                "DELETE FROM face_assignments WHERE norm_path = ? AND face_index = ?",
                (norm, f_idx),
            )

            # Propagate removal to identical copies / very similar misassigned faces of the SAME person
            if propagate_similar and emb_blob:
                eff_thresh = max(0.35, min(0.90, float(propagate_threshold or 0.58)))
                seed_vec = _l2_normalize(self._blob_to_vec(emb_blob))
                if float(np.linalg.norm(seed_vec)) > 1e-6:
                    cand_rows = conn.execute(
                        """
                        SELECT norm_path, file_path, face_index, embedding
                        FROM face_assignments
                        WHERE person_id = ?
                        """,
                        (pid,),
                    ).fetchall()
                    to_remove: list[tuple[str, str, int]] = []
                    for cr in cand_rows:
                        c_blob = bytes(cr["embedding"]) if cr["embedding"] is not None else b""
                        if not c_blob:
                            continue
                        c_vec = _l2_normalize(self._blob_to_vec(c_blob))
                        if float(np.linalg.norm(c_vec)) <= 1e-6:
                            continue
                        if float(np.dot(seed_vec, c_vec)) >= eff_thresh:
                            to_remove.append((str(cr["norm_path"]), str(cr["file_path"]), int(cr["face_index"])))
                    for c_norm, c_path, c_fidx in to_remove:
                        conn.execute(
                            "INSERT OR REPLACE INTO ignored_faces (norm_path, face_index, created_at) VALUES (?, ?, ?)",
                            (c_norm, c_fidx, now),
                        )
                        conn.execute(
                            "DELETE FROM face_assignments WHERE norm_path = ? AND face_index = ?",
                            (c_norm, c_fidx),
                        )
                        propagated_count += 1
                        if c_path:
                            affected_paths.append(c_path)

            remaining = conn.execute(
                "SELECT COUNT(*) AS cnt FROM face_assignments WHERE person_id = ?",
                (pid,),
            ).fetchone()
            if remaining and int(remaining["cnt"]) == 0:
                conn.execute(
                    "DELETE FROM persons WHERE person_id = ? AND is_named = 0",
                    (pid,),
                )
                # For named persons with no remaining assignments, clear stale cover_path
                conn.execute(
                    "UPDATE persons SET cover_path = NULL, cover_bbox = NULL, updated_at = ? WHERE person_id = ? AND is_named = 1",
                    (time.time(), pid),
                )
            else:
                self._recompute_centroid(conn, pid)
                # Rotate cover if the unassigned face belonged to this person's cover_path
                p_row = conn.execute(
                    "SELECT cover_path FROM persons WHERE person_id = ?",
                    (pid,),
                ).fetchone()
                if p_row and p_row["cover_path"] and self._norm_key(str(p_row["cover_path"])) == norm:
                    best_rem = conn.execute(
                        """
                        SELECT file_path, bbox
                        FROM face_assignments
                        WHERE person_id = ?
                        ORDER BY (confidence * (1.0 + sharpness)) DESC
                        LIMIT 1
                        """,
                        (pid,),
                    ).fetchone()
                    new_cover = str(best_rem["file_path"]) if best_rem else None
                    new_bbox = str(best_rem["bbox"]) if best_rem else None
                    conn.execute(
                        "UPDATE persons SET cover_path = ?, cover_bbox = ?, updated_at = ? WHERE person_id = ?",
                        (new_cover, new_bbox, time.time(), pid),
                    )
        return {
            "removed": True,
            "propagated_count": propagated_count,
            "affected_paths": affected_paths,
        }

    def assign_face(
        self,
        file_path: str,
        face_index: int,
        target_person_id: Optional[str] = None,
        new_person_name: Optional[str] = None,
        embedding: Optional[np.ndarray] = None,
        bbox: Optional[list[float]] = None,
        conf: Optional[float] = None,
        eye_sharpness: Optional[float] = None,
        propagate_similar: bool = False,
        propagate_threshold: float = DEFAULT_FACE_MATCH_THRESHOLD,
    ) -> Optional[dict[str, Any]]:
        """Re-assigns (or creates & trains) a face assignment to an existing or newly named person.

        Recomputes L2-normalized centroids for both the target person and any previous person so
        every manual correction actively trains future face matching.
        """
        norm = self._norm_key(file_path)
        f_idx = int(face_index)
        clean_new_name = str(new_person_name or "").strip()[:80]
        now = time.time()

        with self._lock, self._connection() as conn:
            existing = conn.execute(
                """
                SELECT person_id, bbox, embedding, confidence, sharpness
                FROM face_assignments
                WHERE norm_path = ? AND face_index = ?
                """,
                (norm, f_idx),
            ).fetchone()

            prev_pid = str(existing["person_id"]) if existing is not None else None
            # Clear any prior ignore marker since the user is explicitly assigning this face
            conn.execute(
                "DELETE FROM ignored_faces WHERE norm_path = ? AND face_index = ?",
                (norm, f_idx),
            )
            if embedding is not None:
                vec = _l2_normalize(np.asarray(embedding, dtype=np.float32))
                emb_blob = self._vec_to_blob(vec)
            elif existing is not None and existing["embedding"]:
                emb_blob = bytes(existing["embedding"])
            else:
                # Re-extract embedding from cache/image when re-assigning a previously removed face
                rec_match = None
                try:
                    recs = extract_face_embeddings_batch([file_path], use_cache=True)
                    for r in recs:
                        if int(r.get("face_index", -1)) == f_idx and r.get("embedding") is not None:
                            rec_match = r
                            break
                except Exception:
                    rec_match = None
                if rec_match is None:
                    return None
                vec = _l2_normalize(np.asarray(rec_match["embedding"], dtype=np.float32))
                emb_blob = self._vec_to_blob(vec)
                if bbox is None and isinstance(rec_match.get("bbox"), (list, tuple)):
                    bbox = list(rec_match["bbox"])
                if conf is None and rec_match.get("conf") is not None:
                    conf = float(rec_match["conf"])
                if eye_sharpness is None and rec_match.get("eye_sharpness") is not None:
                    eye_sharpness = float(rec_match["eye_sharpness"])

            if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                bbox_json = json.dumps([float(v) for v in bbox])
            elif existing is not None and existing["bbox"]:
                bbox_json = str(existing["bbox"])
            else:
                bbox_json = json.dumps([0.0, 0.0, 0.0, 0.0])

            eff_conf = float(conf) if conf is not None else float(existing["confidence"] or 0.95) if existing else 0.95
            eff_sharp = float(eye_sharpness) if eye_sharpness is not None else float(existing["sharpness"] or 0.0) if existing else 0.0

            if clean_new_name:
                target_pid = uuid.uuid4().hex[:12]
                conn.execute(
                    """
                    INSERT INTO persons (person_id, name, is_named, is_priority, centroid, cover_path, cover_bbox, created_at, updated_at)
                    VALUES (?, ?, 1, 0, ?, ?, ?, ?, ?)
                    """,
                    (target_pid, clean_new_name, emb_blob, file_path, bbox_json, now, now),
                )
            else:
                if not target_person_id:
                    return None
                target_pid = str(target_person_id).strip()
                t_row = conn.execute(
                    "SELECT person_id, cover_path FROM persons WHERE person_id = ?",
                    (target_pid,),
                ).fetchone()
                if t_row is None:
                    return None

            conn.execute(
                """
                INSERT INTO face_assignments
                    (file_path, norm_path, face_index, person_id, bbox, embedding, confidence, sharpness)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(norm_path, face_index) DO UPDATE SET
                    file_path = excluded.file_path,
                    person_id = excluded.person_id,
                    bbox = excluded.bbox,
                    embedding = excluded.embedding,
                    confidence = excluded.confidence,
                    sharpness = excluded.sharpness
                """,
                (file_path, norm, f_idx, target_pid, bbox_json, emb_blob, eff_conf, eff_sharp),
            )

            # Train target person's centroid & prototypes from all its assigned faces
            self._recompute_centroid(conn, target_pid)

            # Immediate manual sub-centroid boost: if this manually trained face is distinct
            # from all existing prototypes (max_sim < PROTOTYPE_DIVERSITY_SIM), ensure it is
            # stored as a `source='manual'` prototype so 1 correction works immediately!
            manual_vec = _l2_normalize(self._blob_to_vec(emb_blob))
            if float(np.linalg.norm(manual_vec)) > 1e-6:
                cur_protos = conn.execute(
                    """
                    SELECT proto_index, vector, sample_count, source
                    FROM person_prototypes
                    WHERE person_id = ?
                    ORDER BY proto_index ASC
                    """,
                    (target_pid,),
                ).fetchall()
                existing_vecs = [
                    _l2_normalize(self._blob_to_vec(bytes(pr["vector"])))
                    for pr in cur_protos
                    if pr["vector"]
                ]
                max_proto_sim = (
                    max(float(np.dot(manual_vec, pv)) for pv in existing_vecs)
                    if existing_vecs
                    else -1.0
                )
                if max_proto_sim < PROTOTYPE_DIVERSITY_SIM:
                    if len(cur_protos) < MAX_PERSON_PROTOTYPES:
                        next_idx = (
                            max(int(pr["proto_index"]) for pr in cur_protos) + 1
                            if cur_protos
                            else 0
                        )
                        conn.execute(
                            """
                            INSERT INTO person_prototypes (person_id, proto_index, vector, sample_count, source, updated_at)
                            VALUES (?, ?, ?, 1, 'manual', ?)
                            """,
                            (target_pid, next_idx, self._vec_to_blob(manual_vec), now),
                        )
                    else:
                        # Replace smallest auto prototype (or last slot if all manual)
                        auto_slots = [pr for pr in cur_protos if str(pr["source"]) == "auto"]
                        victim = (
                            min(auto_slots, key=lambda pr: int(pr["sample_count"]))
                            if auto_slots
                            else cur_protos[-1]
                        )
                        conn.execute(
                            """
                            UPDATE person_prototypes
                            SET vector = ?, sample_count = 1, source = 'manual', updated_at = ?
                            WHERE person_id = ? AND proto_index = ?
                            """,
                            (self._vec_to_blob(manual_vec), now, target_pid, int(victim["proto_index"])),
                        )

            # Ensure target person has a valid cover
            t_cov = conn.execute(
                "SELECT cover_path FROM persons WHERE person_id = ?",
                (target_pid,),
            ).fetchone()
            existing_cov = str(t_cov["cover_path"] or "") if t_cov else ""
            if not existing_cov or not os.path.isfile(win_long_path(existing_cov)):
                conn.execute(
                    "UPDATE persons SET cover_path = ?, cover_bbox = ?, updated_at = ? WHERE person_id = ?",
                    (file_path, bbox_json, now, target_pid),
                )

            # Recompute / clean up previous person if the face moved
            if prev_pid and prev_pid != target_pid:
                remaining = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM face_assignments WHERE person_id = ?",
                    (prev_pid,),
                ).fetchone()
                if remaining and int(remaining["cnt"]) == 0:
                    conn.execute(
                        "DELETE FROM persons WHERE person_id = ? AND is_named = 0",
                        (prev_pid,),
                    )
                    conn.execute(
                        "UPDATE persons SET cover_path = NULL, cover_bbox = NULL, updated_at = ? WHERE person_id = ? AND is_named = 1",
                        (now, prev_pid),
                    )
                else:
                    self._recompute_centroid(conn, prev_pid)
                    p_row = conn.execute(
                        "SELECT cover_path FROM persons WHERE person_id = ?",
                        (prev_pid,),
                    ).fetchone()
                    if p_row and p_row["cover_path"] and self._norm_key(str(p_row["cover_path"])) == norm:
                        best_rem = conn.execute(
                            """
                            SELECT file_path, bbox
                            FROM face_assignments
                            WHERE person_id = ?
                            ORDER BY (confidence * (1.0 + sharpness)) DESC
                            LIMIT 1
                            """,
                            (prev_pid,),
                        ).fetchone()
                        new_cover = str(best_rem["file_path"]) if best_rem else None
                        new_bbox = str(best_rem["bbox"]) if best_rem else None
                        conn.execute(
                            "UPDATE persons SET cover_path = ?, cover_bbox = ?, updated_at = ? WHERE person_id = ?",
                            (new_cover, new_bbox, now, prev_pid),
                        )

            propagated_count = 0
            if propagate_similar:
                raw_prop = (
                    DEFAULT_FACE_MATCH_THRESHOLD
                    if propagate_threshold is None
                    else float(propagate_threshold)
                )
                eff_prop_thresh = max(0.30, min(0.85, raw_prop))
                seed_vec = _l2_normalize(self._blob_to_vec(emb_blob))
                if float(np.linalg.norm(seed_vec)) > 1e-6:
                    prev_centroid: Optional[np.ndarray] = None
                    if prev_pid and prev_pid != target_pid:
                        pc_row = conn.execute(
                            "SELECT centroid FROM persons WHERE person_id = ?",
                            (prev_pid,),
                        ).fetchone()
                        if pc_row and pc_row["centroid"]:
                            prev_centroid = _l2_normalize(self._blob_to_vec(bytes(pc_row["centroid"])))

                    # Never assign two faces in the same photo to the same target person
                    norm_paths_with_target: set[str] = {
                        str(r["norm_path"])
                        for r in conn.execute(
                            "SELECT DISTINCT norm_path FROM face_assignments WHERE person_id = ?",
                            (target_pid,),
                        ).fetchall()
                    }

                    # Search unnamed clusters AND the previous person (where the misassignment lived)
                    # without ever stealing faces from unrelated named people.
                    if prev_pid and prev_pid != target_pid:
                        cand_rows = conn.execute(
                            """
                            SELECT fa.assignment_id, fa.norm_path, fa.person_id, fa.embedding, p.is_named
                            FROM face_assignments fa
                            JOIN persons p ON p.person_id = fa.person_id
                            WHERE fa.person_id != ? AND (p.is_named = 0 OR fa.person_id = ?)
                            """,
                            (target_pid, prev_pid),
                        ).fetchall()
                    else:
                        cand_rows = conn.execute(
                            """
                            SELECT fa.assignment_id, fa.norm_path, fa.person_id, fa.embedding, p.is_named
                            FROM face_assignments fa
                            JOIN persons p ON p.person_id = fa.person_id
                            WHERE fa.person_id != ? AND p.is_named = 0
                            """,
                            (target_pid,),
                        ).fetchall()

                    # Score & sort best-first so group photos always pick the strongest match
                    scored_cands: list[tuple[float, int, str, str]] = []
                    for cr in cand_rows:
                        c_norm = str(cr["norm_path"])
                        if c_norm in norm_paths_with_target:
                            continue
                        raw_e = cr["embedding"]
                        if not raw_e:
                            continue
                        c_vec = _l2_normalize(self._blob_to_vec(bytes(raw_e)))
                        if c_vec.shape != seed_vec.shape:
                            continue
                        sim_seed = float(np.dot(c_vec, seed_vec))
                        if sim_seed < eff_prop_thresh:
                            continue
                        c_pid = str(cr["person_id"])
                        c_is_named = bool(cr["is_named"])
                        # Extra safety margin when pulling faces out of a named person
                        if c_is_named and prev_centroid is not None and prev_centroid.shape == c_vec.shape:
                            sim_prev = float(np.dot(c_vec, prev_centroid))
                            if sim_seed <= sim_prev + 0.03:
                                continue
                        scored_cands.append((sim_seed, int(cr["assignment_id"]), c_norm, c_pid))

                    scored_cands.sort(key=lambda item: item[0], reverse=True)

                    affected_old_pids: set[str] = set()
                    moved_norms_by_pid: dict[str, set[str]] = {}
                    for _sim, aid, c_norm, c_pid in scored_cands:
                        if c_norm in norm_paths_with_target:
                            continue
                        conn.execute(
                            "UPDATE face_assignments SET person_id = ? WHERE assignment_id = ?",
                            (target_pid, aid),
                        )
                        norm_paths_with_target.add(c_norm)
                        affected_old_pids.add(c_pid)
                        moved_norms_by_pid.setdefault(c_pid, set()).add(c_norm)
                        propagated_count += 1

                    if propagated_count > 0:
                        self._recompute_centroid(conn, target_pid)
                        for old_pid in affected_old_pids:
                            rem_row = conn.execute(
                                "SELECT COUNT(*) AS cnt FROM face_assignments WHERE person_id = ?",
                                (old_pid,),
                            ).fetchone()
                            if rem_row and int(rem_row["cnt"]) == 0:
                                conn.execute(
                                    "DELETE FROM persons WHERE person_id = ? AND is_named = 0",
                                    (old_pid,),
                                )
                                conn.execute(
                                    "UPDATE persons SET cover_path = NULL, cover_bbox = NULL, updated_at = ? WHERE person_id = ? AND is_named = 1",
                                    (now, old_pid),
                                )
                            else:
                                self._recompute_centroid(conn, old_pid)
                                p_cov = conn.execute(
                                    "SELECT cover_path FROM persons WHERE person_id = ?",
                                    (old_pid,),
                                ).fetchone()
                                if p_cov and p_cov["cover_path"] and self._norm_key(str(p_cov["cover_path"])) in moved_norms_by_pid.get(old_pid, set()):
                                    best_rem = conn.execute(
                                        """
                                        SELECT file_path, bbox
                                        FROM face_assignments
                                        WHERE person_id = ?
                                        ORDER BY (confidence * (1.0 + sharpness)) DESC
                                        LIMIT 1
                                        """,
                                        (old_pid,),
                                    ).fetchone()
                                    conn.execute(
                                        "UPDATE persons SET cover_path = ?, cover_bbox = ?, updated_at = ? WHERE person_id = ?",
                                        (
                                            str(best_rem["file_path"]) if best_rem else None,
                                            str(best_rem["bbox"]) if best_rem else None,
                                            now,
                                            old_pid,
                                        ),
                                    )

        return {
            "person": self.get_person(target_pid),
            "previous_person_id": prev_pid,
            "propagated_count": propagated_count,
        }

    def rematch_unnamed_faces(
        self,
        threshold: float = DEFAULT_FACE_MATCH_THRESHOLD,
    ) -> dict[str, Any]:
        """Re-matches all unnamed faces against learned named persons' multi-prototypes.

        Processes candidate matches best-first and never assigns the same named person to
        two faces in the same photo. Recomputes centroids/prototypes for touched named and
        unnamed persons and deletes emptied unnamed clusters.
        """
        eff_thresh = max(
            0.30,
            min(
                0.85,
                float(threshold if threshold is not None else DEFAULT_FACE_MATCH_THRESHOLD),
            ),
        )
        now = time.time()
        with self._lock, self._connection() as conn:
            named_rows = conn.execute(
                "SELECT person_id, centroid FROM persons WHERE is_named = 1"
            ).fetchall()
            named_pids = [str(r["person_id"]) for r in named_rows]
            proto_map = self._load_prototypes_map(conn, named_pids)
            named_protos: dict[str, list[np.ndarray]] = {}
            for r in named_rows:
                pid = str(r["person_id"])
                vecs: list[np.ndarray] = []
                for pv in proto_map.get(pid) or []:
                    nv = _l2_normalize(pv)
                    if nv.size > 0 and float(np.linalg.norm(nv)) > 1e-6:
                        vecs.append(nv)
                if not vecs and r["centroid"]:
                    cv = _l2_normalize(self._blob_to_vec(bytes(r["centroid"])))
                    if cv.size > 0 and float(np.linalg.norm(cv)) > 1e-6:
                        vecs.append(cv)
                if vecs:
                    named_protos[pid] = vecs

            if not named_protos:
                rem_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM persons WHERE is_named = 0"
                ).fetchone()
                remaining_unnamed = int(rem_row["cnt"] or 0) if rem_row else 0
                return {
                    "matched_faces": 0,
                    "affected_photos": 0,
                    "affected_paths": [],
                    "affected_people": 0,
                    "remaining_unnamed": remaining_unnamed,
                }

            # Track photos already containing each named person to prevent duplicate person per photo
            norm_paths_by_pid: dict[str, set[str]] = {pid: set() for pid in named_protos}
            for r in conn.execute(
                """
                SELECT fa.person_id, fa.norm_path
                FROM face_assignments fa
                JOIN persons p ON p.person_id = fa.person_id
                WHERE p.is_named = 1
                """
            ).fetchall():
                pid = str(r["person_id"])
                if pid in norm_paths_by_pid:
                    norm_paths_by_pid[pid].add(str(r["norm_path"]))

            unnamed_rows = conn.execute(
                """
                SELECT fa.assignment_id, fa.file_path, fa.norm_path, fa.person_id, fa.embedding
                FROM face_assignments fa
                JOIN persons p ON p.person_id = fa.person_id
                WHERE p.is_named = 0
                """
            ).fetchall()

            # Score all unnamed faces against every named person's prototypes
            scored: list[tuple[float, int, str, str, str, str]] = []
            for ur in unnamed_rows:
                raw_e = ur["embedding"]
                if not raw_e:
                    continue
                c_vec = _l2_normalize(self._blob_to_vec(bytes(raw_e)))
                if c_vec.size == 0 or float(np.linalg.norm(c_vec)) <= 1e-6:
                    continue
                best_sim = -1.0
                best_pid: Optional[str] = None
                for pid, p_vecs in named_protos.items():
                    for pv in p_vecs:
                        if pv.shape != c_vec.shape:
                            continue
                        sim = float(np.dot(c_vec, pv))
                        if math.isfinite(sim) and sim > best_sim:
                            best_sim = sim
                            best_pid = pid
                if best_pid is not None and best_sim >= eff_thresh:
                    scored.append(
                        (
                            best_sim,
                            int(ur["assignment_id"]),
                            str(ur["file_path"] or ""),
                            str(ur["norm_path"]),
                            str(ur["person_id"]),
                            best_pid,
                        )
                    )

            scored.sort(key=lambda x: x[0], reverse=True)

            matched_faces = 0
            touched_named_pids: set[str] = set()
            touched_old_pids: set[str] = set()
            moved_norms_by_old_pid: dict[str, set[str]] = {}
            affected_paths: set[str] = set()

            for _sim, aid, f_path, c_norm, old_pid, best_pid in scored:
                if c_norm in norm_paths_by_pid[best_pid]:
                    continue
                conn.execute(
                    "UPDATE face_assignments SET person_id = ? WHERE assignment_id = ?",
                    (best_pid, aid),
                )
                norm_paths_by_pid[best_pid].add(c_norm)
                touched_named_pids.add(best_pid)
                touched_old_pids.add(old_pid)
                moved_norms_by_old_pid.setdefault(old_pid, set()).add(c_norm)
                if f_path:
                    affected_paths.add(f_path)
                matched_faces += 1

            for pid in touched_named_pids:
                self._recompute_centroid(conn, pid)

            for old_pid in touched_old_pids:
                rem_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM face_assignments WHERE person_id = ?",
                    (old_pid,),
                ).fetchone()
                if rem_row and int(rem_row["cnt"]) == 0:
                    conn.execute(
                        "DELETE FROM persons WHERE person_id = ? AND is_named = 0",
                        (old_pid,),
                    )
                else:
                    self._recompute_centroid(conn, old_pid)
                    p_cov = conn.execute(
                        "SELECT cover_path FROM persons WHERE person_id = ?",
                        (old_pid,),
                    ).fetchone()
                    if (
                        p_cov
                        and p_cov["cover_path"]
                        and self._norm_key(str(p_cov["cover_path"]))
                        in moved_norms_by_old_pid.get(old_pid, set())
                    ):
                        best_rem = conn.execute(
                            """
                            SELECT file_path, bbox
                            FROM face_assignments
                            WHERE person_id = ?
                            ORDER BY (confidence * (1.0 + sharpness)) DESC
                            LIMIT 1
                            """,
                            (old_pid,),
                        ).fetchone()
                        conn.execute(
                            "UPDATE persons SET cover_path = ?, cover_bbox = ?, updated_at = ? WHERE person_id = ?",
                            (
                                str(best_rem["file_path"]) if best_rem else None,
                                str(best_rem["bbox"]) if best_rem else None,
                                now,
                                old_pid,
                            ),
                        )

            rem_unnamed_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM persons WHERE is_named = 0"
            ).fetchone()
            remaining_unnamed = int(rem_unnamed_row["cnt"] or 0) if rem_unnamed_row else 0

        return {
            "matched_faces": matched_faces,
            "affected_photos": len(affected_paths),
            "affected_paths": sorted(affected_paths),
            "affected_people": len(touched_named_pids),
            "remaining_unnamed": remaining_unnamed,
        }

    def get_people_for_files(self, file_paths: list[str]) -> dict[str, list[dict[str, Any]]]:
        """Batch lookup mapping canonical `norm_path` -> list of matched person/face dicts."""
        if not file_paths:
            return {}
        norm_keys = list({self._norm_key(p) for p in file_paths if p})
        if not norm_keys:
            return {}
        result: dict[str, list[dict[str, Any]]] = {}
        with self._lock, self._connection() as conn:
            # Chunk queries to stay safely below SQLite's 999 variable limit
            for start in range(0, len(norm_keys), 400):
                chunk = norm_keys[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                sql = (
                    "SELECT fa.norm_path, fa.face_index, p.person_id, p.name, p.is_named, p.is_priority "
                    "FROM face_assignments fa "
                    "JOIN persons p ON p.person_id = fa.person_id "
                    f"WHERE fa.norm_path IN ({placeholders}) "  # nosec B608 - strictly '?' placeholders
                    "ORDER BY p.is_priority DESC, fa.face_index ASC"
                )
                rows = conn.execute(sql, chunk).fetchall()
                for r in rows:
                    result.setdefault(str(r["norm_path"]), []).append(
                        {
                            "person_id": str(r["person_id"]),
                            "name": str(r["name"]),
                            "is_named": bool(r["is_named"]),
                            "is_priority": bool(r["is_priority"]),
                            "face_index": int(r["face_index"]),
                        }
                    )
        return result

    def clear_all(self, clear_hash_cache: bool = True) -> dict[str, int]:
        """Privacy wipe: deletes all stored people, face assignments, and cached face_id:v1 vectors."""
        with self._lock, self._connection() as conn:
            p_cnt = conn.execute("SELECT COUNT(*) FROM persons").fetchone()[0]
            a_cnt = conn.execute("SELECT COUNT(*) FROM face_assignments").fetchone()[0]
            conn.execute("DELETE FROM face_assignments")
            conn.execute("DELETE FROM ignored_faces")
            conn.execute("DELETE FROM persons")
        if clear_hash_cache:
            try:
                cache = get_hash_cache()
                with cache._lock:
                    conn = cache._conn
                    if conn is not None:
                        conn.execute("DELETE FROM file_hashes WHERE algo = ?", (FACE_ID_CACHE_ALGO,))
                        conn.commit()
            except Exception as e:
                logger.debug("Clearing face_id:v1 from HashCache skipped: %s", e)
        return {"deleted_people": int(p_cnt), "deleted_assignments": int(a_cnt)}

    def compact_and_check(self) -> dict[str, Any]:
        """Runs SQLite integrity check + WAL checkpoint + VACUUM on `people.db`, self-healing on corruption."""
        db_str = str(self.db_path)
        size_before = 0
        try:
            if db_str and db_str != ":memory:" and os.path.isfile(db_str):
                size_before = int(os.path.getsize(db_str))
        except OSError:
            size_before = 0

        def _quarantine_and_rebuild() -> dict[str, Any]:
            if db_str and db_str != ":memory:":
                ts = int(time.time())
                corrupt_path = f"{db_str}.corrupt.{ts}"
                try:
                    if os.path.isfile(db_str):
                        os.replace(db_str, corrupt_path)
                        logger.warning("Corrupt people DB quarantined to %s; rebuilding.", corrupt_path)
                except OSError as move_err:
                    logger.warning("Failed to quarantine corrupt people DB %s: %s", db_str, move_err)
                for suffix in ("-wal", "-shm"):
                    sidecar = f"{db_str}{suffix}"
                    if os.path.isfile(sidecar):
                        try:
                            os.remove(sidecar)
                        except OSError:
                            pass
            self._init_db()
            new_size = int(os.path.getsize(db_str)) if (db_str and db_str != ":memory:" and os.path.isfile(db_str)) else 0
            return {
                "ok": True,
                "integrity": "rebuilt",
                "quarantined": True,
                "size_before": size_before,
                "size_after": new_size,
                "reclaimed_bytes": max(0, size_before - new_size),
            }

        try:
            with self._lock:
                conn = self._connect()
                try:
                    check_row = conn.execute("PRAGMA quick_check;").fetchone()
                    integrity = (
                        str(check_row[0]).strip().lower()
                        if check_row and check_row[0] is not None
                        else ""
                    )
                    if integrity != "ok":
                        raise sqlite3.DatabaseError(f"PRAGMA quick_check returned {integrity!r}")
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                    conn.execute("VACUUM;")
                finally:
                    conn.close()
        except sqlite3.DatabaseError as db_err:
            logger.warning("People DB integrity check failed (%s); quarantining.", db_err)
            return _quarantine_and_rebuild()

        size_after = int(os.path.getsize(db_str)) if (db_str and db_str != ":memory:" and os.path.isfile(db_str)) else 0
        return {
            "ok": True,
            "integrity": "ok",
            "quarantined": False,
            "size_before": size_before,
            "size_after": size_after,
            "reclaimed_bytes": max(0, size_before - size_after),
        }


_PEOPLE_STORE_LOCK = threading.Lock()
_PEOPLE_STORES: dict[str, PeopleStore] = {}


def get_people_store(db_path: str = PEOPLE_DB) -> PeopleStore:
    """Returns a shared, thread-safe `PeopleStore` instance per normalized `db_path`.

    Avoids re-running `_init_db()` DDL on every request while preserving a real
    in-process lock across concurrent API handlers. Direct `PeopleStore(db_path)`
    instantiation remains supported for isolated tests.
    """
    if not db_path or db_path == ":memory:":
        return PeopleStore(db_path)
    key = os.path.normcase(os.path.normpath(os.path.abspath(db_path)))
    with _PEOPLE_STORE_LOCK:
        store = _PEOPLE_STORES.get(key)
        if store is None or not os.path.isfile(store.db_path):
            store = PeopleStore(db_path)
            _PEOPLE_STORES[key] = store
        return store


def match_known_people_for_files(
    filepaths: list[str],
    *,
    threshold: float = DEFAULT_FACE_CLUSTER_THRESHOLD,
    db_path: str = PEOPLE_DB,
    models_dir: str = MODELS_DIR,
    cancel_event: Optional[threading.Event] = None,
) -> int:
    """Fast match-only pass: recognizes already-named people on newly scanned photos.

    - Returns immediately (< 0.1 ms) if no named people exist in `people.db` or SFace is unavailable.
    - Skips files already present in `face_assignments`.
    - Matches remaining faces against named person centroids (`sim >= threshold`) without
      creating new unnamed clusters, persists new assignments, and releases SFace RAM.
    """
    if not filepaths:
        return 0
    store = get_people_store(db_path)
    named = store.get_named_centroids()
    if not named or not is_face_identity_ready(models_dir):
        return 0

    existing_map = store.get_people_for_files(filepaths)
    unmatched: list[str] = []
    seen: set[str] = set()
    for fp in filepaths:
        if not fp or not isinstance(fp, str):
            continue
        nk = PeopleStore._norm_key(fp)
        if nk in existing_map or nk in seen:
            continue
        seen.add(nk)
        unmatched.append(fp)

    if not unmatched:
        return 0

    thresh = max(0.30, min(0.70, float(threshold)))
    records = extract_face_embeddings_batch(
        unmatched,
        models_dir=models_dir,
        use_cache=True,
        cancel_event=cancel_event,
    )
    if not records:
        return 0

    ignored_keys: set[tuple[str, int]] = set()
    try:
        with store._lock, store._connection() as conn:
            u_norms = [PeopleStore._norm_key(fp) for fp in unmatched]
            for start in range(0, len(u_norms), 400):
                chunk = u_norms[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT norm_path, face_index FROM ignored_faces WHERE norm_path IN ({placeholders})",  # nosec B608
                    chunk,
                ).fetchall()
                for r in rows:
                    ignored_keys.add((str(r["norm_path"]), int(r["face_index"])))
    except Exception:
        pass

    matched_rows: list[tuple[str, str, int, str, str, bytes, float, float]] = []
    used_pids_per_photo: dict[str, set[str]] = {}
    proto_rows: list[np.ndarray] = []
    proto_to_person_idx: list[int] = []
    for p_idx, p in enumerate(named):
        p_protos = p.get("prototypes") or [p["centroid"]]
        for pv in p_protos:
            nv = _l2_normalize(np.asarray(pv, dtype=np.float32))
            if float(np.linalg.norm(nv)) > 1e-6:
                proto_rows.append(nv)
                proto_to_person_idx.append(p_idx)
    if not proto_rows:
        return 0
    proto_mat = np.vstack(proto_rows).astype(np.float32)

    for rec in records:
        raw_emb = rec.get("embedding")
        fp = str(rec.get("file_path") or "")
        if raw_emb is None or not fp:
            continue
        nk = PeopleStore._norm_key(fp)
        f_idx = int(rec.get("face_index", 0))
        if (nk, f_idx) in ignored_keys:
            continue
        vec = _l2_normalize(np.asarray(raw_emb, dtype=np.float32))
        if float(np.linalg.norm(vec)) < 1e-6:
            continue
        sims = proto_mat @ vec
        order = np.argsort(sims)[::-1]
        used_in_photo = used_pids_per_photo.setdefault(nk, set())
        best_pid: Optional[str] = None
        for row_i in order:
            if float(sims[int(row_i)]) < thresh:
                break
            cand_pid = str(named[proto_to_person_idx[int(row_i)]]["person_id"])
            if cand_pid not in used_in_photo:
                best_pid = cand_pid
                used_in_photo.add(cand_pid)
                break
        if best_pid is not None:
            bbox_json = json.dumps([float(v) for v in (rec.get("bbox") or [0, 0, 0, 0])])
            matched_rows.append(
                (
                    fp,
                    nk,
                    f_idx,
                    best_pid,
                    bbox_json,
                    PeopleStore._vec_to_blob(vec),
                    float(rec.get("conf") or 0.0),
                    float(rec.get("eye_sharpness") or 0.0),
                )
            )

    if not matched_rows:
        return 0

    with store._lock, store._connection() as conn:
        conn.executemany(
            """
            INSERT INTO face_assignments
                (file_path, norm_path, face_index, person_id, bbox, embedding, confidence, sharpness)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(norm_path, face_index) DO UPDATE SET
                file_path = excluded.file_path,
                person_id = excluded.person_id,
                bbox = excluded.bbox,
                embedding = excluded.embedding,
                confidence = excluded.confidence,
                sharpness = excluded.sharpness
            """,
            matched_rows,
        )
    logger.info(
        "Auto-matched %d known named face(s) across %d new photo(s)",
        len(matched_rows),
        len(unmatched),
    )
    return len(matched_rows)


def identify_faces_in_photo(
    file_path: str,
    threshold: float = DEFAULT_FACE_CLUSTER_THRESHOLD,
    db_path: str = PEOPLE_DB,
    model_dir: Optional[str] = None,
) -> dict[str, Any]:
    """Non-destructively identifies all faces in a single photo against PeopleStore.

    - Never deletes existing unnamed clusters from `persons`.
    - Matches each detected face against all existing persons (named & unnamed)
      with cosine similarity >= `threshold`, or creates a new unnamed person.
    - Avoids assigning two faces from the same photo to the same newly created person.
    """
    eff_models_dir = model_dir if model_dir is not None else MODELS_DIR
    thresh = max(0.30, min(0.70, float(threshold)))
    store = get_people_store(db_path)

    records = extract_face_embeddings_batch(
        [file_path],
        models_dir=eff_models_dir,
        use_cache=True,
    )
    if not records:
        return {
            "path": file_path,
            "faces_detected": 0,
            "matched_known": 0,
            "new_people": 0,
            "faces": [],
            "people": store.list_people(),
        }

    candidates = store.get_all_centroids()
    max_person_num = 0
    for c in candidates:
        cname = str(c.get("name") or "")
        if cname.startswith("Person "):
            tail = cname[7:].strip()
            if tail.isdigit():
                max_person_num = max(max_person_num, int(tail))
    next_num = max_person_num + 1

    norm_path = PeopleStore._norm_key(file_path)
    now = time.time()
    matched_known = 0
    new_people = 0
    faces_out: list[dict[str, Any]] = []
    used_pids_in_photo: set[str] = set()

    with store._lock, store._connection() as conn:
        ignored_indices: set[int] = {
            int(r["face_index"])
            for r in conn.execute(
                "SELECT face_index FROM ignored_faces WHERE norm_path = ?",
                (norm_path,),
            ).fetchall()
        }
        # Pre-seed used_pids_in_photo with any existing stored assignments on this photo
        for r in conn.execute(
            "SELECT person_id FROM face_assignments WHERE norm_path = ?",
            (norm_path,),
        ).fetchall():
            used_pids_in_photo.add(str(r["person_id"]))

        for rec in records:
            raw_emb = rec.get("embedding")
            if raw_emb is None:
                continue
            vec = _l2_normalize(np.asarray(raw_emb, dtype=np.float32))
            if float(np.linalg.norm(vec)) < 1e-6:
                continue

            f_idx = int(rec.get("face_index", 0))
            raw_bbox = rec.get("bbox")
            bbox_list = (
                [float(v) for v in raw_bbox]
                if isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4
                else [0.0, 0.0, 0.0, 0.0]
            )
            bbox_json = json.dumps(bbox_list)
            emb_blob = PeopleStore._vec_to_blob(vec)
            conf = float(rec.get("conf") or 0.0)
            sharp = float(rec.get("eye_sharpness") or 0.0)

            # If the user explicitly removed this face earlier, keep it unassigned instead of re-assigning
            if f_idx in ignored_indices:
                faces_out.append(
                    {
                        "face_index": f_idx,
                        "person_id": "",
                        "name": "Unassigned",
                        "is_named": False,
                        "is_priority": False,
                        "is_new": False,
                        "is_ignored": True,
                        "bbox": bbox_list,
                        "avatar_url": "",
                    }
                )
                continue

            # Respect an already-stored assignment for (norm_path, f_idx) (e.g. from Save & Train)
            # so re-opening Assign & Train Faces never overwrites manual corrections.
            existing_row = conn.execute(
                """
                SELECT p.person_id, p.name, p.is_named, p.is_priority
                FROM face_assignments fa
                JOIN persons p ON p.person_id = fa.person_id
                WHERE fa.norm_path = ? AND fa.face_index = ?
                """,
                (norm_path, f_idx),
            ).fetchone()

            if existing_row is not None:
                pid = str(existing_row["person_id"])
                p_name = str(existing_row["name"])
                is_named = bool(existing_row["is_named"])
                is_priority = bool(existing_row["is_priority"])
                is_new = False
                used_pids_in_photo.add(pid)
                matched_known += 1
            else:
                best_cand: Optional[dict[str, Any]] = None
                best_sim = -1.0
                for cand in candidates:
                    if cand["person_id"] in used_pids_in_photo:
                        continue
                    c_protos = cand.get("prototypes") or [cand["centroid"]]
                    sim = max(float(np.dot(vec, pv)) for pv in c_protos)
                    if sim >= thresh and sim > best_sim:
                        best_sim = sim
                        best_cand = cand

                if best_cand is not None:
                    pid = str(best_cand["person_id"])
                    p_name = str(best_cand["name"])
                    is_named = bool(best_cand["is_named"])
                    is_priority = bool(best_cand["is_priority"])
                    is_new = False
                    used_pids_in_photo.add(pid)

                    conn.execute(
                        """
                        UPDATE persons
                        SET cover_path = COALESCE(cover_path, ?),
                            cover_bbox = COALESCE(cover_bbox, ?),
                            updated_at = ?
                        WHERE person_id = ?
                        """,
                        (file_path, bbox_json, now, pid),
                    )
                    if not best_cand.get("cover_path"):
                        best_cand["cover_path"] = file_path
                        best_cand["cover_bbox"] = bbox_json
                    matched_known += 1
                else:
                    pid = uuid.uuid4().hex[:12]
                    p_name = f"Person {next_num}"
                    next_num += 1
                    is_named = False
                    is_priority = False
                    is_new = True

                    conn.execute(
                        """
                        INSERT INTO persons (person_id, name, is_named, is_priority, centroid, cover_path, cover_bbox, created_at, updated_at)
                        VALUES (?, ?, 0, 0, ?, ?, ?, ?, ?)
                        """,
                        (pid, p_name, emb_blob, file_path, bbox_json, now, now),
                    )
                    used_pids_in_photo.add(pid)
                    candidates.append(
                        {
                            "person_id": pid,
                            "name": p_name,
                            "is_named": False,
                            "is_priority": False,
                            "centroid": vec.copy(),
                            "cover_path": file_path,
                            "cover_bbox": bbox_json,
                        }
                    )
                    new_people += 1

            conn.execute(
                """
                INSERT INTO face_assignments
                    (file_path, norm_path, face_index, person_id, bbox, embedding, confidence, sharpness)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(norm_path, face_index) DO UPDATE SET
                    file_path = excluded.file_path,
                    person_id = excluded.person_id,
                    bbox = excluded.bbox,
                    embedding = excluded.embedding,
                    confidence = excluded.confidence,
                    sharpness = excluded.sharpness
                """,
                (file_path, norm_path, f_idx, pid, bbox_json, emb_blob, conf, sharp),
            )

            faces_out.append(
                {
                    "face_index": f_idx,
                    "person_id": pid,
                    "name": p_name,
                    "is_named": is_named,
                    "is_priority": is_priority,
                    "is_new": is_new,
                    "bbox": bbox_list,
                    "avatar_url": f"/api/people/{pid}/avatar",
                }
            )

    logger.info(
        "Single-photo face identify complete: path=%s, faces=%d, matched=%d, new=%d (threshold=%.2f)",
        file_path,
        len(faces_out),
        matched_known,
        new_people,
        thresh,
    )
    return {
        "path": file_path,
        "faces_detected": len(faces_out),
        "matched_known": matched_known,
        "new_people": new_people,
        "faces": faces_out,
        "people": store.list_people(),
    }


def _encode_face_crop_data_url(
    rgb_img: Image.Image,
    bbox: list[float] | tuple[float, ...],
    size: int = 112,
) -> str:
    """Crops a padded square face thumbnail purely in RAM and returns a JPEG data URL."""
    w, h = rgb_img.size
    if w <= 0 or h <= 0 or len(bbox) != 4:
        return ""
    bx, by, bw, bh = [float(v) for v in bbox]
    cx = (bx + bw * 0.5) * w
    cy = (by + bh * 0.5) * h
    side = max(bw * w, bh * h) * 1.45
    x0 = max(0, int(round(cx - side * 0.5)))
    y0 = max(0, int(round(cy - side * 0.5)))
    x1 = min(w, int(round(cx + side * 0.5)))
    y1 = min(h, int(round(cy + side * 0.5)))
    if x1 <= x0 or y1 <= y0:
        crop = rgb_img.resize((size, size), Image.Resampling.BICUBIC)
    else:
        crop = rgb_img.crop((x0, y0, x1, y1)).resize((size, size), Image.Resampling.BICUBIC)
    buf = io.BytesIO()
    crop.save(buf, format="JPEG", quality=85, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def reverse_search_faces_from_image(
    pil_img: Any,
    people_store: PeopleStore,
    allowed_path_predicate: Optional[Callable[[str], bool]] = None,
    face_index: Optional[int] = None,
    threshold: float = DEFAULT_FACE_MATCH_THRESHOLD,
    max_results: int = 200,
    detector_fn: Optional[Callable[[Image.Image], list[dict[str, Any]]]] = None,
    embedder_fn: Optional[Callable[[Image.Image], np.ndarray]] = None,
    models_dir: str = MODELS_DIR,
) -> dict[str, Any]:
    """Reverse Face Search ("Find Person by Photo") — 100% in-RAM query, zero disk writes.

    Detects faces in `pil_img`. If multiple faces exist and `face_index is None`, returns
    `needs_face_selection=True` with face crop previews. Otherwise extracts a 128-D SFace
    embedding for the selected face and runs vectorized cosine search against all person
    prototypes and stored face embeddings in `people_store` (strictly scoped by
    `allowed_path_predicate` when supplied).
    """
    rgb_img = ImageOps.exif_transpose(pil_img)
    if rgb_img.mode != "RGB":
        rgb_img = rgb_img.convert("RGB")
    img_w, img_h = rgb_img.size
    max_edge = max(img_w, img_h)
    if max_edge > 1600:
        scale = 1600.0 / float(max_edge)
        rgb_img = rgb_img.resize(
            (max(1, int(round(img_w * scale))), max(1, int(round(img_h * scale)))),
            Image.Resampling.BICUBIC,
        )
        img_w, img_h = rgb_img.size

    if detector_fn is not None:
        raw_faces = detector_fn(rgb_img) or []
    else:
        detector = YuNetDetector.get_instance(models_dir=models_dir)
        if detector is None:
            raise RuntimeError("YuNet face detector model is not installed.")
        raw_faces = detector.detect(rgb_img) or []

    parsed_faces: list[dict[str, Any]] = []
    for idx, rf in enumerate(raw_faces):
        if not isinstance(rf, dict):
            continue
        conf = float(rf.get("conf", 1.0))
        if "bbox" in rf and isinstance(rf["bbox"], (list, tuple)) and len(rf["bbox"]) == 4:
            bx, by, bw, bh = [float(v) for v in rf["bbox"]]
        else:
            # YuNet pixel coordinates -> normalized [0..1]
            bx = float(rf.get("x", 0.0)) / float(max(1, img_w))
            by = float(rf.get("y", 0.0)) / float(max(1, img_h))
            bw = float(rf.get("w", 0.0)) / float(max(1, img_w))
            bh = float(rf.get("h", 0.0)) / float(max(1, img_h))
        bx = max(0.0, min(1.0, bx))
        by = max(0.0, min(1.0, by))
        bw = max(0.0, min(1.0 - bx, bw))
        bh = max(0.0, min(1.0 - by, bh))
        bbox_norm = [round(bx, 5), round(by, 5), round(bw, 5), round(bh, 5)]

        kps5 = rf.get("kps5")
        parsed_faces.append(
            {
                "face_index": idx,
                "bbox": bbox_norm,
                "conf": round(conf, 4),
                "kps5": kps5,
                "crop_data_url": _encode_face_crop_data_url(rgb_img, bbox_norm, size=112),
            }
        )

    public_faces = [
        {
            "face_index": f["face_index"],
            "bbox": f["bbox"],
            "conf": f["conf"],
            "crop_data_url": f["crop_data_url"],
        }
        for f in parsed_faces
    ]

    if not parsed_faces:
        return {
            "ok": True,
            "needs_face_selection": False,
            "faces": [],
            "matches": [],
            "best_person": None,
            "message": "No face detected in reference photo.",
        }

    if len(parsed_faces) > 1 and face_index is None:
        return {
            "ok": True,
            "needs_face_selection": True,
            "faces": public_faces,
            "matches": [],
            "best_person": None,
        }

    sel_idx = 0 if face_index is None else int(face_index)
    if sel_idx < 0 or sel_idx >= len(parsed_faces):
        raise ValueError(f"face_index {sel_idx} out of range (detected {len(parsed_faces)} faces)")

    sel_face = parsed_faces[sel_idx]
    aligned = align_face_112(rgb_img, tuple(sel_face["bbox"]), sel_face.get("kps5"))

    try:
        if embedder_fn is not None:
            query_vec = _l2_normalize(np.asarray(embedder_fn(aligned), dtype=np.float32))
        else:
            rec = SFaceRecognizer.get_instance(models_dir=models_dir)
            if rec is None:
                raise RuntimeError("SFace face recognition model is not installed.")
            query_vec = _l2_normalize(rec.embed_aligned_rgb(aligned))
    finally:
        if embedder_fn is None:
            release_face_identity_session()

    if query_vec.size == 0 or float(np.linalg.norm(query_vec)) < 1e-6:
        return {
            "ok": True,
            "needs_face_selection": False,
            "selected_face_index": sel_idx,
            "query_crop_data_url": sel_face["crop_data_url"],
            "faces": public_faces,
            "best_person": None,
            "matches": [],
            "total_matches": 0,
        }

    eff_thresh = float(threshold)
    eff_max = max(1, int(max_results))

    # 1. Vectorized prototype match to identify best_person
    best_person: Optional[dict[str, Any]] = None
    person_entries = people_store.get_all_person_prototypes()
    if person_entries:
        proto_vecs: list[np.ndarray] = []
        proto_meta: list[dict[str, Any]] = []
        q_dim = query_vec.shape[0]
        for pe in person_entries:
            for pv in pe["prototypes"]:
                if pv.shape[0] == q_dim:
                    proto_vecs.append(pv)
                    proto_meta.append(pe)
        if proto_vecs:
            proto_mat = np.vstack(proto_vecs).astype(np.float32, copy=False)
            p_sims = proto_mat @ query_vec
            best_idx = int(np.argmax(p_sims))
            best_sim = float(p_sims[best_idx])
            if math.isfinite(best_sim) and best_sim >= eff_thresh:
                bp = proto_meta[best_idx]
                best_person = {
                    "person_id": bp["person_id"],
                    "name": bp["name"],
                    "is_named": bool(bp["is_named"]),
                    "similarity": round(best_sim, 4),
                    "similarity_pct": round(best_sim * 100.0, 1),
                }

    # 2. Vectorized match against all stored face embeddings (+ HashCache fallback for NULL blobs)
    all_faces = people_store.get_all_face_embeddings()
    cache = None
    cand_vecs: list[np.ndarray] = []
    cand_rows: list[dict[str, Any]] = []
    q_dim = query_vec.shape[0]

    for row in all_faces:
        fpath = row["path"]
        if not fpath:
            continue
        if allowed_path_predicate is not None and not allowed_path_predicate(fpath):
            continue
        vec = row["embedding"]
        if vec is None:
            # Fallback to HashCache face_id:v1 for legacy rows with NULL embedding
            try:
                if cache is None:
                    cache = get_hash_cache()
                long_fp = win_long_path(fpath)
                if os.path.isfile(long_fp):
                    st = os.stat(long_fp)
                    raw_c = cache.get(fpath, int(st.st_size), int(st.st_mtime_ns), FACE_ID_CACHE_ALGO)
                    if isinstance(raw_c, str) and raw_c.startswith("["):
                        parsed_c = json.loads(raw_c)
                        for rec_c in parsed_c:
                            if int(rec_c.get("face_index", -1)) == row["face_index"] and rec_c.get("embedding"):
                                v_c = _l2_normalize(np.asarray(rec_c["embedding"], dtype=np.float32))
                                if float(np.linalg.norm(v_c)) > 1e-6:
                                    vec = v_c
                                break
            except Exception:
                vec = None
        if vec is None or vec.shape[0] != q_dim:
            continue
        cand_vecs.append(vec)
        cand_rows.append(row)

    best_by_path: dict[str, dict[str, Any]] = {}
    if cand_vecs:
        cand_mat = np.vstack(cand_vecs).astype(np.float32, copy=False)
        sims = cand_mat @ query_vec
        for i, sim_val in enumerate(sims):
            sim_f = float(sim_val)
            if not math.isfinite(sim_f) or sim_f < eff_thresh:
                continue
            row = cand_rows[i]
            fpath = row["path"]
            norm_k = os.path.normcase(os.path.normpath(fpath))
            prev = best_by_path.get(norm_k)
            if prev is None or sim_f > prev["similarity"]:
                best_by_path[norm_k] = {
                    "path": fpath,
                    "filename": os.path.basename(fpath),
                    "similarity": round(sim_f, 4),
                    "similarity_pct": round(sim_f * 100.0, 1),
                    "matched_person_id": row["person_id"],
                    "matched_person_name": row["name"],
                    "face_bbox": row["bbox"],
                }

    matches = sorted(best_by_path.values(), key=lambda m: m["similarity"], reverse=True)[:eff_max]
    return {
        "ok": True,
        "needs_face_selection": False,
        "selected_face_index": sel_idx,
        "query_crop_data_url": sel_face["crop_data_url"],
        "faces": public_faces,
        "best_person": best_person,
        "matches": matches,
        "total_matches": len(matches),
    }


__all__ = [
    "DEFAULT_FACE_CLUSTER_THRESHOLD",
    "DEFAULT_FACE_MATCH_THRESHOLD",
    "FACE_ID_CACHE_ALGO",
    "MAX_PERSON_PROTOTYPES",
    "MIN_FACE_CONF",
    "MIN_FACE_SIZE_PX",
    "PROTOTYPE_DIVERSITY_SIM",
    "PeopleStore",
    "SFACE_MODEL_FILENAME",
    "SFaceRecognizer",
    "align_face_112",
    "cluster_face_embeddings",
    "compute_multi_prototypes",
    "estimate_similarity_transform_2d",
    "extract_face_embeddings_batch",
    "extract_face_embeddings_for_image",
    "get_face_identity_status",
    "get_people_store",
    "identify_faces_in_photo",
    "is_face_identity_ready",
    "match_known_people_for_files",
    "release_face_identity_session",
    "reverse_search_faces_from_image",
]
