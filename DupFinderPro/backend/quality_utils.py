"""Pure-NumPy image quality scoring (512px multi-scale tile Laplacian+Tenengrad sharpness + highlight/shadow exposure check + resolution + size + EXIF) and EXIF summary extraction."""

import logging
import math
import os
import re
from typing import Any, Optional

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from backend.af_points import extract_af_points
from backend.geo_tagger import reverse_geocode
from utils.helpers import win_long_path
from utils.image_io import get_native_image_size, is_raw_path, open_image_header_safe, open_image_safe

logger = logging.getLogger(__name__)

QUALITY_CACHE_ALGO = "quality:v5"
EXIF_CACHE_ALGO = "exif:v1"
BLUR_TYPE_CACHE_ALGO = "blurtype:v1"

# Standard EXIF tag IDs
_TAG_MAKE = 271
_TAG_MODEL = 272
_TAG_DATETIME = 306
_TAG_EXIF_IFD = 0x8769
_TAG_GPS_IFD = 34853
_TAG_EXPOSURE_TIME = 33434
_TAG_FNUMBER = 33437
_TAG_ISO = 34855
_TAG_DATETIME_ORIGINAL = 36867
_TAG_DATETIME_DIGITIZED = 36868
_TAG_FOCAL_LENGTH = 37386
_TAG_FOCAL_LENGTH_35MM = 41989
_TAG_LENS_MAKE = 42035
_TAG_LENS_MODEL = 42036

_COPY_NAME_SUBSTRINGS = (
    "- copy",
    "- kopie",
    "_copy",
    "_kopie",
    "copy of ",
    "kopie von ",
    "_dup",
    " duplicate",
)
_COPY_NAME_RE = re.compile(
    r"(?:\(\s*\d{1,3}\s*\)|\[\s*\d{1,3}\s*\]|\s+-\s*(?:copy|kopie)\b)",
    re.IGNORECASE,
)


def is_copy_like_filename(filename_or_path: str) -> bool:
    """Returns True if the file stem matches common copy/duplicate naming patterns."""
    if not filename_or_path or not isinstance(filename_or_path, str):
        return False
    base = os.path.basename(filename_or_path.strip())
    if not base:
        return False
    stem = os.path.splitext(base)[0].lower()
    if not stem:
        return False
    if any(token in stem for token in _COPY_NAME_SUBSTRINGS):
        return True
    return bool(_COPY_NAME_RE.search(stem))

_RELEVANT_BASE_TAGS = (_TAG_MAKE, _TAG_MODEL, _TAG_DATETIME)
_RELEVANT_SUB_TAGS = (
    _TAG_DATETIME_ORIGINAL,
    _TAG_EXPOSURE_TIME,
    _TAG_FNUMBER,
    _TAG_ISO,
    _TAG_FOCAL_LENGTH,
)


def _to_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    try:
        # PIL IFDRational or (num, den) tuple
        if isinstance(val, tuple) and len(val) == 2 and val[1]:
            return float(val[0]) / float(val[1])
        return float(val)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _to_clean_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, bytes):
        text = val.decode("utf-8", errors="ignore").strip("\x00 ").strip()
        return text or None
    text = str(val).strip("\x00 ").strip()
    return text or None


def _format_exposure(val: Any) -> Optional[str]:
    f = _to_float(val)
    if f is None or f <= 0:
        return None
    if f < 1.0:
        denom = round(1.0 / f)
        if denom > 0:
            return f"1/{denom} s"
    return f"{f:.2f} s"


def _format_fnumber(val: Any) -> Optional[str]:
    f = _to_float(val)
    if f is None or f <= 0:
        return None
    return f"f/{f:.1f}"


def _format_focal_length(val: Any) -> Optional[str]:
    f = _to_float(val)
    if f is None or f <= 0:
        return None
    if abs(f - round(f)) < 0.05:
        return f"{int(round(f))} mm"
    return f"{f:.1f} mm"


def _format_iso(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, (list, tuple)) and val:
        val = val[0]
    try:
        return str(int(val))
    except (TypeError, ValueError):
        return _to_clean_str(val)


def _collect_exif_dicts(img: Image.Image) -> tuple[dict[int, Any], dict[int, Any]]:
    base_exif: dict[int, Any] = {}
    sub_exif: dict[int, Any] = {}
    try:
        exif = img.getexif()
        if exif:
            base_exif = dict(exif)
            try:
                ifd = exif.get_ifd(_TAG_EXIF_IFD)
                if ifd:
                    sub_exif = dict(ifd)
            except Exception:
                pass
    except Exception:
        pass
    return base_exif, sub_exif


