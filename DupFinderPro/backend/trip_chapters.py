"""Spatio-Temporal Trip & Day-Chapter Clustering Engine (v9.29.0).

Pure-Python, strictly read-only clustering engine that groups library photos into
logical Trips and chronological Day Chapters using EXIF timestamps, GPS coordinates,
offline place tags, recognized people, and quality/aesthetic/winner signals.
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from contextlib import closing
from datetime import datetime, timezone
import base64
import html as _html
import io
import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Any, Mapping, Optional, Sequence

from PIL import Image, ImageOps

from utils.image_io import open_image_safe

_EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometers between two WGS84 coordinates."""
    rlat1, rlon1, rlat2, rlon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    dlat = rlat2 - rlat1
    dlon = rlon2 - rlon1
    a = math.sin(dlat / 2.0) ** 2 + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon / 2.0) ** 2
    return 2.0 * _EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def _valid_coords(lat: Any, lon: Any) -> Optional[tuple[float, float]]:
    if lat is None or lon is None:
        return None
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(la) and math.isfinite(lo)):
        return None
    if not (-90.0 <= la <= 90.0 and -180.0 <= lo <= 180.0):
        return None
    if abs(la) < 1e-6 and abs(lo) < 1e-6:
        return None
    return la, lo


def _parse_people_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except json.JSONDecodeError:
            pass
    return []


def _highlight_score(rec: Mapping[str, Any]) -> tuple[int, int, float, float]:
    is_winner = 1 if str(rec.get("survey_mark") or "").lower() == "winner" else 0
    raw_rating = rec.get("xmp_rating")
    rating = int(raw_rating) if isinstance(raw_rating, (int, float)) else 0
    if rating < 0:
        return (-1, rating, 0.0, 0.0)
    aes = float(rec.get("aesthetic_score") or 0.0)
    qual = float(rec.get("quality_score") or 0.0)
    taste = float(rec.get("taste_score") or 0.0)
    sharp = float(rec.get("sharpness") or 0.0)
    blended = (aes * 0.45 + taste * 0.30 + qual * 0.25) if taste > 0.0 else (aes * 0.60 + qual * 0.40)
    return (is_winner, rating, blended, sharp)


def _downsample_route(points: list[dict[str, Any]], max_points: int = 150) -> list[dict[str, Any]]:
    if len(points) <= max_points:
        return points
    step = (len(points) - 1) / float(max_points - 1)
    out = [points[int(round(i * step))] for i in range(max_points - 1)]
    out.append(points[-1])
    return out


