"""Gear, Lens & Archive Storage Analytics (v8.10.0 Phase A).

Aggregates per-lens and per-camera performance telemetry (median sharpness,
blurry rate, blink rate, best-keeper rate), focal-length / aperture / ISO
histograms, and archive storage breakdown by year, format, and duplicate waste
from already-indexed scan metadata and cached EXIF headers (`exif:v1`).
"""

from __future__ import annotations

from datetime import datetime
import math
import os
import re
from typing import Any, Optional

import numpy as np

from config import SUPPORTED_AUDIO_EXTENSIONS, SUPPORTED_RAW_EXTENSIONS, SUPPORTED_VIDEO_EXTENSIONS

_YEAR_RE = re.compile(r"^\s*((?:19|20)\d{2})[:\-/]")
_WHITESPACE_RE = re.compile(r"\s+")

_JPEG_EXTS = frozenset({".jpg", ".jpeg", ".jpe", ".jfif"})
_HEIC_EXTS = frozenset({".heic", ".heif", ".hif"})
_OTHER_IMG_EXTS = frozenset({".png", ".webp", ".bmp", ".tif", ".tiff", ".gif", ".avif"})

FOCAL_LENGTH_BUCKETS: tuple[str, ...] = (
    "<24mm",
    "24–35mm",
    "36–50mm",
    "51–85mm",
    "86–135mm",
    "136–200mm",
    ">200mm",
)

APERTURE_BUCKETS: tuple[str, ...] = (
    "≤f/1.8",
    "f/2–2.8",
    "f/3.2–4",
    "f/4.5–5.6",
    "f/6.3–8",
    "f/9–11",
    "≥f/13",
)

ISO_BUCKETS: tuple[str, ...] = (
    "≤200",
    "201–800",
    "801–3200",
    "3201–6400",
    ">6400",
)

HANDHELD_SHUTTER_BUCKETS: tuple[str, ...] = (
    "≥1/1000s",
    "1/500s",
    "1/250s",
    "1/125s",
    "1/60s",
    "1/30s",
    "1/15s",
    "≤1/8s",
)
TRIPOD_SHUTTER_LABEL = "Tripod (≥0.8s)"
SHUTTER_BUCKETS: tuple[str, ...] = (*HANDHELD_SHUTTER_BUCKETS, TRIPOD_SHUTTER_LABEL)


def normalize_lens_name(raw_lens: Optional[str]) -> str:
    """Normalizes EXIF lens model strings to a clean display label."""
    if not isinstance(raw_lens, str):
        return "Unknown Lens"
    cleaned = _WHITESPACE_RE.sub(" ", raw_lens.replace("\x00", " ")).strip(" -_,")
    return cleaned if cleaned else "Unknown Lens"


def normalize_camera_name(raw_camera: Optional[str]) -> str:
    """Normalizes EXIF camera make/model strings to a clean display label."""
    if not isinstance(raw_camera, str):
        return "Unknown Camera"
    cleaned = _WHITESPACE_RE.sub(" ", raw_camera.replace("\x00", " ")).strip(" -_,")
    return cleaned if cleaned else "Unknown Camera"


def classify_media_format(path: str) -> str:
    """Classifies a file path into photographer-friendly storage format buckets."""
    ext = os.path.splitext(str(path or ""))[1].lower()
    if ext in SUPPORTED_RAW_EXTENSIONS:
        return "RAW"
    if ext in _JPEG_EXTS:
        return "JPEG"
    if ext in _HEIC_EXTS:
        return "HEIC"
    if ext in _OTHER_IMG_EXTS:
        return "PNG / WebP"
    if ext in SUPPORTED_VIDEO_EXTENSIONS:
        return "Video"
    if ext in SUPPORTED_AUDIO_EXTENSIONS:
        return "Audio"
    return "Other"


def bucket_focal_length(fl_mm: Optional[float]) -> Optional[str]:
    if fl_mm is None or not math.isfinite(fl_mm) or fl_mm <= 0:
        return None
    if fl_mm < 24.0:
        return "<24mm"
    if fl_mm <= 35.0:
        return "24–35mm"
    if fl_mm <= 50.0:
        return "36–50mm"
    if fl_mm <= 85.0:
        return "51–85mm"
    if fl_mm <= 135.0:
        return "86–135mm"
    if fl_mm <= 200.0:
        return "136–200mm"
    return ">200mm"