def _top_tile_energy(energy_map: np.ndarray, grid: int = 6, top_frac: float = 0.25) -> float:
    """Computes subject-salient focus energy from the sharpest tiles in a grid.

    Inner rule-of-thirds tiles receive a mild spatial prior (1.15x vs 0.85x border) so
    portraits/macros with shallow depth of field and creamy bokeh are scored on their
    in-focus subject rather than penalized for out-of-focus backgrounds.
    """
    h, w = energy_map.shape
    if h < grid * 4 or w < grid * 4:
        return float(np.mean(energy_map))
    th = h // grid
    tw = w // grid
    cropped = energy_map[: th * grid, : tw * grid]
    tiles = cropped.reshape(grid, th, grid, tw).mean(axis=(1, 3))

    weights = np.full((grid, grid), 0.65, dtype=np.float32)
    if grid >= 4:
        weights[1:-1, 1:-1] = 1.35
    weighted = (tiles * weights).ravel()

    k = max(1, int(round(weighted.size * top_frac)))
    top_vals = np.partition(weighted, weighted.size - k)[-k:]
    return float(np.mean(top_vals))


def _laplacian_variance(gray_img: Image.Image) -> float:
    """Computes denoised multi-scale subject-salient focus sharpness (Laplacian + Tenengrad).

    1. Applies a light Gaussian blur (radius=0.6) to suppress high-ISO sensor grain while
       preserving genuine micro-contrast at up to 512x512 resolution.
    2. Combines 3x3 Laplacian energy (55%) with 3x3 Sobel Tenengrad gradient energy (45%)
       for superior resistance to noise and motion blur.
    3. Scores the sharpest 25% of tiles on a 6x6 grid (75% weight) blended with the full
       frame (25% weight) so shallow-DoF bokeh portraits are not penalized.
    4. Modulates by the High-to-Mid multi-scale frequency ratio (full vs 2x downsampled)
       to separate tack-sharp focus from out-of-focus / upscaled softness.
    """
    if gray_img.width < 3 or gray_img.height < 3:
        return 0.0
    denoised = gray_img.filter(ImageFilter.GaussianBlur(radius=0.6))
    arr = np.asarray(denoised, dtype=np.float32)
    if arr.ndim != 2 or arr.shape[0] < 3 or arr.shape[1] < 3:
        return 0.0

    lap = (
        arr[:-2, 1:-1]
        + arr[2:, 1:-1]
        + arr[1:-1, :-2]
        + arr[1:-1, 2:]
        - 4.0 * arr[1:-1, 1:-1]
    )
    lap_sq = lap * lap

    gx = (
        -arr[:-2, :-2] + arr[:-2, 2:]
        - 2.0 * arr[1:-1, :-2] + 2.0 * arr[1:-1, 2:]
        - arr[2:, :-2] + arr[2:, 2:]
    )
    gy = (
        -arr[:-2, :-2] - 2.0 * arr[:-2, 1:-1] - arr[:-2, 2:]
        + arr[2:, :-2] + 2.0 * arr[2:, 1:-1] + arr[2:, 2:]
    )
    grad_sq = (gx * gx + gy * gy) * (1.0 / 16.0)

    energy = 0.55 * lap_sq + 0.45 * grad_sq
    full_mean = float(np.mean(energy))
    h, w = arr.shape
    if h >= 48 and w >= 48:
        tile_focus = _top_tile_energy(energy, grid=6, top_frac=0.25)
        base_sharpness = 0.85 * tile_focus + 0.15 * full_mean
    else:
        base_sharpness = full_mean

    # Multi-scale focus confidence: genuinely sharp images retain strong high-frequency
    # Laplacian energy at full scale relative to a 2x downsampled version.
    if h >= 96 and w >= 96 and base_sharpness > 1e-4:
        hh = h // 2
        hw = w // 2
        arr_half = 0.25 * (
            arr[0 : 2 * hh : 2, 0 : 2 * hw : 2]
            + arr[1 : 2 * hh : 2, 0 : 2 * hw : 2]
            + arr[0 : 2 * hh : 2, 1 : 2 * hw : 2]
            + arr[1 : 2 * hh : 2, 1 : 2 * hw : 2]
        )
        lap_half = (
            arr_half[:-2, 1:-1]
            + arr_half[2:, 1:-1]
            + arr_half[1:-1, :-2]
            + arr_half[1:-1, 2:]
            - 4.0 * arr_half[1:-1, 1:-1]
        )
        full_lap_top = _top_tile_energy(lap_sq, grid=6, top_frac=0.25)
        half_lap_top = _top_tile_energy(lap_half * lap_half, grid=6, top_frac=0.25)
        if half_lap_top > 1e-3:
            hf_ratio = full_lap_top / half_lap_top
            scale_factor = min(1.15, max(0.35, 0.35 + 0.80 * min(1.0, hf_ratio / 0.85)))
            base_sharpness *= scale_factor

    return float(max(0.0, base_sharpness))


