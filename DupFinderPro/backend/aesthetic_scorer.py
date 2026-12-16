"""Glass-Box Prompt-Ensembled Aesthetic Scorer (`aesthetic:v1`) for DupFinder Pro v9.5.0.

Design invariants:
- Zero extra model downloads: computes a single Positive-vs-Negative Aesthetic Axis
  using the active text encoder (CLIP ViT-B/32 512-D or SigLIP 2 768-D) and scores
  cached image embeddings in pure NumPy (< 0.05 ms/photo).
- Graceful degradation: returns `None` / empty dict when the text encoder or image
  embeddings are unavailable.
- Always closes ONNX text encoder sessions in `finally:` and exposes
  `release_aesthetic_cache()` for clean shutdown.
"""

from __future__ import annotations

import base64
import logging
import math
import os
import threading
from typing import Any, Callable, Optional

import numpy as np

from backend.hashing_utils import get_hash_cache
from backend.text_search import ClipTextEncoder, get_text_encoder
from config import MODELS_DIR
from utils.helpers import win_long_path

logger = logging.getLogger(__name__)

AESTHETIC_CACHE_ALGO = "aesthetic:v1"

POSITIVE_AESTHETIC_PROMPTS: tuple[str, ...] = (
    "award-winning photograph, balanced composition, pleasing natural lighting",
    "stunning fine art photography, rich color harmony, sharp subject",
    "editorial portrait, flattering soft light, clean background",
    "dramatic landscape photography, golden hour light, strong depth",
    "professional magazine photo, clean framing, vivid detail",
    "memorable candid photograph, expressive moment, clear focus",
)

NEGATIVE_AESTHETIC_PROMPTS: tuple[str, ...] = (
    "accidental blurry snapshot, messy cluttered background",
    "poorly composed photo, harsh flat direct flash, awkward crop",
    "low quality amateur snapshot, tilted horizon, distracting objects",
    "boring washed out photo, bad lighting, uninteresting framing",
    "out of focus dark snapshot, noisy grainy image",
    "screenshot or cluttered random photo with no clear subject",
)

_AXIS_LOCK = threading.Lock()
_AXIS_CACHE: dict[tuple[str, str], np.ndarray] = {}
_NPZ_HEAD_CACHE: dict[tuple[str, str], Optional[dict[str, Any]]] = {}


