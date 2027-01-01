"""Similar Photo & Burst Stacking for GlassBox Photo Library Mode.

Groups visually similar photos (or time-bounded photo bursts) directly from the
precomputed L2-normalized embeddings in ``LibraryVectorIndex`` without touching
any original files on disk.
"""

from __future__ import annotations

import os
from typing import Any, Optional

import numpy as np

from backend.bracket_detector import detect_bracket_sets

VISUAL_THRESHOLDS: dict[str, float] = {
    "strict": 0.93,
    "balanced": 0.88,
    "loose": 0.82,
}

BURST_THRESHOLDS: dict[str, float] = {
    "strict": 0.88,
    "balanced": 0.82,
    "loose": 0.75,
}

# Contiguous block height for triangular SGEMM in visual clustering (256 * M * 4B ≈ 15 MB at M=15k)
VISUAL_BLOCK_SIZE: int = 256


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if np.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _item_cover_rank(item: dict[str, Any]) -> tuple[int, int, int, float, float, int]:
    """Ranking key for choosing the best cover photo inside a stack (higher is better)."""
    mark = str(item.get("survey_mark") or "").strip().lower()
    is_winner = 1 if mark == "winner" else 0
    not_loser = 0 if mark == "loser" else 1
    rating = _safe_int(item.get("xmp_rating"), 0)
    quality = _safe_float(item.get("quality_score"), 0.0)
    sharpness = _safe_float(item.get("sharpness"), 0.0)
    pixels = _safe_int(item.get("width"), 0) * _safe_int(item.get("height"), 0)
    return (is_winner, not_loser, rating, quality, sharpness, pixels)


def _item_timestamp(item: dict[str, Any]) -> float:
    ts = item.get("exif_ts")
    if ts is not None:
        val = _safe_float(ts, 0.0)
        if val > 0.0:
            return val
    return _safe_float(item.get("mtime"), 0.0)


def resolve_stack_threshold(mode: str, sensitivity: str) -> tuple[str, str, float]:
    """Normalizes mode & sensitivity and returns `(mode, sensitivity, threshold)`."""
    norm_mode = "burst" if str(mode or "").strip().lower() == "burst" else "visual"
    norm_sens = str(sensitivity or "balanced").strip().lower()
    if norm_sens not in VISUAL_THRESHOLDS:
        norm_sens = "balanced"
    table = BURST_THRESHOLDS if norm_mode == "burst" else VISUAL_THRESHOLDS
    return norm_mode, norm_sens, float(table[norm_sens])