def _build_trip_dict(
    trip_items: list[tuple[float, Mapping[str, Any]]],
    trip_idx: int,
    max_highlights_per_day: int,
) -> dict[str, Any]:
    """Build a single Trip dict with chronological Day Chapters from ascending-sorted `(ts, rec)` pairs."""
    start_ts = trip_items[0][0]
    end_ts = trip_items[-1][0]
    start_date = datetime.fromtimestamp(start_ts, tz=timezone.utc).strftime("%Y-%m-%d")
    end_date = datetime.fromtimestamp(end_ts, tz=timezone.utc).strftime("%Y-%m-%d")

    days_map: dict[str, list[tuple[float, Mapping[str, Any]]]] = {}
    for ts, rec in trip_items:
        day_key = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        days_map.setdefault(day_key, []).append((ts, rec))

    trip_places_seq: list[str] = []
    trip_people_counter: Counter[str] = Counter()
    trip_route_raw: list[dict[str, Any]] = []
    total_distance_km = 0.0
    prev_coord: Optional[tuple[float, float]] = None
    chapters: list[dict[str, Any]] = []

    for day_num, (day_key, day_items) in enumerate(sorted(days_map.items()), start=1):
        day_places: list[str] = []
        day_people: Counter[str] = Counter()
        day_coords: list[tuple[float, float]] = []

        for ts, rec in day_items:
            place = str(rec.get("place_tag") or "").strip()
            if place:
                if not day_places or day_places[-1] != place:
                    day_places.append(place)
                if not trip_places_seq or trip_places_seq[-1] != place:
                    trip_places_seq.append(place)
            for person in _parse_people_list(rec.get("people_names")):
                day_people[person] += 1
                trip_people_counter[person] += 1
            coord = _valid_coords(rec.get("lat"), rec.get("lon"))
            if coord is not None:
                day_coords.append(coord)
                if prev_coord is not None:
                    step_km = haversine_km(prev_coord[0], prev_coord[1], coord[0], coord[1])
                    if step_km >= 0.05:
                        total_distance_km += step_km
                prev_coord = coord
                trip_route_raw.append(
                    {
                        "lat": round(coord[0], 5),
                        "lon": round(coord[1], 5),
                        "day": day_num,
                        "date": day_key,
                        "place": place,
                        "path": str(rec.get("canonical_path") or rec.get("path") or ""),
                    }
                )

        ranked_day = sorted(
            (rec for _ts, rec in day_items),
            key=_highlight_score,
            reverse=True,
        )
        day_video_count = sum(
            1 for _ts, rec in day_items if str(rec.get("media_type") or "image").lower() == "video"
        )
        highlights = [
            {
                "path": str(r.get("canonical_path") or r.get("path") or ""),
                "filename": str(r.get("filename") or os.path.basename(str(r.get("canonical_path") or ""))),
                "place": str(r.get("place_tag") or ""),
                "media_type": str(r.get("media_type") or "image").lower(),
                "aesthetic_score": r.get("aesthetic_score"),
                "taste_score": r.get("taste_score"),
                "xmp_rating": r.get("xmp_rating"),
                "is_winner": str(r.get("survey_mark") or "").lower() == "winner",
            }
            for r in ranked_day[: max(1, int(max_highlights_per_day))]
            if (r.get("canonical_path") or r.get("path"))
        ]

        place_summary = " → ".join(day_places[:4]) if day_places else day_key
        top_people = [p for p, _cnt in day_people.most_common(5)]
        vid_suffix = f" · {day_video_count} videos" if day_video_count > 0 else ""
        chapter_title = (
            f"Day {day_num} · {place_summary} · {len(day_items)} items{vid_suffix}"
            if day_video_count > 0
            else f"Day {day_num} · {place_summary} · {len(day_items)} photos"
        )
        chapters.append(
            {
                "day_number": day_num,
                "date": day_key,
                "title": chapter_title,
                "photo_count": len(day_items),
                "video_count": day_video_count,
                "places": day_places,
                "people": top_people,
                "gps_photo_count": len(day_coords),
                "center": (
                    {
                        "lat": round(sum(c[0] for c in day_coords) / len(day_coords), 5),
                        "lon": round(sum(c[1] for c in day_coords) / len(day_coords), 5),
                    }
                    if day_coords
                    else None
                ),
                "highlights": highlights,
                "paths": [
                    str(rec.get("canonical_path") or rec.get("path") or "")
                    for _ts, rec in day_items
                    if (rec.get("canonical_path") or rec.get("path"))
                ],
            }
        )

    unique_places_title = " → ".join(trip_places_seq[:4]) if trip_places_seq else f"Shoot {start_date}"
    date_span = start_date if start_date == end_date else f"{start_date} – {end_date}"
    cover_path = chapters[0]["highlights"][0]["path"] if (chapters and chapters[0]["highlights"]) else ""

    return {
        "trip_id": f"trip_{start_date}_{trip_idx}",
        "title": f"{unique_places_title} ({date_span})",
        "start_date": start_date,
        "end_date": end_date,
        "day_count": len(chapters),
        "photo_count": len(trip_items),
        "video_count": sum(int(c.get("video_count") or 0) for c in chapters),
        "places": trip_places_seq,
        "people": [p for p, _cnt in trip_people_counter.most_common(8)],
        "distance_km": round(total_distance_km, 1),
        "cover_path": cover_path,
        "route_points": _downsample_route(trip_route_raw, max_points=150),
        "chapters": chapters,
    }