def classify_exposure_status(gray_u8: np.ndarray) -> str:
    """Classifies grayscale pixel exposure into 'balanced', 'overexposed', 'underexposed', or 'backlit'."""
    arr = np.asarray(gray_u8, dtype=np.uint8)
    if arr.size == 0:
        return "balanced"
    bright_245 = float(np.mean(arr >= 245))
    dark_45 = float(np.mean(arr <= 45))
    if bright_245 > 0.08 and dark_45 > 0.30:
        return "backlit"
    high_250 = float(np.mean(arr >= 250))
    if high_250 > 0.12:
        return "overexposed"
    low_15 = float(np.mean(arr <= 15))
    if low_15 > 0.28:
        return "underexposed"
    return "balanced"


def estimate_horizon_tilt(gray_u8: np.ndarray) -> float:
    """Estimates dominant near-horizontal horizon tilt in degrees via Canny + HoughLinesP.

    Keeps long segments (`length >= 0.18 * width`) within `[-12.0, +12.0]` degrees.
    Returns the length-weighted median angle (rounded to 0.1 deg) when at least 2
    consistent segments (`IQR <= 2.0 deg`) have `abs(angle) >= 1.5 deg`, else `0.0`.
    Safely falls back to `0.0` if OpenCV (`cv2`) is unavailable.
    """
    arr = np.asarray(gray_u8, dtype=np.uint8)
    if arr.ndim != 2:
        return 0.0
    h, w = arr.shape
    if h < 64 or w < 64:
        return 0.0
    try:
        import cv2  # type: ignore[import-untyped]
    except Exception:
        # Pure-NumPy Radon / vertical-edge projection fallback (works without OpenCV)
        f = arr.astype(np.float32)
        v_edge = np.abs(f[1:, :] - f[:-1, :])
        # Keep only strong horizontal-edge pixels (suppresses uniform texture noise & soft portraits)
        v_edge = np.where(v_edge > 42.0, v_edge, 0.0)
        eh, ew = v_edge.shape
        if float(np.count_nonzero(v_edge)) < max(60.0, 0.35 * ew):
            return 0.0
        # Subsample horizontally to <= 200 columns for <2ms runtime
        step_x = max(1, ew // 200)
        sub = v_edge[:, ::step_x]
        sh, sw = sub.shape
        xs = np.arange(sw, dtype=np.float32) - (sw * 0.5)
        ys = np.arange(sh, dtype=np.int32)[:, None]
        best_angle = 0.0
        best_peak = 0.0
        peaks: list[float] = []
        for ang_i in range(-24, 25):  # -12.0 .. +12.0 deg in 0.5 deg steps
            ang = ang_i * 0.5
            # Positive angle: line slopes down to the right (y increases with x)
            shifts = np.rint(xs * math.tan(math.radians(ang)) * step_x).astype(np.int32)[None, :]
            src_y = ys + shifts
            valid = (src_y >= 0) & (src_y < sh)
            clipped = np.clip(src_y, 0, sh - 1)
            aligned = np.where(valid, sub[clipped, np.arange(sw)[None, :]], 0.0)
            peak = float(np.max(aligned.sum(axis=1)))
            peaks.append(peak)
            if peak > best_peak:
                best_peak = peak
                best_angle = ang
        med_peak = float(np.median(peaks)) if peaks else 0.0
        if best_peak < max(1.0, med_peak * 1.85):
            return 0.0
        if 2.0 <= abs(best_angle) <= 12.0:
            return round(best_angle, 1)
        return 0.0

    try:
        min_len = max(24, int(round(0.18 * w)))
        edges = cv2.Canny(arr, 60, 160)
        lines = cv2.HoughLinesP(
            edges,
            rho=1.0,
            theta=math.pi / 180.0,
            threshold=max(40, int(w * 0.12)),
            minLineLength=min_len,
            maxLineGap=max(8, int(w * 0.03)),
        )
    except Exception:
        return 0.0

    if lines is None or len(lines) < 2:
        return 0.0

    angles: list[float] = []
    weights: list[float] = []
    min_len_f = 0.18 * float(w)
    for seg in lines:
        x1, y1, x2, y2 = (float(seg[0][0]), float(seg[0][1]), float(seg[0][2]), float(seg[0][3]))
        dx = x2 - x1
        dy = y2 - y1
        if dx < 0.0:
            dx = -dx
            dy = -dy
        length = math.hypot(dx, dy)
        if length < min_len_f or dx < 1e-6:
            continue
        deg = math.degrees(math.atan2(dy, dx))
        if -12.0 <= deg <= 12.0:
            angles.append(deg)
            weights.append(length)

    if len(angles) < 2:
        return 0.0

    ang_arr = np.asarray(angles, dtype=np.float64)
    w_arr = np.asarray(weights, dtype=np.float64)
    q25, q75 = np.percentile(ang_arr, [25.0, 75.0])
    if float(q75 - q25) > 2.0:
        return 0.0

    # Length-weighted median
    order = np.argsort(ang_arr)
    ang_sorted = ang_arr[order]
    w_sorted = w_arr[order]
    cum_w = np.cumsum(w_sorted)
    half_w = 0.5 * float(cum_w[-1])
    med_idx = int(np.searchsorted(cum_w, half_w))
    med_angle = float(ang_sorted[min(med_idx, len(ang_sorted) - 1)])

    if abs(med_angle) >= 1.5:
        return round(med_angle, 1)
    return 0.0


def compute_image_quality(
    path: str,
    size: int = 0,
    resolution: Optional[tuple[int, int]] = None,
) -> dict[str, Any]:
    """
    Computes an automatic quality score (0.0-100.0) combining:
      - Resolution (40%)
      - Multi-scale tile-salient Laplacian+Tenengrad sharpness on max 512x512 grayscale (35%)
      - File size (15%)
      - EXIF completeness (10%)
      - Exposure clipping penalties (blown highlights >15% at >=252, crushed shadows >40% at <=4)
      - Pixel exposure classification (`exposure_status`) and tilted-horizon estimation (`horizon_tilt_deg`)
    """
    default_result = {
        "quality_score": 0.0,
        "sharpness": 0.0,
        "has_exif": False,
        "exposure_status": "balanced",
        "horizon_tilt_deg": 0.0,
        "is_tilted_horizon": False,
    }
    if not path or not os.path.isfile(path):
        return default_result

    try:
        file_size = int(size) if size and size > 0 else os.path.getsize(path)
    except OSError:
        file_size = 0

    try:
        lp = win_long_path(path)
        with open_image_safe(lp, max_dim=512) as img:
            orig_w, orig_h = (
                (int(resolution[0]), int(resolution[1]))
                if resolution and len(resolution) == 2
                else get_native_image_size(img)
            )

            base_exif, sub_exif = _collect_exif_dicts(img)
            if not (base_exif or sub_exif) and is_raw_path(path):
                try:
                    with open_image_header_safe(lp) as hdr_img:
                        base_exif, sub_exif = _collect_exif_dicts(hdr_img)
                except Exception:
                    pass
            relevant_count = sum(1 for t in _RELEVANT_BASE_TAGS if t in base_exif) + sum(
                1 for t in _RELEVANT_SUB_TAGS if t in sub_exif
            )
            has_exif = bool(base_exif or sub_exif)

            if img.format == "JPEG":
                img.draft("L", (512, 512))

            gray = img.convert("L")
            gray.thumbnail((512, 512), Image.Resampling.BICUBIC)
            gray_arr = np.asarray(gray, dtype=np.uint8)
            clipped_high = float(np.mean(gray_arr >= 252)) if gray_arr.size > 0 else 0.0
            clipped_low = float(np.mean(gray_arr <= 4)) if gray_arr.size > 0 else 0.0
            exposure_status = classify_exposure_status(gray_arr)
            horizon_tilt_deg = estimate_horizon_tilt(gray_arr)
            is_tilted_horizon = abs(horizon_tilt_deg) >= 1.5
            sharpness = _laplacian_variance(gray)
            # Scale-fairness: images smaller than the 512px reference grid have artificially
            # higher per-tile edge density than a 512px-downsampled full-res photo of the
            # same scene, so normalize by their native max dimension ratio.
            native_max_dim = max(orig_w, orig_h)
            if 0 < native_max_dim < 512:
                sharpness *= native_max_dim / 512.0

        # Normalize each component into [0.0, 1.0]
        megapixels = (orig_w * orig_h) / 1_000_000.0
        res_score = min(1.0, math.log1p(max(0.0, megapixels)) / math.log1p(12.0))
        sharp_score = min(1.0, math.log1p(max(0.0, sharpness)) / math.log1p(2000.0))
        size_mb = file_size / (1024.0 * 1024.0)
        size_score = min(1.0, math.log1p(max(0.0, size_mb)) / math.log1p(10.0))
        exif_score = min(1.0, relevant_count / 5.0) if has_exif else 0.0

        highlight_penalty = (
            min(10.0, ((clipped_high - 0.15) / 0.35) * 10.0)
            if clipped_high > 0.15
            else 0.0
        )
        shadow_penalty = (
            min(8.0, ((clipped_low - 0.40) / 0.40) * 8.0)
            if clipped_low > 0.40
            else 0.0
        )
        exposure_penalty = min(12.0, highlight_penalty + shadow_penalty)

        quality = (
            0.40 * res_score
            + 0.35 * sharp_score
            + 0.15 * size_score
            + 0.10 * exif_score
        ) * 100.0 - exposure_penalty

        return {
            "quality_score": round(max(0.0, min(100.0, quality)), 1),
            "sharpness": round(sharpness, 2),
            "has_exif": has_exif,
            "exposure_status": exposure_status,
            "horizon_tilt_deg": horizon_tilt_deg,
            "is_tilted_horizon": is_tilted_horizon,
        }
    except Exception as e:
        logger.debug("Quality computation failed for %s: %s", path, e)
        return default_result


def _dms_to_decimal(dms: Any, ref: Any) -> Optional[float]:
    """Converts EXIF GPS DMS tuple + N/S/E/W reference to signed decimal degrees."""
    if not isinstance(dms, (tuple, list)) or len(dms) != 3:
        return None
    deg = _to_float(dms[0])
    minutes = _to_float(dms[1])
    seconds = _to_float(dms[2])
    if deg is None or minutes is None or seconds is None:
        return None
    if not (math.isfinite(deg) and math.isfinite(minutes) and math.isfinite(seconds)):
        return None
    val = abs(deg) + (abs(minutes) / 60.0) + (abs(seconds) / 3600.0)
    if not math.isfinite(val):
        return None
    ref_str = _to_clean_str(ref)
    if ref_str:
        ref_upper = ref_str.upper()
        if ref_upper.startswith(("S", "W")):
            val = -val
    elif deg < 0:
        val = -val
    return val


def _extract_gps_from_img(img: Image.Image) -> tuple[Optional[float], Optional[float], Optional[str]]:
    """Safely extracts decimal (lat, lon, 'lat, lon') from EXIF GPSInfo (tag 34853)."""
    try:
        exif = img.getexif()
        if not exif:
            return None, None, None
        gps_ifd: Any = None
        try:
            gps_ifd = exif.get_ifd(_TAG_GPS_IFD)
        except Exception:
            gps_ifd = None
        if not gps_ifd:
            raw_gps = exif.get(_TAG_GPS_IFD)
            if isinstance(raw_gps, dict):
                gps_ifd = raw_gps
        if not gps_ifd or not isinstance(gps_ifd, dict):
            try:
                gps_ifd = dict(gps_ifd) if gps_ifd else None
            except Exception:
                return None, None, None
        if not gps_ifd:
            return None, None, None

        gps_map: dict[Any, Any] = dict(gps_ifd)
        lat_ref = gps_map.get(1, gps_map.get("GPSLatitudeRef"))
        lat_dms = gps_map.get(2, gps_map.get("GPSLatitude"))
        lon_ref = gps_map.get(3, gps_map.get("GPSLongitudeRef"))
        lon_dms = gps_map.get(4, gps_map.get("GPSLongitude"))

        lat = _dms_to_decimal(lat_dms, lat_ref)
        lon = _dms_to_decimal(lon_dms, lon_ref)
        if lat is None or lon is None:
            return None, None, None
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return None, None, None

        lat_r = round(lat, 6)
        lon_r = round(lon, 6)
        return lat_r, lon_r, f"{lat_r:.6f}, {lon_r:.6f}"
    except Exception:
        return None, None, None


def extract_exif_summary(path: str) -> dict[str, Any]:
    """Extracts a clean, JSON-serializable EXIF metadata summary for an image file."""
    summary: dict[str, Any] = {
        "path": path,
        "camera": None,
        "lens_model": None,
        "datetime": None,
        "date_taken": None,
        "exposure": None,
        "fnumber": None,
        "iso": None,
        "focal_length": None,
        "focal_length_35mm": None,
        "dimensions": None,
        "has_exif": False,
        "gps_lat": None,
        "gps_lon": None,
        "gps_text": None,
        "gps_place": None,
        "af_points": [],
        "af_camera_brand": None,
        "af_mode": None,
    }
    if not path or not os.path.isfile(win_long_path(path)):
        return summary

    try:
        with open_image_header_safe(win_long_path(path)) as img:
            summary["dimensions"] = [int(img.width), int(img.height)]
            base_exif, sub_exif = _collect_exif_dicts(img)
            gps_lat, gps_lon, gps_text = _extract_gps_from_img(img)
            if gps_lat is None or gps_lon is None:
                try:
                    from backend.xmp_writer import read_xmp_metadata

                    xmp_m = read_xmp_metadata(path, use_cache=True)
                    x_lat = xmp_m.get("gps_lat")
                    x_lon = xmp_m.get("gps_lon")
                    if x_lat is not None and x_lon is not None:
                        gps_lat = round(float(x_lat), 6)
                        gps_lon = round(float(x_lon), 6)
                        gps_text = f"{gps_lat:.6f}, {gps_lon:.6f}"
                except Exception:
                    pass
            summary["gps_lat"] = gps_lat
            summary["gps_lon"] = gps_lon
            summary["gps_text"] = gps_text
            if gps_lat is not None and gps_lon is not None:
                place = reverse_geocode(gps_lat, gps_lon)
                summary["gps_place"] = place["display"] if place else None

            if base_exif or sub_exif or gps_lat is not None:
                summary["has_exif"] = True

                make = _to_clean_str(base_exif.get(_TAG_MAKE))
                model = _to_clean_str(base_exif.get(_TAG_MODEL))
                if make and model:
                    summary["camera"] = model if model.lower().startswith(make.lower()) else f"{make} {model}"
                else:
                    summary["camera"] = model or make

                date_taken = (
                    _to_clean_str(sub_exif.get(_TAG_DATETIME_ORIGINAL))
                    or _to_clean_str(base_exif.get(_TAG_DATETIME_ORIGINAL))
                    or _to_clean_str(sub_exif.get(_TAG_DATETIME_DIGITIZED))
                    or _to_clean_str(base_exif.get(_TAG_DATETIME_DIGITIZED))
                )
                dt = date_taken or _to_clean_str(base_exif.get(_TAG_DATETIME))
                summary["datetime"] = dt
                summary["date_taken"] = date_taken
                summary["exposure"] = _format_exposure(
                    sub_exif.get(_TAG_EXPOSURE_TIME, base_exif.get(_TAG_EXPOSURE_TIME))
                )
                summary["fnumber"] = _format_fnumber(
                    sub_exif.get(_TAG_FNUMBER, base_exif.get(_TAG_FNUMBER))
                )
                summary["iso"] = _format_iso(
                    sub_exif.get(_TAG_ISO, base_exif.get(_TAG_ISO))
                )
                summary["focal_length"] = _format_focal_length(
                    sub_exif.get(_TAG_FOCAL_LENGTH, base_exif.get(_TAG_FOCAL_LENGTH))
                )
                fl35 = _to_float(
                    sub_exif.get(_TAG_FOCAL_LENGTH_35MM, base_exif.get(_TAG_FOCAL_LENGTH_35MM))
                )
                if fl35 is not None and fl35 > 0:
                    summary["focal_length_35mm"] = _format_focal_length(fl35)
                lens_make = _to_clean_str(
                    sub_exif.get(_TAG_LENS_MAKE, base_exif.get(_TAG_LENS_MAKE))
                )
                lens_model = _to_clean_str(
                    sub_exif.get(_TAG_LENS_MODEL, base_exif.get(_TAG_LENS_MODEL))
                )
                if lens_make and lens_model:
                    summary["lens_model"] = (
                        lens_model
                        if lens_model.lower().startswith(lens_make.lower())
                        else f"{lens_make} {lens_model}"
                    )
                else:
                    summary["lens_model"] = lens_model or lens_make
    except Exception as e:
        logger.debug("EXIF extraction failed for %s: %s", path, e)

    try:
        af_info = extract_af_points(path)
        if isinstance(af_info, dict):
            summary["af_points"] = list(af_info.get("af_points") or af_info.get("points") or [])
            summary["af_camera_brand"] = af_info.get("af_camera_brand") or af_info.get("brand")
            summary["af_mode"] = af_info.get("af_mode")
    except Exception as e:
        logger.debug("AF point extraction failed for %s: %s", path, e)

    return summary


def extract_gear_exif_fast(path: str) -> dict[str, Any]:
    """Header-only EXIF extraction (zero pixel decoding) for Gear & Lens Analytics.

    Returns compact, JSON-serializable numeric/string camera, lens, focal length,
    aperture, ISO, and capture date fields suitable for SQLite HashCache (`exif:v1`).
    """
    result: dict[str, Any] = {
        "camera": None,
        "lens_model": None,
        "focal_length_mm": None,
        "focal_length_35mm": None,
        "fnumber": None,
        "exposure_time_sec": None,
        "iso": None,
        "date_taken": None,
    }
    if not path or not os.path.isfile(win_long_path(path)):
        return result

    try:
        with open_image_header_safe(win_long_path(path)) as img:
            base_exif, sub_exif = _collect_exif_dicts(img)
            if not base_exif and not sub_exif:
                return result

            make = _to_clean_str(base_exif.get(_TAG_MAKE))
            model = _to_clean_str(base_exif.get(_TAG_MODEL))
            if make and model:
                result["camera"] = model if model.lower().startswith(make.lower()) else f"{make} {model}"
            else:
                result["camera"] = model or make

            lens_make = _to_clean_str(sub_exif.get(_TAG_LENS_MAKE, base_exif.get(_TAG_LENS_MAKE)))
            lens_model = _to_clean_str(sub_exif.get(_TAG_LENS_MODEL, base_exif.get(_TAG_LENS_MODEL)))
            if lens_make and lens_model:
                result["lens_model"] = (
                    lens_model
                    if lens_model.lower().startswith(lens_make.lower())
                    else f"{lens_make} {lens_model}"
                )
            else:
                result["lens_model"] = lens_model or lens_make

            fl = _to_float(sub_exif.get(_TAG_FOCAL_LENGTH, base_exif.get(_TAG_FOCAL_LENGTH)))
            if fl is not None and 0.5 <= fl <= 5000.0:
                result["focal_length_mm"] = round(fl, 1)

            fl35 = _to_float(sub_exif.get(_TAG_FOCAL_LENGTH_35MM, base_exif.get(_TAG_FOCAL_LENGTH_35MM)))
            if fl35 is not None and 1.0 <= fl35 <= 5000.0:
                result["focal_length_35mm"] = round(fl35, 1)

            fn = _to_float(sub_exif.get(_TAG_FNUMBER, base_exif.get(_TAG_FNUMBER)))
            if fn is not None and math.isfinite(fn) and 0.5 <= fn <= 128.0:
                result["fnumber"] = round(fn, 2)

            exp_t = _to_float(sub_exif.get(_TAG_EXPOSURE_TIME, base_exif.get(_TAG_EXPOSURE_TIME)))
            if exp_t is not None and math.isfinite(exp_t) and 1e-6 <= exp_t <= 3600.0:
                result["exposure_time_sec"] = round(exp_t, 6)

            raw_iso = sub_exif.get(_TAG_ISO, base_exif.get(_TAG_ISO))
            if isinstance(raw_iso, (list, tuple)) and raw_iso:
                raw_iso = raw_iso[0]
            try:
                iso_val = int(raw_iso) if raw_iso is not None else None
                if iso_val is not None and 1 <= iso_val <= 10_000_000:
                    result["iso"] = iso_val
            except (TypeError, ValueError):
                pass

            dt = (
                _to_clean_str(sub_exif.get(_TAG_DATETIME_ORIGINAL))
                or _to_clean_str(base_exif.get(_TAG_DATETIME_ORIGINAL))
                or _to_clean_str(sub_exif.get(_TAG_DATETIME_DIGITIZED))
                or _to_clean_str(base_exif.get(_TAG_DATETIME))
            )
            result["date_taken"] = dt
    except Exception as e:
        logger.debug("Fast gear EXIF extraction failed for %s: %s", path, e)

    return result


# ---------------------------------------------------------------------------
# Optical Lab (v9.7.0): Pure-NumPy 2D-FFT Directional Blur Classifier
# Separates directional camera shake / motion blur from isotropic defocus.
# ---------------------------------------------------------------------------

_FFT_MASK_CACHE: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}