def bucket_aperture(fnumber: Optional[float]) -> Optional[str]:
    if fnumber is None or not math.isfinite(fnumber) or fnumber <= 0:
        return None
    if fnumber <= 1.85:
        return "≤f/1.8"
    if fnumber <= 2.9:
        return "f/2–2.8"
    if fnumber <= 4.1:
        return "f/3.2–4"
    if fnumber <= 5.8:
        return "f/4.5–5.6"
    if fnumber <= 8.2:
        return "f/6.3–8"
    if fnumber <= 11.5:
        return "f/9–11"
    return "≥f/13"


def bucket_iso(iso: Optional[int]) -> Optional[str]:
    if iso is None or iso <= 0:
        return None
    if iso <= 200:
        return "≤200"
    if iso <= 800:
        return "201–800"
    if iso <= 3200:
        return "801–3200"
    if iso <= 6400:
        return "3201–6400"
    return ">6400"


def bucket_shutter_speed(exposure_time_sec: Optional[float]) -> Optional[str]:
    """Maps numeric exposure time (seconds) into photographer shutter-speed stops."""
    if (
        exposure_time_sec is None
        or isinstance(exposure_time_sec, bool)
        or not math.isfinite(float(exposure_time_sec))
        or float(exposure_time_sec) <= 0.0
    ):
        return None
    t = float(exposure_time_sec)
    if t >= 0.8:
        return TRIPOD_SHUTTER_LABEL
    if t <= 1.0 / 900.0:
        return "≥1/1000s"
    if t <= 1.0 / 380.0:
        return "1/500s"
    if t <= 1.0 / 180.0:
        return "1/250s"
    if t <= 1.0 / 90.0:
        return "1/125s"
    if t <= 1.0 / 45.0:
        return "1/60s"
    if t <= 1.0 / 22.0:
        return "1/30s"
    if t <= 1.0 / 11.0:
        return "1/15s"
    return "≤1/8s"


def format_shutter_short(exposure_time_sec: Optional[float]) -> str:
    if (
        exposure_time_sec is None
        or isinstance(exposure_time_sec, bool)
        or not math.isfinite(float(exposure_time_sec))
        or float(exposure_time_sec) <= 0.0
    ):
        return ""
    t = float(exposure_time_sec)
    if t < 0.5:
        denom = max(1, round(1.0 / t))
        return f"1/{denom}s"
    return f"{t:.1f}s"


