"""Optical Lab 2.0 — AF-Point + Sharpness Correlation & Lens Sweet-Spot Engine (v9.27.0).

Pure-Python, strictly read-only analytics engine combining `library.db` EXIF &
sharpness measurements with `backend.af_points` (8 camera brands) to compute:
1. Per-lens Sharpness vs. Aperture curves with outlier trimming & Sweet-Spot detection.
2. 3x3 Frame-Zone AF Hit-Rate Heatmap (Center vs. Mid vs. Edge accuracy).
3. Focal-Length Usage Advisor (35mm-eq distribution + keeper & sharpness rates).
"""

from __future__ import annotations

from collections import defaultdict
from contextlib import closing
import logging
import math
import os
import statistics
import threading
import time
from typing import Any, Mapping, Optional, Sequence

from backend.af_points import extract_af_points

logger = logging.getLogger(__name__)

_STANDARD_F_STOPS: tuple[float, ...] = (
    1.0, 1.2, 1.4, 1.8, 2.0, 2.2, 2.5, 2.8,
    3.2, 3.5, 4.0, 4.5, 5.0, 5.6, 6.3, 7.1,
    8.0, 9.0, 10.0, 11.0, 13.0, 14.0, 16.0, 18.0, 20.0, 22.0,
)

_FOCAL_BUCKETS: tuple[tuple[str, str, float, float], ...] = (
    ("ultra_wide", "<24mm Ultra-Wide", 0.0, 24.0),
    ("wide", "24–35mm Wide", 24.0, 35.0),
    ("standard", "35–50mm Standard", 35.0, 50.0),
    ("portrait", "50–85mm Portrait", 50.0, 85.0),
    ("short_tele", "85–135mm Short Tele", 85.0, 135.0),
    ("tele", "135–200mm Telephoto", 135.0, 200.0),
    ("super_tele", "200mm+ Super-Tele", 200.0, 1e9),
)

_ZONE_NAMES: tuple[tuple[str, str, str], ...] = (
    ("top_left", "Top-Left", "edge"),
    ("top_center", "Top-Center", "mid"),
    ("top_right", "Top-Right", "edge"),
    ("mid_left", "Mid-Left", "mid"),
    ("center", "Center", "center"),
    ("mid_right", "Mid-Right", "mid"),
    ("bottom_left", "Bottom-Left", "edge"),
    ("bottom_center", "Bottom-Center", "mid"),
    ("bottom_right", "Bottom-Right", "edge"),
)


def snap_aperture_stop(f_num: float) -> Optional[float]:
    """Snap a raw EXIF f-number to the nearest standard photographic 1/3-stop."""
    try:
        val = float(f_num)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val < 0.7 or val > 64.0:
        return None
    return min(_STANDARD_F_STOPS, key=lambda s: abs(s - val))


def _trimmed_mean(values: Sequence[float], trim_ratio: float = 0.1) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    n = len(ordered)
    k = max(1, int(n * trim_ratio)) if n >= 5 else 0
    if k > 0 and (2 * k) < n:
        core = ordered[k : n - k]
    else:
        core = ordered
    return sum(core) / len(core)


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * max(0.0, min(1.0, pct))
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return ordered[lo]
    frac = idx - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def _is_keeper_record(rec: Mapping[str, Any]) -> bool:
    rating = rec.get("xmp_rating")
    if isinstance(rating, (int, float)) and rating >= 4:
        return True
    return str(rec.get("survey_mark") or "").lower() == "winner"