def load_aesthetic_npz_head(
    encoder_id: str = "clip-vit-b32-text-int8",
    models_dir: str = MODELS_DIR,
    head_path: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Loads an optional trained `.npz` linear or 2-layer MLP aesthetic head (allow_pickle=False).

    Supported formats:
    - Linear head: `weights` (shape `(D,)`), optional `bias` (scalar), `scale` (default 10.0), `offset` (default 0.0)
    - 2-layer MLP head: `w1` (`(D, H)`), `b1` (`(H,)`), `w2` (`(H,)`), optional `b2`, `scale`, `offset`
    """
    enc_key = str(encoder_id or "clip-vit-b32-text-int8").strip()
    abs_dir = os.path.normcase(os.path.abspath(models_dir or ""))
    cache_key = (enc_key, head_path or abs_dir)

    if head_path is None:
        with _AXIS_LOCK:
            if cache_key in _NPZ_HEAD_CACHE:
                return _NPZ_HEAD_CACHE[cache_key]

    candidates: list[str] = []
    if head_path:
        candidates.append(head_path)
    elif models_dir:
        safe_enc = enc_key.replace("/", "_").replace("\\", "_")
        candidates.append(os.path.join(models_dir, f"aesthetic_head_{safe_enc}.npz"))
        candidates.append(os.path.join(models_dir, "aesthetic_head.npz"))

    loaded: Optional[dict[str, Any]] = None
    for cand in candidates:
        lp = win_long_path(cand)
        if not os.path.isfile(lp):
            continue
        try:
            with np.load(lp, allow_pickle=False) as npz:
                keys = set(npz.files)
                scale = float(npz["scale"].ravel()[0]) if "scale" in keys else 10.0
                offset = float(npz["offset"].ravel()[0]) if "offset" in keys else 0.0
                if {"w1", "b1", "w2"}.issubset(keys):
                    w1 = np.asarray(npz["w1"], dtype=np.float32)
                    b1 = np.asarray(npz["b1"], dtype=np.float32).ravel()
                    w2 = np.asarray(npz["w2"], dtype=np.float32).ravel()
                    b2 = float(npz["b2"].ravel()[0]) if "b2" in keys else 0.0
                    if w1.ndim == 2 and w1.shape[1] == b1.shape[0] == w2.shape[0]:
                        loaded = {
                            "kind": "mlp",
                            "dim": int(w1.shape[0]),
                            "w1": w1,
                            "b1": b1,
                            "w2": w2,
                            "b2": b2,
                            "scale": scale,
                            "offset": offset,
                            "path": cand,
                        }
                        break
                elif "weights" in keys:
                    w = np.asarray(npz["weights"], dtype=np.float32).ravel()
                    b = float(npz["bias"].ravel()[0]) if "bias" in keys else 0.0
                    if w.size > 0:
                        loaded = {
                            "kind": "linear",
                            "dim": int(w.size),
                            "weights": w,
                            "bias": b,
                            "scale": scale,
                            "offset": offset,
                            "path": cand,
                        }
                        break
        except Exception as e:
            logger.debug("Ignoring invalid aesthetic .npz head %s: %s", cand, e)

    if head_path is None:
        with _AXIS_LOCK:
            _NPZ_HEAD_CACHE[cache_key] = loaded
    return loaded


def score_embedding_with_npz_head(img_vec: np.ndarray, head: dict[str, Any]) -> float:
    """Scores an L2-normalized image embedding using a loaded `.npz` linear or MLP aesthetic head."""
    v = _l2_normalize(img_vec)
    expected_dim = int(head.get("dim") or 0)
    if v.size == 0 or expected_dim <= 0 or v.shape[0] != expected_dim:
        return 50.0
    if head.get("kind") == "mlp":
        hidden = np.maximum(0.0, v @ head["w1"] + head["b1"])
        raw = float(np.dot(hidden, head["w2"]) + float(head.get("b2", 0.0)))
    else:
        raw = float(np.dot(v, head["weights"]) + float(head.get("bias", 0.0)))
    if not math.isfinite(raw):
        return 50.0
    scaled = raw * float(head.get("scale", 10.0)) + float(head.get("offset", 0.0))
    return round(max(0.0, min(100.0, scaled)), 1)


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).ravel()
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12 and math.isfinite(norm):
        return (arr / norm).astype(np.float32)
    return np.zeros_like(arr, dtype=np.float32)


def compute_aesthetic_axis(
    encoder_id: str = "clip-vit-b32-text-int8",
    models_dir: str = MODELS_DIR,
    encode_fn: Optional[Callable[[str], np.ndarray]] = None,
) -> Optional[np.ndarray]:
    """Computes (and caches) the L2-normalized Positive-vs-Negative Aesthetic Axis."""
    enc_key = str(encoder_id or "clip-vit-b32-text-int8").strip()
    cache_key = (enc_key, os.path.normcase(os.path.abspath(models_dir or "")))

    if encode_fn is None:
        with _AXIS_LOCK:
            cached = _AXIS_CACHE.get(cache_key)
            if cached is not None:
                return cached

    pos_vecs: list[np.ndarray] = []
    neg_vecs: list[np.ndarray] = []

    if encode_fn is not None:
        for p in POSITIVE_AESTHETIC_PROMPTS:
            pos_vecs.append(_l2_normalize(np.asarray(encode_fn(p), dtype=np.float32)))
        for p in NEGATIVE_AESTHETIC_PROMPTS:
            neg_vecs.append(_l2_normalize(np.asarray(encode_fn(p), dtype=np.float32)))
    else:
        try:
            encoder = get_text_encoder(enc_key, models_dir=models_dir)
        except Exception as e:
            logger.debug("Aesthetic axis encoder unavailable (%s): %s", enc_key, e)
            return None
        if not encoder.is_ready():
            return None
        try:
            run_fn = getattr(encoder, "_run_text", None)
            if callable(run_fn):
                for p in POSITIVE_AESTHETIC_PROMPTS:
                    pos_vecs.append(_l2_normalize(np.asarray(run_fn(p), dtype=np.float32)))
                for p in NEGATIVE_AESTHETIC_PROMPTS:
                    neg_vecs.append(_l2_normalize(np.asarray(run_fn(p), dtype=np.float32)))
            else:
                for p in POSITIVE_AESTHETIC_PROMPTS:
                    pos_vecs.append(_l2_normalize(np.asarray(encoder.encode_query(p), dtype=np.float32)))
                for p in NEGATIVE_AESTHETIC_PROMPTS:
                    neg_vecs.append(_l2_normalize(np.asarray(encoder.encode_query(p), dtype=np.float32)))
        except Exception as e:
            logger.debug("Failed to build aesthetic axis with %s: %s", enc_key, e)
            return None
        finally:
            try:
                encoder.close()
            except Exception:
                pass

    if not pos_vecs or not neg_vecs:
        return None
    pos_mean = np.mean(np.stack(pos_vecs, axis=0), axis=0).astype(np.float32)
    neg_mean = np.mean(np.stack(neg_vecs, axis=0), axis=0).astype(np.float32)
    axis = _l2_normalize(pos_mean - neg_mean)
    if axis.size == 0 or float(np.linalg.norm(axis)) < 1e-6:
        return None

    if encode_fn is None:
        with _AXIS_LOCK:
            _AXIS_CACHE[cache_key] = axis
    return axis


def score_embedding_aesthetic(img_vec: np.ndarray, axis: np.ndarray) -> float:
    """Maps cosine projection onto the aesthetic axis to a smooth [0.0, 100.0] score."""
    v = _l2_normalize(img_vec)
    a = _l2_normalize(axis)
    if v.size == 0 or a.size == 0 or v.shape[0] != a.shape[0]:
        return 50.0
    proj = float(np.dot(v, a))
    if not math.isfinite(proj):
        return 50.0
    z = max(-40.0, min(40.0, -18.0 * proj))
    score = 100.0 / (1.0 + math.exp(z))
    return round(max(0.0, min(100.0, score)), 1)


def score_embeddings_batch(embeddings: np.ndarray, axis: np.ndarray) -> np.ndarray:
    """Vectorized `(N, D) @ (D,)` aesthetic scoring in pure NumPy."""
    mat = np.asarray(embeddings, dtype=np.float32)
    if mat.ndim == 1:
        mat = mat.reshape(1, -1)
    a = _l2_normalize(axis)
    n = int(mat.shape[0])
    if n == 0:
        return np.zeros((0,), dtype=np.float32)
    if mat.ndim != 2 or a.size == 0 or mat.shape[1] != a.shape[0]:
        return np.full((n,), 50.0, dtype=np.float32)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    normed = np.divide(mat, np.where(norms > 1e-12, norms, 1.0)).astype(np.float32)
    projs = normed @ a
    z = np.clip(-18.0 * projs, -40.0, 40.0)
    scores = 100.0 / (1.0 + np.exp(z))
    return np.round(np.clip(scores, 0.0, 100.0), 1).astype(np.float32)


def _decode_cached_embedding(raw_val: Any) -> Optional[np.ndarray]:
    if not isinstance(raw_val, str) or "|" not in raw_val:
        return None
    try:
        _, b64_part = raw_val.split("|", 1)
        raw = base64.b64decode(b64_part.encode("ascii"))
        vec = np.frombuffer(raw, dtype=np.float16).astype(np.float32)
        if vec.size > 0 and float(np.linalg.norm(vec)) > 1e-12:
            return _l2_normalize(vec)
    except Exception:
        return None
    return None


def score_photos_aesthetic(
    metas: list[dict[str, Any]],
    embeddings_by_path: Optional[dict[str, np.ndarray]] = None,
    encoder_id: str = "clip-vit-b32-text-int8",
    models_dir: str = MODELS_DIR,
    use_cache: bool = True,
    encode_fn: Optional[Callable[[str], np.ndarray]] = None,
) -> dict[str, float]:
    """Batch-scores photos using cached `aesthetic:v1` values or cached/supplied embeddings."""
    if not metas:
        return {}

    cache = get_hash_cache() if use_cache else None
    key_info: list[tuple[str, int, int]] = []
    for m in metas:
        p = str(m.get("path") or "").strip()
        if not p:
            continue
        sz = int(m.get("size") or 0)
        mt_ns = int(m.get("mtime_ns") or 0)
        if sz <= 0 or mt_ns <= 0:
            try:
                st = os.stat(win_long_path(p))
                sz = int(st.st_size)
                mt_ns = int(st.st_mtime_ns)
            except OSError:
                sz, mt_ns = 0, 0
        key_info.append((p, sz, mt_ns))

    scores_out: dict[str, float] = {}
    misses: list[tuple[str, int, int]] = []

    if cache is not None:
        valid_keys = [(p, sz, mt) for p, sz, mt in key_info if sz > 0 and mt > 0]
        cached_map = cache.get_many(AESTHETIC_CACHE_ALGO, valid_keys) if valid_keys else {}
        for p, sz, mt in key_info:
            raw_s = cached_map.get((p, sz, mt)) if (sz > 0 and mt > 0) else None
            if raw_s is not None:
                try:
                    val = float(raw_s)
                    if math.isfinite(val):
                        scores_out[p] = round(max(0.0, min(100.0, val)), 1)
                        continue
                except (ValueError, TypeError):
                    pass
            misses.append((p, sz, mt))
    else:
        misses = list(key_info)

    if not misses:
        return scores_out

    npz_head = (
        load_aesthetic_npz_head(encoder_id=encoder_id, models_dir=models_dir)
        if encode_fn is None
        else None
    )
    axis: Optional[np.ndarray] = None
    if npz_head is None:
        axis = compute_aesthetic_axis(
            encoder_id=encoder_id,
            models_dir=models_dir,
            encode_fn=encode_fn,
        )
        if axis is None:
            return scores_out
    expected_dim = int(npz_head["dim"]) if npz_head is not None else int(axis.shape[0])  # type: ignore[union-attr]

    # Resolve embeddings for cache misses from supplied dict or HashCache CLIP vision cache
    cached_clip_map: dict[tuple[str, int, int], str] = {}
    need_clip_lookup = [
        (p, sz, mt)
        for p, sz, mt in misses
        if (embeddings_by_path is None or p not in embeddings_by_path) and sz > 0 and mt > 0
    ]
    if cache is not None and need_clip_lookup:
        clip_algo = f"embed:onnx:{ClipTextEncoder.paired_vision_model}"
        cached_clip_map = cache.get_many(clip_algo, need_clip_lookup)

    to_write: list[tuple[str, int, int, str, str]] = []
    for p, sz, mt in misses:
        vec: Optional[np.ndarray] = None
        if embeddings_by_path is not None and p in embeddings_by_path:
            vec = np.asarray(embeddings_by_path[p], dtype=np.float32)
        elif (p, sz, mt) in cached_clip_map:
            vec = _decode_cached_embedding(cached_clip_map[(p, sz, mt)])
        if vec is None or vec.size != expected_dim:
            continue
        sc = (
            score_embedding_with_npz_head(vec, npz_head)
            if npz_head is not None
            else score_embedding_aesthetic(vec, axis)  # type: ignore[arg-type]
        )
        scores_out[p] = sc
        if cache is not None and sz > 0 and mt > 0:
            to_write.append((p, sz, mt, AESTHETIC_CACHE_ALGO, f"{sc:.1f}"))

    if cache is not None and to_write:
        try:
            cache.set_many(to_write)
        except Exception as e:
            logger.debug("Failed to persist aesthetic:v1 cache batch: %s", e)

    return scores_out


def release_aesthetic_cache() -> None:
    """Clears cached aesthetic axis vectors and optional .npz heads to free RAM on shutdown."""
    with _AXIS_LOCK:
        _AXIS_CACHE.clear()
        _NPZ_HEAD_CACHE.clear()


__all__ = [
    "AESTHETIC_CACHE_ALGO",
    "NEGATIVE_AESTHETIC_PROMPTS",
    "POSITIVE_AESTHETIC_PROMPTS",
    "compute_aesthetic_axis",
    "load_aesthetic_npz_head",
    "release_aesthetic_cache",
    "score_embedding_aesthetic",
    "score_embedding_with_npz_head",
    "score_embeddings_batch",
    "score_photos_aesthetic",
]