def compute_optical_lab(
    items: list[dict[str, Any]],
    *,
    min_bucket_samples: int = 3,
) -> dict[str, Any]:
    """Computes Optical Lab diagnostics from EXIF + quality:v5 + FFT blurtype:v1.

    1. Aperture Sweet-Spot curve per lens (bokeh-fair P75 sharpness + median per f-stop).
    2. Personal Hand-Held Shutter Limit per focal range (excluding ≥0.8s tripod shots).
    3. Motion Blur vs. Defocus diagnosis breakdown (global, per-lens, and sample shots).
    """
    min_n = max(1, int(min_bucket_samples))

    # 1) Per-lens × aperture accumulators
    lens_ap: dict[str, dict[str, dict[str, Any]]] = {}
    # 2) Per-focal-range × handheld-shutter accumulators
    focal_shutter: dict[str, dict[str, dict[str, Any]]] = {}
    # 3) Blur diagnosis accumulators
    blur_lens: dict[str, dict[str, int]] = {}
    blur_samples: list[dict[str, Any]] = []

    shutter_exif_count = 0
    tripod_excluded_count = 0
    total_blurry = 0
    classified_count = 0
    motion_blur_count = 0
    defocus_count = 0
    flat_or_unknown_count = 0

    for item in items or []:
        if not isinstance(item, dict):
            continue
        lens_name = normalize_lens_name(item.get("lens_model"))
        sharp = item.get("sharpness")
        sharp_val: Optional[float] = None
        if isinstance(sharp, (int, float)) and not isinstance(sharp, bool) and math.isfinite(float(sharp)):
            if float(sharp) > 0.0:
                sharp_val = float(sharp)
        is_blurry = bool(item.get("is_blurry"))

        ap_raw = item.get("fnumber")
        b_ap = (
            bucket_aperture(float(ap_raw))
            if isinstance(ap_raw, (int, float)) and not isinstance(ap_raw, bool)
            else None
        )
        fl_raw = item.get("focal_length_35mm") or item.get("focal_length_mm")
        b_fl = (
            bucket_focal_length(float(fl_raw))
            if isinstance(fl_raw, (int, float)) and not isinstance(fl_raw, bool)
            else None
        )
        exp_raw = item.get("exposure_time_sec")
        b_sh = (
            bucket_shutter_speed(float(exp_raw))
            if isinstance(exp_raw, (int, float)) and not isinstance(exp_raw, bool)
            else None
        )
        if b_sh is not None:
            shutter_exif_count += 1
            if b_sh == TRIPOD_SHUTTER_LABEL:
                tripod_excluded_count += 1

        # Aperture Sweet-Spot accumulation (named lenses with valid sharpness + aperture)
        if lens_name != "Unknown Lens" and b_ap is not None and sharp_val is not None:
            ap_map = lens_ap.setdefault(lens_name, {})
            b_acc = ap_map.setdefault(b_ap, {"sharp_vals": [], "blurry": 0, "count": 0})
            b_acc["count"] += 1
            b_acc["sharp_vals"].append(sharp_val)
            if is_blurry:
                b_acc["blurry"] += 1

        # Hand-held shutter limit accumulation (exclude tripod >= 0.8s; need sharpness or blurry flag)
        if b_fl is not None and b_sh is not None and b_sh != TRIPOD_SHUTTER_LABEL and (sharp_val is not None or is_blurry):
            sh_map = focal_shutter.setdefault(b_fl, {})
            s_acc = sh_map.setdefault(b_sh, {"sharp_vals": [], "blurry": 0, "count": 0})
            s_acc["count"] += 1
            if sharp_val is not None:
                s_acc["sharp_vals"].append(sharp_val)
            if is_blurry:
                s_acc["blurry"] += 1

        # Blur diagnosis accumulation
        if is_blurry:
            total_blurry += 1
            btype = str(item.get("blur_type") or "").strip().lower()
            bl_acc = blur_lens.setdefault(lens_name, {"total": 0, "motion_blur": 0, "defocus": 0})
            bl_acc["total"] += 1
            if btype == "motion_blur":
                classified_count += 1
                motion_blur_count += 1
                bl_acc["motion_blur"] += 1
            elif btype == "defocus":
                classified_count += 1
                defocus_count += 1
                bl_acc["defocus"] += 1
            else:
                flat_or_unknown_count += 1

            if btype in ("motion_blur", "defocus"):
                p = str(item.get("path") or "")
                blur_samples.append(
                    {
                        "path": p,
                        "name": os.path.basename(p) if p else "",
                        "blur_type": btype,
                        "angle_deg": item.get("blur_angle_deg"),
                        "confidence": round(float(item.get("blur_confidence") or 0.0), 2),
                        "anisotropy": round(float(item.get("blur_anisotropy") or 0.0), 3),
                        "lens": lens_name,
                        "fnumber": round(float(ap_raw), 1) if isinstance(ap_raw, (int, float)) else None,
                        "shutter": format_shutter_short(float(exp_raw)) if isinstance(exp_raw, (int, float)) else "",
                        "sharpness": round(sharp_val, 1) if sharp_val is not None else 0.0,
                    }
                )

    # Finalize 1: Lens Aperture Sweet-Spots
    lens_sweet_spots: list[dict[str, Any]] = []
    for lens_name, ap_map in lens_ap.items():
        total_shots = sum(v["count"] for v in ap_map.values())
        populated: list[dict[str, Any]] = []
        all_buckets: list[dict[str, Any]] = []
        for label in APERTURE_BUCKETS:
            acc = ap_map.get(label)
            if not acc or acc["count"] <= 0:
                all_buckets.append(
                    {
                        "label": label,
                        "count": 0,
                        "median_sharpness": 0.0,
                        "p75_sharpness": 0.0,
                        "sharp_rate_pct": 0.0,
                        "blurry_rate_pct": 0.0,
                        "is_sweet_spot": False,
                    }
                )
                continue
            arr = np.asarray(acc["sharp_vals"], dtype=np.float32)
            med = round(float(np.median(arr)), 1)
            # Bokeh-fair P75: portraits shot wide open often have soft backgrounds, so
            # using P75 sharpness reduces shallow-DoF bias when comparing f/1.8 vs f/5.6.
            p75 = round(float(np.percentile(arr, 75)), 1)
            cnt = int(acc["count"])
            blur_pct = round((acc["blurry"] / cnt) * 100.0, 1)
            sharp_pct = round(100.0 - blur_pct, 1)
            b_row = {
                "label": label,
                "count": cnt,
                "median_sharpness": med,
                "p75_sharpness": p75,
                "sharp_rate_pct": sharp_pct,
                "blurry_rate_pct": blur_pct,
                "is_sweet_spot": False,
            }
            all_buckets.append(b_row)
            if cnt >= min_n:
                populated.append(b_row)

        if not populated:
            continue

        best_row = max(populated, key=lambda r: (r["p75_sharpness"], r["sharp_rate_pct"], r["count"]))
        best_row["is_sweet_spot"] = True
        wide_row = populated[0]
        gain_pct: Optional[float] = None
        if wide_row["label"] != best_row["label"] and wide_row["p75_sharpness"] > 0:
            gain_pct = round(((best_row["p75_sharpness"] - wide_row["p75_sharpness"]) / wide_row["p75_sharpness"]) * 100.0, 1)

        if len(populated) < 2:
            insight = f"Most shots at {best_row['label']} (P75 sharpness {int(round(best_row['p75_sharpness']))}, n={best_row['count']}) — shoot more f-stops to map full curve."
        elif wide_row["label"] == best_row["label"]:
            insight = f"Strong wide open at {best_row['label']} (P75 sharpness {int(round(best_row['p75_sharpness']))}, {best_row['sharp_rate_pct']:.0f}% sharp)."
        elif gain_pct is not None and gain_pct >= 8.0:
            insight = f"Sweet spot at {best_row['label']} (+{gain_pct:.0f}% sharper than wide-open {wide_row['label']})."
        else:
            insight = f"Peak sharpness at {best_row['label']} (consistent performance from {wide_row['label']})."

        lens_sweet_spots.append(
            {
                "lens": lens_name,
                "total_shots": total_shots,
                "qualified_buckets": len(populated),
                "best_bucket": best_row["label"],
                "best_p75_sharpness": best_row["p75_sharpness"],
                "wide_open_bucket": wide_row["label"],
                "sweet_spot_gain_pct": gain_pct,
                "insight": insight,
                "buckets": all_buckets,
            }
        )
    lens_sweet_spots.sort(key=lambda r: (-r["qualified_buckets"], -r["total_shots"], r["lens"].lower()))
    lens_sweet_spots = lens_sweet_spots[:12]

    # Finalize 2: Personal Hand-Held Shutter Limits per Focal Range
    handheld_limits: list[dict[str, Any]] = []
    for fl_label in FOCAL_LENGTH_BUCKETS:
        sh_map = focal_shutter.get(fl_label)
        if not sh_map:
            continue
        total_fl = sum(v["count"] for v in sh_map.values())
        populated_sh: list[dict[str, Any]] = []
        all_sh_buckets: list[dict[str, Any]] = []
        for sh_label in HANDHELD_SHUTTER_BUCKETS:
            acc = sh_map.get(sh_label)
            if not acc or acc["count"] <= 0:
                all_sh_buckets.append(
                    {
                        "label": sh_label,
                        "count": 0,
                        "sharp_rate_pct": 0.0,
                        "blurry_rate_pct": 0.0,
                        "median_sharpness": 0.0,
                        "is_cliff": False,
                        "is_safe_limit": False,
                    }
                )
                continue
            cnt = int(acc["count"])
            blur_pct = round((acc["blurry"] / cnt) * 100.0, 1)
            sharp_pct = round(100.0 - blur_pct, 1)
            med_sh = (
                round(float(np.median(np.asarray(acc["sharp_vals"], dtype=np.float32))), 1)
                if acc["sharp_vals"]
                else 0.0
            )
            row = {
                "label": sh_label,
                "count": cnt,
                "sharp_rate_pct": sharp_pct,
                "blurry_rate_pct": blur_pct,
                "median_sharpness": med_sh,
                "is_cliff": False,
                "is_safe_limit": False,
            }
            all_sh_buckets.append(row)
            if cnt >= min_n:
                populated_sh.append(row)

        if not populated_sh:
            continue

        # Detect the first significant drop from fast -> slow shutter speeds
        safe_row: Optional[dict[str, Any]] = None
        cliff_row: Optional[dict[str, Any]] = None
        drop_pp: Optional[float] = None
        running_high = populated_sh[0]
        for idx in range(1, len(populated_sh)):
            prev_row = populated_sh[idx - 1]
            cur_row = populated_sh[idx]
            if prev_row["sharp_rate_pct"] >= running_high["sharp_rate_pct"]:
                running_high = prev_row
            step_drop = prev_row["sharp_rate_pct"] - cur_row["sharp_rate_pct"]
            cum_drop = running_high["sharp_rate_pct"] - cur_row["sharp_rate_pct"]
            if (step_drop >= 15.0 or (cum_drop >= 20.0 and cur_row["sharp_rate_pct"] < 70.0)) and prev_row["sharp_rate_pct"] >= 55.0:
                safe_row = prev_row
                cliff_row = cur_row
                drop_pp = round(prev_row["sharp_rate_pct"] - cur_row["sharp_rate_pct"], 1)
                safe_row["is_safe_limit"] = True
                cliff_row["is_cliff"] = True
                break

        if cliff_row is not None and safe_row is not None:
            insight = (
                f"Sharp rate drops from {safe_row['sharp_rate_pct']:.0f}% at {safe_row['label']} "
                f"to {cliff_row['sharp_rate_pct']:.0f}% at {cliff_row['label']} — keep ≥ {safe_row['label']}."
            )
        elif len(populated_sh) >= 2:
            slowest = populated_sh[-1]
            slowest["is_safe_limit"] = True
            insight = f"Steady hand-held down to {slowest['label']} ({slowest['sharp_rate_pct']:.0f}% sharp, n={total_fl})."
        else:
            only = populated_sh[0]
            only["is_safe_limit"] = True
            insight = f"Mostly shot at {only['label']} ({only['sharp_rate_pct']:.0f}% sharp, n={only['count']})."

        handheld_limits.append(
            {
                "focal_bucket": fl_label,
                "total_shots": total_fl,
                "safe_bucket": safe_row["label"] if safe_row else populated_sh[-1]["label"],
                "cliff_bucket": cliff_row["label"] if cliff_row else None,
                "safe_sharp_rate_pct": safe_row["sharp_rate_pct"] if safe_row else populated_sh[-1]["sharp_rate_pct"],
                "cliff_sharp_rate_pct": cliff_row["sharp_rate_pct"] if cliff_row else None,
                "drop_pp": drop_pp,
                "insight": insight,
                "buckets": all_sh_buckets,
            }
        )

    # Finalize 3: Blur Diagnosis (Motion Blur vs Defocus)
    blur_by_lens = [
        {
            "lens": lname,
            "total_blurry": v["total"],
            "motion_blur": v["motion_blur"],
            "defocus": v["defocus"],
            "dominant_cause": (
                "motion_blur"
                if v["motion_blur"] > v["defocus"]
                else ("defocus" if v["defocus"] > v["motion_blur"] else "mixed")
            ),
        }
        for lname, v in sorted(blur_lens.items(), key=lambda kv: (-kv[1]["total"], kv[0].lower()))
        if v["motion_blur"] + v["defocus"] > 0
    ][:10]

    blur_samples.sort(key=lambda s: (-s["confidence"], -s["anisotropy"]))
    blur_samples = blur_samples[:16]

    denom = max(1, classified_count)
    return {
        "summary": {
            "lenses_profiled": len(lens_sweet_spots),
            "focal_ranges_profiled": len(handheld_limits),
            "shutter_exif_count": shutter_exif_count,
            "tripod_excluded_count": tripod_excluded_count,
            "min_bucket_samples": min_n,
        },
        "lens_sweet_spots": lens_sweet_spots,
        "handheld_limits": handheld_limits,
        "blur_diagnosis": {
            "total_blurry": total_blurry,
            "classified_count": classified_count,
            "motion_blur_count": motion_blur_count,
            "defocus_count": defocus_count,
            "flat_or_unknown_count": flat_or_unknown_count,
            "motion_blur_pct": round((motion_blur_count / denom) * 100.0, 1) if classified_count else 0.0,
            "defocus_pct": round((defocus_count / denom) * 100.0, 1) if classified_count else 0.0,
            "by_lens": blur_by_lens,
            "samples": blur_samples,
        },
    }


