"""'Best N' Story / Highlight Picker using Maximal Marginal Relevance (MMR).

Selects a visually diverse, high-quality subset of photos from a folder or album
by combining technical image quality, face/eye sharpness, catalog signals
(Lightroom / darktable picks, ratings, published status, edits), and CLIP
embedding diversity via greedy MMR.
"""

from __future__ import annotations

from datetime import datetime
import logging
import math
import re
from typing import Any, Optional

import numpy as np

logger = logging.getLogger(__name__)

# Calibrated to quality:v4 (512px multi-scale Laplacian+Tenengrad):
# tack-sharp photos score ~250-4000+, clearly blurred (r>=4) score <=56.
BLUR_ABSOLUTE_FLOOR = 65.0

_EXIF_DT_RE = re.compile(
    r"^(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})"
)


def _parse_sort_timestamp(meta: dict[str, Any]) -> float:
    """Extracts a sortable chronological timestamp (EXIF DateTimeOriginal -> capture_ts -> mtime)."""
    cap_ts = meta.get("capture_ts")
    if isinstance(cap_ts, (int, float)) and not isinstance(cap_ts, bool) and math.isfinite(float(cap_ts)):
        if float(cap_ts) > 0:
            return float(cap_ts)

    for key in ("date_taken", "datetime", "exif_datetime"):
        raw = meta.get(key)
        if isinstance(raw, str) and raw.strip():
            m = _EXIF_DT_RE.match(raw.strip())
            if m:
                try:
                    dt = datetime(
                        int(m.group(1)),
                        int(m.group(2)),
                        int(m.group(3)),
                        int(m.group(4)),
                        int(m.group(5)),
                        int(m.group(6)),
                    )
                    return dt.timestamp()
                except ValueError:
                    pass

    mtime = meta.get("mtime")
    if isinstance(mtime, (int, float)) and not isinstance(mtime, bool) and math.isfinite(float(mtime)):
        return float(mtime)
    return 0.0


def _compute_raw_quality(meta: dict[str, Any]) -> float:
    """Computes an unnormalized composite quality score for a candidate photo."""
    base_q = meta.get("quality_score")
    sharpness = meta.get("sharpness")

    if isinstance(base_q, (int, float)) and not isinstance(base_q, bool) and math.isfinite(float(base_q)):
        score = max(0.0, min(100.0, float(base_q))) / 100.0
    elif isinstance(sharpness, (int, float)) and not isinstance(sharpness, bool) and math.isfinite(float(sharpness)):
        score = min(1.0, math.log1p(max(0.0, float(sharpness))) / math.log1p(1500.0))
    else:
        score = 0.5

    # Face / eye sharpness signal
    face_count = int(meta.get("face_count") or 0)
    eye_sharp = meta.get("primary_eye_sharpness")
    if (
        face_count > 0
        and isinstance(eye_sharp, (int, float))
        and not isinstance(eye_sharp, bool)
        and float(eye_sharp) > 0.0
    ):
        eye_norm = min(1.0, math.log1p(max(0.0, float(eye_sharp))) / math.log1p(800.0))
        score = 0.45 * score + 0.55 * eye_norm

    # Catalog boosts (Lightroom / darktable)
    boost = 0.0
    if bool(meta.get("is_published")) or bool(meta.get("lr_published")):
        boost += 0.25
    if int(meta.get("lr_pick") or 0) == 1:
        boost += 0.20
    rating = int(meta.get("lr_rating") or 0)
    if rating > 0:
        boost += min(5, rating) * 0.05
    if bool(meta.get("is_stack_leader")) or bool(meta.get("lr_stack_leader")):
        boost += 0.08
    if bool(meta.get("lr_edited")):
        boost += 0.06

    # Priority-Person boost (v8.10.0)
    raw_people = meta.get("people")
    if isinstance(raw_people, list) and any(
        isinstance(p, dict) and bool(p.get("is_priority")) for p in raw_people
    ):
        if not bool(meta.get("any_eyes_closed")):
            boost += 0.18

    # Smart Highlights v2: eye contact & smile boosts (when eyes are open)
    if not bool(meta.get("any_eyes_closed")):
        if bool(meta.get("any_looking_at_camera")):
            boost += 0.08
        if bool(meta.get("any_smiling")):
            boost += 0.06

    # Penalties for blinks, catalog rejections, talking, tilt, poor exposure & clutter
    penalty = 0.0
    if bool(meta.get("any_eyes_closed")):
        penalty += 0.35
    if bool(meta.get("catalog_rejected")) or int(meta.get("lr_pick") or 0) == -1:
        penalty += 0.45
    if bool(meta.get("any_mouth_open")):
        penalty += 0.10
    if bool(meta.get("any_looking_away")) and not bool(meta.get("any_looking_at_camera")):
        penalty += 0.06
    if bool(meta.get("is_tilted_horizon")):
        penalty += 0.07
    if str(meta.get("exposure_status") or "") in ("overexposed", "underexposed"):
        penalty += 0.12
    if str(meta.get("clutter_type") or "").strip():
        penalty += 0.55

    return score + boost - penalty


