"""v9.13.1 Offline Performance Milestone: Blocked BLAS Stack Clustering & Benchmarks.

Verifies:
1. 100% exact equivalence of Blocked BLAS ``visual`` mode and contiguous-window ``burst`` mode
   against the original naive reference clustering implementation across randomized seeded
   libraries (N=300) covering planted clusters, exact duplicates, ``_item_cover_rank`` ties,
   ``winner``/``loser`` marks, ``xmp_rating``, NaN/Inf/zero vectors, ``only_stacks=True/False``,
   ``min_stack_size=2..4``, and ``strict``/``balanced``/``loose`` sensitivities.
2. High-scale throughput guard (M=4,000, D=768 SigLIP 2 dimensions) completing well under
   2.0s in both ``visual`` and ``burst`` modes with bounded memory allocation.
"""

from __future__ import annotations

import time
import tracemalloc
from typing import Any

import numpy as np
import pytest

import backend.library_stacks as stacks_mod
from backend.library_stacks import (
    _item_cover_rank,
    _item_timestamp,
    _safe_int,
    cluster_library_stacks,
    resolve_stack_threshold,
)


def _reference_cluster_library_stacks(
    items: list[dict[str, Any]],
    embeddings: np.ndarray,
    *,
    mode: str = "visual",
    sensitivity: str = "balanced",
    time_window_sec: int = 300,
    min_stack_size: int = 2,
    only_stacks: bool = False,
) -> dict[str, Any]:
    """Original pre-v9.13.1 naive reference implementation of ``cluster_library_stacks``."""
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

    m = int(valid_indices.size)
    raw_groups: list[tuple[list[int], float]] = []
    stacked_orig_set: set[int] = set()

    if m >= eff_min_size:
        emb_valid = emb[valid_indices] / norms[valid_indices, None]
        assigned = np.zeros(m, dtype=bool)

        if norm_mode == "burst":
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


def _assert_clustering_equivalent(actual: dict[str, Any], expected: dict[str, Any], *, context: str = "") -> None:
    """Asserts 100% exact equality of stack results (with 1e-4 float tolerance on ``avg_sim``)."""
    for key in (
        "mode",
        "sensitivity",
        "threshold",
        "time_window_sec",
        "total_items",
        "stack_count",
        "stacked_items",
        "single_count",
    ):
        assert actual[key] == expected[key], f"{context} mismatch on {key}: {actual[key]} != {expected[key]}"

    act_entries = actual["entries"]
    exp_entries = expected["entries"]
    assert len(act_entries) == len(exp_entries), f"{context} entries len mismatch: {len(act_entries)} != {len(exp_entries)}"

    for idx, (a_ent, e_ent) in enumerate(zip(act_entries, exp_entries)):
        assert a_ent["kind"] == e_ent["kind"], f"{context} entry[{idx}] kind mismatch"
        if a_ent["kind"] == "single":
            assert a_ent["item"] == e_ent["item"], f"{context} single entry[{idx}] item mismatch"
        else:
            assert a_ent["stack_id"] == e_ent["stack_id"], f"{context} stack[{idx}] stack_id mismatch"
            assert a_ent["count"] == e_ent["count"], f"{context} stack[{idx}] count mismatch"
            assert a_ent["cover_id"] == e_ent["cover_id"], f"{context} stack[{idx}] cover_id mismatch"
            assert abs(float(a_ent["avg_sim"]) - float(e_ent["avg_sim"])) <= 1e-4, (
                f"{context} stack[{idx}] avg_sim mismatch: {a_ent['avg_sim']} vs {e_ent['avg_sim']}"
            )
            a_ids = [it["id"] for it in a_ent["items"]]
            e_ids = [it["id"] for it in e_ent["items"]]
            assert a_ids == e_ids, f"{context} stack[{idx}] member order mismatch: {a_ids} != {e_ids}"
            assert a_ent["items"] == e_ent["items"], f"{context} stack[{idx}] member dicts mismatch"


