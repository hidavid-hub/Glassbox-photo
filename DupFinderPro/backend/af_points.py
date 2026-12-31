"""Pure-Python, zero-dependency EXIF/TIFF/MakerNote AF-point parser (v9.15.0).

Reads only the header bytes (up to 512 KB) of TIFF-based RAW files (e.g. Sony ARW)
and JPEGs (APP1 Exif segment) so multi-megabyte RAW pixel payloads are never loaded.
Transforms sensor-space AF coordinates through EXIF Orientation (1..8) into upright
display coordinates `[0.0 .. 1.0]` and caches results in a bounded thread-safe LRU.
"""

from __future__ import annotations

from collections import OrderedDict
import os
import struct
import threading
from typing import Any, Callable, Optional

from utils.helpers import win_long_path

_MAX_HEADER_BYTES = 512 * 1024
_MAX_IFD_ENTRIES = 512
_LRU_MAX_ENTRIES = 2048

# Standard EXIF/TIFF tag IDs
_TAG_IMAGE_WIDTH = 0x0100
_TAG_IMAGE_LENGTH = 0x0101
_TAG_MAKE = 0x010F
_TAG_MODEL = 0x0110
_TAG_ORIENTATION = 0x0112
_TAG_EXIF_IFD = 0x8769
_TAG_MAKER_NOTE = 0x927C
_TAG_PIXEL_X_DIM = 0xA002
_TAG_PIXEL_Y_DIM = 0xA003

# Sony MakerNote tag IDs
_SONY_TAG_FOCUS_MODE = 0x201B
_SONY_TAG_AF_AREA_MODE = 0x201C
_SONY_TAG_FOCUS_FRAME_SIZE = 0x201E
_SONY_TAG_AF_POINTS_USED = 0x2020
_SONY_TAG_FOCUS_LOCATION = 0x2027
_SONY_TAG_AF_MODE_OR_FRAME = 0x2028
_SONY_TAG_FOCUS_FRAME_SIZE_V2 = 0x202A

# Canon MakerNote tag IDs & ISOBMFF CR3 UUID
_CANON_TAG_AF_INFO2 = 0x0026
_CANON_TAG_AF_INFO3 = 0x003C
_CANON_CR3_UUID = bytes.fromhex("85c0b687820f11e08111f4ce462b6a48")

_CANON_AF_AREA_MODE_MAP: dict[int, str] = {
    0: "Off (Manual Focus)",
    1: "AF Point Expansion",
    2: "Single-Point AF",
    4: "Multi-Point AF",
    5: "Zone AF",
    8: "Single-Point Spot AF",
    9: "AF Point Expansion (Surround)",
    10: "Large Zone AF",
    11: "FlexiZone Multi",
    12: "FlexiZone Single",
    13: "Face + Tracking",
    14: "Zone AF",
    15: "Large Zone AF",
    16: "Whole Area AF",
}

# Nikon MakerNote tag IDs
_NIKON_TAG_AF_INFO2 = 0x00B7

_NIKON_AF_AREA_MODE_MAP: dict[int, str] = {
    0: "Single-Point",
    1: "Dynamic Area",
    2: "Dynamic Area (Closest)",
    3: "Group Dynamic",
    4: "Dynamic Area (9 pts)",
    5: "Dynamic Area (21 pts)",
    6: "Dynamic Area (51 pts)",
    7: "Dynamic Area (3D-Tracking)",
    8: "Auto-Area",
    9: "Dynamic Area (3D-Tracking)",
    10: "Single-Point",
    11: "Pinpoint",
    12: "Wide-Area (S)",
    13: "Wide-Area (L)",
    14: "Auto-Area",
    15: "3D-Tracking",
    16: "Wide-Area (People)",
    17: "Wide-Area (Animal)",
}

# Fujifilm MakerNote tag IDs
_FUJI_TAG_FOCUS_MODE = 0x1021
_FUJI_TAG_AF_MODE = 0x1022
_FUJI_TAG_FOCUS_PIXEL = 0x1023

_FUJI_AF_MODE_MAP: dict[int, str] = {
    0: "Manual",
    1: "Single Point",
    256: "Zone",
    512: "Wide / Tracking",
}

# Olympus / OM System & Panasonic Lumix MakerNote tag IDs
_OLYMPUS_TAG_FOCUS_INFO = 0x2050
_OLYMPUS_FOCUS_TAG_AF_POINT = 0x0305
_OLYMPUS_FOCUS_TAG_AF_MODE = 0x0301

_PANASONIC_TAG_AF_AREA_MODE = 0x000F
_PANASONIC_TAG_AF_POINT_POS = 0x004D

_PANASONIC_AF_AREA_MODE_MAP: dict[tuple[int, int], str] = {
    (0, 1): "9-Area",
    (0, 16): "1-Area",
    (0, 23): "23-Area",
    (0, 49): "49-Area",
    (0, 225): "225-Area",
    (1, 0): "Spot",
    (1, 1): "5-Area",
    (16, 0): "1-Area",
    (16, 16): "1-Area (High Speed)",
    (32, 0): "Auto / Face Detect",
    (32, 1): "Face / Eye Detect",
    (64, 0): "Tracking",
    (128, 0): "Pinpoint",
    (240, 0): "Custom Multi / Zone",
}

# Pentax / Ricoh & Leica MakerNote tag IDs
_PENTAX_TAG_AF_POINT_SELECTED = 0x000E
_PENTAX_TAG_AF_POINT_POSITION = 0x0037

# Standard Pentax 11-point SAFOX grid normalized centers (x, y)
_PENTAX_AF_GRID_COORDS: dict[int, tuple[float, float]] = {
    1: (0.28, 0.34),   # Upper-left
    2: (0.50, 0.30),   # Top
    3: (0.72, 0.34),   # Upper-right
    4: (0.22, 0.50),   # Far Left
    5: (0.36, 0.50),   # Mid-left
    6: (0.50, 0.50),   # Center
    7: (0.64, 0.50),   # Mid-right
    8: (0.78, 0.50),   # Far Right
    9: (0.28, 0.66),   # Lower-left
    10: (0.50, 0.70),  # Bottom
    11: (0.72, 0.66),  # Lower-right
}

# Non-image extensions that never carry camera EXIF MakerNotes (zero disk I/O fast-skip)
_FAST_SKIP_EXTS = frozenset({
    ".mp4", ".mov", ".mkv", ".avi", ".webm", ".wmv", ".m4v", ".flv", ".mpg", ".mpeg",
    ".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac", ".wma", ".opus",
    ".xmp", ".json", ".txt", ".pdf", ".zip", ".db", ".sqlite", ".lrcat",
})

_CACHE_HITS = 0
_CACHE_MISSES = 0

_SONY_FOCUS_MODE_MAP: dict[int, str] = {
    0: "Manual",
    1: "AF-S",
    2: "AF-S",
    3: "AF-C",
    4: "AF-A",
    5: "Continuous",
    6: "DMF",
}

_SONY_AF_MODE_MAP: dict[int, str] = {
    0: "Default",
    1: "Multi",
    2: "Center",
    3: "Spot",
    4: "Flexible Spot",
    5: "Wide",
    6: "Zone",
    7: "Expanded Flexible Spot",
    8: "Lock-on AF",
    9: "Eye AF",
    10: "Tracking AF",
}