def _build_pick_reason(
    meta: dict[str, Any],
    is_first: bool,
    max_sim: float,
    unique_thresh: float = 0.84,
) -> str:
    """Formats a compact, human-readable pick reason for a selected highlight."""
    parts: list[str] = ["Highlight"]

    is_pub = bool(meta.get("is_published")) or bool(meta.get("lr_published"))
    lr_pick = int(meta.get("lr_pick") or 0)
    lr_rating = int(meta.get("lr_rating") or 0)
    face_count = int(meta.get("face_count") or 0)
    eye_sharp = float(meta.get("primary_eye_sharpness") or 0.0)
    q_score = meta.get("quality_score")

    raw_people = meta.get("people")
    prio_names = (
        [str(p.get("name") or "").strip() for p in raw_people if isinstance(p, dict) and bool(p.get("is_priority")) and str(p.get("name") or "").strip()]
        if isinstance(raw_people, list)
        else []
    )
    if is_pub:
        parts.append("Catalog Published")
    elif lr_pick == 1:
        parts.append("Catalog Pick")
    elif lr_rating > 0:
        parts.append(f"Catalog ★{min(5, lr_rating)}")
    elif prio_names:
        parts.append(f"Priority: {prio_names[0]}")
    elif face_count > 0 and eye_sharp > 0.0:
        parts.append(f"Eye Sharpness {int(round(eye_sharp))}")
    elif isinstance(q_score, (int, float)) and not isinstance(q_score, bool) and float(q_score) > 0:
        parts.append(f"Quality Q{int(round(float(q_score)))}")

    if not bool(meta.get("any_eyes_closed")):
        if bool(meta.get("any_smiling")) and bool(meta.get("any_looking_at_camera")):
            parts.append("Smile & Eye Contact")
        elif bool(meta.get("any_smiling")):
            parts.append("Smile")
        elif bool(meta.get("any_looking_at_camera")):
            parts.append("Eye Contact")

    if is_first:
        parts.append("Top Pick")
    elif max_sim < unique_thresh:
        parts.append("Unique Scene")
    else:
        parts.append("Best Framing")

    return " · ".join(parts)


def _calibrate_similarity_range(pool_embs: np.ndarray) -> tuple[float, float]:
    """Estimates the dataset's cosine similarity floor (p15) and ceiling (p98).

    CLIP ViT-B/32 embeddings of natural photos typically cluster in [0.55, 0.96],
    making raw cosine subtraction too weak compared to [0, 1] quality scores.
    Sampling up to 256 evenly spaced vectors calibrates the real spread in O(1) time.
    """
    m = pool_embs.shape[0]
    if m < 3:
        return 0.0, 1.0
    sample_n = min(m, 256)
    if sample_n < m:
        idx = np.linspace(0, m - 1, sample_n, dtype=np.int64)
        sample = pool_embs[idx]
    else:
        sample = pool_embs
    sim_mat = sample @ sample.T
    tri_r, tri_c = np.triu_indices(sample_n, k=1)
    off_diag = sim_mat[tri_r, tri_c]
    if off_diag.size < 3:
        return 0.0, 1.0
    sim_low = float(np.percentile(off_diag, 15))
    sim_high = float(np.percentile(off_diag, 98))
    sim_low = max(0.0, min(sim_low, 0.85))
    sim_high = max(sim_low + 0.12, min(1.0, sim_high))
    return sim_low, sim_high


_DOC_CLUTTER_TYPES = frozenset({"document", "screenshot", "receipt", "whiteboard", "scan", "memo", "whatsapp"})
_DOC_KEYWORDS = (
    "document",
    "dokument",
    "invoice",
    "rechnung",
    "receipt",
    "beleg",
    "quittung",
    "screenshot",
    "bildschirmfoto",
    "whiteboard",
    "vertrag",
    "formular",
    "letter",
    "brief",
)