def _get_fft_sector_lut(size: int, n_bins: int = 18) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Returns cached (2D Hann window, valid annulus mask, sector bin index [0..n_bins-1])."""
    cached = _FFT_MASK_CACHE.get(size)
    if cached is not None:
        return cached
    hann = np.outer(np.hanning(size), np.hanning(size)).astype(np.float32)
    cy = size / 2.0
    cx = size / 2.0
    yy, xx = np.ogrid[:size, :size]
    dy = (yy - cy).astype(np.float32)
    dx = (xx - cx).astype(np.float32)
    radius = np.sqrt(dx * dx + dy * dy)
    r_max = size * 0.24
    r_min = max(4.0, size * 0.04)
    annulus = (radius >= r_min) & (radius <= r_max)
    # Angles mapped into [0, 180) because FFT magnitude of real signals is pi-periodic
    angles_deg = (np.degrees(np.arctan2(dy, dx)) + 180.0) % 180.0
    bin_idx = np.clip((angles_deg * (n_bins / 180.0)).astype(np.int32), 0, n_bins - 1)
    result = (hann, annulus, bin_idx)
    if len(_FFT_MASK_CACHE) < 8:
        _FFT_MASK_CACHE[size] = result
    return result


def classify_blur_type_array(gray: np.ndarray) -> dict[str, Any]:
    """Classifies a grayscale 2D image array into `motion_blur`, `defocus`, or `flat`.

    Uses a 2D Hann-windowed FFT log-power spectrum over a mid-frequency annulus
    partitioned into 18 angular sectors `[0, 180)`. Directional camera shake causes
    a broad 180-degree periodic attenuation notch along the motion vector, whereas
    optical defocus attenuates all directions isotropically.
    """
    arr = np.asarray(gray, dtype=np.float32)
    if arr.ndim != 2 or min(arr.shape) < 64:
        return {"blur_type": "unknown", "anisotropy": 0.0, "angle_deg": None, "confidence": 0.0}

    h, w = arr.shape
    side = min(h, w, 256)
    y0 = (h - side) // 2
    x0 = (w - side) // 2
    crop = arr[y0 : y0 + side, x0 : x0 + side]

    std_val = float(np.std(crop))
    if not math.isfinite(std_val) or std_val < 3.5:
        return {"blur_type": "flat", "anisotropy": 0.0, "angle_deg": None, "confidence": 0.0}

    n_bins = 18
    hann, annulus, bin_idx = _get_fft_sector_lut(side, n_bins=n_bins)
    zero_mean = crop - float(np.mean(crop))
    windowed = zero_mean * hann

    fft_mag = np.abs(np.fft.fftshift(np.fft.fft2(windowed)))
    log_pow = np.log1p(fft_mag * fft_mag)

    # Mean log-power per 10-degree angular sector inside the mid-frequency annulus
    masked_bins = bin_idx[annulus]
    masked_pow = log_pow[annulus]
    sector_sums = np.bincount(masked_bins, weights=masked_pow, minlength=n_bins).astype(np.float64)
    sector_counts = np.maximum(np.bincount(masked_bins, minlength=n_bins), 1).astype(np.float64)
    energies = sector_sums / sector_counts

    # Measure smooth directional anisotropy (pi-periodic cosine dip across [0, 180))
    # Subtract the mean so baseline brightness cancels out; compute 1st harmonic on [0, pi)
    # which corresponds to the 2nd angular harmonic on [0, 2*pi).
    e_mean = float(np.mean(energies))
    e_min = float(np.min(energies))
    e_max = float(np.max(energies))
    e_span = max(0.0, e_max - e_min)

    thetas = np.linspace(0.0, 2.0 * math.pi, n_bins, endpoint=False)
    centered = energies - e_mean
    # Harmonic amplitude (insensitive to narrow architectural cross-spikes at 0°/90°)
    c1 = np.sum(centered * np.cos(thetas)) * (2.0 / n_bins)
    s1 = np.sum(centered * np.sin(thetas)) * (2.0 / n_bins)
    harmonic_amp = float(math.hypot(c1, s1))

    # Relative modulation + directional notch depth
    rel_harmonic = harmonic_amp / max(e_mean, 1.0)
    # Directional dip angle: minimum of c1*cos(phi) + s1*sin(phi) is at atan2(s1, c1) + pi
    peak_phi = math.atan2(s1, c1)
    min_phi = (peak_phi + math.pi) % (2.0 * math.pi)
    blur_angle_deg = round((math.degrees(min_phi) / 2.0) % 180.0, 1)

    # Combined anisotropy score calibrated on mid-frequency annulus (0.04..0.24*side):
    # - Sharp / isotropic Gaussian defocus (r=2..5px): rel_harmonic ~ 0.002..0.040, harmonic_amp <= 0.30
    # - Linear camera shake / motion blur (>= 9px):    rel_harmonic ~ 0.10..0.18,   harmonic_amp >= 1.20
    anisotropy = round(rel_harmonic, 4)

    threshold = 0.068
    if rel_harmonic >= threshold and harmonic_amp >= 0.65:
        conf = min(0.98, max(0.55, (rel_harmonic - threshold) / 0.10 + 0.58))
        return {
            "blur_type": "motion_blur",
            "anisotropy": anisotropy,
            "angle_deg": blur_angle_deg,
            "confidence": round(conf, 2),
        }
    conf = min(0.95, max(0.52, (threshold - min(rel_harmonic, threshold)) / threshold * 0.43 + 0.52))
    return {
        "blur_type": "defocus",
        "anisotropy": anisotropy,
        "angle_deg": None,
        "confidence": round(conf, 2),
    }


def classify_blur_type(path: str) -> dict[str, Any]:
    """Loads an image (max 512px, EXIF-transposed) and classifies motion blur vs defocus."""
    if not path or not os.path.isfile(win_long_path(path)):
        return {"blur_type": "unknown", "anisotropy": 0.0, "angle_deg": None, "confidence": 0.0}
    try:
        with open_image_safe(win_long_path(path), max_dim=512) as img:
            img = ImageOps.exif_transpose(img)
            img.thumbnail((512, 512), Image.Resampling.BILINEAR)
            gray = np.asarray(img.convert("L"), dtype=np.float32)
        return classify_blur_type_array(gray)
    except Exception as e:
        logger.debug("FFT blur classification failed for %s: %s", path, e)
        return {"blur_type": "unknown", "anisotropy": 0.0, "angle_deg": None, "confidence": 0.0}