def _extract_year(item: dict[str, Any]) -> str:
    for key in ("date_taken", "datetime", "exif_datetime"):
        raw = item.get(key)
        if isinstance(raw, str):
            m = _YEAR_RE.match(raw)
            if m:
                return m.group(1)
    for key in ("capture_ts", "mtime"):
        ts = item.get(key)
        if isinstance(ts, (int, float)) and not isinstance(ts, bool) and math.isfinite(float(ts)):
            if float(ts) > 0:
                try:
                    yr = datetime.fromtimestamp(float(ts)).year
                    if 1970 <= yr <= 2100:
                        return str(yr)
                except (OSError, OverflowError, ValueError):
                    pass
    return "Unknown"


def _finalize_group_rows(groups: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name, acc in groups.items():
        count = int(acc["photo_count"])
        sharp_list = acc["sharpness_vals"]
        median_sharp = (
            round(float(np.median(np.asarray(sharp_list, dtype=np.float32))), 1)
            if sharp_list
            else 0.0
        )
        face_photos = int(acc["face_photos"])
        blink_denom = face_photos if face_photos > 0 else count
        rows.append(
            {
                "name": name,
                "photo_count": count,
                "total_bytes": int(acc["total_bytes"]),
                "median_sharpness": median_sharp,
                "blurry_rate_pct": round((acc["blurry_count"] / count) * 100.0, 1) if count > 0 else 0.0,
                "blink_rate_pct": round((acc["blink_count"] / blink_denom) * 100.0, 1) if blink_denom > 0 else 0.0,
                "best_keeper_rate_pct": round((acc["best_count"] / count) * 100.0, 1) if count > 0 else 0.0,
            }
        )
    rows.sort(key=lambda r: (-r["photo_count"], -r["total_bytes"], r["name"].lower()))
    return rows


def aggregate_gear_analytics(
    items: list[dict[str, Any]],
    duplicate_waste_bytes: int = 0,
) -> dict[str, Any]:
    """Aggregates lens/camera stats, exposure histograms, and storage breakdown."""
    lens_groups: dict[str, dict[str, Any]] = {}
    camera_groups: dict[str, dict[str, Any]] = {}

    fl_counts = {k: 0 for k in FOCAL_LENGTH_BUCKETS}
    ap_counts = {k: 0 for k in APERTURE_BUCKETS}
    iso_counts = {k: 0 for k in ISO_BUCKETS}
    shutter_counts = {k: 0 for k in SHUTTER_BUCKETS}

    year_storage: dict[str, dict[str, int]] = {}
    format_storage: dict[str, dict[str, int]] = {}

    total_bytes = 0
    total_files = 0
    exif_files = 0

    clutter_count = 0
    clutter_bytes = 0
    blurry_count_all = 0
    blurry_bytes = 0
    blink_count_all = 0
    exposure_issue_count = 0
    smiling_count = 0
    eye_contact_count = 0
    people_groups: dict[str, dict[str, Any]] = {}

    def _get_acc(store: dict[str, dict[str, Any]], key: str) -> dict[str, Any]:
        acc = store.get(key)
        if acc is None:
            acc = {
                "photo_count": 0,
                "total_bytes": 0,
                "sharpness_vals": [],
                "blurry_count": 0,
                "blink_count": 0,
                "face_photos": 0,
                "best_count": 0,
            }
            store[key] = acc
        return acc

    for item in items or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "")
        size = int(item.get("size") or 0)
        if size < 0:
            size = 0
        total_files += 1
        total_bytes += size

        fmt = classify_media_format(path)
        f_acc = format_storage.setdefault(fmt, {"count": 0, "bytes": 0})
        f_acc["count"] += 1
        f_acc["bytes"] += size

        yr = _extract_year(item)
        y_acc = year_storage.setdefault(yr, {"count": 0, "bytes": 0})
        y_acc["count"] += 1
        y_acc["bytes"] += size

        has_any_gear = any(
            item.get(k) is not None
            for k in ("camera", "lens_model", "focal_length_mm", "focal_length_35mm", "fnumber", "iso")
        )
        if has_any_gear:
            exif_files += 1

        lens_name = normalize_lens_name(item.get("lens_model"))
        cam_name = normalize_camera_name(item.get("camera"))

        sharp = item.get("sharpness")
        sharp_val: Optional[float] = None
        if isinstance(sharp, (int, float)) and not isinstance(sharp, bool) and math.isfinite(float(sharp)):
            if float(sharp) > 0.0:
                sharp_val = float(sharp)

        is_blurry = bool(item.get("is_blurry"))
        is_blink = bool(item.get("is_blink")) or bool(item.get("any_eyes_closed"))
        has_face = int(item.get("face_count") or 0) > 0
        is_best = bool(item.get("is_best"))
        is_smiling = bool(item.get("any_smiling"))
        is_eye_contact = bool(item.get("any_looking_at_camera")) and not is_blink
        clutter_type = str(item.get("clutter_type") or "").strip()
        exp_status = str(item.get("exposure_status") or "").strip()

        if clutter_type:
            clutter_count += 1
            clutter_bytes += size
        if is_blurry:
            blurry_count_all += 1
            blurry_bytes += size
        if is_blink:
            blink_count_all += 1
        if exp_status in ("overexposed", "underexposed"):
            exposure_issue_count += 1
        if is_smiling:
            smiling_count += 1
        if is_eye_contact:
            eye_contact_count += 1

        raw_people = item.get("people")
        raw_faces = item.get("faces") if isinstance(item.get("faces"), list) else []
        if isinstance(raw_people, list):
            seen_pids: set[str] = set()
            for pe in raw_people:
                if not isinstance(pe, dict):
                    continue
                pid = str(pe.get("person_id") or "").strip()
                pname = str(pe.get("name") or "").strip()
                if not pid or not pname or pid in seen_pids:
                    continue
                seen_pids.add(pid)
                p_acc = people_groups.get(pid)
                if p_acc is None:
                    p_acc = {
                        "person_id": pid,
                        "name": pname,
                        "is_priority": bool(pe.get("is_priority")),
                        "is_named": bool(pe.get("is_named")),
                        "photo_count": 0,
                        "smile_count": 0,
                        "eye_contact_count": 0,
                        "blink_count": 0,
                    }
                    people_groups[pid] = p_acc

                # Prefer per-face metrics when face_idx maps to item["faces"] so group-photo
                # blinks/smiles from OTHER people don't skew this person's individual rates.
                f_idx = pe.get("face_idx")
                matched_face: Optional[dict[str, Any]] = None
                if isinstance(f_idx, int) and 0 <= f_idx < len(raw_faces) and isinstance(raw_faces[f_idx], dict):
                    matched_face = raw_faces[f_idx]
                if matched_face is not None:
                    p_blink = bool(matched_face.get("eyes_closed") or matched_face.get("is_blink"))
                    p_smile = bool(matched_face.get("is_smiling") or matched_face.get("smiling"))
                    p_eye = bool(matched_face.get("looking_at_camera") or matched_face.get("eye_contact")) and not p_blink
                else:
                    p_blink = is_blink
                    p_smile = is_smiling
                    p_eye = is_eye_contact

                p_acc["photo_count"] += 1
                if p_smile:
                    p_acc["smile_count"] += 1
                if p_eye:
                    p_acc["eye_contact_count"] += 1
                if p_blink:
                    p_acc["blink_count"] += 1

        for store, gname in ((lens_groups, lens_name), (camera_groups, cam_name)):
            acc = _get_acc(store, gname)
            acc["photo_count"] += 1
            acc["total_bytes"] += size
            if sharp_val is not None:
                acc["sharpness_vals"].append(sharp_val)
            if is_blurry:
                acc["blurry_count"] += 1
            if has_face:
                acc["face_photos"] += 1
            if is_blink:
                acc["blink_count"] += 1
            if is_best:
                acc["best_count"] += 1

        # Histograms (prefer 35mm equivalent focal length when available)
        fl_raw = item.get("focal_length_35mm") or item.get("focal_length_mm")
        if isinstance(fl_raw, (int, float)) and not isinstance(fl_raw, bool):
            b_fl = bucket_focal_length(float(fl_raw))
            if b_fl:
                fl_counts[b_fl] += 1

        ap_raw = item.get("fnumber")
        if isinstance(ap_raw, (int, float)) and not isinstance(ap_raw, bool):
            b_ap = bucket_aperture(float(ap_raw))
            if b_ap:
                ap_counts[b_ap] += 1

        iso_raw = item.get("iso")
        if isinstance(iso_raw, (int, float)) and not isinstance(iso_raw, bool):
            b_iso = bucket_iso(int(iso_raw))
            if b_iso:
                iso_counts[b_iso] += 1

        exp_raw = item.get("exposure_time_sec")
        if isinstance(exp_raw, (int, float)) and not isinstance(exp_raw, bool):
            b_sh = bucket_shutter_speed(float(exp_raw))
            if b_sh:
                shutter_counts[b_sh] += 1

    waste_bytes = max(0, int(duplicate_waste_bytes or 0))
    waste_pct = round((waste_bytes / total_bytes) * 100.0, 1) if total_bytes > 0 else 0.0

    by_year = [
        {"label": yr, "count": v["count"], "bytes": v["bytes"]}
        for yr, v in sorted(
            year_storage.items(),
            key=lambda kv: (kv[0] == "Unknown", kv[0]),
        )
    ]
    by_format = [
        {"label": fmt, "count": v["count"], "bytes": v["bytes"]}
        for fmt, v in sorted(
            format_storage.items(),
            key=lambda kv: (-kv[1]["bytes"], -kv[1]["count"], kv[0]),
        )
    ]

    top_people = [
        {
            "person_id": p["person_id"],
            "name": p["name"],
            "is_priority": p["is_priority"],
            "is_named": p["is_named"],
            "photo_count": p["photo_count"],
            "smile_rate_pct": round((p["smile_count"] / p["photo_count"]) * 100.0, 1) if p["photo_count"] > 0 else 0.0,
            "eye_contact_rate_pct": round((p["eye_contact_count"] / p["photo_count"]) * 100.0, 1) if p["photo_count"] > 0 else 0.0,
            "blink_rate_pct": round((p["blink_count"] / p["photo_count"]) * 100.0, 1) if p["photo_count"] > 0 else 0.0,
        }
        for p in sorted(
            people_groups.values(),
            key=lambda x: (-int(x["is_priority"]), -int(x["is_named"]), -x["photo_count"], x["name"].lower()),
        )[:10]
    ]

    return {
        "summary": {
            "total_files": total_files,
            "exif_files": exif_files,
            "total_bytes": total_bytes,
            "duplicate_waste_bytes": waste_bytes,
            "waste_pct": waste_pct,
            "unique_lenses": sum(1 for k in lens_groups if k != "Unknown Lens"),
            "unique_cameras": sum(1 for k in camera_groups if k != "Unknown Camera"),
        },
        "insights": {
            "clutter_count": clutter_count,
            "clutter_bytes": clutter_bytes,
            "blurry_count": blurry_count_all,
            "blurry_bytes": blurry_bytes,
            "blink_count": blink_count_all,
            "exposure_issue_count": exposure_issue_count,
            "smiling_count": smiling_count,
            "eye_contact_count": eye_contact_count,
            "top_people": top_people,
        },
        "lenses": _finalize_group_rows(lens_groups),
        "cameras": _finalize_group_rows(camera_groups),
        "histograms": {
            "focal_length": [{"label": k, "count": fl_counts[k]} for k in FOCAL_LENGTH_BUCKETS],
            "aperture": [{"label": k, "count": ap_counts[k]} for k in APERTURE_BUCKETS],
            "iso": [{"label": k, "count": iso_counts[k]} for k in ISO_BUCKETS],
            "shutter": [{"label": k, "count": shutter_counts[k]} for k in SHUTTER_BUCKETS],
        },
        "storage": {
            "by_year": by_year,
            "by_format": by_format,
        },
        "optical_lab": compute_optical_lab(items),
    }


__all__ = [
    "APERTURE_BUCKETS",
    "FOCAL_LENGTH_BUCKETS",
    "HANDHELD_SHUTTER_BUCKETS",
    "ISO_BUCKETS",
    "SHUTTER_BUCKETS",
    "TRIPOD_SHUTTER_LABEL",
    "aggregate_gear_analytics",
    "bucket_aperture",
    "bucket_focal_length",
    "bucket_iso",
    "bucket_shutter_speed",
    "classify_media_format",
    "compute_optical_lab",
    "format_shutter_short",
    "normalize_camera_name",
    "normalize_lens_name",
]
