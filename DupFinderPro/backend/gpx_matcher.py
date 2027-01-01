"""Pure-Python, XXE-safe GPX 1.0/1.1 Track-Log Parser & Timestamp Interpolation Matcher (v9.16.0).

Invariants:
- Zero external dependencies beyond Python stdlib + existing project helpers.
- XXE-safe: enforces a 25 MB payload cap, rejects `<!DOCTYPE` and `<!ENTITY` declarations
  before XML parsing, and prefers `defusedxml.ElementTree` when installed.
- O(log N) timestamp matching via `bisect` with linear interpolation and configurable
  timezone offset (minutes), camera clock drift (seconds), and max segment gap (seconds).
- Never overwrites existing embedded camera/phone EXIF GPS when `embedded_gps_reader` is supplied.
"""

from __future__ import annotations

import bisect
from datetime import datetime, timezone
import logging
import math
import os
import re
from typing import Any, Callable, Optional

try:
    import defusedxml.ElementTree as _XML_ET  # type: ignore[import-not-found]
    _USING_DEFUSEDXML = True
except ImportError:
    # XXE is explicitly blocked via _reject_xxe() and 25 MB size cap before parsing.
    import xml.etree.ElementTree as _XML_ET  # nosec B405
    _USING_DEFUSEDXML = False

from backend.geo_tagger import reverse_geocode
from utils.helpers import win_long_path
from utils.image_io import open_image_header_safe

logger = logging.getLogger(__name__)

MAX_GPX_BYTES = 25 * 1024 * 1024  # 25 MB safety cap
MAX_POLYLINE_POINTS = 400

_FORBIDDEN_XML_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)

# Standard EXIF tag IDs for capture timestamp extraction
_TAG_EXIF_IFD = 0x8769
_TAG_DATETIME = 306
_TAG_DATETIME_ORIGINAL = 36867
_TAG_DATETIME_DIGITIZED = 36868

_EXIF_DT_RE = re.compile(
    r"^(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?"
)


def _local_name(tag: Any) -> str:
    """Strips XML namespace prefix `{uri}local` and returns lowercase local tag name."""
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[-1].lower()
    return tag.lower()


