"""100% Offline GPS Reverse-Geocoding Engine for DupFinder Pro v8.9.0.

Uses a bundled, compressed GeoNames `cities15000` index (`data/cities_offline.json.gz`, CC-BY-4.0)
projected once onto 3D unit vectors (`float32`, shape `(N, 3)`) for sub-millisecond vectorized
nearest-city lookup without any network calls or external geo libraries.
"""

from __future__ import annotations

import gc
import gzip
import json
import logging
import math
import os
import threading
from typing import Any, Optional

import numpy as np

from config import BASE_DIR, GEO_CITIES_DB, RESOURCE_DIR
from utils.helpers import win_long_path

logger = logging.getLogger(__name__)

_EARTH_RADIUS_KM = 6371.0

_GEO_LOCK = threading.Lock()
_GEO_CACHE: dict[str, tuple[np.ndarray, list[tuple[str, str, str, float, float]]]] = {}


def _resolve_db_path(db_path: str) -> Optional[str]:
    """Resolves the offline cities database path with a frozen-safe fallback."""
    if not isinstance(db_path, str) or not db_path.strip():
        return None
    candidates = [db_path]
    if db_path == GEO_CITIES_DB:
        alt_base = os.path.join(BASE_DIR, "data", "cities_offline.json.gz")
        alt_res = os.path.join(RESOURCE_DIR, "data", "cities_offline.json.gz")
        for alt in (alt_res, alt_base):
            if alt not in candidates:
                candidates.append(alt)
    for cand in candidates:
        lp = win_long_path(cand)
        if os.path.isfile(lp):
            return cand
    return None


def _load_geo_index(db_path: str) -> Optional[tuple[np.ndarray, list[tuple[str, str, str, float, float]]]]:
    """Lazily loads and caches the `(N, 3)` float32 unit-vector matrix and city metadata."""
    resolved = _resolve_db_path(db_path)
    if resolved is None:
        return None
    cache_key = os.path.normcase(os.path.abspath(resolved))

    with _GEO_LOCK:
        cached = _GEO_CACHE.get(cache_key)
        if cached is not None:
            return cached

        lp = win_long_path(resolved)
        try:
            with gzip.open(lp, "rt", encoding="utf-8") as fh:
                payload = json.load(fh)
        except Exception as e:
            logger.warning("Failed to load offline geo database %s: %s", resolved, e)
            return None

        countries_raw = payload.get("countries") if isinstance(payload, dict) else None
        cities_raw = payload.get("cities") if isinstance(payload, dict) else None
        if not isinstance(cities_raw, list) or not cities_raw:
            return None
        countries: dict[str, str] = (
            {str(k): str(v) for k, v in countries_raw.items()}
            if isinstance(countries_raw, dict)
            else {}
        )

        lats: list[float] = []
        lons: list[float] = []
        meta: list[tuple[str, str, str, float, float]] = []
        for row in cities_raw:
            if not isinstance(row, (list, tuple)) or len(row) < 4:
                continue
            try:
                lat = float(row[0])
                lon = float(row[1])
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(lat) and math.isfinite(lon)):
                continue
            city_name = str(row[2]).strip()
            cc = str(row[3]).strip().upper()
            if not city_name:
                continue
            country_name = countries.get(cc, cc or "Unknown").strip()
            lats.append(lat)
            lons.append(lon)
            meta.append((city_name, country_name, cc, lat, lon))

        if not lats:
            return None

        lat_rad = np.deg2rad(np.asarray(lats, dtype=np.float64))
        lon_rad = np.deg2rad(np.asarray(lons, dtype=np.float64))
        cos_lat = np.cos(lat_rad)
        xyz = np.column_stack(
            (
                cos_lat * np.cos(lon_rad),
                cos_lat * np.sin(lon_rad),
                np.sin(lat_rad),
            )
        ).astype(np.float32)

        entry = (xyz, meta)
        _GEO_CACHE[cache_key] = entry
        return entry


def reverse_geocode(
    lat: float,
    lon: float,
    max_distance_km: float = 50.0,
    db_path: str = GEO_CITIES_DB,
) -> Optional[dict[str, Any]]:
    """Resolves decimal `(lat, lon)` to the nearest city within `max_distance_km`, or `None`.

    Returns `None` for invalid coordinates, missing database files, or remote locations
    farther than `max_distance_km` from any indexed city (Zero-Clutter guarantee).
    """
    if isinstance(lat, bool) or isinstance(lon, bool):
        return None
    try:
        lat_f = float(lat)
        lon_f = float(lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat_f) and math.isfinite(lon_f)):
        return None
    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0):
        return None

    index = _load_geo_index(db_path)
    if index is None:
        return None
    cities_xyz, meta = index

    lat_r = math.radians(lat_f)
    lon_r = math.radians(lon_f)
    cos_lat = math.cos(lat_r)
    q_xyz = np.array(
        [cos_lat * math.cos(lon_r), cos_lat * math.sin(lon_r), math.sin(lat_r)],
        dtype=np.float32,
    )

    dots = cities_xyz @ q_xyz
    idx = int(np.argmax(dots))
    clamped_dot = max(-1.0, min(1.0, float(dots[idx])))
    dist_km = _EARTH_RADIUS_KM * math.acos(clamped_dot)
    if dist_km > float(max_distance_km):
        return None

    city_name, country_name, cc, _clat, _clon = meta[idx]
    label = f"{city_name}, {country_name}"
    return {
        "city": city_name,
        "country": country_name,
        "country_code": cc,
        "distance_km": round(dist_km, 1),
        "display": label,
        "label": label,
        "tag": f"dupfinder|place|{country_name}|{city_name}",
    }


def search_cities_offline(
    query: str,
    limit: int = 8,
    db_path: str = GEO_CITIES_DB,
) -> list[dict[str, Any]]:
    """Offline city search over cached GeoNames index (prefix matches first, then substring)."""
    if not isinstance(query, str):
        return []
    q_low = query.strip().lower()
    if not q_low:
        return []

    eff_limit = max(1, min(50, int(limit)))
    index = _load_geo_index(db_path)
    if index is None:
        return []
    _cities_xyz, meta = index

    prefix_hits: list[dict[str, Any]] = []
    substr_hits: list[dict[str, Any]] = []
    seen: set[tuple[str, str, float, float]] = set()

    for city_name, country_name, _cc, lat, lon in meta:
        city_low = city_name.lower()
        label = f"{city_name}, {country_name}"
        label_low = label.lower()

        is_prefix = city_low.startswith(q_low)
        is_substr = (not is_prefix) and (q_low in city_low or q_low in label_low)
        if not is_prefix and not is_substr:
            continue

        dedup_key = (city_low, country_name.lower(), round(lat, 3), round(lon, 3))
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        item = {
            "city": city_name,
            "country": country_name,
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "label": label,
        }
        if is_prefix:
            prefix_hits.append(item)
        else:
            substr_hits.append(item)

    combined = prefix_hits + substr_hits
    return combined[:eff_limit]


def release_geo_index() -> None:
    """Clears the cached offline city coordinate index from RAM and triggers GC."""
    with _GEO_LOCK:
        _GEO_CACHE.clear()
    gc.collect()


__all__ = [
    "release_geo_index",
    "reverse_geocode",
    "search_cities_offline",
]
