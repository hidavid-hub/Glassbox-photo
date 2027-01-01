"""Tests for v9.16.1 — Multi-Day GPX Merging, Track Elevation in XMP & Edge-Case Audit."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.gpx_matcher import (
    MAX_GPX_BYTES,
    match_photos_to_gpx,
    parse_gpx_xml_list,
)
from backend.library_store import LibraryStore
from backend.xmp_writer import (
    parse_xmp_gps_altitude,
    read_xmp_bundle,
    read_xmp_metadata,
    write_xmp_gps,
)
from web_api import server as srv


DAY1_GPX = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="GlassBoxTest" xmlns="http://www.topografix.com/GPX/1/1">
  <trk>
    <name>Day 1 Zermatt</name>
    <trkseg>
      <trkpt lat="46.0207" lon="7.7491"><ele>1620.0</ele><time>2026-07-01T08:00:00Z</time></trkpt>
      <trkpt lat="46.0257" lon="7.7541"><ele>1820.0</ele><time>2026-07-01T08:10:00Z</time></trkpt>
    </trkseg>
  </trk>
</gpx>
"""

DAY2_GPX = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="GlassBoxTest" xmlns="http://www.topografix.com/GPX/1/1">
  <trk>
    <name>Day 2 Gornergrat</name>
    <trkseg>
      <trkpt lat="45.9836" lon="7.7850"><ele>3089.5</ele><time>2026-07-02T09:00:00Z</time></trkpt>
      <trkpt lat="45.9886" lon="7.7900"><ele>3100.5</ele><time>2026-07-02T09:10:00Z</time></trkpt>
    </trkseg>
  </trk>
</gpx>
"""

DAY3_GPX_BELOW_SEA = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="GlassBoxTest" xmlns="http://www.topografix.com/GPX/1/1">
  <trk>
    <name>Day 3 Dead Sea</name>
    <trkseg>
      <trkpt lat="31.5590" lon="35.4732"><ele>-420.5</ele><time>2026-07-03T10:00:00Z</time></trkpt>
      <trkpt lat="31.5600" lon="35.4740"><ele>-420.5</ele><time>2026-07-03T10:10:00Z</time></trkpt>
    </trkseg>
  </trk>
</gpx>
"""


def _make_jpeg(path: Path, dt_original: str) -> str:
    img = Image.new("RGB", (32, 32), (80, 120, 160))
    exif = img.getexif()
    exif[306] = dt_original
    exif[36867] = dt_original
    img.save(path, format="JPEG", exif=exif.tobytes())
    return str(path)


def test_parse_xmp_gps_altitude_formats() -> None:
    assert parse_xmp_gps_altitude("16205/10", "0") == pytest.approx(1620.5, abs=0.01)
    assert parse_xmp_gps_altitude("4205/10", "1") == pytest.approx(-420.5, abs=0.01)
    assert parse_xmp_gps_altitude("3089.5", "0") == pytest.approx(3089.5, abs=0.01)
    assert parse_xmp_gps_altitude("-85.5", None) == pytest.approx(-85.5, abs=0.01)
    assert parse_xmp_gps_altitude("100/0", "0") is None
    assert parse_xmp_gps_altitude("999999/1", "0") is None
    assert parse_xmp_gps_altitude("", "0") is None


def test_write_and_read_xmp_gps_altitude_roundtrip(tmp_path: Path) -> None:
    photo = tmp_path / "matterhorn.jpg"
    _make_jpeg(photo, "2026:07:01 08:05:00")

    # Above sea level
    res_pos = write_xmp_gps(str(photo), 46.0232, 7.7516, gps_alt=1620.5)
    assert res_pos["ok"] is True
    assert res_pos["gps_alt"] == pytest.approx(1620.5, abs=0.01)

    xmp_text = Path(res_pos["sidecar_path"]).read_text(encoding="utf-8")
    assert 'GPSAltitude="16205/10"' in xmp_text
    assert 'GPSAltitudeRef="0"' in xmp_text

    meta = read_xmp_metadata(str(photo))
    assert meta["gps_alt"] == pytest.approx(1620.5, abs=0.01)
    bundle = read_xmp_bundle(str(photo), use_cache=False)
    assert bundle["gps_alt"] == pytest.approx(1620.5, abs=0.01)

    # Below sea level (Dead Sea)
    res_neg = write_xmp_gps(str(photo), 31.5595, 35.4736, gps_alt=-420.5)
    assert res_neg["gps_alt"] == pytest.approx(-420.5, abs=0.01)
    xmp_text_neg = Path(res_neg["sidecar_path"]).read_text(encoding="utf-8")
    assert 'GPSAltitude="4205/10"' in xmp_text_neg
    assert 'GPSAltitudeRef="1"' in xmp_text_neg
    assert read_xmp_metadata(str(photo))["gps_alt"] == pytest.approx(-420.5, abs=0.01)

    # Clear removes altitude tags too
    res_clr = write_xmp_gps(str(photo), None, None, clear=True)
    assert res_clr["cleared"] is True
    assert res_clr["gps_alt"] is None
    xmp_text_clr = Path(res_clr["sidecar_path"]).read_text(encoding="utf-8")
    assert "GPSAltitude" not in xmp_text_clr
    assert read_xmp_metadata(str(photo))["gps_alt"] is None