# TIFF field type -> byte size per component
_TIFF_TYPE_SIZES: dict[int, int] = {
    1: 1,   # BYTE
    2: 1,   # ASCII
    3: 2,   # SHORT
    4: 4,   # LONG
    5: 8,   # RATIONAL
    6: 1,   # SBYTE
    7: 1,   # UNDEFINED
    8: 2,   # SSHORT
    9: 4,   # SLONG
    10: 8,  # SRATIONAL
    11: 4,  # FLOAT
    12: 8,  # DOUBLE
}

_DEFAULT_BOX_W = 0.045
_DEFAULT_BOX_H = 0.045

_CACHE_LOCK = threading.Lock()
_AF_CACHE: OrderedDict[tuple[str, int, int], dict[str, Any]] = OrderedDict()


def _empty_result(
    brand: Optional[str] = None,
    model: Optional[str] = None,
    orientation: int = 1,
) -> dict[str, Any]:
    return {
        "brand": brand,
        "af_camera_brand": brand,
        "model": model,
        "orientation": orientation,
        "source": None,
        "af_mode": None,
        "points": [],
        "af_points": [],
    }


def _clone_result(res: dict[str, Any]) -> dict[str, Any]:
    pts = [dict(pt) for pt in (res.get("points") or res.get("af_points") or [])]
    return {
        "brand": res.get("brand"),
        "af_camera_brand": res.get("af_camera_brand"),
        "model": res.get("model"),
        "orientation": res.get("orientation", 1),
        "source": res.get("source"),
        "af_mode": res.get("af_mode"),
        "points": pts,
        "af_points": [dict(pt) for pt in pts],
    }


def clear_af_points_cache() -> None:
    """Clears the in-memory AF-point LRU cache and resets hit/miss counters."""
    global _CACHE_HITS, _CACHE_MISSES
    with _CACHE_LOCK:
        _AF_CACHE.clear()
        _CACHE_HITS = 0
        _CACHE_MISSES = 0


def get_af_points_cache_stats() -> dict[str, int]:
    """Returns thread-safe telemetry for the AF-point LRU cache."""
    with _CACHE_LOCK:
        return {
            "entries": len(_AF_CACHE),
            "max_entries": _LRU_MAX_ENTRIES,
            "hits": _CACHE_HITS,
            "misses": _CACHE_MISSES,
        }


def _detect_camera_brand(make: Optional[str]) -> Optional[str]:
    if not make:
        return None
    low = make.strip().lower()
    if not low:
        return None
    if "sony" in low:
        return "sony"
    if "canon" in low:
        return "canon"
    if "nikon" in low:
        return "nikon"
    if "fuji" in low:
        return "fujifilm"
    if "olympus" in low or "om digital" in low or "om system" in low:
        return "olympus"
    if "panasonic" in low or "lumix" in low:
        return "panasonic"
    if "pentax" in low or "ricoh" in low:
        return "pentax"
    if "leica" in low:
        return "leica"
    return None


def _extract_tiff_slice_from_jpeg(data: bytes) -> Optional[bytes]:
    """Extracts the embedded TIFF buffer from a JPEG APP1 `Exif\\x00\\x00` segment."""
    n = len(data)
    if n < 4 or data[0:2] != b"\xff\xd8":
        return None
    pos = 2
    while pos + 4 <= n:
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            return None
        marker = data[pos]
        pos += 1
        if marker in (0xD9, 0xDA):
            return None
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            continue
        if pos + 2 > n:
            return None
        seg_len = struct.unpack_from(">H", data, pos)[0]
        if seg_len < 2:
            return None
        payload_start = pos + 2
        payload_end = pos + seg_len
        if marker == 0xE1 and payload_start + 6 <= n:
            seg_end_clamped = min(payload_end, n)
            if data[payload_start : payload_start + 6] == b"Exif\x00\x00":
                return data[payload_start + 6 : seg_end_clamped]
        pos = payload_end
    return None


def _get_tiff_endian_and_ifd0(tiff: bytes) -> Optional[tuple[str, int]]:
    if len(tiff) < 8:
        return None
    bom = tiff[0:2]
    if bom == b"II":
        endian = "<"
    elif bom == b"MM":
        endian = ">"
    else:
        return None
    magic, ifd0_off = struct.unpack_from(endian + "HI", tiff, 2)
    # Standard TIFF (42), Olympus ORF (0x4F52 "RO" / 0x5352 "RS"), Panasonic RW2 (0x0055)
    if magic not in (42, 0x4F52, 0x5352, 0x0055):
        return None
    if ifd0_off < 8 or ifd0_off >= len(tiff):
        return None
    return endian, ifd0_off


def _parse_ifd(
    buf: bytes,
    ifd_offset: int,
    endian: str,
    *,
    offset_base: int = 0,
) -> dict[int, tuple[int, int, bytes, int]]:
    """Parses a single TIFF IFD into `{tag: (field_type, count, raw_bytes, abs_offset)}`."""
    n = len(buf)
    if ifd_offset < 0 or ifd_offset + 2 > n:
        return {}
    num_entries = struct.unpack_from(endian + "H", buf, ifd_offset)[0]
    if num_entries == 0 or num_entries > _MAX_IFD_ENTRIES:
        num_entries = min(num_entries, _MAX_IFD_ENTRIES)
    entries: dict[int, tuple[int, int, bytes, int]] = {}
    pos = ifd_offset + 2
    for _ in range(num_entries):
        if pos + 12 > n:
            break
        tag, ftype, count = struct.unpack_from(endian + "HHI", buf, pos)
        type_size = _TIFF_TYPE_SIZES.get(ftype, 1)
        total_bytes = count * type_size
        if total_bytes <= 0:
            entries[tag] = (ftype, count, b"", pos + 8)
        elif total_bytes <= 4:
            entries[tag] = (ftype, count, buf[pos + 8 : pos + 8 + total_bytes], pos + 8)
        else:
            rel_off = struct.unpack_from(endian + "I", buf, pos + 8)[0]
            abs_off = offset_base + rel_off
            if 0 <= abs_off <= n and abs_off + total_bytes <= n:
                entries[tag] = (ftype, count, buf[abs_off : abs_off + total_bytes], abs_off)
        pos += 12
    return entries


def _decode_ascii(entry: Optional[tuple[int, int, bytes, int]]) -> Optional[str]:
    if not entry:
        return None
    raw = entry[2]
    if not raw:
        return None
    text = raw.split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
    return text or None


