"""Similar Photo & Burst Stacking for GlassBox Photo Library Mode.

Groups visually similar photos (or time-bounded photo bursts) directly from the
precomputed L2-normalized embeddings in ``LibraryVectorIndex`` without touching
any original files on disk.
"""

from __future__ import annotations

from typing import Any

import numpy as np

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
    valid_indices = np.flatnonzero(valid_mask)

    # Normalize valid embeddings into a compact (M, D) float32 matrix
    m = int(valid_indices.size)
    raw_groups: list[tuple[list[int], float]] = []
    stacked_orig_set: set[int] = set()

    if m >= eff_min_size:
        emb_valid = emb[valid_indices] / norms[valid_indices, None]
        assigned = np.zeros(m, dtype=bool)

        if norm_mode == "burst":
            # Sort embedded items chronologically for fast sliding-window burst grouping
            timestamps = np.asarray([_item_timestamp(items[int(i)]) for i in valid_indices], dtype=np.float64)
            order = np.argsort(timestamps, kind="stable")
            max_lookahead = 250

            for pos_a in range(m):
                a = int(order[pos_a])
                if assigned[a]:
                    continue
                ts_a = timestamps[a]
                if ts_a <= 0.0:
                    continue

                # Gather unassigned candidates within the forward time window
                cand_local: list[int] = []
                end_pos = min(m, pos_a + 1 + max_lookahead)
                for pos_b in range(pos_a + 1, end_pos):
                    b = int(order[pos_b])
                    if assigned[b]:
                        continue
                    if (timestamps[b] - ts_a) > eff_window:
                        break
                    cand_local.append(b)

                if not cand_local:
                    continue

                cand_arr = np.asarray(cand_local, dtype=np.int64)
                sims = emb_valid[cand_arr] @ emb_valid[a]
                hit_mask = np.isfinite(sims) & (sims >= threshold)
                if not np.any(hit_mask):
                    continue

                hits = cand_arr[hit_mask]
                if (1 + hits.size) >= eff_min_size:
                    assigned[a] = True
                    assigned[hits] = True
                    member_orig = [int(valid_indices[a])] + [int(valid_indices[int(h)]) for h in hits]
                    avg_sim = float(np.mean(sims[hit_mask]))
                    raw_groups.append((member_orig, avg_sim))
                    stacked_orig_set.update(member_orig)
        else:
            # Visual mode: anchor on best-quality photos first so the strongest shot defines the stack
            order_list = sorted(
                range(m),
                key=lambda idx: _item_cover_rank(items[int(valid_indices[idx])]),
                reverse=True,
            )
            for a in order_list:
                if assigned[a]:
                    continue
                assigned[a] = True
                remaining = np.flatnonzero(~assigned)
                if remaining.size == 0:
                    continue
                sims = emb_valid[remaining] @ emb_valid[a]
                hit_mask = np.isfinite(sims) & (sims >= threshold)
                if not np.any(hit_mask):
                    continue
                hits = remaining[hit_mask]
                if (1 + hits.size) >= eff_min_size:
                    assigned[hits] = True
                    member_orig = [int(valid_indices[a])] + [int(valid_indices[int(h)]) for h in hits]
                    avg_sim = float(np.mean(sims[hit_mask]))
                    raw_groups.append((member_orig, avg_sim))
                    stacked_orig_set.update(member_orig)

    # Assemble entries preserving the caller's original sort order
    positioned_entries: list[tuple[int, dict[str, Any]]] = []
    stacked_items_total = 0

    for member_orig, avg_sim in raw_groups:
        pos = min(member_orig)
        member_items = [items[i] for i in member_orig]
        member_items.sort(key=_item_cover_rank, reverse=True)
        cover_item = member_items[0]
        cover_id = _safe_int(cover_item.get("id"), pos)
        stacked_items_total += len(member_items)
        positioned_entries.append(
            (
                pos,
                {
                    "kind": "stack",
                    "stack_id": f"stk_{cover_id}",
                    "count": len(member_items),
                    "avg_sim": round(max(0.0, min(1.0, avg_sim)), 4),
                    "cover_id": cover_id,
                    "items": member_items,
                },
            )
        )

    single_count = 0
    if not only_stacks:
        for i, item in enumerate(items):
            if i not in stacked_orig_set:
                single_count += 1
                positioned_entries.append((i, {"kind": "single", "item": item}))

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
        "entries": entries,
    }