def cluster_trips_and_days(
    records: Sequence[Mapping[str, Any]],
    *,
    gap_hours: float = 36.0,
    min_photos_per_trip: int = 3,
    max_highlights_per_day: int = 6,
    max_trips: int = 50,
) -> list[dict[str, Any]]:
    """Group chronological photo records into Trips and Day Chapters."""
    dated: list[tuple[float, Mapping[str, Any]]] = []
    for rec in records:
        ts_raw = rec.get("exif_ts") or rec.get("mtime")
        if ts_raw is None:
            continue
        try:
            ts = float(ts_raw)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(ts) or ts <= 0.0:
            continue
        dated.append((ts, rec))

    if not dated:
        return []

    dated.sort(key=lambda pair: pair[0])
    gap_sec = max(1.0, float(gap_hours or 36.0)) * 3600.0

    # 1. Segment into trips by temporal gap
    raw_trips: list[list[tuple[float, Mapping[str, Any]]]] = []
    current_trip: list[tuple[float, Mapping[str, Any]]] = [dated[0]]
    for ts, rec in dated[1:]:
        if (ts - current_trip[-1][0]) > gap_sec:
            raw_trips.append(current_trip)
            current_trip = [(ts, rec)]
        else:
            current_trip.append((ts, rec))
    raw_trips.append(current_trip)

    trips_out: list[dict[str, Any]] = []
    min_n = max(1, int(min_photos_per_trip))

    for trip_idx, trip_items in enumerate(reversed(raw_trips), start=1):
        if len(trip_items) < min_n:
            continue
        trips_out.append(_build_trip_dict(trip_items, trip_idx, max_highlights_per_day))
        if len(trips_out) >= max_trips:
            break

    return trips_out


_TRIPS_CACHE_LOCK = threading.RLock()
_TRIPS_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_TRIPS_CACHE_MAX_ENTRIES = 16


def clear_trip_chapters_cache() -> None:
    """Clear the in-memory Trip Chapters LRU cache."""
    with _TRIPS_CACHE_LOCK:
        _TRIPS_CACHE.clear()