def _format_utc_iso(epoch_sec: float) -> str:
    """Formats a UTC epoch timestamp as an ISO-8601 `YYYY-MM-DDTHH:MM:SSZ` string."""
    return datetime.fromtimestamp(float(epoch_sec), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _parse_iso_timestamp(raw: str) -> Optional[float]:
    """Parses an ISO-8601 GPX `<time>` string (UTC `Z` or `±HH:MM` offset) to UTC epoch seconds."""
    text = (raw or "").strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return float(dt.timestamp())


def _downsample_polyline(
    trackpoints: list[tuple[float, float, float, Optional[float]]],
    max_points: int = MAX_POLYLINE_POINTS,
) -> list[list[float]]:
    """Downsamples full-resolution trackpoints to at most `max_points` `[lat, lon]` pairs."""
    n = len(trackpoints)
    if n == 0:
        return []
    limit = max(2, int(max_points))
    if n <= limit:
        return [[round(tp[1], 6), round(tp[2], 6)] for tp in trackpoints]
    sampled: list[list[float]] = []
    step = (n - 1) / float(limit - 1)
    for i in range(limit):
        idx = int(round(i * step))
        if idx >= n:
            idx = n - 1
        tp = trackpoints[idx]
        sampled.append([round(tp[1], 6), round(tp[2], 6)])
    return sampled


def _reject_xxe_and_oversize(gpx_xml: str) -> bytes:
    """Validates GPX payload type, size cap (25 MB), and rejects DOCTYPE/ENTITY declarations."""
    if not isinstance(gpx_xml, str) or not gpx_xml.strip():
        raise ValueError("GPX XML payload is empty")
    raw_bytes = gpx_xml.encode("utf-8", errors="strict")
    if len(raw_bytes) > MAX_GPX_BYTES:
        raise ValueError(
            f"GPX XML exceeds maximum allowed size ({MAX_GPX_BYTES // (1024 * 1024)} MB)"
        )
    if _FORBIDDEN_XML_RE.search(gpx_xml):
        raise ValueError("GPX XML contains forbidden DOCTYPE or ENTITY declaration")
    return raw_bytes


def _extract_point(elem: Any) -> Optional[tuple[float, float, float, Optional[float]]]:
    """Extracts `(epoch_sec, lat, lon, ele)` from a `<trkpt>` or `<wpt>` element."""
    lat_raw = elem.attrib.get("lat")
    lon_raw = elem.attrib.get("lon")
    if lat_raw is None or lon_raw is None:
        raise ValueError("GPX point is missing required lat/lon attributes")
    try:
        lat = float(lat_raw)
        lon = float(lon_raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid GPX coordinate values: lat={lat_raw!r}, lon={lon_raw!r}") from exc
    if (
        not math.isfinite(lat)
        or not math.isfinite(lon)
        or not (-90.0 <= lat <= 90.0)
        or not (-180.0 <= lon <= 180.0)
    ):
        raise ValueError(
            f"GPX coordinates out of valid range: lat={lat}, lon={lon}"
        )

    ele: Optional[float] = None
    epoch_sec: Optional[float] = None
    for child in elem:
        cname = _local_name(child.tag)
        if cname == "ele" and child.text:
            try:
                ele_val = float(child.text.strip())
                if math.isfinite(ele_val):
                    ele = ele_val
            except (TypeError, ValueError):
                ele = None
        elif cname == "time" and child.text:
            epoch_sec = _parse_iso_timestamp(child.text)

    if epoch_sec is None:
        return None
    return (epoch_sec, lat, lon, ele)


def parse_gpx_xml(gpx_xml: str) -> dict[str, Any]:
    """Parses GPX 1.0, GPX 1.1, or unnamespaced GPX XML into sorted trackpoints and map polyline.

    Returns:
        dict with keys:
        - `track_name`: str
        - `trackpoints`: list[tuple[float, float, float, Optional[float]]]  (epoch_sec, lat, lon, ele)
        - `trackpoint_count`: int
        - `track_start_utc`: str
        - `track_end_utc`: str
        - `polyline`: list[list[float]]  (up to 400 `[lat, lon]` points)
    """
    raw_bytes = _reject_xxe_and_oversize(gpx_xml)

    try:
        # XXE and entity expansion are already rejected above; defusedxml is used when present.
        root = _XML_ET.fromstring(raw_bytes)  # nosec B314
    except Exception as exc:
        raise ValueError(f"Malformed GPX XML: {exc}") from exc

    if _local_name(root.tag) != "gpx":
        raise ValueError(f"Invalid GPX root element: expected <gpx>, got <{root.tag}>")

    track_name = ""
    meta_name = ""
    root_name = ""
    trkpts: list[tuple[float, float, float, Optional[float]]] = []
    wpts: list[tuple[float, float, float, Optional[float]]] = []

    for child in root:
        cname = _local_name(child.tag)
        if cname == "name" and child.text and not root_name:
            root_name = child.text.strip()
        elif cname == "metadata":
            for mchild in child:
                if _local_name(mchild.tag) == "name" and mchild.text and not meta_name:
                    meta_name = mchild.text.strip()
        elif cname == "trk":
            for tchild in child:
                tname = _local_name(tchild.tag)
                if tname == "name" and tchild.text and not track_name:
                    track_name = tchild.text.strip()
                elif tname == "trkseg":
                    for pt_elem in tchild:
                        if _local_name(pt_elem.tag) == "trkpt":
                            pt = _extract_point(pt_elem)
                            if pt is not None:
                                trkpts.append(pt)
                elif tname == "trkpt":
                    pt = _extract_point(pt_elem := tchild)
                    if pt is not None:
                        trkpts.append(pt)
        elif cname == "trkpt":
            pt = _extract_point(child)
            if pt is not None:
                trkpts.append(pt)
        elif cname == "wpt":
            pt = _extract_point(child)
            if pt is not None:
                wpts.append(pt)

    trackpoints = trkpts if trkpts else wpts
    if not trackpoints:
        raise ValueError("GPX file contains no valid timestamped trackpoints or waypoints")

    trackpoints.sort(key=lambda tp: tp[0])
    resolved_name = track_name or meta_name or root_name or "GPX Track"

    return {
        "track_name": resolved_name,
        "track_count": 1,
        "trackpoints": trackpoints,
        "trackpoint_count": len(trackpoints),
        "track_start_utc": _format_utc_iso(trackpoints[0][0]),
        "track_end_utc": _format_utc_iso(trackpoints[-1][0]),
        "polyline": _downsample_polyline(trackpoints, MAX_POLYLINE_POINTS),
    }


def parse_gpx_xml_list(gpx_xmls: list[str]) -> dict[str, Any]:
    """Parses and merges one or more GPX 1.0/1.1 XML documents chronologically (v9.16.1).

    - Enforces the combined 25 MB `MAX_GPX_BYTES` cap across all documents.
    - Deduplicates identical UTC timestamps (preserving first entry, preferring non-None elevation).
    - Downsamples the merged polyline to at most `MAX_POLYLINE_POINTS` (400).
    """
    if not isinstance(gpx_xmls, list):
        raise ValueError("gpx_xmls must be a list of GPX XML strings")

    cleaned = [x for x in gpx_xmls if isinstance(x, str) and x.strip()]
    if not cleaned:
        raise ValueError("GPX XML payload is empty")

    if len(cleaned) == 1:
        return parse_gpx_xml(cleaned[0])

    total_bytes = 0
    for xml_str in cleaned:
        total_bytes += len(xml_str.encode("utf-8", errors="strict"))
        if total_bytes > MAX_GPX_BYTES:
            raise ValueError(
                f"Combined GPX XML exceeds maximum allowed size ({MAX_GPX_BYTES // (1024 * 1024)} MB)"
            )

    merged_raw: list[tuple[float, float, float, Optional[float]]] = []
    names: list[str] = []
    for xml_str in cleaned:
        parsed = parse_gpx_xml(xml_str)
        merged_raw.extend(parsed["trackpoints"])
        tname = str(parsed.get("track_name") or "").strip()
        if tname and tname not in names:
            names.append(tname)

    if not merged_raw:
        raise ValueError("GPX files contain no valid timestamped trackpoints or waypoints")

    merged_raw.sort(key=lambda tp: tp[0])

    # Deduplicate identical UTC timestamps while preserving elevation if available
    deduped: list[tuple[float, float, float, Optional[float]]] = []
    for tp in merged_raw:
        if deduped and tp[0] == deduped[-1][0]:
            prev = deduped[-1]
            if prev[3] is None and tp[3] is not None:
                deduped[-1] = (prev[0], prev[1], prev[2], tp[3])
            continue
        deduped.append(tp)

    track_count = len(cleaned)
    if len(names) == 0:
        combined_name = f"{track_count} GPX Tracks"
    elif len(names) == 1:
        combined_name = f"{names[0]} ({track_count} files)"
    else:
        combined_name = f"{names[0]} + {track_count - 1} track{'s' if track_count - 1 != 1 else ''}"

    return {
        "track_name": combined_name,
        "track_count": track_count,
        "trackpoints": deduped,
        "trackpoint_count": len(deduped),
        "track_start_utc": _format_utc_iso(deduped[0][0]),
        "track_end_utc": _format_utc_iso(deduped[-1][0]),
        "polyline": _downsample_polyline(deduped, MAX_POLYLINE_POINTS),
    }


def _parse_exif_datetime_to_naive_utc_epoch(raw_val: Any) -> Optional[float]:
    """Parses EXIF DateTime strings (`YYYY:MM:DD HH:MM:SS`) as naive UTC epoch seconds."""
    if raw_val is None:
        return None
    if isinstance(raw_val, bytes):
        text = raw_val.decode("utf-8", errors="ignore").strip("\x00 ").strip()
    else:
        text = str(raw_val).strip("\x00 ").strip()
    if not text or text.startswith("0000:00:00"):
        return None
    match = _EXIF_DT_RE.match(text)
    if not match:
        return None
    try:
        year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
        frac_str = match.group(7)
        microsecond = int(frac_str[:6].ljust(6, "0")) if frac_str else 0
        dt = datetime(year, month, day, hour, minute, second, microsecond, tzinfo=timezone.utc)
        return float(dt.timestamp())
    except ValueError:
        return None


def extract_photo_capture_epoch(
    path: str,
    timezone_offset_min: int = 0,
    clock_drift_sec: int = 0,
) -> Optional[float]:
    """Extracts photo capture time as UTC epoch seconds.

    Reads EXIF `DateTimeOriginal` -> `DateTimeDigitized` -> `DateTime` via
    `open_image_header_safe`, converting camera local time to UTC by subtracting
    `timezone_offset_min * 60` and adding `clock_drift_sec`. Falls back to file
    `mtime` (already UTC, adjusted by `clock_drift_sec`) only if no EXIF date exists.
    """
    if not path or not isinstance(path, str):
        return None
    lp = win_long_path(path)

    exif_epoch: Optional[float] = None
    try:
        with open_image_header_safe(lp) as img:
            exif = img.getexif()
            if exif:
                sub_ifd: dict[int, Any] = {}
                try:
                    ifd = exif.get_ifd(_TAG_EXIF_IFD)
                    if ifd:
                        sub_ifd = dict(ifd)
                except Exception:
                    sub_ifd = {}
                for candidate in (
                    sub_ifd.get(_TAG_DATETIME_ORIGINAL),
                    exif.get(_TAG_DATETIME_ORIGINAL),
                    sub_ifd.get(_TAG_DATETIME_DIGITIZED),
                    exif.get(_TAG_DATETIME_DIGITIZED),
                    exif.get(_TAG_DATETIME),
                ):
                    parsed = _parse_exif_datetime_to_naive_utc_epoch(candidate)
                    if parsed is not None:
                        exif_epoch = parsed
                        break
    except Exception as exc:
        logger.debug("EXIF capture time read skipped for %s: %s", path, exc)

    if exif_epoch is not None:
        return exif_epoch - (float(timezone_offset_min) * 60.0) + float(clock_drift_sec)

    try:
        mtime = float(os.stat(lp).st_mtime)
        return mtime + float(clock_drift_sec)
    except OSError:
        return None


def _interpolate_lon(lon0: float, lon1: float, frac: float) -> float:
    """Linearly interpolates longitude along the shortest arc (handles antimeridian)."""
    diff = lon1 - lon0
    if diff > 180.0:
        diff -= 360.0
    elif diff < -180.0:
        diff += 360.0
    lon = lon0 + frac * diff
    if lon > 180.0:
        lon -= 360.0
    elif lon < -180.0:
        lon += 360.0
    return lon


def _lookup_place_label(lat: float, lon: float) -> str:
    """Computes offline human-readable place string via `reverse_geocode`."""
    try:
        geo = reverse_geocode(lat, lon)
        if isinstance(geo, dict):
            return str(geo.get("display") or geo.get("label") or "")
    except Exception:
        return ""
    return ""


def match_photos_to_gpx(
    paths: list[str],
    trackpoints: list[tuple[float, float, float, Optional[float]]],
    *,
    timezone_offset_min: int = 0,
    clock_drift_sec: int = 0,
    max_gap_sec: int = 1800,
    embedded_gps_reader: Optional[Callable[[str], Optional[tuple[float, float]]]] = None,
) -> list[dict[str, Any]]:
    """Matches photo timestamps to a sorted GPX track via O(log N) `bisect` + linear interpolation.

    If `embedded_gps_reader(path)` returns `(orig_lat, orig_lon)`, marks the photo
    `status="preserved_exif"` with its original coordinates so embedded EXIF GPS is never overwritten.
    """
    sorted_tps = sorted(trackpoints, key=lambda tp: tp[0])
    times = [tp[0] for tp in sorted_tps]
    n = len(sorted_tps)
    eff_max_gap = max(0.0, float(max_gap_sec))

    results: list[dict[str, Any]] = []
    for path in paths:
        name = os.path.basename(path)
        photo_epoch = extract_photo_capture_epoch(
            path,
            timezone_offset_min=timezone_offset_min,
            clock_drift_sec=clock_drift_sec,
        )
        photo_ts_utc = _format_utc_iso(photo_epoch) if photo_epoch is not None else None

        # Never overwrite existing embedded camera/phone EXIF GPS
        if embedded_gps_reader is not None:
            embedded: Optional[tuple[float, float]] = None
            try:
                embedded = embedded_gps_reader(path)
            except Exception as exc:
                logger.debug("Embedded GPS reader skipped for %s: %s", path, exc)
            if embedded is not None:
                orig_lat = round(float(embedded[0]), 6)
                orig_lon = round(float(embedded[1]), 6)
                results.append(
                    {
                        "path": path,
                        "name": name,
                        "status": "preserved_exif",
                        "lat": orig_lat,
                        "lon": orig_lon,
                        "ele": None,
                        "place": _lookup_place_label(orig_lat, orig_lon),
                        "photo_ts_utc": photo_ts_utc,
                        "delta_sec": 0.0,
                        "reason": "Existing embedded EXIF GPS preserved",
                    }
                )
                continue

        if photo_epoch is None:
            results.append(
                {
                    "path": path,
                    "name": name,
                    "status": "unmatched",
                    "lat": None,
                    "lon": None,
                    "ele": None,
                    "place": "",
                    "photo_ts_utc": None,
                    "delta_sec": None,
                    "reason": "No capture timestamp found",
                }
            )
            continue

        if n == 0:
            results.append(
                {
                    "path": path,
                    "name": name,
                    "status": "unmatched",
                    "lat": None,
                    "lon": None,
                    "ele": None,
                    "place": "",
                    "photo_ts_utc": photo_ts_utc,
                    "delta_sec": None,
                    "reason": "GPX track contains no trackpoints",
                }
            )
            continue

        idx = bisect.bisect_left(times, photo_epoch)
        matched_lat: Optional[float] = None
        matched_lon: Optional[float] = None
        matched_ele: Optional[float] = None
        delta_sec: Optional[float] = None
        reason = ""

        if idx < n and times[idx] == photo_epoch:
            _, matched_lat, matched_lon, matched_ele = sorted_tps[idx]
            delta_sec = 0.0
            reason = "Exact trackpoint match"
        elif 0 < idx < n:
            t0, lat0, lon0, ele0 = sorted_tps[idx - 1]
            t1, lat1, lon1, ele1 = sorted_tps[idx]
            gap = t1 - t0
            d0 = photo_epoch - t0
            d1 = t1 - photo_epoch
            min_d = min(d0, d1)
            if gap <= eff_max_gap:
                frac = (d0 / gap) if gap > 0 else 0.0
                matched_lat = lat0 + frac * (lat1 - lat0)
                matched_lon = _interpolate_lon(lon0, lon1, frac)
                if ele0 is not None and ele1 is not None:
                    matched_ele = ele0 + frac * (ele1 - ele0)
                elif ele0 is not None:
                    matched_ele = ele0
                elif ele1 is not None:
                    matched_ele = ele1
                delta_sec = min_d
                reason = f"Interpolated ({int(round(gap))}s segment)"
            elif min_d <= eff_max_gap:
                if d0 <= d1:
                    matched_lat, matched_lon, matched_ele = lat0, lon0, ele0
                else:
                    matched_lat, matched_lon, matched_ele = lat1, lon1, ele1
                delta_sec = min_d
                reason = f"Snapped to nearest trackpoint ({int(round(min_d))}s)"
            else:
                delta_sec = min_d
                reason = (
                    f"Gap exceeds max_gap_sec ({int(round(min_d))}s > {int(round(eff_max_gap))}s)"
                )
        elif idx == 0:
            t0, lat0, lon0, ele0 = sorted_tps[0]
            delta = t0 - photo_epoch
            delta_sec = delta
            if delta <= eff_max_gap:
                matched_lat, matched_lon, matched_ele = lat0, lon0, ele0
                reason = f"Snapped to track start ({int(round(delta))}s)"
            else:
                reason = (
                    f"Before track start ({int(round(delta))}s > {int(round(eff_max_gap))}s)"
                )
        else:
            t_last, lat_last, lon_last, ele_last = sorted_tps[-1]
            delta = photo_epoch - t_last
            delta_sec = delta
            if delta <= eff_max_gap:
                matched_lat, matched_lon, matched_ele = lat_last, lon_last, ele_last
                reason = f"Snapped to track end ({int(round(delta))}s)"
            else:
                reason = (
                    f"After track end ({int(round(delta))}s > {int(round(eff_max_gap))}s)"
                )

        if matched_lat is not None and matched_lon is not None:
            lat_r = round(float(matched_lat), 6)
            lon_r = round(float(matched_lon), 6)
            ele_r = round(float(matched_ele), 2) if matched_ele is not None else None
            results.append(
                {
                    "path": path,
                    "name": name,
                    "status": "matched",
                    "lat": lat_r,
                    "lon": lon_r,
                    "ele": ele_r,
                    "place": _lookup_place_label(lat_r, lon_r),
                    "photo_ts_utc": photo_ts_utc,
                    "delta_sec": round(float(delta_sec), 2) if delta_sec is not None else 0.0,
                    "reason": reason,
                }
            )
        else:
            results.append(
                {
                    "path": path,
                    "name": name,
                    "status": "unmatched",
                    "lat": None,
                    "lon": None,
                    "ele": None,
                    "place": "",
                    "photo_ts_utc": photo_ts_utc,
                    "delta_sec": round(float(delta_sec), 2) if delta_sec is not None else None,
                    "reason": reason,
                }
            )

    return results


__all__ = [
    "MAX_GPX_BYTES",
    "MAX_POLYLINE_POINTS",
    "extract_photo_capture_epoch",
    "match_photos_to_gpx",
    "parse_gpx_xml",
    "parse_gpx_xml_list",
]