def compute_lens_sharpness_curves(
    records: Sequence[Mapping[str, Any]],
    *,
    min_samples_per_stop: int = 2,
    max_lenses: int = 20,
) -> list[dict[str, Any]]:
    """Compute per-lens Sharpness vs. Aperture curves and Sweet-Spot f-stop."""
    by_lens: dict[str, dict[float, list[tuple[float, bool]]]] = defaultdict(lambda: defaultdict(list))
    lens_totals: dict[str, int] = defaultdict(int)

    for rec in records:
        lens_name = str(rec.get("lens") or "").strip()
        if not lens_name:
            continue
        sharp = rec.get("sharpness")
        ap = rec.get("aperture")
        if sharp is None or ap is None:
            continue
        try:
            s_val = float(sharp)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(s_val) or s_val <= 0.0:
            continue
        stop = snap_aperture_stop(ap)
        if stop is None:
            continue
        keeper = _is_keeper_record(rec)
        by_lens[lens_name][stop].append((s_val, keeper))
        lens_totals[lens_name] += 1

    ranked_lenses = sorted(lens_totals.items(), key=lambda kv: kv[1], reverse=True)[:max_lenses]
    results: list[dict[str, Any]] = []

    for lens_name, total_n in ranked_lenses:
        stops_map = by_lens[lens_name]
        curve: list[dict[str, Any]] = []
        for stop in sorted(stops_map.keys()):
            pairs = stops_map[stop]
            if len(pairs) < max(1, int(min_samples_per_stop)):
                continue
            vals = [p[0] for p in pairs]
            keepers = sum(1 for p in pairs if p[1])
            curve.append(
                {
                    "aperture": stop,
                    "label": f"f/{stop:g}",
                    "sample_count": len(vals),
                    "median_sharpness": round(statistics.median(vals), 1),
                    "trimmed_mean_sharpness": round(_trimmed_mean(vals, 0.1), 1),
                    "p75_sharpness": round(_percentile(vals, 0.75), 1),
                    "keeper_rate_pct": round((keepers / len(vals)) * 100.0, 1),
                }
            )
        if not curve:
            continue
        # Pick sweet spot by highest trimmed_mean_sharpness (tie-break by sample count)
        sweet = max(curve, key=lambda c: (c["trimmed_mean_sharpness"], c["sample_count"]))
        results.append(
            {
                "lens": lens_name,
                "total_samples": total_n,
                "sweet_spot_aperture": sweet["aperture"],
                "sweet_spot_label": sweet["label"],
                "peak_sharpness": sweet["trimmed_mean_sharpness"],
                "advice": (
                    f"Sweet spot around {sweet['label']} "
                    f"(trimmed mean S:{sweet['trimmed_mean_sharpness']} across {sweet['sample_count']} shots)"
                ),
                "curve": curve,
            }
        )
    return results


def _point_to_zone_index(x: float, y: float) -> int:
    col = 0 if x < (1.0 / 3.0) else (1 if x < (2.0 / 3.0) else 2)
    row = 0 if y < (1.0 / 3.0) else (1 if y < (2.0 / 3.0) else 2)
    return row * 3 + col


def compute_af_hit_rate_heatmap(
    records: Sequence[Mapping[str, Any]],
    *,
    af_points_by_path: Optional[Mapping[str, Mapping[str, Any]]] = None,
    sharp_threshold: float = 60.0,
    sample_af_from_disk: bool = False,
    max_disk_samples: int = 80,
) -> dict[str, Any]:
    """Correlate normalized AF-point coordinates with sharpness into a 3x3 Hit-Rate Heatmap."""
    zone_stats: list[dict[str, Any]] = [
        {"zone": zid, "label": lbl, "ring": ring, "total": 0, "hits": 0, "sharpness_vals": []}
        for zid, lbl, ring in _ZONE_NAMES
    ]
    disk_checked = 0
    matched_photos = 0
    brands_seen: set[str] = set()

    for rec in records:
        path = str(rec.get("canonical_path") or rec.get("path") or "").strip()
        sharp = rec.get("sharpness")
        if not path or sharp is None:
            continue
        try:
            s_val = float(sharp)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(s_val) or s_val <= 0.0:
            continue

        af_info: Optional[Mapping[str, Any]] = None
        if af_points_by_path is not None and path in af_points_by_path:
            af_info = af_points_by_path[path]
        elif sample_af_from_disk and disk_checked < max_disk_samples and os.path.isfile(path):
            disk_checked += 1
            try:
                af_info = extract_af_points(path)
            except Exception as exc:
                logger.debug("AF extract skipped for %s: %s", path, exc)
                af_info = None

        if not af_info:
            continue
        points = af_info.get("points")
        if not isinstance(points, list) or not points:
            continue

        # Prefer active/selected AF point; fall back to first reported point
        chosen = next((pt for pt in points if isinstance(pt, Mapping) and pt.get("active")), None)
        if chosen is None:
            chosen = points[0] if isinstance(points[0], Mapping) else None
        if not chosen:
            continue

        try:
            nx = float(chosen.get("x", 0.5))
            ny = float(chosen.get("y", 0.5))
        except (TypeError, ValueError):
            continue
        if not (0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0):
            continue

        brand = str(af_info.get("brand") or "").strip()
        if brand:
            brands_seen.add(brand)

        z_idx = _point_to_zone_index(nx, ny)
        bucket = zone_stats[z_idx]
        bucket["total"] += 1
        bucket["sharpness_vals"].append(s_val)
        if s_val >= sharp_threshold:
            bucket["hits"] += 1
        matched_photos += 1

    ring_totals = {"center": [0, 0], "mid": [0, 0], "edge": [0, 0]}
    zones_out: list[dict[str, Any]] = []
    for st in zone_stats:
        tot = st["total"]
        hits = st["hits"]
        ring_totals[st["ring"]][0] += hits
        ring_totals[st["ring"]][1] += tot
        vals = st["sharpness_vals"]
        zones_out.append(
            {
                "zone": st["zone"],
                "label": st["label"],
                "ring": st["ring"],
                "total": tot,
                "hits": hits,
                "hit_rate_pct": round((hits / tot) * 100.0, 1) if tot > 0 else None,
                "median_sharpness": round(statistics.median(vals), 1) if vals else None,
            }
        )

    def _ring_pct(key: str) -> Optional[float]:
        h, t = ring_totals[key]
        return round((h / t) * 100.0, 1) if t > 0 else None

    total_hits = sum(st["hits"] for st in zone_stats)
    overall_pct = round((total_hits / matched_photos) * 100.0, 1) if matched_photos > 0 else None

    return {
        "matched_photos": matched_photos,
        "total_hits": total_hits,
        "overall_hit_rate_pct": overall_pct,
        "sharp_threshold": float(sharp_threshold),
        "brands": sorted(brands_seen),
        "center_hit_rate_pct": _ring_pct("center"),
        "mid_hit_rate_pct": _ring_pct("mid"),
        "edge_hit_rate_pct": _ring_pct("edge"),
        "zones": zones_out,
    }