def detect_library_trips(
    library_store: Any,
    *,
    gap_hours: float = 36.0,
    min_photos_per_trip: int = 3,
    year: Optional[int] = None,
    include_offline: bool = True,
    max_highlights_per_day: int = 6,
    max_trips: int = 50,
) -> dict[str, Any]:
    """Read-only SQLite query & spatio-temporal trip/day clustering on `LibraryStore`."""
    t0 = time.perf_counter()
    db_id = str(getattr(library_store, "db_path", id(library_store)))
    eff_gap_hours = float(gap_hours or 36.0)
    gap_sec = max(1.0, eff_gap_hours) * 3600.0
    min_n = max(1, int(min_photos_per_trip))
    eff_max_trips = max(1, int(max_trips))
    eff_max_hl = max(1, int(max_highlights_per_day))

    with closing(library_store._connect()) as conn:
        m_cnt, m_max = conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(updated_at), 0.0) FROM media_items"
        ).fetchone()
        s_cnt = conn.execute("SELECT COUNT(*) FROM survey_marks").fetchone()[0]

        cache_key = (
            db_id,
            int(m_cnt or 0),
            float(m_max or 0.0),
            int(s_cnt or 0),
            eff_gap_hours,
            int(min_photos_per_trip),
            year,
            bool(include_offline),
            int(max_highlights_per_day),
            int(max_trips),
        )
        with _TRIPS_CACHE_LOCK:
            cached = _TRIPS_CACHE.get(cache_key)
            if cached is not None:
                _TRIPS_CACHE.move_to_end(cache_key)
                return {
                    **cached,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }

        winners_lower: set[str] = {
            str(r[0]).lower()
            for r in conn.execute("SELECT canonical_path FROM survey_marks WHERE mark = 'winner'").fetchall()
            if r[0]
        }

        where_clauses = ["m.media_type IN ('image', 'video')"]
        params: list[Any] = []
        if not include_offline:
            where_clauses.append("m.is_offline = 0")
        if year is not None:
            where_clauses.append("m.year = ?")
            params.append(int(year))

        where_sql = " AND ".join(where_clauses)
        sql = (
            "SELECT m.canonical_path, m.filename, m.media_type, m.exif_ts, m.mtime, m.lat, m.lon, "
            "m.place_tag, m.people_names, m.sharpness, m.quality_score, m.aesthetic_score, "
            "m.xmp_rating "
            "FROM media_items m "
            f"WHERE {where_sql} "  # nosec B608 - strictly parameterized WHERE clauses
            "ORDER BY COALESCE(m.exif_ts, m.mtime) DESC"
        )

        trips: list[dict[str, Any]] = []
        current_trip_desc: list[tuple[float, dict[str, Any]]] = []
        raw_trip_idx = 0
        total_scanned = 0
        done = False

        cur = conn.execute(sql, params)
        while not done:
            batch = cur.fetchmany(4096)
            if not batch:
                break
            for r in batch:
                total_scanned += 1
                ts_raw = r[3] or r[4]
                if ts_raw is None:
                    continue
                try:
                    ts = float(ts_raw)
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(ts) or ts <= 0.0:
                    continue

                cpath = str(r[0] or "")
                rec = {
                    "canonical_path": r[0],
                    "filename": r[1],
                    "media_type": r[2],
                    "exif_ts": r[3],
                    "mtime": r[4],
                    "lat": r[5],
                    "lon": r[6],
                    "place_tag": r[7],
                    "people_names": r[8],
                    "sharpness": r[9],
                    "quality_score": r[10],
                    "aesthetic_score": r[11],
                    "xmp_rating": r[12],
                    "survey_mark": "winner" if (cpath and cpath.lower() in winners_lower) else None,
                }

                if current_trip_desc and (current_trip_desc[-1][0] - ts) > gap_sec:
                    raw_trip_idx += 1
                    if len(current_trip_desc) >= min_n:
                        trip_items_asc = list(reversed(current_trip_desc))
                        trip_items_asc.sort(key=lambda pair: pair[0])
                        trips.append(_build_trip_dict(trip_items_asc, raw_trip_idx, eff_max_hl))
                        if len(trips) >= eff_max_trips:
                            done = True
                            break
                    current_trip_desc = [(ts, rec)]
                else:
                    current_trip_desc.append((ts, rec))

        if not done and current_trip_desc and len(trips) < eff_max_trips:
            raw_trip_idx += 1
            if len(current_trip_desc) >= min_n:
                trip_items_asc = list(reversed(current_trip_desc))
                trip_items_asc.sort(key=lambda pair: pair[0])
                trips.append(_build_trip_dict(trip_items_asc, raw_trip_idx, eff_max_hl))

    result = {
        "total_photos_scanned": total_scanned,
        "trip_count": len(trips),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "trips": trips,
    }
    with _TRIPS_CACHE_LOCK:
        _TRIPS_CACHE[cache_key] = result
        _TRIPS_CACHE.move_to_end(cache_key)
        while len(_TRIPS_CACHE) > _TRIPS_CACHE_MAX_ENTRIES:
            _TRIPS_CACHE.popitem(last=False)
    return result


def _load_offline_country_rings(
    min_lon: float,
    max_lon: float,
    min_lat: float,
    max_lat: float,
) -> list[list[tuple[float, float]]]:
    """Load offline country border rings intersecting the trip bounding box (if installed)."""
    try:
        from config import MODELS_DIR
        import json as _json

        gj_path = os.path.join(MODELS_DIR, "world_countries_110m.geojson")
        if not os.path.isfile(gj_path):
            return []
        with open(gj_path, "r", encoding="utf-8") as fh:
            data = _json.load(fh)
        rings: list[list[tuple[float, float]]] = []
        for feat in data.get("features") or []:
            geom = feat.get("geometry") or {}
            gtype = geom.get("type")
            coords = geom.get("coordinates") or []
            poly_list = [coords] if gtype == "Polygon" else (coords if gtype == "MultiPolygon" else [])
            for poly in poly_list:
                if not poly or not poly[0]:
                    continue
                outer = poly[0]
                xs = [float(c[0]) for c in outer]
                ys = [float(c[1]) for c in outer]
                if max(xs) < min_lon or min(xs) > max_lon or max(ys) < min_lat or min(ys) > max_lat:
                    continue
                rings.append([(float(c[0]), float(c[1])) for c in outer])
        return rings
    except Exception:
        return []


