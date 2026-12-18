"""Personal Taste Model ("Cull like Me") for DupFinder Pro v9.6.0.

100% pure-NumPy, local-only Dual-Form L2-Regularized Ridge Classifier with
5-Fold Stratified Cross-Validation, block-balanced visual + metadata features,
sigmoid calibration to [0..100], Glass-Box top traits, and model-isolated
`allow_pickle=False` `.npz` persistence.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
import uuid
from typing import Any, Optional

import numpy as np

from config import APP_DIR
from utils.helpers import win_long_path

logger = logging.getLogger(__name__)

MIN_SAMPLES_PER_CLASS = 15
ALPHA_VISUAL = 0.80
ALPHA_META = 0.20
RIDGE_LAMBDAS: tuple[float, ...] = (0.1, 1.0, 5.0, 20.0)

META_FEATURE_NAMES: tuple[str, ...] = (
    "sharpness",
    "focal_35mm",
    "aperture",
    "exposure_balanced",
    "exposure_backlit",
    "exposure_overexposed",
    "exposure_underexposed",
    "any_smile",
    "any_eye_contact",
    "is_blink",
)

_TASTE_LOCK = threading.Lock()
_TASTE_CACHE: dict[tuple[str, str], dict[str, Any]] = {}


def _safe_model_key(model_id: Optional[str]) -> str:
    raw = str(model_id or "clip-vit-b32").strip().lower()
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", raw).strip("_")
    return cleaned or "clip-vit-b32"


def get_personal_taste_path(
    model_id: str = "clip-vit-b32",
    app_dir: str = APP_DIR,
) -> str:
    """Returns the model-isolated `.npz` file path for the Personal Taste Model."""
    safe_id = _safe_model_key(model_id)
    return os.path.join(app_dir, f"personal_taste_{safe_id}.npz")


def _extract_meta_vector(item: dict[str, Any]) -> np.ndarray:
    """Extracts the 10-element metadata feature vector for one media item."""
    raw_sharp = item.get("sharpness")
    sharp_val = (
        math.log1p(max(0.0, float(raw_sharp)))
        if isinstance(raw_sharp, (int, float)) and not isinstance(raw_sharp, bool) and math.isfinite(float(raw_sharp))
        else 0.0
    )
    raw_focal = item.get("focal_35mm")
    focal_val = (
        float(raw_focal)
        if isinstance(raw_focal, (int, float)) and not isinstance(raw_focal, bool) and math.isfinite(float(raw_focal))
        else 0.0
    )
    raw_ap = item.get("aperture")
    ap_val = (
        float(raw_ap)
        if isinstance(raw_ap, (int, float)) and not isinstance(raw_ap, bool) and math.isfinite(float(raw_ap))
        else 0.0
    )
    exp = str(item.get("exposure_status") or "").strip().lower()
    return np.array(
        [
            sharp_val,
            focal_val,
            ap_val,
            1.0 if exp == "balanced" else 0.0,
            1.0 if exp == "backlit" else 0.0,
            1.0 if exp == "overexposed" else 0.0,
            1.0 if exp == "underexposed" else 0.0,
            1.0 if bool(item.get("any_smile")) else 0.0,
            1.0 if bool(item.get("any_eye_contact")) else 0.0,
            1.0 if bool(item.get("is_blink")) else 0.0,
        ],
        dtype=np.float32,
    )


def _l2_normalize_rows(mat: np.ndarray) -> np.ndarray:
    arr = np.asarray(mat, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[np.newaxis, :]
    if arr.size == 0:
        return arr
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    safe = np.where(norms > 1e-12, norms, 1.0)
    return (arr / safe).astype(np.float32)


def _scale_meta_block(
    meta_mat: np.ndarray,
    meta_mean: np.ndarray,
    meta_std: np.ndarray,
) -> np.ndarray:
    z = (meta_mat.astype(np.float32) - meta_mean.astype(np.float32)) / meta_std.astype(np.float32)
    z = np.clip(z, -4.0, 4.0)
    return _l2_normalize_rows(z) * np.float32(ALPHA_META)


def _fit_dual_ridge(
    x_train: np.ndarray,
    y_signed: np.ndarray,
    lam: float,
) -> tuple[np.ndarray, float]:
    """Solves dual-form L2-regularized Ridge `(K + lam*I) alpha = y_signed` (O(N^3), N << D)."""
    n = int(x_train.shape[0])
    x64 = np.asarray(x_train, dtype=np.float64)
    y64 = np.asarray(y_signed, dtype=np.float64).ravel()
    x_aug = np.hstack([x64, np.ones((n, 1), dtype=np.float64)])
    gram = x_aug @ x_aug.T
    gram[np.diag_indices(n)] += float(lam)
    try:
        alpha = np.linalg.solve(gram, y64)
    except np.linalg.LinAlgError:
        alpha, *_ = np.linalg.lstsq(gram, y64, rcond=None)
    w_aug = x_aug.T @ alpha
    w = w_aug[:-1].astype(np.float32)
    bias = float(w_aug[-1])
    return w, bias


def _stratified_k_folds(y: np.ndarray, k: int = 5) -> list[tuple[np.ndarray, np.ndarray]]:
    """Deterministic stratified K-fold splitter (pure NumPy)."""
    rng = np.random.default_rng(42)
    pos_idx = np.flatnonzero(y > 0)
    neg_idx = np.flatnonzero(y <= 0)
    rng.shuffle(pos_idx)
    rng.shuffle(neg_idx)

    pos_splits = np.array_split(pos_idx, k)
    neg_splits = np.array_split(neg_idx, k)

    folds: list[tuple[np.ndarray, np.ndarray]] = []
    for fold_i in range(k):
        val_idx = np.concatenate([pos_splits[fold_i], neg_splits[fold_i]])
        train_parts = [
            arr
            for j in range(k)
            if j != fold_i
            for arr in (pos_splits[j], neg_splits[j])
            if arr.size > 0
        ]
        train_idx = np.concatenate(train_parts) if train_parts else np.array([], dtype=np.int64)
        folds.append((train_idx, val_idx))
    return folds


def _extract_top_traits(w_meta: np.ndarray, max_traits: int = 5) -> list[str]:
    """Converts learned metadata primal weights into concise Glass-Box human traits."""
    w = np.asarray(w_meta, dtype=np.float32).ravel()
    if w.size < len(META_FEATURE_NAMES):
        return []

    trait_rules: list[tuple[int, str, Optional[str]]] = [
        (0, "Prefers: High Sharpness", "Prefers: Soft / Dreamy Focus"),
        (1, "Prefers: Telephoto", "Prefers: Wide Angle"),
        (2, "Prefers: Deep Depth of Field", "Prefers: Wide Aperture (Shallow DOF)"),
        (3, "Prefers: Balanced Exposure", None),
        (4, "Prefers: Backlit", "Avoids: Backlit"),
        (5, "Prefers: High-Key / Bright", "Avoids: Overexposed"),
        (6, "Prefers: Low-Key / Moody", "Avoids: Underexposed"),
        (7, "Prefers: Smiling", "Prefers: Serious Expressions"),
        (8, "Prefers: Eye Contact", "Prefers: Candid / Looking Away"),
        (9, "Tolerates: Closed Eyes", "Avoids: Blinks"),
    ]

    scored: list[tuple[float, str]] = []
    for idx, pos_label, neg_label in trait_rules:
        val = float(w[idx])
        if not math.isfinite(val) or abs(val) < 0.02:
            continue
        label = pos_label if val > 0.0 else neg_label
        if label:
            scored.append((abs(val), label))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [lbl for _, lbl in scored[:max_traits]]


def _calibrate_scores_array(
    raw_scores: np.ndarray,
    score_scale: float,
    score_shift: float,
) -> np.ndarray:
    z = np.clip(-float(score_scale) * (raw_scores.astype(np.float64) - float(score_shift)), -40.0, 40.0)
    probs = 100.0 / (1.0 + np.exp(z))
    return np.round(np.clip(probs, 0.0, 100.0), 1).astype(np.float32)


def _save_taste_model_npz(path: str, model_data: dict[str, Any]) -> None:
    meta_payload = {
        "model_id": str(model_data["model_id"]),
        "visual_dim": int(model_data["visual_dim"]),
        "sample_count": int(model_data["sample_count"]),
        "pos_count": int(model_data["pos_count"]),
        "neg_count": int(model_data["neg_count"]),
        "best_lambda": float(model_data["best_lambda"]),
        "cv_accuracy": float(model_data["cv_accuracy"]),
        "top_traits": list(model_data["top_traits"]),
        "trained_at": float(model_data["trained_at"]),
        "used_background_fallback": bool(model_data["used_background_fallback"]),
    }
    meta_bytes = np.frombuffer(
        json.dumps(meta_payload, separators=(",", ":")).encode("utf-8"),
        dtype=np.uint8,
    )

    parent = os.path.dirname(path)
    if parent:
        os.makedirs(win_long_path(parent), exist_ok=True)
    tmp_path = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    lp_tmp = win_long_path(tmp_path)
    lp_dst = win_long_path(path)
    try:
        with open(lp_tmp, "wb") as fh:
            np.savez(
                fh,
                w_visual=np.asarray(model_data["w_visual"], dtype=np.float32),
                w_meta=np.asarray(model_data["w_meta"], dtype=np.float32),
                bias=np.array([float(model_data["bias"])], dtype=np.float32),
                meta_mean=np.asarray(model_data["meta_mean"], dtype=np.float32),
                meta_std=np.asarray(model_data["meta_std"], dtype=np.float32),
                score_scale=np.array([float(model_data["score_scale"])], dtype=np.float32),
                score_shift=np.array([float(model_data["score_shift"])], dtype=np.float32),
                meta_json=meta_bytes,
            )
        os.replace(lp_tmp, lp_dst)
    except Exception:
        try:
            if os.path.exists(lp_tmp):
                os.remove(lp_tmp)
        except OSError:
            pass
        raise


def load_personal_taste_model(
    model_id: str = "clip-vit-b32",
    app_dir: str = APP_DIR,
) -> Optional[dict[str, Any]]:
    """Loads the trained Personal Taste Model strictly with `allow_pickle=False`."""
    safe_id = _safe_model_key(model_id)
    path = get_personal_taste_path(model_id=safe_id, app_dir=app_dir)
    cache_key = (safe_id, os.path.normcase(os.path.abspath(app_dir or "")))

    with _TASTE_LOCK:
        cached = _TASTE_CACHE.get(cache_key)
        if cached is not None:
            return cached

    lp_path = win_long_path(path)
    if not os.path.isfile(lp_path):
        return None

    try:
        with open(lp_path, "rb") as fh:
            with np.load(fh, allow_pickle=False) as npz:
                w_visual = np.asarray(npz["w_visual"], dtype=np.float32).ravel()
                w_meta = np.asarray(npz["w_meta"], dtype=np.float32).ravel()
                bias = float(np.asarray(npz["bias"], dtype=np.float32).ravel()[0])
                meta_mean = np.asarray(npz["meta_mean"], dtype=np.float32).ravel()
                meta_std = np.asarray(npz["meta_std"], dtype=np.float32).ravel()
                score_scale = float(np.asarray(npz["score_scale"], dtype=np.float32).ravel()[0])
                score_shift = float(np.asarray(npz["score_shift"], dtype=np.float32).ravel()[0])
                meta_bytes = np.asarray(npz["meta_json"], dtype=np.uint8).tobytes()
                meta = json.loads(meta_bytes.decode("utf-8"))
    except Exception as e:
        logger.warning("Failed to load personal taste model %s: %s", path, e)
        return None

    model_data: dict[str, Any] = {
        "model_id": str(meta.get("model_id") or model_id),
        "visual_dim": int(meta.get("visual_dim") or w_visual.shape[0]),
        "sample_count": int(meta.get("sample_count") or 0),
        "pos_count": int(meta.get("pos_count") or 0),
        "neg_count": int(meta.get("neg_count") or 0),
        "best_lambda": float(meta.get("best_lambda") or 1.0),
        "cv_accuracy": float(meta.get("cv_accuracy") or 0.0),
        "top_traits": list(meta.get("top_traits") or []),
        "trained_at": float(meta.get("trained_at") or 0.0),
        "used_background_fallback": bool(meta.get("used_background_fallback", False)),
        "w_visual": w_visual,
        "w_meta": w_meta,
        "bias": bias,
        "meta_mean": meta_mean,
        "meta_std": meta_std,
        "score_scale": score_scale,
        "score_shift": score_shift,
    }
    with _TASTE_LOCK:
        _TASTE_CACHE[cache_key] = model_data
    return model_data


def get_personal_taste_status(
    model_id: str = "clip-vit-b32",
    app_dir: str = APP_DIR,
) -> dict[str, Any]:
    """Returns JSON-serializable status metadata for the Personal Taste Model."""
    mdl = load_personal_taste_model(model_id=model_id, app_dir=app_dir)
    if mdl is None:
        return {
            "trained": False,
            "model_id": str(model_id or "clip-vit-b32"),
            "sample_count": 0,
            "pos_count": 0,
            "neg_count": 0,
            "cv_accuracy": 0.0,
            "top_traits": [],
            "trained_at": 0.0,
            "used_background_fallback": False,
        }
    return {
        "trained": True,
        "model_id": str(mdl["model_id"]),
        "sample_count": int(mdl["sample_count"]),
        "pos_count": int(mdl["pos_count"]),
        "neg_count": int(mdl["neg_count"]),
        "cv_accuracy": round(float(mdl["cv_accuracy"]), 4),
        "top_traits": list(mdl["top_traits"]),
        "trained_at": float(mdl["trained_at"]),
        "used_background_fallback": bool(mdl["used_background_fallback"]),
    }


def _classify_training_labels(
    items: list[dict[str, Any]],
    *,
    album_paths: Optional[set[str]] = None,
    catalog_signals: Optional[dict[str, dict[str, Any]]] = None,
    use_unrated_background: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """Partitions items into positive and negative training sets (100% local, read-only)."""
    norm_albums = {
        os.path.normcase(os.path.normpath(p))
        for p in (album_paths or set())
        if isinstance(p, str) and p.strip()
    }
    cat_map = catalog_signals or {}

    positives: list[dict[str, Any]] = []
    negatives: list[dict[str, Any]] = []
    unrated: list[dict[str, Any]] = []

    for it in items:
        cpath = str(it.get("canonical_path") or it.get("path") or "")
        nk = os.path.normcase(os.path.normpath(cpath)) if cpath else ""
        cat = cat_map.get(nk) or {}

        xmp_r = it.get("xmp_rating")
        xmp_rating = int(xmp_r) if isinstance(xmp_r, (int, float)) and not isinstance(xmp_r, bool) else None
        cat_pick = int(cat.get("pick") or it.get("catalog_pick") or it.get("pick") or 0)
        cat_rating = int(cat.get("rating") or it.get("catalog_rating") or 0)
        cat_rejected = bool(cat.get("rejected") or it.get("catalog_rejected"))
        is_pub = bool(cat.get("is_published") or it.get("is_published"))
        s_mark = str(it.get("survey_mark") or "").strip().lower()

        is_pos = (
            s_mark == "winner"
            or (xmp_rating is not None and xmp_rating >= 4)
            or cat_pick == 1
            or cat_rating >= 4
            or is_pub
            or (nk in norm_albums)
        )
        is_neg = (
            s_mark == "loser"
            or cat_rejected
            or cat_pick == -1
            or (xmp_rating is not None and xmp_rating in (-1, 1))
        )

        if is_pos and not is_neg:
            positives.append(it)
        elif is_neg and not is_pos:
            negatives.append(it)
        elif not is_pos and not is_neg:
            unrated.append(it)

    used_background_fallback = False
    if use_unrated_background and len(negatives) < MIN_SAMPLES_PER_CLASS and unrated:
        target_neg = min(max(30, 2 * len(positives)), len(negatives) + len(unrated))
        needed = max(0, target_neg - len(negatives))
        if needed > 0:
            # Prefer blinks, clutter, and lowest-sharpness unrated photos as background negatives
            def _bg_priority(item: dict[str, Any]) -> tuple[int, int, float]:
                blink_rank = 0 if bool(item.get("is_blink")) else 1
                clutter_rank = 0 if str(item.get("clutter_type") or "").strip() else 1
                raw_sh = item.get("sharpness")
                sh = (
                    float(raw_sh)
                    if isinstance(raw_sh, (int, float)) and not isinstance(raw_sh, bool) and math.isfinite(float(raw_sh))
                    else float("inf")
                )
                return (blink_rank, clutter_rank, sh)

            unrated_sorted = sorted(unrated, key=_bg_priority)
            negatives.extend(unrated_sorted[:needed])
            used_background_fallback = True

    return positives, negatives, used_background_fallback


def train_personal_taste_model(
    library_store: Any,
    *,
    model_id: str = "clip-vit-b32",
    album_ids: Optional[list[int]] = None,
    use_unrated_background: bool = True,
    catalog_signals: Optional[dict[str, dict[str, Any]]] = None,
    app_dir: str = APP_DIR,
) -> dict[str, Any]:
    """Trains and persists the model-isolated Personal Taste Model from local library signals."""
    vec_index = library_store.get_vector_index(model_id)
    vec_ids, vec_mat = vec_index.load_all()
    if not vec_ids or vec_mat.ndim != 2 or vec_mat.shape[0] == 0:
        raise ValueError(
            f"No semantic embeddings found for model '{model_id}'. Run Library Sync with CLIP/SigLIP 2 first."
        )

    vec_row_by_id: dict[int, int] = {int(mid): idx for idx, mid in enumerate(vec_ids)}
    all_items = library_store.list_all_items_for_taste()
    eligible_items = [it for it in all_items if int(it["id"]) in vec_row_by_id]

    album_paths: set[str] = set()
    if album_ids:
        album_paths = library_store.get_collection_paths([int(cid) for cid in album_ids])

    positives, negatives, used_bg = _classify_training_labels(
        eligible_items,
        album_paths=album_paths,
        catalog_signals=catalog_signals,
        use_unrated_background=use_unrated_background,
    )

    if len(positives) < MIN_SAMPLES_PER_CLASS or len(negatives) < MIN_SAMPLES_PER_CLASS:
        raise ValueError(
            f"Insufficient labeled photos to train Personal Taste Model: "
            f"found {len(positives)} positive(s) and {len(negatives)} negative(s); "
            f"at least {MIN_SAMPLES_PER_CLASS} positives and {MIN_SAMPLES_PER_CLASS} negatives are required."
        )

    train_items = [*positives, *negatives]
    y = np.array([1] * len(positives) + [0] * len(negatives), dtype=np.int32)
    y_signed = np.where(y > 0, 1.0, -1.0).astype(np.float64)

    row_indices = np.array([vec_row_by_id[int(it["id"])] for it in train_items], dtype=np.int64)
    vis_raw = np.asarray(vec_mat[row_indices], dtype=np.float32)
    vis_block = _l2_normalize_rows(vis_raw) * np.float32(ALPHA_VISUAL)
    meta_raw = np.stack([_extract_meta_vector(it) for it in train_items], axis=0).astype(np.float32)

    folds = _stratified_k_folds(y, k=5)
    best_lam = RIDGE_LAMBDAS[1]
    best_cv = -1.0

    for lam in RIDGE_LAMBDAS:
        correct = 0
        total_val = 0
        for tr_idx, va_idx in folds:
            if tr_idx.size == 0 or va_idx.size == 0:
                continue
            m_tr = meta_raw[tr_idx]
            m_mean = np.mean(m_tr, axis=0).astype(np.float32)
            m_std_raw = np.std(m_tr, axis=0).astype(np.float32)
            m_std = np.where(m_std_raw > 1e-6, m_std_raw, 1.0).astype(np.float32)

            x_tr = np.hstack([vis_block[tr_idx], _scale_meta_block(m_tr, m_mean, m_std)])
            x_va = np.hstack([vis_block[va_idx], _scale_meta_block(meta_raw[va_idx], m_mean, m_std)])

            w_fold, b_fold = _fit_dual_ridge(x_tr, y_signed[tr_idx], lam)
            preds = (x_va @ w_fold + b_fold) >= 0.0
            correct += int(np.sum(preds == (y[va_idx] > 0)))
            total_val += int(va_idx.size)

        acc = float(correct) / float(max(1, total_val))
        if acc > best_cv:
            best_cv = acc
            best_lam = float(lam)

    # Refit on all training samples with best_lam
    meta_mean = np.mean(meta_raw, axis=0).astype(np.float32)
    meta_std_raw = np.std(meta_raw, axis=0).astype(np.float32)
    meta_std = np.where(meta_std_raw > 1e-6, meta_std_raw, 1.0).astype(np.float32)
    meta_block = _scale_meta_block(meta_raw, meta_mean, meta_std)
    x_full = np.hstack([vis_block, meta_block])

    w_full, bias = _fit_dual_ridge(x_full, y_signed, best_lam)
    vis_dim = int(vis_block.shape[1])
    w_visual = w_full[:vis_dim].astype(np.float32)
    w_meta = w_full[vis_dim:].astype(np.float32)

    raw_train_scores = (vis_block @ w_visual) + (meta_block @ w_meta) + float(bias)
    raw_std = float(np.std(raw_train_scores))
    score_scale = max(1.0, min(20.0, 2.5 / max(raw_std, 0.15)))
    score_shift = 0.0

    top_traits = _extract_top_traits(w_meta, max_traits=5)
    trained_at = time.time()

    model_data: dict[str, Any] = {
        "model_id": str(model_id or "clip-vit-b32"),
        "visual_dim": vis_dim,
        "sample_count": len(train_items),
        "pos_count": len(positives),
        "neg_count": len(negatives),
        "best_lambda": float(best_lam),
        "cv_accuracy": round(float(max(0.0, min(1.0, best_cv))), 4),
        "top_traits": top_traits,
        "trained_at": trained_at,
        "used_background_fallback": bool(used_bg),
        "w_visual": w_visual,
        "w_meta": w_meta,
        "bias": float(bias),
        "meta_mean": meta_mean,
        "meta_std": meta_std,
        "score_scale": float(score_scale),
        "score_shift": float(score_shift),
    }

    out_path = get_personal_taste_path(model_id=model_id, app_dir=app_dir)
    _save_taste_model_npz(out_path, model_data)

    safe_id = _safe_model_key(model_id)
    cache_key = (safe_id, os.path.normcase(os.path.abspath(app_dir or "")))
    with _TASTE_LOCK:
        _TASTE_CACHE[cache_key] = model_data

    return get_personal_taste_status(model_id=model_id, app_dir=app_dir)


def score_single_embedding_taste(
    img_vec: np.ndarray,
    item_meta: dict[str, Any],
    model_data: dict[str, Any],
) -> Optional[float]:
    """Scores a single photo embedding + metadata dict in [0.0, 100.0] using `model_data`."""
    w_vis = np.asarray(model_data["w_visual"], dtype=np.float32).ravel()
    w_meta = np.asarray(model_data["w_meta"], dtype=np.float32).ravel()
    vec = np.asarray(img_vec, dtype=np.float32).ravel()
    if vec.size == 0 or vec.shape[0] != w_vis.shape[0]:
        return None
    v_norm = float(np.linalg.norm(vec))
    if v_norm < 1e-12 or not math.isfinite(v_norm):
        return None
    vis_scaled = (vec / v_norm) * np.float32(ALPHA_VISUAL)

    m_vec = _extract_meta_vector(item_meta)[np.newaxis, :]
    m_scaled = _scale_meta_block(m_vec, model_data["meta_mean"], model_data["meta_std"])[0]

    raw = float(np.dot(vis_scaled, w_vis) + np.dot(m_scaled, w_meta) + float(model_data["bias"]))
    if not math.isfinite(raw):
        return None
    val = float(
        _calibrate_scores_array(
            np.array([raw], dtype=np.float32),
            float(model_data["score_scale"]),
            float(model_data["score_shift"]),
        )[0]
    )
    return round(val, 1)


def score_library_with_taste_model(
    library_store: Any,
    *,
    model_id: str = "clip-vit-b32",
    app_dir: str = APP_DIR,
) -> dict[int, float]:
    """Vectorized scoring of all indexed Library items in chunks, returning `{media_id: score}`."""
    model_data = load_personal_taste_model(model_id=model_id, app_dir=app_dir)
    if model_data is None:
        return {}

    vec_index = library_store.get_vector_index(model_id)
    vec_ids, vec_mat = vec_index.load_all()
    if not vec_ids or vec_mat.ndim != 2 or vec_mat.shape[0] == 0:
        return {}

    w_vis = np.asarray(model_data["w_visual"], dtype=np.float32).ravel()
    w_meta = np.asarray(model_data["w_meta"], dtype=np.float32).ravel()
    if int(vec_mat.shape[1]) != int(w_vis.shape[0]):
        return {}

    items_by_id = {int(it["id"]): it for it in library_store.list_all_items_for_taste()}
    scores_by_id: dict[int, float] = {}
    bias = float(model_data["bias"])
    meta_mean = model_data["meta_mean"]
    meta_std = model_data["meta_std"]
    scale = float(model_data["score_scale"])
    shift = float(model_data["score_shift"])

    n = min(len(vec_ids), int(vec_mat.shape[0]))
    chunk = 4096
    for start in range(0, n, chunk):
        end = min(n, start + chunk)
        chunk_ids = vec_ids[start:end]
        vis_chunk = _l2_normalize_rows(np.asarray(vec_mat[start:end], dtype=np.float32)) * np.float32(ALPHA_VISUAL)
        meta_chunk = np.stack(
            [_extract_meta_vector(items_by_id.get(int(mid), {})) for mid in chunk_ids],
            axis=0,
        ).astype(np.float32)
        meta_scaled = _scale_meta_block(meta_chunk, meta_mean, meta_std)

        raw = (vis_chunk @ w_vis) + (meta_scaled @ w_meta) + bias
        cal = _calibrate_scores_array(raw, scale, shift)
        for idx_i, mid in enumerate(chunk_ids):
            scores_by_id[int(mid)] = round(float(cal[idx_i]), 1)

    return scores_by_id


def delete_personal_taste_model(
    model_id: str = "clip-vit-b32",
    app_dir: str = APP_DIR,
) -> bool:
    """Deletes the persisted `.npz` Personal Taste Model file and clears cache."""
    path = get_personal_taste_path(model_id=model_id, app_dir=app_dir)
    safe_id = _safe_model_key(model_id)
    cache_key = (safe_id, os.path.normcase(os.path.abspath(app_dir or "")))
    with _TASTE_LOCK:
        _TASTE_CACHE.pop(cache_key, None)

    lp = win_long_path(path)
    if os.path.isfile(lp):
        try:
            os.remove(lp)
            return True
        except OSError as e:
            logger.warning("Failed to delete personal taste model %s: %s", path, e)
            return False
    return False


def release_personal_taste_cache() -> None:
    """Clears in-memory cached Personal Taste Models on shutdown."""
    with _TASTE_LOCK:
        _TASTE_CACHE.clear()


__all__ = [
    "ALPHA_META",
    "ALPHA_VISUAL",
    "META_FEATURE_NAMES",
    "MIN_SAMPLES_PER_CLASS",
    "RIDGE_LAMBDAS",
    "delete_personal_taste_model",
    "get_personal_taste_path",
    "get_personal_taste_status",
    "load_personal_taste_model",
    "release_personal_taste_cache",
    "score_library_with_taste_model",
    "score_single_embedding_taste",
    "train_personal_taste_model",
]