def compute_focal_length_advisor(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Bucket 35mm-equivalent focal lengths with usage share, sharpness & keeper rates."""
    buckets: dict[str, dict[str, Any]] = {
        bid: {"id": bid, "label": lbl, "count": 0, "keepers": 0, "sharp_vals": []}
        for bid, lbl, _lo, _hi in _FOCAL_BUCKETS
    }
    total_with_focal = 0

    for rec in records:
        fl = rec.get("focal_35mm")
        if fl is None:
            continue
        try:
            f_val = float(fl)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(f_val) or f_val <= 0.0 or f_val > 3000.0:
            continue
        total_with_focal += 1
        sharp = rec.get("sharpness")
        keeper = _is_keeper_record(rec)
        for bid, _lbl, lo, hi in _FOCAL_BUCKETS:
            if lo <= f_val < hi:
                b = buckets[bid]
                b["count"] += 1
                if keeper:
                    b["keepers"] += 1
                if isinstance(sharp, (int, float)) and math.isfinite(sharp) and sharp > 0:
                    b["sharp_vals"].append(float(sharp))
                break

    out_buckets: list[dict[str, Any]] = []
    for bid, _lbl, _lo, _hi in _FOCAL_BUCKETS:
        b = buckets[bid]
        cnt = b["count"]
        vals = b["sharp_vals"]
        out_buckets.append(
            {
                "id": b["id"],
                "label": b["label"],
                "count": cnt,
                "share_pct": round((cnt / total_with_focal) * 100.0, 1) if total_with_focal > 0 else 0.0,
                "keeper_rate_pct": round((b["keepers"] / cnt) * 100.0, 1) if cnt > 0 else 0.0,
                "median_sharpness": round(statistics.median(vals), 1) if vals else None,
            }
        )

    top_bucket = max(out_buckets, key=lambda x: x["count"]) if total_with_focal > 0 else None
    advice = (
        f"Most used range: {top_bucket['label']} ({top_bucket['share_pct']}% of {total_with_focal} photos)"
        if top_bucket and top_bucket["count"] > 0
        else "No EXIF focal-length data available yet."
    )
    return {
        "total_with_focal": total_with_focal,
        "top_range": top_bucket["label"] if (top_bucket and top_bucket["count"] > 0) else "",
        "advice": advice,
        "buckets": out_buckets,
    }


_OPTICAL_CACHE_LOCK = threading.RLock()
_OPTICAL_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_OPTICAL_CACHE_MAX_ENTRIES = 32


def clear_optical_lab_v2_cache() -> None:
    """Clear the in-memory Optical Lab 2.0 aggregation cache."""
    with _OPTICAL_CACHE_LOCK:
        _OPTICAL_CACHE.clear()


def compute_multi_camera_summary(records: Sequence[Mapping[str, Any]], max_cameras: int = 12) -> list[dict[str, Any]]:
    """Aggregate shot count, median sharpness & keeper rate per camera body."""
    by_cam: dict[str, list[tuple[Optional[float], bool]]] = defaultdict(list)
    for rec in records:
        cam = str(rec.get("camera") or "").strip()
        if not cam:
            continue
        sharp = rec.get("sharpness")
        s_val: Optional[float] = None
        if isinstance(sharp, (int, float)) and math.isfinite(sharp) and sharp > 0:
            s_val = float(sharp)
        by_cam[cam].append((s_val, _is_keeper_record(rec)))

    ranked = sorted(by_cam.items(), key=lambda kv: len(kv[1]), reverse=True)[:max_cameras]
    out: list[dict[str, Any]] = []
    for cam, pairs in ranked:
        cnt = len(pairs)
        vals = [p[0] for p in pairs if p[0] is not None]
        keepers = sum(1 for p in pairs if p[1])
        out.append(
            {
                "camera": cam,
                "photo_count": cnt,
                "median_sharpness": round(statistics.median(vals), 1) if vals else None,
                "keeper_rate_pct": round((keepers / cnt) * 100.0, 1) if cnt > 0 else 0.0,
            }
        )
    return out


def analyze_library_optical_lab_v2(
    library_store: Any,
    *,
    lens: str = "",
    camera: str = "",
    include_offline: bool = True,
    min_samples_per_stop: int = 2,
    sharp_threshold: float = 60.0,
    sample_af_from_disk: bool = False,
    max_disk_samples: int = 80,
    af_points_by_path: Optional[Mapping[str, Mapping[str, Any]]] = None,
    force: bool = False,
) -> dict[str, Any]:
    """Run Optical Lab 2.0 analytics directly against `LibraryStore` SQLite (read-only + cached)."""
    t0 = time.perf_counter()
    db_id = str(getattr(library_store, "db_path", id(library_store)))
    use_cache = (af_points_by_path is None) and (not force)

    cache_key: Optional[tuple[Any, ...]] = None
    if use_cache:
        with closing(library_store._connect()) as conn:
            m_cnt, m_max = conn.execute(
                "SELECT COUNT(*), COALESCE(MAX(updated_at), 0.0) FROM media_items"
            ).fetchone()
            s_cnt, s_max = conn.execute(
                "SELECT COUNT(*), COALESCE(MAX(updated_at), 0.0) FROM survey_marks"
            ).fetchone()
        cache_key = (
            db_id,
            int(m_cnt or 0),
            float(m_max or 0.0),
            int(s_cnt or 0),
            float(s_max or 0.0),
            lens.strip(),
            camera.strip(),
            bool(include_offline),
            int(min_samples_per_stop),
            round(float(sharp_threshold), 2),
            bool(sample_af_from_disk),
            int(max_disk_samples),
        )
        with _OPTICAL_CACHE_LOCK:
            cached = _OPTICAL_CACHE.get(cache_key)
            if cached is not None:
                return {
                    **cached,
                    "cache_hit": True,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }

    where_clauses = ["m.media_type = 'image'"]
    params: list[Any] = []
    if not include_offline:
        where_clauses.append("m.is_offline = 0")
    if lens and lens.strip():
        where_clauses.append("m.lens = ?")
        params.append(lens.strip())
    if camera and camera.strip():
        where_clauses.append("m.camera = ?")
        params.append(camera.strip())

    where_sql = " AND ".join(where_clauses)
    sql = (
        "SELECT m.canonical_path, m.camera, m.lens, m.focal_35mm, m.aperture, "
        "m.sharpness, m.xmp_rating "
        "FROM media_items m "
        f"WHERE {where_sql}"  # nosec B608 - strictly parameterized WHERE clauses
    )

    by_lens: dict[str, dict[float, list[tuple[float, bool]]]] = defaultdict(lambda: defaultdict(list))
    lens_totals: dict[str, int] = defaultdict(int)
    focal_buckets: dict[str, dict[str, Any]] = {
        bid: {"id": bid, "label": lbl, "count": 0, "keepers": 0, "sharp_vals": []}
        for bid, lbl, _lo, _hi in _FOCAL_BUCKETS
    }
    total_with_focal = 0
    by_cam: dict[str, list[Any]] = {}  # cam -> [count, keepers, sharp_vals]
    af_records_from_map: list[dict[str, Any]] = []
    af_disk_records: list[dict[str, Any]] = []
    total_photos_analyzed = 0

    with closing(library_store._connect()) as conn:
        winners_lower: set[str] = {
            str(r[0]).lower()
            for r in conn.execute("SELECT canonical_path FROM survey_marks WHERE mark = 'winner'").fetchall()
            if r[0]
        }

        cur = conn.execute(sql, params)
        while True:
            batch = cur.fetchmany(4096)
            if not batch:
                break
            total_photos_analyzed += len(batch)
            for cpath_raw, cam_raw, lens_raw, fl_raw, ap_raw, sharp_raw, rating_raw in batch:
                cpath = str(cpath_raw or "")
                is_keeper = (
                    isinstance(rating_raw, (int, float)) and rating_raw >= 4
                ) or (bool(cpath) and cpath.lower() in winners_lower)

                s_val: Optional[float] = None
                if sharp_raw is not None:
                    try:
                        sv = float(sharp_raw)
                        if math.isfinite(sv) and sv > 0.0:
                            s_val = sv
                    except (TypeError, ValueError):
                        pass

                # 1. Lens sharpness curves
                lens_name = str(lens_raw or "").strip()
                if lens_name and s_val is not None and ap_raw is not None:
                    stop = snap_aperture_stop(ap_raw)
                    if stop is not None:
                        by_lens[lens_name][stop].append((s_val, is_keeper))
                        lens_totals[lens_name] += 1

                # 2. Focal-length advisor
                if fl_raw is not None:
                    try:
                        f_val = float(fl_raw)
                    except (TypeError, ValueError):
                        f_val = -1.0
                    if math.isfinite(f_val) and 0.0 < f_val <= 3000.0:
                        total_with_focal += 1
                        for bid, _lbl, lo, hi in _FOCAL_BUCKETS:
                            if lo <= f_val < hi:
                                b = focal_buckets[bid]
                                b["count"] += 1
                                if is_keeper:
                                    b["keepers"] += 1
                                if isinstance(sharp_raw, (int, float)) and math.isfinite(sharp_raw) and sharp_raw > 0:
                                    b["sharp_vals"].append(float(sharp_raw))
                                break

                # 3. Multi-camera summary
                cam_name = str(cam_raw or "").strip()
                if cam_name:
                    cam_entry = by_cam.get(cam_name)
                    if cam_entry is None:
                        cam_entry = [0, 0, []]
                        by_cam[cam_name] = cam_entry
                    cam_entry[0] += 1
                    if is_keeper:
                        cam_entry[1] += 1
                    if isinstance(sharp_raw, (int, float)) and math.isfinite(sharp_raw) and sharp_raw > 0:
                        cam_entry[2].append(float(sharp_raw))

                # 4. Pre-supplied AF map (only keep matched rows)
                if af_points_by_path is not None and s_val is not None:
                    path_stripped = cpath.strip()
                    if path_stripped and path_stripped in af_points_by_path:
                        af_records_from_map.append(
                            {"canonical_path": path_stripped, "sharpness": s_val}
                        )

        # Separate bounded query for on-disk AF sampling so the main analytics scan stays ORDER BY-free
        if af_points_by_path is None and sample_af_from_disk and int(max_disk_samples) > 0:
            af_sql = (
                "SELECT m.canonical_path, m.sharpness "
                "FROM media_items m "
                f"WHERE {where_sql} AND m.sharpness IS NOT NULL AND m.sharpness > 0 "  # nosec B608
                "ORDER BY m.is_offline ASC, COALESCE(m.exif_ts, m.mtime) DESC "
                "LIMIT ?"
            )
            af_rows = conn.execute(af_sql, [*params, int(max_disk_samples)]).fetchall()
            af_disk_records = [
                {"canonical_path": r[0], "sharpness": r[1]}
                for r in af_rows
            ]

    # Finalize lens curves (identical math to compute_lens_sharpness_curves)
    ranked_lenses = sorted(lens_totals.items(), key=lambda kv: kv[1], reverse=True)[:20]
    lens_curves: list[dict[str, Any]] = []
    min_stop_n = max(1, int(min_samples_per_stop))
    for lens_name, total_n in ranked_lenses:
        stops_map = by_lens[lens_name]
        curve: list[dict[str, Any]] = []
        for stop in sorted(stops_map.keys()):
            pairs = stops_map[stop]
            if len(pairs) < min_stop_n:
                continue
            vals = [p[0] for p in pairs]
            keepers = sum(1 for p in pairs if p[1])
            curve.append(
                {
                    "aperture": stop,
                    "label": f"f/{stop:g}",
                    "sample_count": len(vals),
                    "median_sharpness": round(statistics.median(vals), 1),
                    "trimmed_mean_sharpness": round(_trimmed_mean(vals, 0.1), 1),
                    "p75_sharpness": round(_percentile(vals, 0.75), 1),
                    "keeper_rate_pct": round((keepers / len(vals)) * 100.0, 1),
                }
            )
        if not curve:
            continue
        sweet = max(curve, key=lambda c: (c["trimmed_mean_sharpness"], c["sample_count"]))
        lens_curves.append(
            {
                "lens": lens_name,
                "total_samples": total_n,
                "sweet_spot_aperture": sweet["aperture"],
                "sweet_spot_label": sweet["label"],
                "peak_sharpness": sweet["trimmed_mean_sharpness"],
                "advice": (
                    f"Sweet spot around {sweet['label']} "
                    f"(trimmed mean S:{sweet['trimmed_mean_sharpness']} across {sweet['sample_count']} shots)"
                ),
                "curve": curve,
            }
        )

    # Finalize AF heatmap
    if af_points_by_path is not None:
        af_heatmap = compute_af_hit_rate_heatmap(
            af_records_from_map,
            af_points_by_path=af_points_by_path,
            sharp_threshold=sharp_threshold,
            sample_af_from_disk=False,
            max_disk_samples=max_disk_samples,
        )
    elif sample_af_from_disk and af_disk_records:
        af_heatmap = compute_af_hit_rate_heatmap(
            af_disk_records,
            af_points_by_path=None,
            sharp_threshold=sharp_threshold,
            sample_af_from_disk=True,
            max_disk_samples=max_disk_samples,
        )
    else:
        af_heatmap = compute_af_hit_rate_heatmap(
            (),
            af_points_by_path=None,
            sharp_threshold=sharp_threshold,
            sample_af_from_disk=False,
            max_disk_samples=max_disk_samples,
        )

    # Finalize focal-length advisor (identical math to compute_focal_length_advisor)
    out_buckets: list[dict[str, Any]] = []
    for bid, _lbl, _lo, _hi in _FOCAL_BUCKETS:
        b = focal_buckets[bid]
        cnt = b["count"]
        vals = b["sharp_vals"]
        out_buckets.append(
            {
                "id": b["id"],
                "label": b["label"],
                "count": cnt,
                "share_pct": round((cnt / total_with_focal) * 100.0, 1) if total_with_focal > 0 else 0.0,
                "keeper_rate_pct": round((b["keepers"] / cnt) * 100.0, 1) if cnt > 0 else 0.0,
                "median_sharpness": round(statistics.median(vals), 1) if vals else None,
            }
        )
    top_bucket = max(out_buckets, key=lambda x: x["count"]) if total_with_focal > 0 else None
    focal_advice = (
        f"Most used range: {top_bucket['label']} ({top_bucket['share_pct']}% of {total_with_focal} photos)"
        if top_bucket and top_bucket["count"] > 0
        else "No EXIF focal-length data available yet."
    )
    focal_advisor = {
        "total_with_focal": total_with_focal,
        "top_range": top_bucket["label"] if (top_bucket and top_bucket["count"] > 0) else "",
        "advice": focal_advice,
        "buckets": out_buckets,
    }

    # Finalize multi-camera summary (identical math to compute_multi_camera_summary)
    ranked_cams = sorted(by_cam.items(), key=lambda kv: kv[1][0], reverse=True)[:12]
    camera_summary: list[dict[str, Any]] = []
    for cam, entry in ranked_cams:
        cnt, keepers, vals = entry[0], entry[1], entry[2]
        camera_summary.append(
            {
                "camera": cam,
                "photo_count": cnt,
                "median_sharpness": round(statistics.median(vals), 1) if vals else None,
                "keeper_rate_pct": round((keepers / cnt) * 100.0, 1) if cnt > 0 else 0.0,
            }
        )

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    result = {
        "total_photos_analyzed": total_photos_analyzed,
        "elapsed_ms": elapsed_ms,
        "cache_hit": False,
        "filters": {
            "lens": lens.strip(),
            "camera": camera.strip(),
            "include_offline": bool(include_offline),
        },
        "camera_summary": camera_summary,
        "lens_curves": lens_curves,
        "af_heatmap": af_heatmap,
        "focal_advisor": focal_advisor,
    }
    if cache_key is not None:
        with _OPTICAL_CACHE_LOCK:
            if len(_OPTICAL_CACHE) >= _OPTICAL_CACHE_MAX_ENTRIES:
                _OPTICAL_CACHE.pop(next(iter(_OPTICAL_CACHE)))
            _OPTICAL_CACHE[cache_key] = result
    return result