def _is_document_like(meta: dict[str, Any]) -> bool:
    """Returns True if a candidate is a document, receipt, scan, whiteboard, or screenshot."""
    ctype = str(meta.get("clutter_type") or "").strip().lower()
    if ctype in _DOC_CLUTTER_TYPES:
        return True
    ocr_txt = str(meta.get("ocr_text") or "").strip()
    if len(ocr_txt) >= 40:
        return True
    fname = str(meta.get("filename") or meta.get("name") or meta.get("path") or "").lower()
    if any(k in fname for k in _DOC_KEYWORDS):
        return True
    raw_tags = meta.get("xmp_tags") or meta.get("tags") or []
    if isinstance(raw_tags, list):
        for t in raw_tags:
            tl = str(t or "").strip().lower()
            if tl and any(k in tl for k in _DOC_KEYWORDS):
                return True
    return False


def select_highlights_mmr(
    candidates: list[dict[str, Any]],
    embeddings: np.ndarray,
    count: int = 25,
    diversity: float = 0.5,
    exclude_blinks: bool = True,
    exclude_blurry: bool = True,
    exclude_clutter: bool = True,
    exclude_documents: bool = True,
    aesthetic_weight: float = 0.25,
    personal_taste_weight: float = 0.0,
) -> list[dict[str, Any]]:
    """Selects up to `count` diverse, high-quality highlight photos using calibrated MMR.

    Enhancements over vanilla linear MMR:
      1. Pool-calibrated similarity normalization (p15..p98) + non-linear near-duplicate
         hinge penalty so CLIP cosine compression does not dilute Scene Diversity.
      2. Two-pass Scene-First selection: Pass 1 suppresses same-scene near-duplicates
         above an adaptive threshold; Pass 2 relaxes only if fewer distinct scenes exist.
      3. Temporal burst suppression (<=30s + visually similar) and gentle event-wide
         temporal spread when EXIF timestamps span >= 1 hour.
      4. Adaptive blur filtering using an absolute + median-relative sharpness floor
         instead of blindly discarding the bottom 25% of sharp photos.

    Args:
        candidates: List of photo metadata dicts (aligned with rows of `embeddings`).
        embeddings: 2D float32 array of shape `(N, D)` (CLIP embeddings).
        count: Maximum number of highlights to return.
        diversity: Trade-off in `[0.0, 1.0]` (`0.0` = pure quality, `1.0` = max visual diversity).
        exclude_blinks: Filter out photos with `any_eyes_closed == True` when possible.
        exclude_blurry: Filter out genuinely blurry photos when possible.

    Returns:
        Chronologically sorted list of selected candidate dicts with `pick_reason` attached.
    """
    if not candidates or count <= 0:
        return []

    emb = np.asarray(embeddings, dtype=np.float32)
    if emb.ndim == 1 and len(candidates) == 1:
        emb = emb.reshape(1, -1)
    if emb.ndim != 2 or emb.shape[0] != len(candidates):
        raise ValueError(
            f"embeddings shape {emb.shape} does not match candidates length {len(candidates)}."
        )

    n_total = len(candidates)
    target_count = max(1, min(int(count), n_total))
    div = max(0.0, min(1.0, float(diversity)))

    # L2-normalize embeddings for cosine similarity
    norms = np.linalg.norm(emb, axis=1, keepdims=True)
    emb_norm = np.divide(emb, np.where(norms > 1e-12, norms, 1.0)).astype(np.float32)

    # Candidate index pool
    pool: list[int] = list(range(n_total))

    # Optional blink filter (graceful fallback if all candidates have closed eyes)
    filtered_blinks = 0
    if exclude_blinks:
        no_blinks = [i for i in pool if not bool(candidates[i].get("any_eyes_closed"))]
        if no_blinks:
            filtered_blinks = len(pool) - len(no_blinks)
            pool = no_blinks

    # Optional document/screenshot/receipt filter (graceful fallback if all candidates are documents)
    if exclude_documents:
        no_docs = [i for i in pool if not _is_document_like(candidates[i])]
        if no_docs:
            pool = no_docs

    # Optional clutter filter (drop screenshots/documents/memes/pocket shots when real photos exist)
    if exclude_clutter:
        no_clutter = [i for i in pool if not str(candidates[i].get("clutter_type") or "").strip()]
        if no_clutter:
            pool = no_clutter

    # Optional adaptive blurry filter: drop explicitly flagged blurry or genuinely soft
    # frames below max(BLUR_ABSOLUTE_FLOOR, 0.40 * median_sharpness) without discarding
    # sharp bokeh portraits
    filtered_blurry = 0
    median_sharp = 0.0
    blur_floor = 0.0
    if exclude_blurry and len(pool) >= 4:
        sharp_vals: list[float] = []
        pos_sharp: list[float] = []
        for i in pool:
            sh = candidates[i].get("sharpness")
            if isinstance(sh, (int, float)) and not isinstance(sh, bool) and math.isfinite(float(sh)):
                val = float(sh)
                sharp_vals.append(val)
                if val > 0.0:
                    pos_sharp.append(val)
            else:
                sharp_vals.append(0.0)

        if pos_sharp:
            median_sharp = float(np.median(np.asarray(pos_sharp, dtype=np.float32)))
            blur_floor = max(BLUR_ABSOLUTE_FLOOR, 0.40 * median_sharp)
            sharp_pool = [
                idx
                for idx, val in zip(pool, sharp_vals)
                if not bool(candidates[idx].get("is_blurry")) and val >= blur_floor
            ]
            if sharp_pool:
                filtered_blurry = len(pool) - len(sharp_pool)
                pool = sharp_pool

    # Compute normalized quality scores q_norm in [0, 1] over the active pool
    raw_q = np.array([_compute_raw_quality(candidates[i]) for i in pool], dtype=np.float32)
    q_min = float(np.min(raw_q))
    q_max = float(np.max(raw_q))
    if q_max - q_min > 1e-6:
        q_norm = (raw_q - q_min) / (q_max - q_min)
    else:
        q_norm = np.ones_like(raw_q, dtype=np.float32)

    # Strictly AFTER blink/blurry/clutter filtering, gently blend aesthetic_score when present
    eff_aes_w = max(0.0, min(0.5, float(aesthetic_weight or 0.0)))
    if eff_aes_w > 0.0:
        for local_i, cand_i in enumerate(pool):
            raw_aes = candidates[cand_i].get("aesthetic_score")
            if (
                isinstance(raw_aes, (int, float))
                and not isinstance(raw_aes, bool)
                and math.isfinite(float(raw_aes))
            ):
                aes_norm = max(0.0, min(1.0, float(raw_aes) / 100.0))
                q_norm[local_i] = (1.0 - eff_aes_w) * q_norm[local_i] + eff_aes_w * aes_norm

    # Strictly AFTER blink/blurry/clutter filtering, optionally blend personal taste_score
    eff_taste_w = max(0.0, min(0.5, float(personal_taste_weight or 0.0)))
    if eff_taste_w > 0.0:
        for local_i, cand_i in enumerate(pool):
            raw_taste = candidates[cand_i].get("taste_score")
            if (
                isinstance(raw_taste, (int, float))
                and not isinstance(raw_taste, bool)
                and math.isfinite(float(raw_taste))
            ):
                taste_norm = max(0.0, min(1.0, float(raw_taste) / 100.0))
                q_norm[local_i] = (1.0 - eff_taste_w) * q_norm[local_i] + eff_taste_w * taste_norm

    # Responsive quality vs diversity balance
    lam = max(0.10, min(0.95, 1.0 - 0.85 * div))
    effective_k = min(target_count, len(pool))

    pool_embs = emb_norm[pool]
    sim_low, sim_high = _calibrate_similarity_range(pool_embs)
    sim_span = max(0.12, sim_high - sim_low)
    unique_thresh = min(0.84, max(0.65, sim_high - 0.06))

    # Adaptive same-scene suppression threshold for Pass 1 (only when diversity > 0.25)
    use_scene_block = div > 0.25
    scene_block_thresh = 0.94 - 0.16 * div  # e.g., 0.86 at div=0.5, 0.81 at div=0.8, 0.78 at div=1.0

    # Temporal metadata for burst suppression & story-wide spread
    pool_ts = np.array([_parse_sort_timestamp(candidates[i]) for i in pool], dtype=np.float64)
    valid_ts = pool_ts[pool_ts > 0.0]
    ts_span = float(np.max(valid_ts) - np.min(valid_ts)) if valid_ts.size >= 2 else 0.0
    use_temporal_spread = ts_span >= 3600.0 and div >= 0.35
    temporal_scale = max(300.0, ts_span / max(4.0, float(effective_k) * 1.5)) if use_temporal_spread else 1.0

    selected_local: list[int] = []
    selected_max_sims: list[float] = []
    chosen_mask = np.zeros(len(pool), dtype=bool)
    max_sim_to_selected = np.full(len(pool), -1.0, dtype=np.float32)
    min_dt_to_selected = np.full(len(pool), np.inf, dtype=np.float64)

    for step in range(effective_k):
        if step == 0:
            # Deterministic tie-breaker: highest q_norm, then lowest original index
            best_local = min(
                range(len(pool)),
                key=lambda loc: (-float(q_norm[loc]), pool[loc]),
            )
            sim_val = 0.0
        else:
            # Calibrated similarity penalty + non-linear near-duplicate hinge
            sim_norm = np.clip((max_sim_to_selected - sim_low) / sim_span, 0.0, 1.0)
            dup_excess = np.clip((max_sim_to_selected - 0.78) / 0.22, 0.0, 1.0)
            sim_penalty = 0.65 * sim_norm + 0.35 * (dup_excess * dup_excess)

            # Burst suppression: shots within <=30s that are visually similar
            burst_pen = np.zeros(len(pool), dtype=np.float32)
            if div > 0.20:
                is_burst = (min_dt_to_selected <= 30.0) & (max_sim_to_selected > 0.75)
                if np.any(is_burst):
                    burst_pen = np.where(is_burst, np.float32(0.25 * div), np.float32(0.0))

            # Gentle temporal spread across multi-hour / multi-day events
            temp_pen = np.zeros(len(pool), dtype=np.float32)
            if use_temporal_spread:
                finite_dt = np.isfinite(min_dt_to_selected)
                if np.any(finite_dt):
                    safe_dt = np.where(finite_dt, min_dt_to_selected, temporal_scale * 20.0)
                    temp_pen = np.where(
                        finite_dt,
                        (0.12 * div) * np.exp(-safe_dt / temporal_scale),
                        0.0,
                    ).astype(np.float32)

            mmr_scores = lam * q_norm - (1.0 - lam) * sim_penalty - burst_pen - temp_pen

            # Two-pass selection: Pass 1 avoids already-covered scenes; Pass 2 relaxes if needed
            best_local = -1
            best_mmr = -float("inf")
            best_orig = 1 << 30
            passes = (True, False) if use_scene_block else (False,)
            for enforce_block in passes:
                for loc in range(len(pool)):
                    if chosen_mask[loc]:
                        continue
                    if enforce_block and float(max_sim_to_selected[loc]) >= scene_block_thresh:
                        continue
                    s = float(mmr_scores[loc])
                    orig = pool[loc]
                    if s > best_mmr + 1e-9 or (abs(s - best_mmr) <= 1e-9 and orig < best_orig):
                        best_mmr = s
                        best_orig = orig
                        best_local = loc
                if best_local >= 0:
                    break

            if best_local < 0:
                break
            sim_val = float(max_sim_to_selected[best_local])

        chosen_mask[best_local] = True
        selected_local.append(best_local)
        selected_max_sims.append(sim_val)

        # Update max visual similarity and min time delta to the newly selected item
        sims_new = pool_embs @ pool_embs[best_local]
        max_sim_to_selected = np.maximum(max_sim_to_selected, sims_new)
        sel_ts = float(pool_ts[best_local])
        if sel_ts > 0.0:
            has_ts = pool_ts > 0.0
            dt_new = np.where(has_ts, np.abs(pool_ts - sel_ts), np.inf)
            min_dt_to_selected = np.minimum(min_dt_to_selected, dt_new)

    picked_items: list[dict[str, Any]] = []
    for rank_idx, (loc, sim_val) in enumerate(zip(selected_local, selected_max_sims), start=1):
        orig_idx = pool[loc]
        item = dict(candidates[orig_idx])
        item["pick_reason"] = _build_pick_reason(
            item,
            is_first=(rank_idx == 1),
            max_sim=sim_val,
            unique_thresh=unique_thresh,
        )
        item["highlight_score"] = round(float(q_norm[loc]) * 100.0, 1)
        item["highlight_rank"] = rank_idx
        picked_items.append(item)

    # Sort selected highlights chronologically (ascending capture time / mtime, path tie-breaker)
    picked_items.sort(key=lambda m: (_parse_sort_timestamp(m), str(m.get("path") or "")))
    logger.info(
        "MMR highlights diagnostics: total=%d, filtered_blinks=%d, filtered_blurry=%d "
        "(median_sharp=%.1f, blur_floor=%.1f), sim_range=[%.2f..%.2f], scene_block=%.2f, picked=%d",
        n_total,
        filtered_blinks,
        filtered_blurry,
        median_sharp,
        blur_floor,
        sim_low,
        sim_high,
        scene_block_thresh if use_scene_block else 1.0,
        len(picked_items),
    )
    return picked_items


__all__ = [
    "BLUR_ABSOLUTE_FLOOR",
    "select_highlights_mmr",
]
