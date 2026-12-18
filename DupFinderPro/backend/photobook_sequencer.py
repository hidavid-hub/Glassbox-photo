"""Smart Photobook & Print Sequencer (`palette:v1`) for DupFinder Pro v9.6.0.

100% pure-NumPy + Pillow (via `open_image_safe(win_long_path(p))`), zero new
dependencies, strictly read-only on original media files.
- Extracts 5-color k-Means palettes cached in `HashCache` (`algo="palette:v1"`).
- Checks 300 DPI max print size, cached `face:v3` near-edge crop risk (never runs ONNX!),
  and exposure softproof highlight/shadow warnings.
- Sequences chronological, color-harmonious double-page photobook spreads (`cover`, `pair`, `hero`).
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import math
import os
from typing import Any, Optional

import numpy as np
from PIL import Image

from backend.face_culling import FACE_CACHE_ALGO
from backend.hashing_utils import get_hash_cache
from utils.helpers import win_long_path
from utils.image_io import open_image_header_safe, open_image_safe

logger = logging.getLogger(__name__)

PALETTE_CACHE_ALGO = "palette:v1"
_EDGE_CROP_MARGIN = 0.05


def _default_palette() -> dict[str, Any]:
    return {
        "colors": ["#444444", "#666666", "#888888", "#aaaaaa", "#cccccc"],
        "temp": "neutral",
        "brightness": 0.5,
        "mean_rgb": [128.0, 128.0, 128.0],
    }


def _rgb_to_hex(rgb: np.ndarray) -> str:
    r = max(0, min(255, int(round(float(rgb[0])))))
    g = max(0, min(255, int(round(float(rgb[1])))))
    b = max(0, min(255, int(round(float(rgb[2])))))
    return f"#{r:02x}{g:02x}{b:02x}"


def _compute_palette_from_rgb(img_rgb: Image.Image, k: int = 5, iters: int = 8) -> dict[str, Any]:
    """Deterministic pure-NumPy 5-color k-Means on a 64x64 RGB thumbnail."""
    small = img_rgb.resize((64, 64), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] < 3 or arr.size == 0:
        return _default_palette()
    pixels = arr[:, :, :3].reshape(-1, 3)  # (4096, 3)

    mean_rgb = np.mean(pixels, axis=0)
    # Rec.709 luminance normalized to [0..1]
    brightness = float(
        (0.2126 * mean_rgb[0] + 0.7152 * mean_rgb[1] + 0.0722 * mean_rgb[2]) / 255.0
    )
    brightness = round(max(0.0, min(1.0, brightness)), 3)

    warmth = float(mean_rgb[0] - mean_rgb[2])
    if warmth >= 12.0:
        temp = "warm"
    elif warmth <= -12.0:
        temp = "cool"
    else:
        temp = "neutral"

    # Deterministic quantile + farthest-point initialization on luminance-sorted pixels
    luma = 0.2126 * pixels[:, 0] + 0.7152 * pixels[:, 1] + 0.0722 * pixels[:, 2]
    order = np.argsort(luma, kind="stable")
    n_px = int(pixels.shape[0])
    q_indices = [min(n_px - 1, int(round((i + 0.5) * n_px / float(k)))) for i in range(k)]
    centers = pixels[order[q_indices]].copy()  # (k, 3)

    labels = np.zeros(n_px, dtype=np.int32)
    for _ in range(max(1, int(iters))):
        # Squared Euclidean distances: (n_px, k)
        diff = pixels[:, np.newaxis, :] - centers[np.newaxis, :, :]
        dists = np.sum(diff * diff, axis=2)
        new_labels = np.argmin(dists, axis=1).astype(np.int32)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for c_idx in range(k):
            mask = labels == c_idx
            if np.any(mask):
                centers[c_idx] = np.mean(pixels[mask], axis=0)

    counts = np.bincount(labels, minlength=k)
    sorted_clusters = np.argsort(-counts, kind="stable")
    hex_colors = [_rgb_to_hex(centers[int(ci)]) for ci in sorted_clusters]

    return {
        "colors": hex_colors,
        "temp": temp,
        "brightness": brightness,
        "mean_rgb": [round(float(mean_rgb[0]), 1), round(float(mean_rgb[1]), 1), round(float(mean_rgb[2]), 1)],
    }


def _extract_palette_from_disk(filepath: str) -> tuple[dict[str, Any], bool]:
    """Decodes an image using JPEG DCT draft acceleration and computes its 5-color palette."""
    cpath = os.path.normpath(os.path.abspath(filepath.strip()))
    lp = win_long_path(cpath)
    try:
        with open_image_safe(lp, max_dim=256) as img:
            if getattr(img, "format", None) == "JPEG":
                try:
                    img.draft("RGB", (256, 256))
                except Exception:
                    pass
            rgb = img.convert("RGB")
            return _compute_palette_from_rgb(rgb, k=5, iters=8), True
    except Exception as e:
        logger.debug("Palette extraction fallback for %s: %s", cpath, e)
        return _default_palette(), False


def extract_color_palette(
    filepath: str,
    hash_cache: Any = None,
) -> dict[str, Any]:
    """Extracts (or retrieves from `palette:v1` HashCache) a 5-color palette for `filepath`."""
    if not isinstance(filepath, str) or not filepath.strip():
        return _default_palette()
    cpath = os.path.normpath(os.path.abspath(filepath.strip()))
    lp = win_long_path(cpath)

    size = 0
    mtime_ns = 0
    try:
        st = os.stat(lp)
        size = int(st.st_size)
        mtime_ns = int(st.st_mtime_ns)
    except OSError:
        return _default_palette()

    cache = hash_cache if hash_cache is not None else get_hash_cache()
    if cache is not None and size > 0 and mtime_ns > 0:
        try:
            raw = cache.get(cpath, size, mtime_ns, PALETTE_CACHE_ALGO)
            if isinstance(raw, str) and raw.startswith("{"):
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and isinstance(parsed.get("colors"), list):
                    return parsed
        except Exception:
            pass

    palette, ok = _extract_palette_from_disk(cpath)
    if not ok:
        return palette

    if cache is not None and size > 0 and mtime_ns > 0:
        try:
            cache.set(
                cpath,
                size,
                mtime_ns,
                PALETTE_CACHE_ALGO,
                json.dumps(palette, separators=(",", ":")),
            )
        except Exception:
            pass

    return palette


def _classify_print_size(width: int, height: int) -> tuple[str, str]:
    w = max(0, int(width or 0))
    h = max(0, int(height or 0))
    if w <= 0 or h <= 0:
        return "Unknown", ""
    long_e = max(w, h)
    short_e = min(w, h)
    dpi_300_cm = f"{w / 300.0 * 2.54:.1f}×{h / 300.0 * 2.54:.1f} cm"

    if long_e >= 7016 and short_e >= 4961:
        label = "A1 / Poster (60×84 cm)"
    elif long_e >= 4961 and short_e >= 3508:
        label = "A2 (42×59 cm)"
    elif long_e >= 3508 and short_e >= 2480:
        label = "A3 (30×42 cm)"
    elif long_e >= 2480 and short_e >= 1748:
        label = "A4 (21×30 cm)"
    elif long_e >= 1535 and short_e >= 1063:
        label = "13×18 cm"
    elif long_e >= 1181 and short_e >= 827:
        label = "10×15 cm"
    else:
        label = "Small / Web Only"
    return label, dpi_300_cm


def _has_face_near_edge(face_dict: dict[str, Any]) -> bool:
    faces = face_dict.get("faces")
    if not isinstance(faces, list):
        return False
    for f in faces:
        if not isinstance(f, dict):
            continue
        x = f.get("x")
        y = f.get("y")
        w = f.get("w")
        h = f.get("h")
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (x, y, w, h)):
            fx, fy, fw, fh = float(x), float(y), float(w), float(h)
            if (
                fx < _EDGE_CROP_MARGIN
                or fy < _EDGE_CROP_MARGIN
                or (fx + fw) > (1.0 - _EDGE_CROP_MARGIN)
                or (fy + fh) > (1.0 - _EDGE_CROP_MARGIN)
            ):
                return True
    return False


def check_print_readiness(
    items_meta: list[dict[str, Any]],
    hash_cache: Any = None,
) -> list[dict[str, Any]]:
    """Evaluates 300 DPI print size, cached `face:v3` crop risk, and exposure softproof warnings."""
    if not items_meta:
        return []

    cache = hash_cache if hash_cache is not None else get_hash_cache()

    # Batch-read cached face:v3 (NEVER runs ONNX!)
    key_by_idx: dict[int, tuple[str, int, int]] = {}
    cache_keys: list[tuple[str, int, int]] = []
    for idx, it in enumerate(items_meta):
        p = str(it.get("path") or it.get("canonical_path") or "").strip()
        if not p:
            continue
        cpath = os.path.normpath(os.path.abspath(p))
        sz = int(it.get("size") or 0)
        mt_ns = int(it.get("mtime_ns") or 0)
        if sz <= 0 or mt_ns <= 0:
            try:
                st = os.stat(win_long_path(cpath))
                sz = int(st.st_size)
                mt_ns = int(st.st_mtime_ns)
            except OSError:
                sz, mt_ns = 0, 0
        if sz > 0 and mt_ns > 0:
            k = (cpath, sz, mt_ns)
            key_by_idx[idx] = k
            cache_keys.append(k)

    face_cache_map: dict[tuple[str, int, int], str] = {}
    if cache is not None and cache_keys:
        try:
            face_cache_map = cache.get_many(FACE_CACHE_ALGO, cache_keys)
        except Exception as e:
            logger.debug("Print check face:v3 cache lookup skipped: %s", e)

    results: list[dict[str, Any]] = []
    for idx, it in enumerate(items_meta):
        p = str(it.get("path") or it.get("canonical_path") or "").strip()
        w = int(it.get("width") or 0)
        h = int(it.get("height") or 0)
        if (w <= 0 or h <= 0) and p:
            try:
                with open_image_header_safe(win_long_path(p)) as img:
                    w, h = img.size
            except Exception:
                pass

        max_print, dpi_300_cm = _classify_print_size(w, h)
        crop_warning = False
        crop_reason = ""
        k = key_by_idx.get(idx)
        raw_face = face_cache_map.get(k) if k is not None else None
        if isinstance(raw_face, str) and raw_face.startswith("{"):
            try:
                f_obj = json.loads(raw_face)
                if isinstance(f_obj, dict) and _has_face_near_edge(f_obj):
                    crop_warning = True
                    crop_reason = "Face within 5% of frame edge (crop risk)"
            except ValueError:
                pass
        elif isinstance(it.get("faces"), list) and _has_face_near_edge(it):
            crop_warning = True
            crop_reason = "Face within 5% of frame edge (crop risk)"

        exp = str(it.get("exposure_status") or "").strip().lower()
        highlight_warning = exp == "overexposed"
        shadow_warning = exp == "underexposed"

        results.append(
            {
                "path": p,
                "filename": str(it.get("filename") or os.path.basename(p)),
                "width": w,
                "height": h,
                "max_print_size": max_print,
                "dpi_300_cm": dpi_300_cm,
                "print_ready": max_print not in ("Small / Web Only", "Unknown"),
                "crop_warning": crop_warning,
                "crop_reason": crop_reason,
                "highlight_warning": highlight_warning,
                "shadow_warning": shadow_warning,
            }
        )
    return results


def _pair_harmony_score(a: dict[str, Any], b: dict[str, Any], idx_gap: int) -> int:
    """Computes a 0..100 harmony score combining color similarity, visual rhythm, and story flow."""
    rgb_a = np.asarray(a["palette"].get("mean_rgb") or [128.0, 128.0, 128.0], dtype=np.float32)
    rgb_b = np.asarray(b["palette"].get("mean_rgb") or [128.0, 128.0, 128.0], dtype=np.float32)
    dist = float(np.linalg.norm(rgb_a - rgb_b))
    # Max RGB distance is ~441.7 -> normalize to [0..1] similarity
    color_sim = max(0.0, 1.0 - dist / 260.0)

    temp_a = str(a["palette"].get("temp") or "neutral")
    temp_b = str(b["palette"].get("temp") or "neutral")
    if temp_a == temp_b:
        temp_bonus = 12.0
    elif "neutral" in (temp_a, temp_b):
        temp_bonus = 6.0
    else:
        temp_bonus = -8.0

    # Visual rhythm bonus: wide establishing shot (<=35mm) + detail/portrait (>=50mm), or differing orientation
    fa = a.get("focal_35mm")
    fb = b.get("focal_35mm")
    rhythm_bonus = 0.0
    if isinstance(fa, (int, float)) and isinstance(fb, (int, float)):
        if (float(fa) <= 35.0 and float(fb) >= 50.0) or (float(fb) <= 35.0 and float(fa) >= 50.0):
            rhythm_bonus += 10.0

    orient_a = "landscape" if int(a["width"] or 0) >= int(a["height"] or 0) else "portrait"
    orient_b = "landscape" if int(b["width"] or 0) >= int(b["height"] or 0) else "portrait"
    if orient_a != orient_b:
        rhythm_bonus += 6.0

    # Chronological proximity penalty for jumping ahead in the window
    gap_penalty = max(0, idx_gap - 1) * 5.0

    raw = 50.0 + color_sim * 34.0 + temp_bonus + rhythm_bonus - gap_penalty
    return max(0, min(100, int(round(raw))))


def _is_panorama(item: dict[str, Any]) -> bool:
    w = int(item.get("width") or 0)
    h = int(item.get("height") or 0)
    return w > 0 and h > 0 and (float(w) / float(h) >= 2.2)


def sequence_photobook(
    items_meta: list[dict[str, Any]],
    hash_cache: Any = None,
) -> dict[str, Any]:
    """Sequences photos into chronological, color-harmonious photobook double-page spreads."""
    if not items_meta:
        return {"total_photos": 0, "spread_count": 0, "spreads": []}

    print_list = check_print_readiness(items_meta, hash_cache=hash_cache)
    cache = hash_cache if hash_cache is not None else get_hash_cache()

    # Batch-check HashCache (`palette:v1`) for all items first
    item_stat_keys: list[Optional[tuple[str, int, int]]] = []
    lookup_keys: list[tuple[str, int, int]] = []
    for it, pr in zip(items_meta, print_list):
        p = pr["path"]
        if not isinstance(p, str) or not p.strip():
            item_stat_keys.append(None)
            continue
        cpath = os.path.normpath(os.path.abspath(p.strip()))
        sz = int(it.get("size") or 0)
        mt_ns = int(it.get("mtime_ns") or 0)
        if sz <= 0 or mt_ns <= 0:
            try:
                st = os.stat(win_long_path(cpath))
                sz = int(st.st_size)
                mt_ns = int(st.st_mtime_ns)
            except OSError:
                sz, mt_ns = 0, 0
        if sz > 0 and mt_ns > 0:
            key = (cpath, sz, mt_ns)
            item_stat_keys.append(key)
            lookup_keys.append(key)
        else:
            item_stat_keys.append(None)

    cached_raw_map: dict[tuple[str, int, int], str] = {}
    if cache is not None and lookup_keys:
        try:
            if hasattr(cache, "get_many"):
                cached_raw_map = cache.get_many(PALETTE_CACHE_ALGO, lookup_keys)
            else:
                for k in lookup_keys:
                    val = cache.get(k[0], k[1], k[2], PALETTE_CACHE_ALGO)
                    if val is not None:
                        cached_raw_map[k] = val
        except Exception as e:
            logger.debug("Photobook palette batch cache lookup skipped: %s", e)

    palettes_by_idx: dict[int, dict[str, Any]] = {}
    misses: list[tuple[int, str, tuple[str, int, int]]] = []
    for idx, (pr, stat_key) in enumerate(zip(print_list, item_stat_keys)):
        p = pr["path"]
        parsed_pal: Optional[dict[str, Any]] = None
        if stat_key is not None:
            raw = cached_raw_map.get(stat_key)
            if isinstance(raw, str) and raw.startswith("{"):
                try:
                    obj = json.loads(raw)
                    if isinstance(obj, dict) and isinstance(obj.get("colors"), list):
                        parsed_pal = obj
                except ValueError:
                    parsed_pal = None
        if parsed_pal is not None:
            palettes_by_idx[idx] = parsed_pal
        elif stat_key is not None:
            misses.append((idx, p, stat_key))
        else:
            palettes_by_idx[idx] = _default_palette()

    # Compute cache misses in parallel with bounded thread pool, preserving deterministic order
    if misses:
        new_cache_entries: list[tuple[str, int, int, str, str]] = []
        if len(misses) == 1:
            idx, p, stat_key = misses[0]
            pal, ok = _extract_palette_from_disk(p)
            palettes_by_idx[idx] = pal
            if ok:
                new_cache_entries.append(
                    (
                        stat_key[0],
                        stat_key[1],
                        stat_key[2],
                        PALETTE_CACHE_ALGO,
                        json.dumps(pal, separators=(",", ":")),
                    )
                )
        else:
            max_workers = min(4, len(misses))
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
                fut_entries = [
                    (idx, stat_key, executor.submit(_extract_palette_from_disk, p))
                    for idx, p, stat_key in misses
                ]
                for idx, stat_key, fut in fut_entries:
                    try:
                        pal, ok = fut.result()
                    except Exception:
                        pal, ok = _default_palette(), False
                    palettes_by_idx[idx] = pal
                    if ok:
                        new_cache_entries.append(
                            (
                                stat_key[0],
                                stat_key[1],
                                stat_key[2],
                                PALETTE_CACHE_ALGO,
                                json.dumps(pal, separators=(",", ":")),
                            )
                        )
        if cache is not None and new_cache_entries:
            try:
                if hasattr(cache, "set_many"):
                    cache.set_many(new_cache_entries)
                else:
                    for cpath, sz, mt_ns, algo, val in new_cache_entries:
                        cache.set(cpath, sz, mt_ns, algo, val)
            except Exception as e:
                logger.debug("Photobook palette batch cache write skipped: %s", e)

    enriched: list[dict[str, Any]] = []
    for idx, (it, pr) in enumerate(zip(items_meta, print_list)):
        p = pr["path"]
        pal = palettes_by_idx.get(idx) or _default_palette()
        ts_val = it.get("exif_ts")
        if not isinstance(ts_val, (int, float)) or isinstance(ts_val, bool):
            ts_val = it.get("mtime")
        sort_ts = float(ts_val) if isinstance(ts_val, (int, float)) and not isinstance(ts_val, bool) else 0.0
        enriched.append(
            {
                "path": p,
                "filename": pr["filename"],
                "width": pr["width"],
                "height": pr["height"],
                "exif_ts": float(it["exif_ts"]) if isinstance(it.get("exif_ts"), (int, float)) else None,
                "focal_35mm": float(it["focal_35mm"]) if isinstance(it.get("focal_35mm"), (int, float)) else None,
                "palette": pal,
                "print": pr,
                "_sort_ts": sort_ts,
            }
        )

    enriched.sort(key=lambda x: (x["_sort_ts"], x["filename"].lower()))

    def _public_photo(obj: dict[str, Any]) -> dict[str, Any]:
        return {
            "path": obj["path"],
            "filename": obj["filename"],
            "width": obj["width"],
            "height": obj["height"],
            "exif_ts": obj["exif_ts"],
            "focal_35mm": obj["focal_35mm"],
            "palette": obj["palette"],
            "print": obj["print"],
        }

    spreads: list[dict[str, Any]] = []
    remaining = list(enriched)

    # Opening cover hero if odd count or single photo
    if len(remaining) == 1 or (len(remaining) >= 3 and len(remaining) % 2 == 1):
        cover_item = remaining.pop(0)
        spreads.append(
            {
                "spread_index": len(spreads) + 1,
                "layout": "cover",
                "harmony_score": 100,
                "palette_temp": str(cover_item["palette"].get("temp") or "neutral"),
                "photos": [_public_photo(cover_item)],
            }
        )

    # Greedily pair neighboring photos within a small chronological window (up to 4 ahead)
    while remaining:
        first = remaining.pop(0)
        if not remaining or _is_panorama(first):
            spreads.append(
                {
                    "spread_index": len(spreads) + 1,
                    "layout": "hero",
                    "harmony_score": 100,
                    "palette_temp": str(first["palette"].get("temp") or "neutral"),
                    "photos": [_public_photo(first)],
                }
            )
            continue

        window = min(4, len(remaining))
        best_j = 0
        best_score = -1
        for j in range(window):
            cand = remaining[j]
            if _is_panorama(cand) and window > 1:
                continue
            sc = _pair_harmony_score(first, cand, idx_gap=j + 1)
            if sc > best_score:
                best_score = sc
                best_j = j

        second = remaining.pop(best_j)
        if best_score < 0:
            best_score = _pair_harmony_score(first, second, idx_gap=1)

        t1 = str(first["palette"].get("temp") or "neutral")
        t2 = str(second["palette"].get("temp") or "neutral")
        spread_temp = t1 if t1 == t2 else ("neutral" if "neutral" in (t1, t2) else t1)

        spreads.append(
            {
                "spread_index": len(spreads) + 1,
                "layout": "pair",
                "harmony_score": int(best_score),
                "palette_temp": spread_temp,
                "photos": [_public_photo(first), _public_photo(second)],
            }
        )

    return {
        "total_photos": len(enriched),
        "spread_count": len(spreads),
        "spreads": spreads,
    }


__all__ = [
    "PALETTE_CACHE_ALGO",
    "check_print_readiness",
    "extract_color_palette",
    "sequence_photobook",
]