def test_parse_gpx_xml_list_multiday_out_of_order_and_dedup() -> None:
    # Pass out-of-order (Day 3, Day 1, Day 2) + duplicate Day 1 timestamp without elevation
    dup_day1 = """<?xml version="1.0" encoding="UTF-8"?>
    <gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">
      <trk><name>Day 1 Zermatt</name><trkseg>
        <trkpt lat="46.0207" lon="7.7491"><time>2026-07-01T08:00:00Z</time></trkpt>
      </trkseg></trk>
    </gpx>"""

    merged = parse_gpx_xml_list([DAY3_GPX_BELOW_SEA, dup_day1, DAY1_GPX, DAY2_GPX])
    assert merged["track_count"] == 4
    # 6 unique timestamps (duplicate 2026-07-01T08:00:00Z deduplicated, elevation preserved)
    assert merged["trackpoint_count"] == 6
    assert merged["track_start_utc"] == "2026-07-01T08:00:00Z"
    assert merged["track_end_utc"] == "2026-07-03T10:10:00Z"
    assert merged["trackpoints"][0][3] == pytest.approx(1620.0)
    assert len(merged["polyline"]) == 6


def test_parse_gpx_xml_list_rejects_xxe_and_oversize() -> None:
    xxe = '<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY xxe "boom">]><gpx/>'
    with pytest.raises(ValueError, match="DOCTYPE|ENTITY"):
        parse_gpx_xml_list([DAY1_GPX, xxe])

    # Combined size over 25 MB rejected
    half_plus = "a" * (MAX_GPX_BYTES // 2 + 1024)
    with pytest.raises(ValueError, match="exceeds maximum allowed size"):
        parse_gpx_xml_list([half_plus, half_plus])


def test_multiday_gap_rejects_photo_between_days(tmp_path: Path) -> None:
    merged = parse_gpx_xml_list([DAY1_GPX, DAY2_GPX])
    p_day1 = _make_jpeg(tmp_path / "d1.jpg", "2026:07:01 08:05:00")
    p_between = _make_jpeg(tmp_path / "between.jpg", "2026:07:01 20:00:00")
    p_day2 = _make_jpeg(tmp_path / "d2.jpg", "2026:07:02 09:05:00")

    matches = match_photos_to_gpx(
        [p_day1, p_between, p_day2],
        merged["trackpoints"],
        timezone_offset_min=0,
        clock_drift_sec=0,
        max_gap_sec=1800,
    )
    by_name = {m["name"]: m for m in matches}
    assert by_name["d1.jpg"]["status"] == "matched"
    assert by_name["d1.jpg"]["ele"] == pytest.approx(1720.0, abs=0.1)
    assert by_name["between.jpg"]["status"] == "unmatched"
    assert by_name["d2.jpg"]["status"] == "matched"
    assert by_name["d2.jpg"]["ele"] == pytest.approx(3095.0, abs=0.1)


def test_api_gpx_multiday_preview_and_apply_writes_altitude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shoot_dir = tmp_path / "shoot"
    shoot_dir.mkdir(parents=True, exist_ok=True)
    p1 = _make_jpeg(shoot_dir / "day1.jpg", "2026:07:01 08:05:00")
    p2 = _make_jpeg(shoot_dir / "day3.jpg", "2026:07:03 10:05:00")

    app_dir = tmp_path / "app_cfg"
    app_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(srv, "APP_DIR", str(app_dir))
    monkeypatch.setattr(srv, "SETTINGS_FILE", str(app_dir / "settings.json"))
    monkeypatch.setattr(srv, "SESSIONS_DIR", str(app_dir / "sessions"))
    monkeypatch.setattr(srv, "LAST_SESSION_FILE", str(app_dir / "sessions" / "last_session.json"))
    monkeypatch.setattr(srv, "PROFILES_DIR", str(app_dir / "profiles"))
    monkeypatch.setattr(srv, "EXPORTS_DIR", str(app_dir / "exports"))
    monkeypatch.setattr(srv, "VAULT_DIR", str(app_dir / "vault"))
    monkeypatch.setattr(srv, "VAULT_METADATA", str(app_dir / "vault" / "metadata.json"))
    monkeypatch.setattr(srv, "LOG_FILE", str(app_dir / "app.log"))

    app = srv.create_app()
    lib_store = LibraryStore(db_path=app_dir / "library.db")
    with TestClient(app) as client:
        ctx = app.state.ctx
        ctx._library_store = lib_store
        with ctx.lock:
            ctx.folders = [os.path.normpath(str(shoot_dir))]
            ctx.protected_folders = []

        prev = client.post(
            "/api/geo/gpx/preview",
            json={
                "paths": [p1, p2],
                "gpx_xmls": [DAY3_GPX_BELOW_SEA, DAY1_GPX],
                "timezone_offset_min": 0,
                "clock_drift_sec": 0,
                "max_gap_sec": 1800,
            },
        )
        assert prev.status_code == 200, prev.text
        pdata = prev.json()
        assert pdata["ok"] is True
        assert pdata["track_count"] == 2
        assert pdata["matched_count"] == 2

        applied = client.post(
            "/api/geo/gpx/apply",
            json={
                "paths": [p1, p2],
                "gpx_xmls": [DAY3_GPX_BELOW_SEA, DAY1_GPX],
                "timezone_offset_min": 0,
                "clock_drift_sec": 0,
                "max_gap_sec": 1800,
            },
        )
        assert applied.status_code == 200, applied.text
        adata = applied.json()
        assert adata["ok"] is True
        assert adata["updated"] == 2

        m1 = read_xmp_metadata(p1)
        m2 = read_xmp_metadata(p2)
        assert m1["gps_alt"] == pytest.approx(1720.0, abs=0.2)
        assert m2["gps_alt"] == pytest.approx(-420.5, abs=0.2)