def _build_seeded_synthetic_dataset(seed: int = 42, n: int = 300, dim: int = 128) -> tuple[list[dict[str, Any]], np.ndarray]:
    """Generates an N=300 synthetic library stressing every edge case of visual & burst clustering."""
    rng = np.random.default_rng(seed)

    # Create 28 distinct cluster centroids + singleton noise vectors
    num_centroids = 28
    centroids = rng.normal(size=(num_centroids, dim)).astype(np.float32)
    centroids /= np.linalg.norm(centroids, axis=1, keepdims=True)

    embeddings = np.empty((n, dim), dtype=np.float32)
    items: list[dict[str, Any]] = []

    marks_pool = ["", "", "", "winner", "loser", None, "  WINNER ", "Loser"]
    ratings_pool = [0, 0, 1, 2, 3, 4, 5, None]
    resolutions = [(4000, 3000), (6000, 4000), (4000, 3000), (1920, 1080)]
    base_ts = 1_700_000_000.1

    for i in range(n):
        if i < 190:
            # Planted clusters with varying tightness (covers strict/balanced/loose thresholds)
            c_idx = i % num_centroids
            noise_scale = [0.0, 0.03, 0.06, 0.09, 0.12][i % 5]
            vec = centroids[c_idx] + rng.normal(scale=noise_scale, size=dim).astype(np.float32)
            # Scale roughly to exercise unnormalized embedding handling as well
            vec *= float(rng.uniform(0.5, 2.5))
            ts = base_ts + float(c_idx * 600) + float((i // num_centroids) * 18.5)
        elif i < 215:
            # Exact duplicate vectors AND exact ties in _item_cover_rank!
            src = (i - 190) % 10
            vec = embeddings[src].copy()
            ts = base_ts + float(src * 600) + 5.0
        elif i < 235:
            # Degenerate vectors: zero, near-zero, NaN, Inf
            kind = i % 4
            if kind == 0:
                vec = np.zeros(dim, dtype=np.float32)
            elif kind == 1:
                vec = np.full(dim, 1e-10, dtype=np.float32)
            elif kind == 2:
                vec = rng.normal(size=dim).astype(np.float32)
                vec[3] = np.nan
            else:
                vec = rng.normal(size=dim).astype(np.float32)
                vec[7] = np.inf
            ts = base_ts + float(i * 15)
        else:
            # Truly independent random singletons + missing/zero timestamps for burst edge cases
            vec = rng.normal(size=dim).astype(np.float32)
            ts = 0.0 if (i % 7 == 0) else (base_ts + 50_000.0 + float(i * 420))

        embeddings[i] = vec

        if 190 <= i < 215:
            # Deliberate exact rank tie with an earlier item
            tie_ref = items[(i - 190) % 10]
            items.append(
                {
                    "id": 1000 + i,
                    "path": f"/photos/tie_{i:04d}.jpg",
                    "survey_mark": tie_ref["survey_mark"],
                    "xmp_rating": tie_ref["xmp_rating"],
                    "quality_score": tie_ref["quality_score"],
                    "sharpness": tie_ref["sharpness"],
                    "width": tie_ref["width"],
                    "height": tie_ref["height"],
                    "exif_ts": ts,
                    "mtime": ts + 10.0,
                }
            )
        else:
            w, h = resolutions[int(rng.integers(0, len(resolutions)))]
            has_exif = (i % 11) != 0
            items.append(
                {
                    "id": 1000 + i,
                    "path": f"/photos/img_{i:04d}.jpg",
                    "survey_mark": marks_pool[int(rng.integers(0, len(marks_pool)))],
                    "xmp_rating": ratings_pool[int(rng.integers(0, len(ratings_pool)))],
                    "quality_score": round(float(rng.choice([50.0, 72.5, 85.0, 91.25])), 2),
                    "sharpness": round(float(rng.choice([80.0, 140.0, 220.0, 310.0])), 2),
                    "width": w,
                    "height": h,
                    "exif_ts": ts if has_exif else None,
                    "mtime": ts if not has_exif else (ts + 5.0),
                }
            )

    # Shuffle item order so caller order, chronological order, and cover-rank order all differ
    perm = rng.permutation(n)
    shuffled_items = [items[int(p)] for p in perm]
    shuffled_emb = np.ascontiguousarray(embeddings[perm], dtype=np.float32)
    return shuffled_items, shuffled_emb


@pytest.mark.parametrize("mode", ["visual", "burst"])
@pytest.mark.parametrize("sensitivity", ["strict", "balanced", "loose"])
@pytest.mark.parametrize("min_stack_size", [2, 3, 4])
@pytest.mark.parametrize("only_stacks", [False, True])
def test_exact_reference_equivalence_across_modes_and_parameters(
    mode: str,
    sensitivity: str,
    min_stack_size: int,
    only_stacks: bool,
) -> None:
    """Verifies 100% exact equivalence against the reference algorithm across N=300 seeded items."""
    items, emb = _build_seeded_synthetic_dataset(seed=42, n=300, dim=128)
    emb_snapshot = emb.copy()

    expected = _reference_cluster_library_stacks(
        items,
        emb,
        mode=mode,
        sensitivity=sensitivity,
        time_window_sec=120,
        min_stack_size=min_stack_size,
        only_stacks=only_stacks,
    )
    actual = cluster_library_stacks(
        items,
        emb,
        mode=mode,
        sensitivity=sensitivity,
        time_window_sec=120,
        min_stack_size=min_stack_size,
        only_stacks=only_stacks,
    )

    # Ensure caller's embedding matrix was never mutated in-place (including NaN positions)
    np.testing.assert_array_equal(emb, emb_snapshot)
    ctx = f"mode={mode},sens={sensitivity},min_size={min_stack_size},only_stacks={only_stacks}"
    _assert_clustering_equivalent(actual, expected, context=ctx)


def test_multi_block_boundary_equivalence_with_small_prime_block_size(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forces 18+ GEMM blocks on N=300 (VISUAL_BLOCK_SIZE=17) in both visual & burst modes."""
    items, emb = _build_seeded_synthetic_dataset(seed=42, n=300, dim=96)
    monkeypatch.setattr(stacks_mod, "VISUAL_BLOCK_SIZE", 17)

    for mode in ("visual", "burst"):
        for sens in ("strict", "balanced", "loose"):
            for min_sz in (2, 3, 4):
                expected = _reference_cluster_library_stacks(
                    items,
                    emb,
                    mode=mode,
                    sensitivity=sens,
                    time_window_sec=120,
                    min_stack_size=min_sz,
                    only_stacks=False,
                )
                actual = cluster_library_stacks(
                    items,
                    emb,
                    mode=mode,
                    sensitivity=sens,
                    time_window_sec=120,
                    min_stack_size=min_sz,
                    only_stacks=False,
                )
                assert actual["stack_count"] > 0
                _assert_clustering_equivalent(
                    actual, expected, context=f"block17,mode={mode},sens={sens},min_sz={min_sz}"
                )


def test_burst_max_lookahead_250_and_float64_window_boundary_equivalence() -> None:
    """Verifies burst mode matches reference on >250 dense bursts and exact float64 window edges."""
    rng = np.random.default_rng(1337)
    n = 320
    dim = 64
    base_vec = rng.normal(size=dim).astype(np.float32)
    base_vec /= np.linalg.norm(base_vec)

    # Place 300 photos within 30s so max_lookahead=250 caps the first burst at 1 + 250 = 251 items,
    # plus 20 photos right around the IEEE-754 float64 window boundary (ts_a + 300.0).
    t0 = 1_712_345_678.1234567
    items: list[dict[str, Any]] = []
    emb = np.empty((n, dim), dtype=np.float32)

    for i in range(n):
        if i < 270:
            ts = t0 + i * 0.05
            vec = base_vec + rng.normal(scale=0.02, size=dim).astype(np.float32)
        else:
            # Boundary timestamps around t0 + 300.0 +/- 1e-7..1e-5
            offset = (i - 285) * 1e-7
            ts = (t0 + 300.0) + offset
            vec = base_vec + rng.normal(scale=0.015, size=dim).astype(np.float32)
        emb[i] = vec
        items.append(
            {
                "id": 5000 + i,
                "path": f"/burst/shot_{i:04d}.jpg",
                "quality_score": float(50 + (i % 40)),
                "sharpness": float(100 + (i % 90)),
                "exif_ts": ts,
            }
        )

    perm = rng.permutation(n)
    shuf_items = [items[int(p)] for p in perm]
    shuf_emb = np.ascontiguousarray(emb[perm], dtype=np.float32)

    expected = _reference_cluster_library_stacks(
        shuf_items, shuf_emb, mode="burst", sensitivity="balanced", time_window_sec=300
    )
    actual = cluster_library_stacks(
        shuf_items, shuf_emb, mode="burst", sensitivity="balanced", time_window_sec=300
    )
    _assert_clustering_equivalent(actual, expected, context="burst_lookahead_boundary")


def test_degenerate_and_empty_inputs_equivalence() -> None:
    """Verifies empty, malformed shape, and all-invalid embedding fallbacks match reference."""
    assert cluster_library_stacks([], np.zeros((0, 768), dtype=np.float32)) == _reference_cluster_library_stacks(
        [], np.zeros((0, 768), dtype=np.float32)
    )

    items = [{"id": i, "path": f"/p/{i}.jpg"} for i in range(5)]
    for bad_emb in (
        np.zeros(5, dtype=np.float32),
        np.zeros((3, 16), dtype=np.float32),
        np.zeros((5, 0), dtype=np.float32),
        np.zeros((5, 16), dtype=np.float32),
        np.full((5, 16), np.nan, dtype=np.float32),
    ):
        for only_s in (False, True):
            act = cluster_library_stacks(items, bad_emb, only_stacks=only_s)
            exp = _reference_cluster_library_stacks(items, bad_emb, only_stacks=only_s)
            _assert_clustering_equivalent(act, exp, context=f"bad_shape={bad_emb.shape},only={only_s}")


def test_high_scale_throughput_benchmark_4000x768_visual_and_burst() -> None:
    """Benchmark guard: M=4,000 x D=768 clustering must finish well under 2.0s with bounded memory."""
    rng = np.random.default_rng(2026)
    m = 4000
    d = 768

    # Build a realistic photo library mix: ~35% stacked across 350 scene centroids + ~65% unique shots
    num_scenes = 350
    scenes = rng.normal(size=(num_scenes, d)).astype(np.float32)
    scenes /= np.linalg.norm(scenes, axis=1, keepdims=True)

    emb = rng.normal(size=(m, d)).astype(np.float32)
    items: list[dict[str, Any]] = []
    base_ts = 1_710_000_000.0

    for i in range(m):
        if i < 1400:
            sc = i % num_scenes
            # In D=768, scale=0.008 gives ||noise||≈0.22 -> pairwise cosine sim ≈ 0.953 > 0.88
            emb[i] = scenes[sc] + rng.normal(scale=0.008, size=d).astype(np.float32)
            ts = base_ts + sc * 900.0 + (i // num_scenes) * 4.0
        else:
            ts = base_ts + 400_000.0 + i * 25.0
        emb[i] /= np.linalg.norm(emb[i])
        items.append(
            {
                "id": i + 1,
                "path": f"/bench/photo_{i:05d}.jpg",
                "survey_mark": "winner" if (i % 50 == 0) else "",
                "xmp_rating": i % 6,
                "quality_score": float(60 + (i % 38)),
                "sharpness": float(90 + (i % 200)),
                "width": 6000,
                "height": 4000,
                "exif_ts": ts,
            }
        )

    # Warm-up BLAS thread pool once on a tiny matrix so cold DLL init isn't counted
    _ = cluster_library_stacks(items[:16], emb[:16], mode="visual")

    # 1. Visual Mode Benchmark + Memory Bound Check
    tracemalloc.start()
    t0 = time.perf_counter()
    res_visual = cluster_library_stacks(items, emb, mode="visual", sensitivity="balanced")
    dt_visual = time.perf_counter() - t0
    _, peak_visual_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert res_visual["stack_count"] == num_scenes
    assert res_visual["stacked_items"] == 1400
    assert res_visual["single_count"] == m - 1400
    assert dt_visual < 2.0, f"Visual clustering 4000x768 took {dt_visual:.3f}s (expected < 2.0s)"
    # Full 4000x4000 float32 pair matrix alone would be 64 MB + copies; blocked GEMM stays far smaller
    assert peak_visual_bytes < 48 * 1024 * 1024, (
        f"Visual clustering peak memory too high: {peak_visual_bytes / (1024 * 1024):.1f} MB"
    )

    # 2. Burst Mode Benchmark + Memory Bound Check
    tracemalloc.start()
    t1 = time.perf_counter()
    res_burst = cluster_library_stacks(items, emb, mode="burst", sensitivity="balanced", time_window_sec=300)
    dt_burst = time.perf_counter() - t1
    _, peak_burst_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert res_burst["stack_count"] == num_scenes
    assert res_burst["stacked_items"] == 1400
    assert dt_burst < 2.0, f"Burst clustering 4000x768 took {dt_burst:.3f}s (expected < 2.0s)"
    assert peak_burst_bytes < 48 * 1024 * 1024, (
        f"Burst clustering peak memory too high: {peak_burst_bytes / (1024 * 1024):.1f} MB"
    )


# ---------------------------------------------------------------------------
# Worker 1 Sync & XMP Engine Optimization Regression Tests (v9.13.1)
# ---------------------------------------------------------------------------


def test_read_xmp_bundle_single_pass_equivalence_and_zero_syscall_skip(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifies read_xmp_bundle matches read_xmp_tags + read_xmp_metadata + detect_xmp_develop_edits in 1 open."""
    from PIL import Image
    import backend.xmp_writer as xmp_mod
    from backend.xmp_writer import (
        detect_xmp_develop_edits,
        read_xmp_bundle,
        read_xmp_metadata,
        read_xmp_tags,
        write_xmp_metadata,
    )

    img_path = tmp_path / "DSC0001.JPG"
    Image.new("RGB", (64, 48), (40, 80, 120)).save(img_path, format="JPEG")

    # 1. Zero-syscall fast-path when caller knows from scandir that no sidecar exists
    def _fail_find(*_a, **_kw):
        raise AssertionError("find_existing_xmp_sidecar must not be called when sidecar_exists=False")

    monkeypatch.setattr(xmp_mod, "find_existing_xmp_sidecar", _fail_find)
    empty_bundle = read_xmp_bundle(str(img_path), sidecar_exists=False)
    assert empty_bundle["tags"] == []
    assert empty_bundle["rating"] is None
    assert empty_bundle["sidecar_path"] is None
    assert empty_bundle["xmp_mtime"] == 0.0
    monkeypatch.undo()

    # 2. Full sidecar equivalence with CRS develop edit attribute
    res_w = write_xmp_metadata(
        str(img_path),
        rating=4,
        label="Green",
        title="Dolomites Dawn",
        description="Sharp ridge light",
        location="Tre Cime",
        tags=["nature|mountains", "golden-hour"],
    )
    sidecar_p = res_w["sidecar_path"]
    # Inject a Camera Raw develop attribute to also verify xmp_edited detection
    raw_txt = open(sidecar_p, "r", encoding="utf-8").read()
    raw_txt = raw_txt.replace(
        "<rdf:Description ",
        '<rdf:Description xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" crs:Exposure2012="+0.65" ',
        1,
    )
    with open(sidecar_p, "w", encoding="utf-8") as fh:
        fh.write(raw_txt)

    bundle = read_xmp_bundle(str(img_path), sidecar_path=sidecar_p, use_cache=False)
    expected_tags = read_xmp_tags(str(img_path), use_cache=False)
    expected_meta = read_xmp_metadata(str(img_path))
    expected_edit = detect_xmp_develop_edits(str(img_path))

    assert bundle["tags"] == expected_tags
    assert bundle["rating"] == expected_meta["rating"] == 4
    assert bundle["label"] == expected_meta["label"] == "Green"
    assert bundle["title"] == expected_meta["title"] == "Dolomites Dawn"
    assert bundle["description"] == expected_meta["description"] == "Sharp ridge light"
    assert bundle["location"] == expected_meta["location"] == "Tre Cime"
    assert bundle["xmp_edited"] is True and expected_edit["xmp_edited"] is True
    assert bundle["edit_source"] == expected_edit["edit_source"]
    assert bundle["xmp_mtime"] > 0.0


def test_library_sync_external_xmp_sidecar_edit_and_zero_change_vector_skip(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifies external .xmp edits trigger incremental sync without invalidating image HashCache, and no-op sync skips vector stat/rebuild."""
    import os
    from PIL import Image
    from backend.hashing_utils import HashCache
    from backend.library_store import LibraryStore
    from backend.library_sync import LibrarySyncWorker
    from backend.xmp_writer import write_xmp_metadata

    root_dir = tmp_path / "photos"
    root_dir.mkdir()
    img1 = root_dir / "IMG_101.JPG"
    img2 = root_dir / "IMG_102.JPG"
    Image.new("RGB", (80, 60), (120, 60, 30)).save(img1, format="JPEG")
    Image.new("RGB", (80, 60), (30, 90, 150)).save(img2, format="JPEG")

    store = LibraryStore(db_path=tmp_path / "library.db")
    cache = HashCache(db_path=str(tmp_path / "hash_cache.db"))
    root_rec = store.add_root(str(root_dir))
    rid = int(root_rec["id"])

    # Seed pre-cached vectors so initial sync populates the float16 vector index
    vec_dim = 16
    for idx, p in enumerate((img1, img2)):
        st = os.stat(p)
        v = np.zeros(vec_dim, dtype=np.float32)
        v[idx] = 1.0
        b64 = __import__("base64").b64encode(v.astype(np.float16).tobytes()).decode("ascii")
        cache.set(str(p), int(st.st_size), int(st.st_mtime_ns), "embed:onnx:clip-vit-b32-vision-int8.onnx", f"16|{b64}")

    worker = LibrarySyncWorker(store=store, hash_cache=cache)
    s1 = worker.sync(root_id=rid, compute_clip=False, model_id="clip-vit-b32")
    assert s1["added"] == 2
    assert s1["vectors_indexed"] == 2

    # 2. Second sync with 0 file changes must skip all items AND fast-skip HashCache vector decoding!
    get_many_calls = []
    orig_get_many = cache.get_many
    monkeypatch.setattr(cache, "get_many", lambda *a, **kw: (get_many_calls.append(a[0]), orig_get_many(*a, **kw))[1])
    s2 = worker.sync(root_id=rid, compute_clip=False, model_id="clip-vit-b32")
    assert s2["added"] == 0 and s2["updated"] == 0 and s2["skipped"] == 2
    assert s2["vectors_indexed"] == 2
    assert "embed:onnx:clip-vit-b32-vision-int8.onnx" not in get_many_calls
    monkeypatch.undo()

    # 3. Modify ONLY the .xmp sidecar externally (leaving IMG_101.JPG mtime & size untouched!)
    img1_stat_before = os.stat(img1)
    write_xmp_metadata(str(img1), rating=5, label="Green", title="External DT Pick", tags=["pick", "alps"])
    img1_stat_after = os.stat(img1)
    assert img1_stat_before.st_mtime_ns == img1_stat_after.st_mtime_ns

    s3 = worker.sync(root_id=rid, compute_clip=False, model_id="clip-vit-b32")
    assert s3["updated"] == 1 and s3["skipped"] == 1
    q = store.query_items(min_rating=5)
    assert q["total"] == 1
    synced_item = q["items"][0]
    assert synced_item["xmp_rating"] == 5
    assert synced_item["xmp_label"] == "Green"
    assert synced_item["xmp_title"] == "External DT Pick"

    # 4. Clear rating/label in the external .xmp sidecar (advance sidecar mtime by +2s) and confirm DB clears them too
    xmp_info = write_xmp_metadata(str(img1), rating=None, label="", title="")
    sc_path = xmp_info["sidecar_path"]
    sc_st = os.stat(sc_path)
    os.utime(sc_path, (sc_st.st_atime + 2.0, sc_st.st_mtime + 2.0))

    s4 = worker.sync(root_id=rid, compute_clip=False, model_id="clip-vit-b32")
    assert s4["updated"] == 1
    all_items = {it["filename"]: it for it in store.query_items(limit=10)["items"]}
    assert all_items["IMG_101.JPG"]["xmp_rating"] is None
    assert all_items["IMG_101.JPG"]["xmp_label"] == ""
    assert all_items["IMG_101.JPG"]["xmp_title"] == ""


def test_refresh_vector_index_reuses_single_ai_embedding_engine_across_chunks(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifies 70 missing images (3 chunks of 32/32/6) instantiate and release AIEmbeddingEngine exactly ONCE."""
    from PIL import Image
    import backend.ai_embeddings as ai_mod
    from backend.hashing_utils import HashCache
    from backend.library_store import LibraryStore
    from backend.library_sync import LibrarySyncWorker

    root_dir = tmp_path / "batch70"
    root_dir.mkdir()
    for i in range(70):
        p = root_dir / f"P_{i:03d}.JPG"
        Image.new("RGB", (32, 32), (i * 3 % 255, 100, 150)).save(p, format="JPEG")

    store = LibraryStore(db_path=tmp_path / "lib70.db")
    cache = HashCache(db_path=str(tmp_path / "hc70.db"))
    rid = int(store.add_root(str(root_dir))["id"])

    init_count = 0
    release_count = 0
    batch_calls = 0

    class _CountingEngine:
        def __init__(self, model_name="", models_dir="", compute_device="auto"):
            nonlocal init_count
            init_count += 1
            self.model_name = model_name

        def compute_embeddings_batch(self, metas, cancel_event=None):
            nonlocal batch_calls
            batch_calls += 1
            vecs = []
            for idx, _m in enumerate(metas):
                v = np.ones(8, dtype=np.float32) * float(idx + 1)
                v /= np.linalg.norm(v)
                vecs.append(v)
            return list(metas), vecs

        def release_onnx_session(self):
            nonlocal release_count
            release_count += 1

    monkeypatch.setattr(ai_mod, "resolve_model_path", lambda name, mdir=None: str(tmp_path / name))
    monkeypatch.setattr(ai_mod, "AIEmbeddingEngine", _CountingEngine)

    worker = LibrarySyncWorker(store=store, hash_cache=cache)
    res = worker.sync(root_id=rid, compute_clip=True, model_id="clip-vit-b32")
    assert res["added"] == 70
    assert res["vectors_indexed"] == 70
    assert batch_calls == 3  # 32 + 32 + 6
    assert init_count == 1, f"Expected AIEmbeddingEngine to initialize ONCE, got {init_count}"
    assert release_count == 1, f"Expected AIEmbeddingEngine to release ONCE, got {release_count}"