def _decode_uints(entry: Optional[tuple[int, int, bytes, int]], endian: str) -> list[int]:
    if not entry:
        return []
    ftype, count, raw, _off = entry
    if not raw or count <= 0:
        return []
    fmt_char = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i"}.get(ftype)
    if not fmt_char:
        return []
    elem_size = struct.calcsize(fmt_char)
    max_items = min(count, len(raw) // elem_size)
    if max_items <= 0:
        return []
    try:
        return list(struct.unpack_from(f"{endian}{max_items}{fmt_char}", raw, 0))
    except struct.error:
        return []


def _decode_first_uint(entry: Optional[tuple[int, int, bytes, int]], endian: str) -> Optional[int]:
    vals = _decode_uints(entry, endian)
    return vals[0] if vals else None


def _transform_point_orientation(u: float, v: float, orientation: int) -> tuple[float, float]:
    """Transforms a normalized sensor-space point `(u, v)` into upright display coordinates."""
    if orientation == 2:
        return 1.0 - u, v
    if orientation == 3:
        return 1.0 - u, 1.0 - v
    if orientation == 4:
        return u, 1.0 - v
    if orientation == 5:
        return v, u
    if orientation == 6:
        return 1.0 - v, u
    if orientation == 7:
        return 1.0 - v, 1.0 - u
    if orientation == 8:
        return v, 1.0 - u
    return u, v


def transform_normalized_box(
    x: float,
    y: float,
    w: float,
    h: float,
    orientation: int,
) -> tuple[float, float, float, float]:
    """Transforms a normalized box `(x, y, w, h)` through EXIF Orientation `1..8`."""
    x1 = max(0.0, min(1.0, x))
    y1 = max(0.0, min(1.0, y))
    x2 = max(0.0, min(1.0, x + w))
    y2 = max(0.0, min(1.0, y + h))
    tx1, ty1 = _transform_point_orientation(x1, y1, orientation)
    tx2, ty2 = _transform_point_orientation(x2, y2, orientation)
    nx = max(0.0, min(1.0, min(tx1, tx2)))
    ny = max(0.0, min(1.0, min(ty1, ty2)))
    nw = max(0.0, min(1.0 - nx, abs(tx2 - tx1)))
    nh = max(0.0, min(1.0 - ny, abs(ty2 - ty1)))
    return round(nx, 4), round(ny, 4), round(nw, 4), round(nh, 4)


def _clamp_box_from_center(
    cx: float,
    cy: float,
    bw: float,
    bh: float,
    orientation: int,
) -> tuple[float, float, float, float]:
    bw_c = max(0.01, min(1.0, bw))
    bh_c = max(0.01, min(1.0, bh))
    cx_c = max(0.0, min(1.0, cx))
    cy_c = max(0.0, min(1.0, cy))
    x0 = max(0.0, min(1.0 - bw_c, cx_c - bw_c * 0.5))
    y0 = max(0.0, min(1.0 - bh_c, cy_c - bh_c * 0.5))
    return transform_normalized_box(x0, y0, bw_c, bh_c, orientation)


def _decode_sony_focus_location(
    mn_ifd: dict[int, tuple[int, int, bytes, int]],
    endian: str,
    fallback_w: int,
    fallback_h: int,
) -> Optional[tuple[int, int, int, int]]:
    """Extracts validated `(img_w, img_h, fx, fy)` from Sony tag `0x2027`, rejecting `(0, 0)` MF sentinels."""
    fl_vals = _decode_uints(mn_ifd.get(_SONY_TAG_FOCUS_LOCATION), endian)
    if len(fl_vals) >= 4:
        cand_w, cand_h, cand_x, cand_y = fl_vals[0], fl_vals[1], fl_vals[2], fl_vals[3]
        if (
            cand_w >= 64
            and cand_h >= 64
            and 0 <= cand_x <= cand_w
            and 0 <= cand_y <= cand_h
            and not (cand_x == 0 and cand_y == 0)
        ):
            return cand_w, cand_h, cand_x, cand_y
    elif len(fl_vals) == 2 and fallback_w >= 64 and fallback_h >= 64:
        cand_x, cand_y = fl_vals[0], fl_vals[1]
        if 0 <= cand_x <= fallback_w and 0 <= cand_y <= fallback_h and not (cand_x == 0 and cand_y == 0):
            return fallback_w, fallback_h, cand_x, cand_y
    return None


def _parse_sony_makernote(
    tiff: bytes,
    mn_raw: bytes,
    mn_offset: int,
    endian: str,
    orientation: int,
    fallback_w: int,
    fallback_h: int,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Parses Sony ARW/JPEG MakerNote tags (`0x2027`, `0x201B`, `0x201C`, `0x2028`, `0x202A`, `0x201E`, `0x2020`)."""
    res = _empty_result("sony", model=model, orientation=orientation)
    if not mn_raw or len(mn_raw) < 14:
        return res

    if mn_raw.startswith((b"SONY DSC \x00\x00\x00", b"SONY CAM \x00\x00\x00")):
        ifd_start = mn_offset + 12
        mn_ifd = _parse_ifd(tiff, ifd_start, endian, offset_base=0)
        if not mn_ifd or _decode_sony_focus_location(mn_ifd, endian, fallback_w, fallback_h) is None:
            alt_ifd = _parse_ifd(tiff, ifd_start, endian, offset_base=mn_offset)
            if alt_ifd and (
                _decode_sony_focus_location(alt_ifd, endian, fallback_w, fallback_h) is not None or not mn_ifd
            ):
                mn_ifd = alt_ifd
        if not mn_ifd:
            mn_ifd = _parse_ifd(mn_raw, 12, endian, offset_base=0)
    elif mn_raw[0:2] in (b"II", b"MM") and len(mn_raw) >= 8:
        sub_hdr = _get_tiff_endian_and_ifd0(mn_raw)
        if sub_hdr is None:
            return res
        sub_endian, sub_ifd0 = sub_hdr
        mn_ifd = _parse_ifd(mn_raw, sub_ifd0, sub_endian, offset_base=0)
        endian = sub_endian
    else:
        mn_ifd = _parse_ifd(tiff, mn_offset, endian, offset_base=0)
        if not mn_ifd or _decode_sony_focus_location(mn_ifd, endian, fallback_w, fallback_h) is None:
            alt_ifd = _parse_ifd(tiff, mn_offset, endian, offset_base=mn_offset)
            if alt_ifd and (
                _decode_sony_focus_location(alt_ifd, endian, fallback_w, fallback_h) is not None or not mn_ifd
            ):
                mn_ifd = alt_ifd
        if not mn_ifd:
            mn_ifd = _parse_ifd(mn_raw, 0, endian, offset_base=0)

    if not mn_ifd:
        return res

    # Human-readable FocusMode (0x201B) / AFAreaMode (0x201C) / AFMode (0x2028 when scalar or ASCII)
    mode_parts: list[str] = []
    fm_entry = mn_ifd.get(_SONY_TAG_FOCUS_MODE)
    if fm_entry is not None:
        if fm_entry[0] == 2:
            fm_str = _decode_ascii(fm_entry)
            if fm_str:
                mode_parts.append(fm_str)
        else:
            fm_val = _decode_first_uint(fm_entry, endian)
            if fm_val is not None:
                mode_parts.append(_SONY_FOCUS_MODE_MAP.get(fm_val, f"FocusMode {fm_val}"))

    for area_tag in (_SONY_TAG_AF_AREA_MODE, _SONY_TAG_AF_MODE_OR_FRAME):
        afm_entry = mn_ifd.get(area_tag)
        if afm_entry is None:
            continue
        if afm_entry[0] == 2:
            afm_str = _decode_ascii(afm_entry)
            if afm_str and afm_str not in mode_parts:
                mode_parts.append(afm_str)
        elif afm_entry[1] == 1:
            afm_val = _decode_first_uint(afm_entry, endian)
            if afm_val is not None:
                mapped = _SONY_AF_MODE_MAP.get(afm_val)
                if mapped and mapped not in mode_parts:
                    mode_parts.append(mapped)
                elif not mode_parts and area_tag == _SONY_TAG_AF_MODE_OR_FRAME:
                    mode_parts.append(f"AFMode {afm_val}")

    if mode_parts:
        res["af_mode"] = " · ".join(mode_parts)

    decoded_fl = _decode_sony_focus_location(mn_ifd, endian, fallback_w, fallback_h)
    if decoded_fl is None:
        return res
    img_w, img_h, fx, fy = decoded_fl

    # Optional box size from FocusFrameSize (0x202A / 0x2028 / 0x201E / 0x2020) when encoded as (fw, fh)
    box_w = _DEFAULT_BOX_W
    box_h = _DEFAULT_BOX_H
    for size_tag in (
        _SONY_TAG_FOCUS_FRAME_SIZE_V2,
        _SONY_TAG_AF_MODE_OR_FRAME,
        _SONY_TAG_FOCUS_FRAME_SIZE,
        _SONY_TAG_AF_POINTS_USED,
    ):
        sz_vals = _decode_uints(mn_ifd.get(size_tag), endian)
        if len(sz_vals) == 2:
            fw, fh = sz_vals[0], sz_vals[1]
            if 4 <= fw <= img_w and 4 <= fh <= img_h:
                box_w = max(0.02, min(0.5, fw / float(img_w)))
                box_h = max(0.02, min(0.5, fh / float(img_h)))
                break

    cx = fx / float(img_w)
    cy = fy / float(img_h)
    nx, ny, nw, nh = _clamp_box_from_center(cx, cy, box_w, box_h, orientation)
    pt = {
        "x": nx,
        "y": ny,
        "w": nw,
        "h": nh,
        "selected": True,
        "label": res["af_mode"] or "AF",
    }
    res["source"] = "makernote"
    res["points"] = [pt]
    res["af_points"] = [dict(pt)]
    return res


def _parse_canon_af_info_block(
    raw: bytes,
    endian: str,
    orientation: int,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Decodes Canon `AFInfo2` (`0x0026`) / `AFInfo3` (`0x003C`) into upright `[0..1]` AF boxes."""
    res = _empty_result("canon", model=model, orientation=orientation)
    if not raw or len(raw) < 16:
        return res

    # Header: 8 int16/uint16 values
    # [0]=AFInfoSize, [1]=AFAreaMode, [2]=NumAFPoints, [3]=ValidAFPoints,
    # [4]=CanonImageWidth, [5]=CanonImageHeight, [6]=AFImageWidth, [7]=AFImageHeight
    total_shorts = len(raw) // 2
    if total_shorts < 8:
        return res

    hdr_u = struct.unpack_from(f"{endian}8H", raw, 0)
    af_area_mode = hdr_u[1]
    num_pts = hdr_u[2]
    valid_pts = hdr_u[3]
    canon_w, canon_h = hdr_u[4], hdr_u[5]
    af_w = hdr_u[6] if hdr_u[6] >= 64 else canon_w
    af_h = hdr_u[7] if hdr_u[7] >= 64 else canon_h

    mode_str = _CANON_AF_AREA_MODE_MAP.get(af_area_mode)
    if mode_str:
        res["af_mode"] = mode_str

    if af_area_mode == 0 or num_pts <= 0 or af_w < 64 or af_h < 64:
        return res
    if num_pts > 2048:
        return res

    valid_count = min(valid_pts if valid_pts > 0 else num_pts, num_pts)
    arrays_end = 8 + 4 * num_pts
    if total_shorts < arrays_end:
        return res

    widths = struct.unpack_from(f"{endian}{num_pts}h", raw, 8 * 2)
    heights = struct.unpack_from(f"{endian}{num_pts}h", raw, (8 + num_pts) * 2)
    x_pos = struct.unpack_from(f"{endian}{num_pts}h", raw, (8 + 2 * num_pts) * 2)
    y_pos = struct.unpack_from(f"{endian}{num_pts}h", raw, (8 + 3 * num_pts) * 2)

    mask_words = (num_pts + 15) // 16
    in_focus_indices: set[int] = set()
    selected_indices: set[int] = set()

    if total_shorts >= arrays_end + mask_words:
        focus_words = struct.unpack_from(f"{endian}{mask_words}H", raw, arrays_end * 2)
        for idx in range(valid_count):
            if (focus_words[idx // 16] >> (idx % 16)) & 1:
                in_focus_indices.add(idx)

    if total_shorts >= arrays_end + 2 * mask_words:
        sel_words = struct.unpack_from(f"{endian}{mask_words}H", raw, (arrays_end + mask_words) * 2)
        for idx in range(valid_count):
            if (sel_words[idx // 16] >> (idx % 16)) & 1:
                selected_indices.add(idx)

    active_indices = sorted(in_focus_indices | selected_indices)
    if not active_indices and valid_count == 1:
        active_indices = [0]

    points: list[dict[str, Any]] = []
    for idx in active_indices[:16]:
        # Canon AF coordinates are centered at (0, 0) with +Y pointing UP
        cx = 0.5 + (float(x_pos[idx]) / float(af_w))
        cy = 0.5 - (float(y_pos[idx]) / float(af_h))
        if not (-0.05 <= cx <= 1.05 and -0.05 <= cy <= 1.05):
            continue
        raw_bw = abs(float(widths[idx])) / float(af_w) if widths[idx] > 0 else _DEFAULT_BOX_W
        raw_bh = abs(float(heights[idx])) / float(af_h) if heights[idx] > 0 else _DEFAULT_BOX_H
        bw = max(0.02, min(0.5, raw_bw))
        bh = max(0.02, min(0.5, raw_bh))
        nx, ny, nw, nh = _clamp_box_from_center(cx, cy, bw, bh, orientation)
        is_in_focus = idx in in_focus_indices or not in_focus_indices
        points.append(
            {
                "x": nx,
                "y": ny,
                "w": nw,
                "h": nh,
                "selected": bool(is_in_focus),
                "label": res["af_mode"] or "AF",
            }
        )

    if points:
        res["source"] = "makernote"
        res["points"] = points
        res["af_points"] = [dict(pt) for pt in points]
    return res


def _parse_canon_makernote(
    tiff: bytes,
    mn_raw: bytes,
    mn_offset: int,
    endian: str,
    orientation: int,
    fallback_w: int,
    fallback_h: int,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Parses Canon CR2/CR3/JPEG MakerNote AFInfo2 (`0x0026`) & AFInfo3 (`0x003C`)."""
    del fallback_w, fallback_h
    res = _empty_result("canon", model=model, orientation=orientation)
    if not mn_raw or len(mn_raw) < 14:
        return res

    mn_ifd = _parse_ifd(tiff, mn_offset, endian, offset_base=0)
    if not mn_ifd or (_CANON_TAG_AF_INFO3 not in mn_ifd and _CANON_TAG_AF_INFO2 not in mn_ifd):
        alt_ifd = _parse_ifd(tiff, mn_offset, endian, offset_base=mn_offset)
        if alt_ifd and (_CANON_TAG_AF_INFO3 in alt_ifd or _CANON_TAG_AF_INFO2 in alt_ifd or not mn_ifd):
            mn_ifd = alt_ifd
    if not mn_ifd:
        mn_ifd = _parse_ifd(mn_raw, 0, endian, offset_base=0)
    if not mn_ifd:
        return res

    for tag_id in (_CANON_TAG_AF_INFO3, _CANON_TAG_AF_INFO2):
        entry = mn_ifd.get(tag_id)
        if entry and entry[2]:
            parsed = _parse_canon_af_info_block(entry[2], endian, orientation, model=model)
            if parsed["af_points"] or parsed["af_mode"]:
                return parsed
    return res


def _iter_isobmff_boxes(buf: bytes, start: int, end: int):
    """Yields `(box_type, payload_start, payload_end)` for ISOBMFF containers (Canon CR3)."""
    pos = start
    limit = min(end, len(buf))
    while pos + 8 <= limit:
        size = struct.unpack_from(">I", buf, pos)[0]
        box_type = buf[pos + 4 : pos + 8]
        hdr_len = 8
        if size == 1:
            if pos + 16 > limit:
                break
            size = struct.unpack_from(">Q", buf, pos + 8)[0]
            hdr_len = 16
        elif size == 0:
            size = limit - pos
        if size < hdr_len:
            break
        box_end = min(pos + size, limit)
        yield box_type, pos + hdr_len, box_end
        if box_end <= pos:
            break
        pos = box_end


def _extract_canon_cr3_af_points(data: bytes) -> dict[str, Any]:
    """Parses Canon `.CR3` ISOBMFF header boxes (`moov -> uuid(Canon) -> CMT1/CMT3`)."""
    cmt1: Optional[bytes] = None
    cmt3: Optional[bytes] = None

    for btype, pstart, pend in _iter_isobmff_boxes(data, 0, len(data)):
        if btype != b"moov":
            continue
        for ctype, cpstart, cpend in _iter_isobmff_boxes(data, pstart, pend):
            if ctype == b"uuid" and cpstart + 16 <= cpend:
                if data[cpstart : cpstart + 16] == _CANON_CR3_UUID:
                    for stype, spstart, spend in _iter_isobmff_boxes(data, cpstart + 16, cpend):
                        if stype == b"CMT1" and cmt1 is None:
                            cmt1 = data[spstart:spend]
                        elif stype == b"CMT3" and cmt3 is None:
                            cmt3 = data[spstart:spend]

    orientation = 1
    model: Optional[str] = None
    if cmt1:
        hdr1 = _get_tiff_endian_and_ifd0(cmt1)
        if hdr1 is not None:
            e1, ifd0_off1 = hdr1
            ifd0 = _parse_ifd(cmt1, ifd0_off1, e1, offset_base=0)
            model = _decode_ascii(ifd0.get(_TAG_MODEL))
            ori = _decode_first_uint(ifd0.get(_TAG_ORIENTATION), e1) or 1
            if 1 <= ori <= 8:
                orientation = ori

    if not cmt3:
        return _empty_result("canon", model=model, orientation=orientation)

    hdr3 = _get_tiff_endian_and_ifd0(cmt3)
    if hdr3 is None:
        return _empty_result("canon", model=model, orientation=orientation)
    e3, ifd0_off3 = hdr3
    mn_ifd = _parse_ifd(cmt3, ifd0_off3, e3, offset_base=0)
    if not mn_ifd:
        return _empty_result("canon", model=model, orientation=orientation)

    for tag_id in (_CANON_TAG_AF_INFO3, _CANON_TAG_AF_INFO2):
        entry = mn_ifd.get(tag_id)
        if entry and entry[2]:
            parsed = _parse_canon_af_info_block(entry[2], e3, orientation, model=model)
            if parsed["af_points"] or parsed["af_mode"]:
                return parsed
    return _empty_result("canon", model=model, orientation=orientation)


def _parse_nikon_af_info2_block(
    raw: bytes,
    endian: str,
    orientation: int,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Decodes Nikon `AFInfo2` (`0x00B7`, versions `0100`–`0400`) into upright `[0..1]` AF box."""
    res = _empty_result("nikon", model=model, orientation=orientation)
    if not raw or len(raw) < 28:
        return res

    ver = raw[0:4].decode("ascii", errors="ignore")
    contrast_af = raw[4]
    af_area_mode = raw[5]
    phase_af = raw[6]

    mode_label = _NIKON_AF_AREA_MODE_MAP.get(af_area_mode)
    if mode_label:
        res["af_mode"] = mode_label
    elif contrast_af == 1:
        res["af_mode"] = "Contrast / Z-AF"
    elif phase_af > 0:
        res["af_mode"] = "Phase-Detect AF"

    # AFImageWidth, AFImageHeight, AFAreaXPosition, AFAreaYPosition, AFAreaWidth, AFAreaHeight
    # Standard Nikon AFInfo2 layout starts at byte offset 16 (6 uint16 values); some v0300/v0400 bodies shift to 20.
    candidate_offsets = (16, 20) if ver.startswith(("03", "04")) else (16,)
    decoded: Optional[tuple[int, int, int, int, int, int]] = None
    for off in candidate_offsets:
        if off + 12 > len(raw):
            continue
        af_w, af_h, cx_px, cy_px, area_w, area_h = struct.unpack_from(f"{endian}6H", raw, off)
        if (
            af_w >= 64
            and af_h >= 64
            and 0 <= cx_px <= af_w
            and 0 <= cy_px <= af_h
            and not (cx_px == 0 and cy_px == 0)
        ):
            decoded = (af_w, af_h, cx_px, cy_px, area_w, area_h)
            break

    if decoded is None:
        return res

    af_w, af_h, cx_px, cy_px, area_w, area_h = decoded
    cx = float(cx_px) / float(af_w)
    cy = float(cy_px) / float(af_h)
    bw = max(0.02, min(0.5, float(area_w) / float(af_w))) if 4 <= area_w <= af_w else _DEFAULT_BOX_W
    bh = max(0.02, min(0.5, float(area_h) / float(af_h))) if 4 <= area_h <= af_h else _DEFAULT_BOX_H

    nx, ny, nw, nh = _clamp_box_from_center(cx, cy, bw, bh, orientation)
    pt = {
        "x": nx,
        "y": ny,
        "w": nw,
        "h": nh,
        "selected": True,
        "label": res["af_mode"] or "AF",
    }
    res["source"] = "makernote"
    res["points"] = [pt]
    res["af_points"] = [dict(pt)]
    return res


def _parse_nikon_makernote(
    tiff: bytes,
    mn_raw: bytes,
    mn_offset: int,
    endian: str,
    orientation: int,
    fallback_w: int,
    fallback_h: int,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Parses Nikon Type-3 (`Nikon\\x00` + embedded TIFF) and raw IFD MakerNote `AFInfo2` (`0x00B7`)."""
    del fallback_w, fallback_h
    res = _empty_result("nikon", model=model, orientation=orientation)
    if not mn_raw or len(mn_raw) < 18:
        return res

    mn_ifd: dict[int, tuple[int, int, bytes, int]] = {}
    mn_endian = endian

    if mn_raw.startswith(b"Nikon\x00") and len(mn_raw) >= 18:
        sub_tiff = mn_raw[10:]
        sub_hdr = _get_tiff_endian_and_ifd0(sub_tiff)
        if sub_hdr is not None:
            mn_endian, sub_ifd0 = sub_hdr
            mn_ifd = _parse_ifd(sub_tiff, sub_ifd0, mn_endian, offset_base=0)
    if not mn_ifd:
        mn_ifd = _parse_ifd(tiff, mn_offset, endian, offset_base=0)
        if not mn_ifd or _NIKON_TAG_AF_INFO2 not in mn_ifd:
            alt_ifd = _parse_ifd(tiff, mn_offset, endian, offset_base=mn_offset)
            if alt_ifd and (_NIKON_TAG_AF_INFO2 in alt_ifd or not mn_ifd):
                mn_ifd = alt_ifd

    if not mn_ifd:
        return res

    af_entry = mn_ifd.get(_NIKON_TAG_AF_INFO2)
    if af_entry and af_entry[2]:
        return _parse_nikon_af_info2_block(af_entry[2], mn_endian, orientation, model=model)
    return res


def _parse_fujifilm_makernote(
    tiff: bytes,
    mn_raw: bytes,
    mn_offset: int,
    endian: str,
    orientation: int,
    fallback_w: int,
    fallback_h: int,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Parses Fujifilm `.RAF` (embedded JPEG EXIF) and `.JPG` `FUJIFILM` MakerNote (`0x1023` `FocusPixel`)."""
    del tiff, mn_offset, endian
    res = _empty_result("fujifilm", model=model, orientation=orientation)
    if not mn_raw or len(mn_raw) < 16 or not mn_raw.startswith(b"FUJIFILM"):
        return res

    # Fujifilm MakerNote is always little-endian with offsets relative to mn_raw[0]
    fuji_endian = "<"
    ifd_off = struct.unpack_from("<I", mn_raw, 8)[0]
    if ifd_off < 12 or ifd_off >= len(mn_raw):
        return res

    mn_ifd = _parse_ifd(mn_raw, ifd_off, fuji_endian, offset_base=0)
    if not mn_ifd:
        return res

    fm_val = _decode_first_uint(mn_ifd.get(_FUJI_TAG_FOCUS_MODE), fuji_endian)
    afm_val = _decode_first_uint(mn_ifd.get(_FUJI_TAG_AF_MODE), fuji_endian)
    if afm_val is not None and afm_val in _FUJI_AF_MODE_MAP:
        res["af_mode"] = _FUJI_AF_MODE_MAP[afm_val]
    elif fm_val == 1:
        res["af_mode"] = "Manual"
    elif fm_val == 0:
        res["af_mode"] = "Auto"

    fp_vals = _decode_uints(mn_ifd.get(_FUJI_TAG_FOCUS_PIXEL), fuji_endian)
    if len(fp_vals) < 2 or fallback_w < 64 or fallback_h < 64:
        return res

    fx, fy = fp_vals[0], fp_vals[1]
    if not (0 <= fx <= fallback_w and 0 <= fy <= fallback_h) or (fx == 0 and fy == 0):
        return res

    cx = float(fx) / float(fallback_w)
    cy = float(fy) / float(fallback_h)
    nx, ny, nw, nh = _clamp_box_from_center(cx, cy, _DEFAULT_BOX_W, _DEFAULT_BOX_H, orientation)
    pt = {
        "x": nx,
        "y": ny,
        "w": nw,
        "h": nh,
        "selected": True,
        "label": res["af_mode"] or "AF",
    }
    res["source"] = "makernote"
    res["points"] = [pt]
    res["af_points"] = [dict(pt)]
    return res


def _extract_fujifilm_raf_jpeg(data: bytes) -> Optional[bytes]:
    """Seeks directly to the embedded JPEG header inside a Fujifilm `.RAF` file."""
    if len(data) < 92 or not data.startswith(b"FUJIFILMCCD-RAW "):
        return None
    jpeg_off, jpeg_len = struct.unpack_from(">II", data, 84)
    if jpeg_off < 92 or jpeg_off >= len(data) or jpeg_len < 16:
        return None
    jpeg_end = min(len(data), jpeg_off + jpeg_len)
    if data[jpeg_off : jpeg_off + 2] != b"\xff\xd8":
        return None
    return data[jpeg_off:jpeg_end]


def _decode_rationals(entry: Optional[tuple[int, int, bytes, int]], endian: str) -> list[float]:
    """Decodes TIFF RATIONAL (type 5) or SRATIONAL (type 10) into floats."""
    if not entry:
        return []
    ftype, count, raw, _off = entry
    if ftype not in (5, 10) or not raw or count <= 0:
        return []
    fmt = f"{endian}2I" if ftype == 5 else f"{endian}2i"
    max_items = min(count, len(raw) // 8)
    out: list[float] = []
    for i in range(max_items):
        try:
            num, den = struct.unpack_from(fmt, raw, i * 8)
        except struct.error:
            break
        if den != 0:
            out.append(float(num) / float(den))
        else:
            out.append(-1.0)
    return out


def _parse_olympus_makernote(
    tiff: bytes,
    mn_raw: bytes,
    mn_offset: int,
    endian: str,
    orientation: int,
    fallback_w: int,
    fallback_h: int,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Parses OM System / Olympus `.ORF`/`.JPG` MakerNote FocusInfo (`0x2050` -> `0x0305` `AFPointSelected`)."""
    del fallback_w, fallback_h
    res = _empty_result("olympus", model=model, orientation=orientation)
    if not mn_raw or len(mn_raw) < 16:
        return res

    mn_endian = endian
    if mn_raw.startswith(b"OLYMPUS\x00") and len(mn_raw) >= 14:
        sub_bom = mn_raw[8:10]
        if sub_bom == b"II":
            mn_endian = "<"
        elif sub_bom == b"MM":
            mn_endian = ">"
        mn_ifd = _parse_ifd(mn_raw, 12, mn_endian, offset_base=0)
        base_buf = mn_raw
    elif mn_raw.startswith(b"OLYMP\x00") and len(mn_raw) >= 10:
        mn_ifd = _parse_ifd(tiff, mn_offset + 8, endian, offset_base=0)
        base_buf = tiff
    else:
        mn_ifd = _parse_ifd(mn_raw, 0, endian, offset_base=0)
        base_buf = mn_raw

    if not mn_ifd:
        return res

    # FocusInfo Sub-IFD (0x2050)
    fi_entry = mn_ifd.get(_OLYMPUS_TAG_FOCUS_INFO)
    if not fi_entry:
        return res
    fi_off = _decode_first_uint(fi_entry, mn_endian)
    if fi_off is None or fi_off <= 0 or fi_off >= len(base_buf):
        return res

    fi_ifd = _parse_ifd(base_buf, fi_off, mn_endian, offset_base=0)
    if not fi_ifd:
        return res

    af_mode_val = _decode_first_uint(fi_ifd.get(_OLYMPUS_FOCUS_TAG_AF_MODE), mn_endian)
    if af_mode_val is not None:
        res["af_mode"] = f"AF Mode {af_mode_val}"

    rats = _decode_rationals(fi_ifd.get(_OLYMPUS_FOCUS_TAG_AF_POINT), mn_endian)
    if len(rats) < 2:
        return res

    cx, cy = rats[0], rats[1]
    if not (0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0) or (cx == 0.0 and cy == 0.0):
        return res

    nx, ny, nw, nh = _clamp_box_from_center(cx, cy, _DEFAULT_BOX_W, _DEFAULT_BOX_H, orientation)
    pt = {
        "x": nx,
        "y": ny,
        "w": nw,
        "h": nh,
        "selected": True,
        "label": res["af_mode"] or "AF",
    }
    res["source"] = "makernote"
    res["points"] = [pt]
    res["af_points"] = [dict(pt)]
    return res


def _parse_panasonic_makernote(
    tiff: bytes,
    mn_raw: bytes,
    mn_offset: int,
    endian: str,
    orientation: int,
    fallback_w: int,
    fallback_h: int,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Parses Panasonic Lumix `.RW2`/`.JPG` MakerNote (`0x004D` `AFPointPosition` + `0x000F` `AFAreaMode`)."""
    del fallback_w, fallback_h
    res = _empty_result("panasonic", model=model, orientation=orientation)
    if not mn_raw or len(mn_raw) < 16:
        return res

    ifd_rel = 12 if mn_raw.startswith(b"Panasonic\x00\x00\x00") else 0
    mn_ifd = _parse_ifd(tiff, mn_offset + ifd_rel, endian, offset_base=0)
    if not mn_ifd or _PANASONIC_TAG_AF_POINT_POS not in mn_ifd:
        alt_ifd = _parse_ifd(tiff, mn_offset + ifd_rel, endian, offset_base=mn_offset)
        if alt_ifd and (_PANASONIC_TAG_AF_POINT_POS in alt_ifd or not mn_ifd):
            mn_ifd = alt_ifd
    if not mn_ifd:
        mn_ifd = _parse_ifd(mn_raw, ifd_rel, endian, offset_base=0)
    if not mn_ifd:
        return res

    area_vals = _decode_uints(mn_ifd.get(_PANASONIC_TAG_AF_AREA_MODE), endian)
    if len(area_vals) >= 2:
        mode_label = _PANASONIC_AF_AREA_MODE_MAP.get((area_vals[0], area_vals[1]))
        if mode_label:
            res["af_mode"] = mode_label

    rats = _decode_rationals(mn_ifd.get(_PANASONIC_TAG_AF_POINT_POS), endian)
    if len(rats) < 2:
        return res

    cx, cy = rats[0], rats[1]
    if not (0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0) or (cx == 0.0 and cy == 0.0):
        return res

    nx, ny, nw, nh = _clamp_box_from_center(cx, cy, _DEFAULT_BOX_W, _DEFAULT_BOX_H, orientation)
    pt = {
        "x": nx,
        "y": ny,
        "w": nw,
        "h": nh,
        "selected": True,
        "label": res["af_mode"] or "AF",
    }
    res["source"] = "makernote"
    res["points"] = [pt]
    res["af_points"] = [dict(pt)]
    return res


def _parse_pentax_makernote(
    tiff: bytes,
    mn_raw: bytes,
    mn_offset: int,
    endian: str,
    orientation: int,
    fallback_w: int,
    fallback_h: int,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Parses Pentax / Ricoh `.PEF`/`.DNG`/`.JPG` MakerNotes (`AOC\\x00`, `PENTAX \\x00`, `RICOH\\x00`)."""
    del fallback_w, fallback_h
    res = _empty_result("pentax", model=model, orientation=orientation)
    if not mn_raw or len(mn_raw) < 14:
        return res

    mn_endian = endian
    mn_ifd: dict[int, tuple[int, int, bytes, int]] = {}
    if mn_raw.startswith(b"AOC\x00") and len(mn_raw) >= 10:
        if mn_raw[4:6] == b"MM":
            mn_endian = ">"
        elif mn_raw[4:6] == b"II":
            mn_endian = "<"
        mn_ifd = _parse_ifd(tiff, mn_offset + 6, mn_endian, offset_base=0)
        if not mn_ifd:
            mn_ifd = _parse_ifd(mn_raw, 6, mn_endian, offset_base=0)
    elif mn_raw.startswith(b"PENTAX \x00") and len(mn_raw) >= 14:
        if mn_raw[8:10] == b"MM":
            mn_endian = ">"
        elif mn_raw[8:10] == b"II":
            mn_endian = "<"
        mn_ifd = _parse_ifd(mn_raw, 10, mn_endian, offset_base=0)
    elif mn_raw.startswith(b"RICOH\x00") and len(mn_raw) >= 12:
        mn_ifd = _parse_ifd(mn_raw, 8, mn_endian, offset_base=0)
    else:
        mn_ifd = _parse_ifd(tiff, mn_offset, endian, offset_base=0)

    if not mn_ifd:
        return res

    # Prefer explicit normalized AFPointPosition (0x0037) when present
    cx: Optional[float] = None
    cy: Optional[float] = None
    pos_entry = mn_ifd.get(_PENTAX_TAG_AF_POINT_POSITION)
    if pos_entry is not None:
        rats = _decode_rationals(pos_entry, mn_endian)
        if len(rats) >= 2 and 0.0 <= rats[0] <= 1.0 and 0.0 <= rats[1] <= 1.0 and not (rats[0] == 0.0 and rats[1] == 0.0):
            cx, cy = rats[0], rats[1]
            res["af_mode"] = "AF Point"
        else:
            uvals = _decode_uints(pos_entry, mn_endian)
            if len(uvals) >= 2 and 0 < uvals[0] <= 100 and 0 < uvals[1] <= 100:
                cx, cy = uvals[0] / 100.0, uvals[1] / 100.0
                res["af_mode"] = "AF Point"

    # Fallback to SAFOX grid index (0x000E AFPointSelected)
    if cx is None or cy is None:
        sel_val = _decode_first_uint(mn_ifd.get(_PENTAX_TAG_AF_POINT_SELECTED), mn_endian)
        if sel_val is not None and sel_val in _PENTAX_AF_GRID_COORDS:
            cx, cy = _PENTAX_AF_GRID_COORDS[sel_val]
            res["af_mode"] = f"SAFOX Point #{sel_val}"

    if cx is None or cy is None:
        return res

    nx, ny, nw, nh = _clamp_box_from_center(cx, cy, _DEFAULT_BOX_W, _DEFAULT_BOX_H, orientation)
    pt = {
        "x": nx,
        "y": ny,
        "w": nw,
        "h": nh,
        "selected": True,
        "label": res["af_mode"] or "AF",
    }
    res["source"] = "makernote"
    res["points"] = [pt]
    res["af_points"] = [dict(pt)]
    return res


def _parse_leica_makernote(
    tiff: bytes,
    mn_raw: bytes,
    mn_offset: int,
    endian: str,
    orientation: int,
    fallback_w: int,
    fallback_h: int,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Parses Leica `.DNG`/`.JPG` MakerNotes (Q/Q2/Q3/SL2/SL3/D-Lux `0x004D` rational AFPointPosition)."""
    del fallback_w, fallback_h
    res = _empty_result("leica", model=model, orientation=orientation)
    if not mn_raw or len(mn_raw) < 14:
        return res

    if mn_raw.startswith(b"LEICA\x00\x00\x00"):
        ifd_rel = 8
    elif mn_raw.startswith(b"Panasonic\x00\x00\x00"):
        ifd_rel = 12
    else:
        ifd_rel = 0

    mn_ifd = _parse_ifd(tiff, mn_offset + ifd_rel, endian, offset_base=0)
    if not mn_ifd or _PANASONIC_TAG_AF_POINT_POS not in mn_ifd:
        alt_ifd = _parse_ifd(tiff, mn_offset + ifd_rel, endian, offset_base=mn_offset)
        if alt_ifd and (_PANASONIC_TAG_AF_POINT_POS in alt_ifd or not mn_ifd):
            mn_ifd = alt_ifd
    if not mn_ifd:
        mn_ifd = _parse_ifd(mn_raw, ifd_rel, endian, offset_base=0)
    if not mn_ifd:
        return res

    area_vals = _decode_uints(mn_ifd.get(_PANASONIC_TAG_AF_AREA_MODE), endian)
    if len(area_vals) >= 2:
        mode_label = _PANASONIC_AF_AREA_MODE_MAP.get((area_vals[0], area_vals[1]))
        if mode_label:
            res["af_mode"] = mode_label

    rats = _decode_rationals(mn_ifd.get(_PANASONIC_TAG_AF_POINT_POS), endian)
    if len(rats) < 2:
        return res

    cx, cy = rats[0], rats[1]
    if not (0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0) or (cx == 0.0 and cy == 0.0):
        return res

    nx, ny, nw, nh = _clamp_box_from_center(cx, cy, _DEFAULT_BOX_W, _DEFAULT_BOX_H, orientation)
    pt = {
        "x": nx,
        "y": ny,
        "w": nw,
        "h": nh,
        "selected": True,
        "label": res["af_mode"] or "AF",
    }
    res["source"] = "makernote"
    res["points"] = [pt]
    res["af_points"] = [dict(pt)]
    return res


# Extensible brand registry for MakerNote AF-point parsers (8 camera brands)
AF_PARSERS: dict[
    str,
    Callable[..., dict[str, Any]],
] = {
    "sony": _parse_sony_makernote,
    "canon": _parse_canon_makernote,
    "nikon": _parse_nikon_makernote,
    "fujifilm": _parse_fujifilm_makernote,
    "olympus": _parse_olympus_makernote,
    "panasonic": _parse_panasonic_makernote,
    "pentax": _parse_pentax_makernote,
    "leica": _parse_leica_makernote,
}


def _extract_af_points_from_bytes(data: bytes) -> dict[str, Any]:
    if not data or len(data) < 12:
        return _empty_result()

    # Canon CR3 ISOBMFF container (`ftyp` = `crx `)
    if data[4:8] == b"ftyp" and b"crx " in data[8:32]:
        return _extract_canon_cr3_af_points(data)

    # Fujifilm RAF container (`FUJIFILMCCD-RAW ` -> embedded JPEG EXIF)
    if data.startswith(b"FUJIFILMCCD-RAW "):
        raf_jpeg = _extract_fujifilm_raf_jpeg(data)
        if raf_jpeg is None:
            return _empty_result("fujifilm")
        data = raf_jpeg

    if data[0:2] == b"\xff\xd8":
        tiff = _extract_tiff_slice_from_jpeg(data)
        if tiff is None:
            return _empty_result()
    elif data[0:2] in (b"II", b"MM"):
        tiff = data
    else:
        return _empty_result()

    hdr = _get_tiff_endian_and_ifd0(tiff)
    if hdr is None:
        return _empty_result()
    endian, ifd0_off = hdr

    ifd0 = _parse_ifd(tiff, ifd0_off, endian, offset_base=0)
    if not ifd0:
        return _empty_result()

    make = _decode_ascii(ifd0.get(_TAG_MAKE))
    model = _decode_ascii(ifd0.get(_TAG_MODEL))
    brand = _detect_camera_brand(make)

    orientation = _decode_first_uint(ifd0.get(_TAG_ORIENTATION), endian) or 1
    if orientation < 1 or orientation > 8:
        orientation = 1

    fallback_w = _decode_first_uint(ifd0.get(_TAG_IMAGE_WIDTH), endian) or 0
    fallback_h = _decode_first_uint(ifd0.get(_TAG_IMAGE_LENGTH), endian) or 0

    exif_off = _decode_first_uint(ifd0.get(_TAG_EXIF_IFD), endian)
    if exif_off is None or exif_off <= 0 or exif_off >= len(tiff):
        return _empty_result(brand, model=model, orientation=orientation)

    exif_ifd = _parse_ifd(tiff, exif_off, endian, offset_base=0)
    if not exif_ifd:
        return _empty_result(brand, model=model, orientation=orientation)

    px_w = _decode_first_uint(exif_ifd.get(_TAG_PIXEL_X_DIM), endian) or 0
    px_h = _decode_first_uint(exif_ifd.get(_TAG_PIXEL_Y_DIM), endian) or 0
    if px_w > 0 and px_h > 0:
        fallback_w, fallback_h = px_w, px_h

    mn_entry = exif_ifd.get(_TAG_MAKER_NOTE)
    if not mn_entry or not mn_entry[2]:
        return _empty_result(brand, model=model, orientation=orientation)

    mn_raw = mn_entry[2]
    mn_offset = mn_entry[3]

    if brand is None and mn_raw.startswith((b"SONY DSC ", b"SONY CAM ")):
        brand = "sony"

    parser = AF_PARSERS.get(brand) if brand else None
    if parser is None:
        return _empty_result(brand, model=model, orientation=orientation)

    return parser(
        tiff,
        mn_raw,
        mn_offset,
        endian,
        orientation,
        fallback_w,
        fallback_h,
        model=model,
    )


def _extract_af_points_uncached(path: str, file_size: int) -> dict[str, Any]:
    if file_size <= 0:
        return _empty_result()
    lp = win_long_path(path)
    with open(lp, "rb") as fh:
        header = fh.read(min(_MAX_HEADER_BYTES, file_size))
    return _extract_af_points_from_bytes(header)


def extract_af_points(path: str) -> dict[str, Any]:
    """Extracts camera autofocus point(s) in upright `[0..1]` coordinates from EXIF MakerNotes.

    Reads at most 512 KB of header bytes, skips non-image extensions with zero disk I/O,
    caches results in a bounded thread-safe LRU keyed by `(norm_path, size, mtime_ns)`,
    and never raises on corrupt, truncated, or missing files.
    """
    global _CACHE_HITS, _CACHE_MISSES
    if not path or not isinstance(path, str):
        return _empty_result()

    _, ext = os.path.splitext(path)
    if ext and ext.lower() in _FAST_SKIP_EXTS:
        return _empty_result()

    try:
        lp = win_long_path(path)
        st = os.stat(lp)
        file_size = int(st.st_size)
        if file_size <= 0:
            return _empty_result()
        norm_key = os.path.normcase(os.path.normpath(os.path.abspath(path)))
        cache_key = (norm_key, file_size, int(st.st_mtime_ns))
    except OSError:
        return _empty_result()

    with _CACHE_LOCK:
        cached = _AF_CACHE.get(cache_key)
        if cached is not None:
            _AF_CACHE.move_to_end(cache_key)
            _CACHE_HITS += 1
            return _clone_result(cached)
        _CACHE_MISSES += 1

    try:
        result = _extract_af_points_uncached(path, file_size)
    except Exception:
        result = _empty_result()

    with _CACHE_LOCK:
        _AF_CACHE[cache_key] = _clone_result(result)
        _AF_CACHE.move_to_end(cache_key)
        while len(_AF_CACHE) > _LRU_MAX_ENTRIES:
            _AF_CACHE.popitem(last=False)

    return result


__all__ = [
    "AF_PARSERS",
    "clear_af_points_cache",
    "extract_af_points",
    "get_af_points_cache_stats",
    "transform_normalized_box",
]