def _build_story_route_svg(
    route_points: Sequence[Mapping[str, Any]],
    *,
    places: Sequence[str] = (),
    distance_km: float = 0.0,
) -> str:
    """Build a crisp standalone offline SVG map & route graphic for the Travel Story HTML."""
    pts = [
        (float(p["lon"]), float(p["lat"]), int(p.get("day") or 1))
        for p in (route_points or [])
        if p.get("lat") is not None and p.get("lon") is not None
    ]
    if not pts:
        return ""

    W, H = 760.0, 260.0
    aspect = W / H
    lons = [p[0] for p in pts]
    lats = [p[1] for p in pts]
    raw_min_lon, raw_max_lon = min(lons), max(lons)
    raw_min_lat, raw_max_lat = min(lats), max(lats)
    c_lon = (raw_min_lon + raw_max_lon) / 2.0
    c_lat = (raw_min_lat + raw_max_lat) / 2.0

    # Symmetric, aspect-corrected bounding box so even a 1-city trip is dead-center with real geographic context
    cos_lat = max(0.2, math.cos(math.radians(c_lat)))
    span_lat = max(raw_max_lat - raw_min_lat, 1.8) * 1.45
    span_lon = max(raw_max_lon - raw_min_lon, span_lat * aspect / cos_lat) * 1.25
    # Re-balance aspect ratio
    if (span_lon * cos_lat) / span_lat < aspect:
        span_lon = (span_lat * aspect) / cos_lat
    else:
        span_lat = (span_lon * cos_lat) / aspect

    min_lon = c_lon - span_lon / 2.0
    max_lon = c_lon + span_lon / 2.0
    min_lat = max(-85.0, c_lat - span_lat / 2.0)
    max_lat = min(85.0, c_lat + span_lat / 2.0)

    def _proj(lon: float, lat: float) -> tuple[float, float]:
        x = ((lon - min_lon) / max(1e-6, max_lon - min_lon)) * W
        y = H - ((lat - min_lat) / max(1e-6, max_lat - min_lat)) * H
        return x, y

    # 1. Subtle geographic lat/lon graticule grid
    grid_parts: list[str] = []
    for i in range(1, 6):
        gx = (W / 6.0) * i
        glon = min_lon + (max_lon - min_lon) * (i / 6.0)
        grid_parts.append(
            f'<line x1="{gx:.1f}" y1="0" x2="{gx:.1f}" y2="{H:.0f}" stroke="#1d283a" stroke-width="1" stroke-dasharray="3 4"/>'
            f'<text x="{gx + 4:.1f}" y="{H - 6:.0f}" fill="#475569" font-size="9" font-family="system-ui,sans-serif">{glon:.1f}°E</text>'
        )
    for j in range(1, 4):
        gy = (H / 4.0) * j
        glat = max_lat - (max_lat - min_lat) * (j / 4.0)
        grid_parts.append(
            f'<line x1="0" y1="{gy:.1f}" x2="{W:.0f}" y2="{gy:.1f}" stroke="#1d283a" stroke-width="1" stroke-dasharray="3 4"/>'
            f'<text x="6" y="{gy - 4:.1f}" fill="#475569" font-size="9" font-family="system-ui,sans-serif">{glat:.1f}°N</text>'
        )

    # 2. Real offline country borders (if world_countries_110m.geojson is installed)
    land_parts: list[str] = []
    for ring in _load_offline_country_rings(min_lon - 2.0, max_lon + 2.0, min_lat - 2.0, max_lat + 2.0):
        pts_str = " ".join(f"{_proj(lo, la)[0]:.1f},{_proj(lo, la)[1]:.1f}" for lo, la in ring)
        land_parts.append(
            f'<polygon points="{pts_str}" fill="#172233" stroke="#2c3e58" stroke-width="1.2" stroke-linejoin="round"/>'
        )

    # 3. Route polyline & numbered Day Markers
    screen = [(_proj(lo, la), d, lo, la) for lo, la, d in pts]
    poly = " ".join(f"{x:.1f},{y:.1f}" for (x, y), _d, _lo, _la in screen)
    seen_days: set[int] = set()
    nodes: list[str] = []
    for (x, y), d, _lo, _la in screen:
        if d in seen_days:
            continue
        seen_days.add(d)
        nodes.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="22" fill="rgba(245,158,11,0.12)" stroke="rgba(245,158,11,0.35)" stroke-width="1"/>'
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="11" fill="#f59e0b" stroke="#0f1520" stroke-width="2.5"/>'
            f'<text x="{x:.1f}" y="{y + 3.5:.1f}" text-anchor="middle" fill="#0f1520" font-size="10" font-weight="800" font-family="system-ui,sans-serif">D{d}</text>'
        )

    # Place label next to center or first pin
    primary_place = _html.escape(str(places[0])) if places else ""
    first_x, first_y = screen[0][0]
    place_tag = ""
    if primary_place:
        lbl_x = min(W - 140.0, first_x + 18.0)
        lbl_y = max(24.0, first_y + 4.0)
        place_tag = (
            f'<text x="{lbl_x:.1f}" y="{lbl_y:.1f}" fill="#f8fafc" font-size="12" font-weight="700" '
            f'font-family="system-ui,sans-serif" stroke="#0b101b" stroke-width="3" paint-order="stroke">{primary_place}</text>'
        )

    # Top-right coordinate / distance pill
    coord_lbl = f"{c_lat:.2f}°N, {c_lon:.2f}°E"
    badge_txt = f"{distance_km:.1f} km · {coord_lbl}" if distance_km > 0.1 else coord_lbl
    badge_svg = (
        f'<rect x="{W - 210:.0f}" y="10" width="198" height="24" rx="6" fill="rgba(15,21,32,0.86)" stroke="#2c3e58" stroke-width="1"/>'
        f'<text x="{W - 111:.0f}" y="26" text-anchor="middle" fill="#cbd5e1" font-size="10.5" font-weight="600" font-family="system-ui,sans-serif">{_html.escape(badge_txt)}</text>'
    )

    route_line = (
        f'<polyline fill="none" stroke="#f59e0b" stroke-width="3" stroke-dasharray="7 5" stroke-linecap="round" points="{poly}"/>'
        if len(screen) >= 2
        else ""
    )

    return (
        f'<svg viewBox="0 0 {int(W)} {int(H)}" class="route-svg" role="img" aria-label="Travel Route Map">'
        f'<defs><clipPath id="mapClip"><rect width="{int(W)}" height="{int(H)}" rx="10"/></clipPath></defs>'
        f'<rect width="{int(W)}" height="{int(H)}" rx="10" fill="#0d1421"/>'
        f'<g clip-path="url(#mapClip)">'
        f'{"".join(land_parts)}'
        f'{"".join(grid_parts)}'
        f'{route_line}'
        f'{"".join(nodes)}'
        f'{place_tag}'
        f'{badge_svg}'
        f'</g></svg>'
    )