def cluster_library_stacks(
    items: list[dict[str, Any]],
    embeddings: np.ndarray,
    *,
    mode: str = "visual",
    sensitivity: str = "balanced",
    time_window_sec: int = 300,
    min_stack_size: int = 2,
    only_stacks: bool = False,
    excluded_paths: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Groups similar library items into collapsible stacks while preserving sort order.

    Uses anchor-based cosine clustering (no transitive chaining drift):
    - ``mode='visual'``: groups visually similar photos anywhere in ``items``.
    - ``mode='burst'``: groups visually similar photos captured within ``time_window_sec``.
    """
    norm_mode, norm_sens, threshold = resolve_stack_threshold(mode, sensitivity)
    eff_window = max(5, min(86400, int(time_window_sec or 300)))
    eff_min_size = max(2, min(50, int(min_stack_size or 2)))

    n = len(items)
    if n == 0:
        return {
            "mode": norm_mode,
            "sensitivity": norm_sens,
            "threshold": threshold,
            "time_window_sec": eff_window,
            "total_items": 0,
            "stack_count": 0,
            "stacked_items": 0,
            "single_count": 0,
            "entries": [],
        }

    emb = np.asarray(embeddings, dtype=np.float32)
    if emb.ndim != 2 or emb.shape[0] != n or emb.shape[1] == 0:
        # No usable embeddings — return singletons unless only_stacks
        entries = [] if only_stacks else [{"kind": "single", "item": it} for it in items]
        return {
            "mode": norm_mode,
            "sensitivity": norm_sens,
            "threshold": threshold,
            "time_window_sec": eff_window,
            "total_items": n,
            "stack_count": 0,
            "stacked_items": 0,
            "single_count": len(entries),
            "entries": entries,
        }

    norms = np.linalg.norm(emb, axis=1)
    valid_mask = np.isfinite(norms) & (norms > 1e-6)
    if excluded_paths:
        excluded_norm: set[str] = set()
        for raw_p in excluded_paths:
            s = str(raw_p or "").strip()
            if not s:
                continue
            excluded_norm.add(os.path.normcase(os.path.normpath(os.path.abspath(s))))
            excluded_norm.add(os.path.normcase(os.path.normpath(s)))
            excluded_norm.add(os.path.normcase(s))
        if excluded_norm:
            for idx_i, it in enumerate(items):
                if not valid_mask[idx_i]:
                    continue
                for key in ("canonical_path", "path"):
                    val = it.get(key)
                    if not val:
                        continue
                    s = str(val).strip()
                    if not s:
                        continue
                    if (
                        os.path.normcase(s) in excluded_norm
                        or os.path.normcase(os.path.normpath(s)) in excluded_norm
                        or os.path.normcase(os.path.normpath(os.path.abspath(s))) in excluded_norm
                    ):
                        valid_mask[idx_i] = False
                        break
    valid_indices = np.flatnonzero(valid_mask)

    # Normalize valid embeddings into a compact (M, D) float32 matrix
    m = int(valid_indices.size)
    raw_groups: list[tuple[list[int], float]] = []
    stacked_orig_set: set[int] = set()

    if m >= eff_min_size:
        if norm_mode == "burst":
            # Pre-permute into chronological order once and evaluate forward lookahead windows via
            # banded Blocked SGEMM ((<=256, D) @ (D, <=506) ≈ 0.5 MB per block, L2-cache resident).
            timestamps = np.asarray([_item_timestamp(items[int(i)]) for i in valid_indices], dtype=np.float64)
            order = np.argsort(timestamps, kind="stable")
            chrono_orig = valid_indices[order]
            ts_chrono = timestamps[order]
            emb_chrono = np.ascontiguousarray(emb[chrono_orig], dtype=np.float32)
            emb_chrono /= norms[chrono_orig, None]
            assigned_chrono = np.zeros(m, dtype=bool)
            max_lookahead = 250
            block_size = max(1, int(VISUAL_BLOCK_SIZE))

            for b_start in range(0, m, block_size):
                b_end = min(m, b_start + block_size)
                active_local = np.flatnonzero(
                    (~assigned_chrono[b_start:b_end]) & (ts_chrono[b_start:b_end] > 0.0)
                )
                if active_local.size == 0:
                    continue

                col_end = min(m, b_end + max_lookahead)
                if active_local.size == (b_end - b_start):
                    q_block = emb_chrono[b_start:b_end]
                else:
                    q_block = emb_chrono[b_start + active_local]

                sim_block = q_block @ emb_chrono[b_start:col_end].T
                with np.errstate(invalid="ignore"):
                    ge_block = sim_block >= threshold

                for row_idx, local_i in enumerate(active_local.tolist()):
                    pos_a = b_start + local_i
                    if assigned_chrono[pos_a]:
                        continue
                    ts_a = float(ts_chrono[pos_a])

                    max_end = min(m, pos_a + 1 + max_lookahead)
                    if pos_a + 1 >= max_end:
                        continue

                    ts_window = ts_chrono[pos_a + 1 : max_end]
                    if (ts_window[0] - ts_a) > eff_window:
                        continue

                    rel_end = int(np.searchsorted(ts_window, ts_a + eff_window, side="right"))
                    while rel_end < ts_window.size and (ts_window[rel_end] - ts_a) <= eff_window:
                        rel_end += 1
                    while rel_end > 0 and (ts_window[rel_end - 1] - ts_a) > eff_window:
                        rel_end -= 1
                    if rel_end == 0:
                        continue

                    cand_rel = np.flatnonzero(ge_block[row_idx, local_i + 1 : local_i + 1 + rel_end])
                    if cand_rel.size == 0:
                        continue

                    cand_pos = (pos_a + 1) + cand_rel
                    cand_sims = sim_block[row_idx, (local_i + 1) + cand_rel]
                    keep = (~assigned_chrono[cand_pos]) & np.isfinite(cand_sims)
                    if not np.any(keep):
                        continue

                    hit_pos = cand_pos[keep]
                    if (1 + hit_pos.size) >= eff_min_size:
                        assigned_chrono[pos_a] = True
                        assigned_chrono[hit_pos] = True
                        member_orig = [int(chrono_orig[pos_a])] + [int(chrono_orig[int(hp)]) for hp in hit_pos]
                        avg_sim = float(np.mean(cand_sims[keep]))
                        raw_groups.append((member_orig, avg_sim))
                        stacked_orig_set.update(member_orig)
        else:
            # Visual mode: anchor on best-quality photos first so the strongest shot defines the stack.
            # Pre-permute embeddings once into anchor-rank order for triangular blocked BLAS (SGEMM).
            ranks = [_item_cover_rank(items[int(orig_i)]) for orig_i in valid_indices]
            order_list = sorted(range(m), key=ranks.__getitem__, reverse=True)
            order_arr = np.asarray(order_list, dtype=np.int64)
            ordered_orig = valid_indices[order_arr]
            emb_ordered = np.ascontiguousarray(emb[ordered_orig], dtype=np.float32)
            emb_ordered /= norms[ordered_orig, None]
            assigned_ord = np.zeros(m, dtype=bool)
            block_size = max(1, int(VISUAL_BLOCK_SIZE))

            for b_start in range(0, m, block_size):
                b_end = min(m, b_start + block_size)
                active_local = np.flatnonzero(~assigned_ord[b_start:b_end])
                if active_local.size == 0:
                    continue

                if active_local.size == (b_end - b_start):
                    q_block = emb_ordered[b_start:b_end]
                else:
                    q_block = emb_ordered[b_start + active_local]

                # Triangular blocked SGEMM: indices < b_start were already visited/assigned
                sim_block = q_block @ emb_ordered[b_start:].T
                with np.errstate(invalid="ignore"):
                    ge_block = sim_block >= threshold

                for row_idx, local_i in enumerate(active_local.tolist()):
                    p = b_start + local_i
                    if assigned_ord[p]:
                        continue
                    assigned_ord[p] = True
                    if p + 1 >= m:
                        continue

                    cand_rel = np.flatnonzero(ge_block[row_idx, local_i + 1 :])
                    if cand_rel.size == 0:
                        continue

                    cand_ord = (p + 1) + cand_rel
                    cand_sims = sim_block[row_idx, (local_i + 1) + cand_rel]
                    keep = (~assigned_ord[cand_ord]) & np.isfinite(cand_sims)
                    if not np.any(keep):
                        continue

                    hit_ord = cand_ord[keep]
                    if (1 + hit_ord.size) >= eff_min_size:
                        assigned_ord[hit_ord] = True
                        orig_a = int(ordered_orig[p])
                        orig_hits = sorted(int(ordered_orig[int(h)]) for h in hit_ord)
                        member_orig = [orig_a] + orig_hits
                        avg_sim = float(np.mean(cand_sims[keep]))
                        raw_groups.append((member_orig, avg_sim))
                        stacked_orig_set.update(member_orig)

    # v9.17.1: Detect HDR / Focus-Stack / Panorama sets across all items for stack protection & badges
    bracket_result = detect_bracket_sets(items)
    bracket_by_path: dict[str, dict[str, Any]] = bracket_result.get("by_path") or {}

    # Assemble entries preserving the caller's original sort order
    positioned_entries: list[tuple[int, dict[str, Any]]] = []
    stacked_items_total = 0
    bracket_protected_stacks = 0

    for member_orig, avg_sim in raw_groups:
        pos = min(member_orig)
        member_items = []
        bracket_votes: dict[str, dict[str, Any]] = {}
        bracket_counts_in_group: dict[str, int] = {}
        for i in member_orig:
            it_copy = dict(items[i])
            p_key = str(it_copy.get("canonical_path") or it_copy.get("path") or "")
            b_info = bracket_by_path.get(p_key)
            if b_info is not None:
                it_copy["bracket_info"] = b_info
                sid = str(b_info["set_id"])
                bracket_votes[sid] = b_info
                bracket_counts_in_group[sid] = bracket_counts_in_group.get(sid, 0) + 1
            member_items.append(it_copy)

        member_items.sort(key=_item_cover_rank, reverse=True)
        cover_item = member_items[0]
        cover_id = _safe_int(cover_item.get("id"), pos)
        stacked_items_total += len(member_items)

        stack_entry: dict[str, Any] = {
            "kind": "stack",
            "stack_id": f"stk_{cover_id}",
            "count": len(member_items),
            "avg_sim": round(max(0.0, min(1.0, avg_sim)), 4),
            "cover_id": cover_id,
            "items": member_items,
            "bracket_protected": False,
            "bracket_kind": None,
            "bracket_label": None,
            "bracket_reason": None,
        }

        if bracket_counts_in_group:
            top_sid, top_hits = max(bracket_counts_in_group.items(), key=lambda kv: kv[1])
            if top_hits >= 2:
                b_meta = bracket_votes[top_sid]
                stack_entry["bracket_protected"] = True
                stack_entry["bracket_kind"] = b_meta["kind"]
                stack_entry["bracket_label"] = b_meta["label"]
                stack_entry["bracket_reason"] = b_meta["reason"]
                bracket_protected_stacks += 1

        positioned_entries.append((pos, stack_entry))

    single_count = 0
    if not only_stacks:
        for i, item in enumerate(items):
            if i not in stacked_orig_set:
                single_count += 1
                it_copy = dict(item)
                p_key = str(it_copy.get("canonical_path") or it_copy.get("path") or "")
                b_info = bracket_by_path.get(p_key)
                if b_info is not None:
                    it_copy["bracket_info"] = b_info
                positioned_entries.append((i, {"kind": "single", "item": it_copy}))

    positioned_entries.sort(key=lambda pair: pair[0])
    entries = [entry for _, entry in positioned_entries]

    return {
        "mode": norm_mode,
        "sensitivity": norm_sens,
        "threshold": threshold,
        "time_window_sec": eff_window,
        "total_items": n,
        "stack_count": len(raw_groups),
        "stacked_items": stacked_items_total,
        "single_count": single_count,
        "bracket_protected_stacks": bracket_protected_stacks,
        "bracket_counts": bracket_result.get("counts") or {},
        "entries": entries,
    }