def export_trip_story_html(
    trip: Mapping[str, Any],
    output_path: Path,
    *,
    max_dim: int = 960,
    max_photos_per_day: int = 6,
) -> dict[str, Any]:
    """Export a single self-contained 100% offline HTML Travel Story (zero host paths)."""
    title = str(trip.get("title") or "GlassBox Travel Story").strip()
    safe_title = _html.escape(title)
    places = [str(p) for p in (trip.get("places") or []) if str(p).strip()]
    people = [str(p) for p in (trip.get("people") or []) if str(p).strip()]
    dist_km = float(trip.get("distance_km") or 0.0)
    route_svg = _build_story_route_svg(
        trip.get("route_points") or [],
        places=places,
        distance_km=dist_km,
    )

    chapters_html_parts: list[str] = []
    embedded_photos = 0
    bounded = max(320, min(1600, int(max_dim or 960)))

    for ch in trip.get("chapters") or []:
        ch_title = _html.escape(str(ch.get("title") or f"Day {ch.get('day_number', 1)}"))
        ch_people = [str(p) for p in (ch.get("people") or []) if str(p).strip()]
        people_line = f'<div class="ch-people">With: {_html.escape(", ".join(ch_people))}</div>' if ch_people else ""
        cards: list[str] = []
        for hi in (ch.get("highlights") or [])[: max(1, int(max_photos_per_day))]:
            src_path = str(hi.get("path") or "").strip()
            if not src_path or not os.path.isfile(src_path):
                continue
            try:
                with open_image_safe(src_path, max_dim=bounded) as img:
                    img = ImageOps.exif_transpose(img)
                    if img.mode != "RGB":
                        img = img.convert("RGB")
                    img.thumbnail((bounded, bounded), Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    img.save(buf, format="JPEG", quality=84, optimize=True)
                    uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
            except Exception:
                continue
            embedded_photos += 1
            fname = _html.escape(str(hi.get("filename") or os.path.basename(src_path)))
            place_lbl = _html.escape(str(hi.get("place") or ""))
            badge = f'<span class="cap-place">{place_lbl}</span>' if place_lbl else ""
            cards.append(
                f'<figure class="photo-card"><img src="{uri}" alt="{fname}" loading="lazy"/>'
                f'<figcaption><span>{fname}</span>{badge}</figcaption></figure>'
            )
        if cards:
            chapters_html_parts.append(
                f'<section class="chapter"><h2>{ch_title}</h2>{people_line}'
                f'<div class="photo-grid">{"".join(cards)}</div></section>'
            )

    meta_bits = [f"{int(trip.get('day_count') or len(chapters_html_parts))} days", f"{embedded_photos} highlight photos"]
    if dist_km > 0:
        meta_bits.append(f"{dist_km:.1f} km")
    if people:
        meta_bits.append("With: " + ", ".join(people[:6]))

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{safe_title} — GlassBox Travel Story</title>
  <style>
    body {{ margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #0e131b; color: #edf2f7; }}
    .wrap {{ max-width: 1080px; margin: 0 auto; padding: 28px 20px 56px; }}
    .hero {{ background: #161e2b; border: 1px solid #263143; border-radius: 14px; padding: 22px 24px; margin-bottom: 24px; }}
    .hero h1 {{ margin: 0 0 8px; font-size: 24px; }}
    .hero-meta {{ color: #9aa7bd; font-size: 13px; margin-bottom: 14px; }}
    .route-svg {{ width: 100%; height: auto; display: block; border: 1px solid #263143; border-radius: 10px; }}
    .chapter {{ margin-bottom: 28px; }}
    .chapter h2 {{ margin: 0 0 6px; font-size: 17px; color: #f8fafc; }}
    .ch-people {{ font-size: 12px; color: #9aa7bd; margin-bottom: 10px; }}
    .photo-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 14px; }}
    .photo-card {{ margin: 0; background: #161e2b; border: 1px solid #263143; border-radius: 10px; overflow: hidden; }}
    .photo-card img {{ width: 100%; aspect-ratio: 4 / 3; object-fit: cover; display: block; }}
    .photo-card figcaption {{ padding: 8px 10px; font-size: 12px; color: #cbd5e1; display: flex; justify-content: space-between; gap: 8px; }}
    .cap-place {{ color: #f59e0b; font-weight: 600; }}
    .foot {{ text-align: center; color: #64748b; font-size: 12px; margin-top: 32px; }}
    @media print {{ body {{ background: #fff; color: #111; }} .hero, .photo-card {{ border-color: #cbd5e1; background: #fff; }} }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="hero">
      <h1>{safe_title}</h1>
      <div class="hero-meta">{_html.escape(" · ".join(meta_bits))}</div>
      {route_svg}
    </header>
    {"".join(chapters_html_parts) or '<p>No highlight photos available for this trip.</p>'}
    <footer class="foot">100% Offline Travel Story &middot; Generated locally by GlassBox Photo</footer>
  </div>
</body>
</html>
"""
    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_file.with_suffix(".tmp")
    try:
        tmp.write_text(html_doc, encoding="utf-8")
        os.replace(tmp, out_file)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise
    return {
        "trip_id": str(trip.get("trip_id") or ""),
        "title": title,
        "path": str(out_file),
        "filename": out_file.name,
        "photo_count": embedded_photos,
        "size_bytes": out_file.stat().st_size,
    }
