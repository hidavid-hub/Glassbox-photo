"""Tests for GlassBox Photo v9.16.0: GPX Track-Log Parser, Interpolation Matcher & API."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import time

from fastapi.testclient import TestClient
from PIL import Image
import pytest

import config as config_mod
import web_api.server as server_mod
from backend.gpx_matcher import (
    MAX_POLYLINE_POINTS,
    extract_photo_capture_epoch,
    match_photos_to_gpx,
    parse_gpx_xml,
)
from backend.library_store import LibraryStore
from backend.xmp_writer import read_xmp_metadata
from web_api.server import create_app


_GPX_11_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="GlassBoxTest" xmlns="http://www.topografix.com/GPX/1/1">
  <metadata><name>Meta Fallback Name</name></metadata>
  <trk>
    <name>Berlin Morning Walk</name>
    <trkseg>
      <trkpt lat="52.5200" lon="13.4050">
        <ele>34.0</ele>
        <time>2025-07-15T10:00:00Z</time>
      </trkpt>
      <trkpt lat="52.5300" lon="13.4250">
        <ele>54.0</ele>
        <time>2025-07-15T10:10:00Z</time>
      </trkpt>
    </trkseg>
  </trk>
</gpx>
"""

_GPX_10_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.0" creator="LegacyGPS" xmlns="http://www.topografix.com/GPX/1/0">
  <trk>
    <name>Zurich Old Town</name>
    <trkseg>
      <trkpt lat="47.3700" lon="8.5400">
        <ele>408.5</ele>
        <time>2025-07-15T12:00:00+02:00</time>
      </trkpt>
      <trkpt lat="47.3800" lon="8.5500">
        <ele>428.5</ele>
        <time>2025-07-15T12:20:00+02:00</time>
      </trkpt>
    </trkseg>
  </trk>
</gpx>
"""

_GPX_XXE_PAYLOAD = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE gpx [
  <!ENTITY xxe SYSTEM "file:///etc/passwd">
]>
<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">
  <trk><name>&xxe;</name>
    <trkseg>
      <trkpt lat="52.52" lon="13.405"><time>2025-07-15T10:00:00Z</time></trkpt>
    </trkseg>
  </trk>
</gpx>
"""


def _save_jpeg_with_exif(
    path: Path,
    dt_original: str | None = None,
    gps_ifd: dict | None = None,
) -> None:
    im = Image.new("RGB", (32, 32), (100, 130, 160))
    exif = im.getexif()
    if dt_original is not None:
        exif[306] = dt_original
        exif[36867] = dt_original
    if gps_ifd is not None:
        exif[0x8825] = gps_ifd
    if dt_original is not None or gps_ifd is not None:
        im.save(path, format="JPEG", exif=exif.tobytes())
    else:
        im.save(path, format="JPEG")


# ---------------------------------------------------------------------------
# 1. GPX 1.1 / 1.0 Parsing, Polyline Downsampling & Security Rejection
# ---------------------------------------------------------------------------


class TestGpxParser:
    def test_parse_gpx_11_and_10(self):
        parsed_11 = parse_gpx_xml(_GPX_11_SAMPLE)
        assert parsed_11["track_name"] == "Berlin Morning Walk"
        assert parsed_11["trackpoint_count"] == 2
        assert parsed_11["track_start_utc"] == "2025-07-15T10:00:00Z"
        assert parsed_11["track_end_utc"] == "2025-07-15T10:10:00Z"
        assert len(parsed_11["polyline"]) == 2
        assert parsed_11["polyline"][0] == [52.52, 13.405]

        parsed_10 = parse_gpx_xml(_GPX_10_SAMPLE)
        assert parsed_10["track_name"] == "Zurich Old Town"
        assert parsed_10["trackpoint_count"] == 2
        # 12:00:00+02:00 == 10:00:00Z
        assert parsed_10["track_start_utc"] == "2025-07-15T10:00:00Z"
        assert parsed_10["track_end_utc"] == "2025-07-15T10:20:00Z"

    def test_parse_unnamespaced_wpt_and_polyline_cap(self):
        pts = []
        base_epoch = int(datetime(2025, 7, 15, 10, 0, 0, tzinfo=timezone.utc).timestamp())
        for i in range(600):
            ts = datetime.fromtimestamp(base_epoch + i * 5, tz=timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            pts.append(f'<wpt lat="{52.0 + i * 0.0001:.6f}" lon="{13.0 + i * 0.0001:.6f}"><time>{ts}</time></wpt>')
        xml = f"<gpx><metadata><name>Dense Track</name></metadata>{''.join(pts)}</gpx>"

        parsed = parse_gpx_xml(xml)
        assert parsed["track_name"] == "Dense Track"
        assert parsed["trackpoint_count"] == 600
        assert len(parsed["trackpoints"]) == 600
        assert len(parsed["polyline"]) == MAX_POLYLINE_POINTS

    def test_rejects_xxe_doctype_malformed_and_invalid_coords(self):
        with pytest.raises(ValueError, match="DOCTYPE|ENTITY"):
            parse_gpx_xml(_GPX_XXE_PAYLOAD)

        with pytest.raises(ValueError):
            parse_gpx_xml("")

        with pytest.raises(ValueError):
            parse_gpx_xml("<gpx><trk><trkseg><trkpt")

        bad_coord_xml = """<gpx><trk><trkseg>
            <trkpt lat="95.0" lon="13.4"><time>2025-07-15T10:00:00Z</time></trkpt>
        </trkseg></trk></gpx>"""
        with pytest.raises(ValueError, match="range"):
            parse_gpx_xml(bad_coord_xml)


# ---------------------------------------------------------------------------
# 2. Linear Interpolation, Timezone Offset (+120 CEST), Clock Drift & Max Gap
# ---------------------------------------------------------------------------


class TestGpxMatcher:
    def test_linear_interpolation_timezone_and_clock_drift(self, tmp_path: Path):
        parsed = parse_gpx_xml(_GPX_11_SAMPLE)
        tps = parsed["trackpoints"]

        # Track is 10:00:00Z (52.5200, 13.4050, ele=34) -> 10:10:00Z (52.5300, 13.4250, ele=54)
        # Midpoint is 10:05:00Z -> (52.5250, 13.4150, ele=44.0)
        # Camera is in CEST (+120 min) and 15 seconds behind GPS (clock_drift_sec=+15):
        # Local EXIF time 12:04:45 - 120 min + 15 sec = 10:05:00Z!
        mid_photo = tmp_path / "berlin_mid.jpg"
        _save_jpeg_with_exif(mid_photo, dt_original="2025:07:15 12:04:45")

        epoch = extract_photo_capture_epoch(
            str(mid_photo), timezone_offset_min=120, clock_drift_sec=15
        )
        assert epoch == pytest.approx(
            datetime(2025, 7, 15, 10, 5, 0, tzinfo=timezone.utc).timestamp(), abs=0.5
        )

        matches = match_photos_to_gpx(
            [str(mid_photo)],
            tps,
            timezone_offset_min=120,
            clock_drift_sec=15,
            max_gap_sec=1800,
        )
        assert len(matches) == 1
        m = matches[0]
        assert m["status"] == "matched"
        assert m["lat"] == pytest.approx(52.5250, abs=1e-4)
        assert m["lon"] == pytest.approx(13.4150, abs=1e-4)
        assert m["ele"] == pytest.approx(44.0, abs=0.1)
        assert "Berlin" in m["place"]
        assert m["photo_ts_utc"] == "2025-07-15T10:05:00Z"

    def test_max_gap_unmatched_rejection(self, tmp_path: Path):
        parsed = parse_gpx_xml(_GPX_11_SAMPLE)
        tps = parsed["trackpoints"]

        # Photo taken 2 hours after track end (12:10:00Z), max_gap_sec=1800 (30 min)
        late_photo = tmp_path / "late.jpg"
        _save_jpeg_with_exif(late_photo, dt_original="2025:07:15 12:10:00")

        matches = match_photos_to_gpx(
            [str(late_photo)],
            tps,
            timezone_offset_min=0,
            clock_drift_sec=0,
            max_gap_sec=1800,
        )
        assert len(matches) == 1
        assert matches[0]["status"] == "unmatched"
        assert matches[0]["lat"] is None
        assert matches[0]["lon"] is None


# ---------------------------------------------------------------------------
# 3. FastAPI Endpoints: POST /api/geo/gpx/preview & POST /api/geo/gpx/apply
# ---------------------------------------------------------------------------


@pytest.fixture
def gpx_api_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    app_dir = tmp_path / "appdata"
    app_dir.mkdir(parents=True, exist_ok=True)
    lib_db = app_dir / "library.db"

    monkeypatch.setattr(server_mod, "APP_DIR", str(app_dir))
    monkeypatch.setattr(config_mod, "APP_DIR", str(app_dir))
    monkeypatch.setattr(server_mod, "SETTINGS_FILE", str(app_dir / "settings.json"))
    monkeypatch.setattr(config_mod, "SETTINGS_FILE", str(app_dir / "settings.json"))
    monkeypatch.setattr(server_mod, "SESSIONS_DIR", str(app_dir / "sessions"))
    monkeypatch.setattr(
        server_mod, "LAST_SESSION_FILE", str(app_dir / "sessions" / "last_session.json")
    )
    monkeypatch.setattr(server_mod, "PROFILES_DIR", str(app_dir / "profiles"))
    monkeypatch.setattr(server_mod, "EXPORTS_DIR", str(app_dir / "exports"))
    monkeypatch.setattr(server_mod, "VAULT_DIR", str(app_dir / "vault"))
    monkeypatch.setattr(server_mod, "VAULT_METADATA", str(app_dir / "vault" / "metadata.json"))
    monkeypatch.setattr(server_mod, "LOG_FILE", str(app_dir / "app.log"))
    monkeypatch.setattr(config_mod, "LOG_FILE", str(app_dir / "app.log"))
    monkeypatch.setattr(config_mod, "INSTANCE_LOCK_FILE", str(app_dir / "instance.json"))

    allowed_dir = tmp_path / "shoot"
    allowed_dir.mkdir()
    protected_dir = tmp_path / "protected"
    protected_dir.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()

    # 1. GPS-less camera photo at 10:05:00Z (midpoint of Berlin GPX track)
    cam_photo = allowed_dir / "DSC0001.jpg"
    _save_jpeg_with_exif(cam_photo, dt_original="2025:07:15 10:05:00")

    # 2. Smartphone photo with embedded Munich EXIF GPS (must NEVER be overwritten!)
    phone_photo = allowed_dir / "IMG_PHONE_MUNICH.jpg"
    _save_jpeg_with_exif(
        phone_photo,
        dt_original="2025:07:15 10:05:00",
        gps_ifd={
            1: "N",
            2: (48.0, 8.0, 6.36),
            3: "E",
            4: (11.0, 34.0, 55.2),
        },
    )

    # 3. Unmatched photo taken 4 hours later
    late_photo = allowed_dir / "DSC0002_LATE.jpg"
    _save_jpeg_with_exif(late_photo, dt_original="2025:07:15 14:30:00")

    # 4. Protected & outside photos for security guard tests
    prot_photo = protected_dir / "master.jpg"
    _save_jpeg_with_exif(prot_photo, dt_original="2025:07:15 10:05:00")
    outside_photo = outside_dir / "secret.jpg"
    _save_jpeg_with_exif(outside_photo, dt_original="2025:07:15 10:05:00")

    app = create_app()
    with TestClient(app) as client:
        ctx = app.state.ctx
        ctx._library_store = LibraryStore(db_path=lib_db)
        lib_store = ctx.get_library_store()
        root_row = lib_store.add_root(str(allowed_dir), label="Berlin Shoot")
        now_ts = time.time()
        lib_store.upsert_items(
            [
                {
                    "canonical_path": str(p),
                    "root_id": root_row["id"],
                    "filename": p.name,
                    "ext": ".jpg",
                    "media_type": "image",
                    "mtime": now_ts,
                    "size": p.stat().st_size,
                }
                for p in (cam_photo, phone_photo, late_photo)
            ]
        )
        with ctx.lock:
            ctx.folders = [str(allowed_dir), str(protected_dir)]
            ctx.protected_folders = [str(protected_dir)]

        yield client, {
            "ctx": ctx,
            "cam_photo": cam_photo,
            "phone_photo": phone_photo,
            "late_photo": late_photo,
            "prot_photo": prot_photo,
            "outside_photo": outside_photo,
        }


class TestGpxApiEndpoints:
    def test_preview_and_apply_writes_xmp_updates_db_and_preserves_phone_exif(
        self, gpx_api_client
    ):
        client, info = gpx_api_client
        cam_photo = info["cam_photo"]
        phone_photo = info["phone_photo"]
        late_photo = info["late_photo"]
        ctx = info["ctx"]

        # 1. Preview
        r_prev = client.post(
            "/api/geo/gpx/preview",
            json={
                "paths": [str(cam_photo), str(phone_photo), str(late_photo)],
                "gpx_xml": _GPX_11_SAMPLE,
                "timezone_offset_min": 0,
                "clock_drift_sec": 0,
                "max_gap_sec": 1800,
            },
        )
        assert r_prev.status_code == 200
        prev = r_prev.json()
        assert prev["ok"] is True
        assert prev["track_name"] == "Berlin Morning Walk"
        assert prev["trackpoint_count"] == 2
        assert prev["matched_count"] == 1
        assert prev["preserved_existing_gps"] == 1
        assert prev["unmatched_count"] == 1
        assert len(prev["polyline"]) == 2
        by_name = {m["name"]: m for m in prev["matches"]}
        assert by_name[cam_photo.name]["status"] == "matched"
        assert by_name[cam_photo.name]["lat"] == pytest.approx(52.5250, abs=1e-4)
        assert by_name[phone_photo.name]["status"] == "preserved_exif"
        assert by_name[phone_photo.name]["lat"] == pytest.approx(48.1351, abs=0.01)
        assert by_name[late_photo.name]["status"] == "unmatched"

        # 2. Apply
        r_apply = client.post(
            "/api/geo/gpx/apply",
            json={
                "paths": [str(cam_photo), str(phone_photo), str(late_photo)],
                "gpx_xml": _GPX_11_SAMPLE,
                "timezone_offset_min": 0,
                "clock_drift_sec": 0,
                "max_gap_sec": 1800,
            },
        )
        assert r_apply.status_code == 200
        applied = r_apply.json()
        assert applied["ok"] is True
        assert applied["updated"] == 1
        assert applied["preserved_existing_gps"] == 1
        assert applied["unmatched"] == 1
        assert applied["preserved_files"] == [phone_photo.name]
        assert applied["errors"] == []

        # Verify GPS-less camera photo got interpolated Berlin coordinates in .xmp & library.db
        cam_meta = read_xmp_metadata(str(cam_photo), use_cache=False)
        assert cam_meta["gps_lat"] == pytest.approx(52.5250, abs=1e-4)
        assert cam_meta["gps_lon"] == pytest.approx(13.4150, abs=1e-4)

        items_map = ctx.get_library_store().get_items_by_paths(
            [str(cam_photo), str(phone_photo)]
        )
        db_by_name = {v["filename"]: v for v in items_map.values()}
        assert db_by_name[cam_photo.name]["lat"] == pytest.approx(52.5250, abs=1e-4)
        assert db_by_name[cam_photo.name]["lon"] == pytest.approx(13.4150, abs=1e-4)
        assert "Berlin" in db_by_name[cam_photo.name]["place_tag"]

        # Verify phone photo kept its ORIGINAL Munich EXIF GPS (never overwritten with Berlin!)
        phone_meta = read_xmp_metadata(str(phone_photo), use_cache=False)
        assert phone_meta["gps_lat"] == pytest.approx(48.1351, abs=0.01)
        assert phone_meta["gps_lon"] == pytest.approx(11.5820, abs=0.01)
        assert db_by_name[phone_photo.name]["lat"] == pytest.approx(48.1351, abs=0.01)
        assert db_by_name[phone_photo.name]["lon"] == pytest.approx(11.5820, abs=0.01)

    def test_security_guards_xxe_400_and_traversal_protected_403(self, gpx_api_client):
        client, info = gpx_api_client

        # XXE payload -> HTTP 400 on both preview and apply
        for endpoint in ("/api/geo/gpx/preview", "/api/geo/gpx/apply"):
            r_xxe = client.post(
                endpoint,
                json={"paths": [str(info["cam_photo"])], "gpx_xml": _GPX_XXE_PAYLOAD},
            )
            assert r_xxe.status_code == 400
            assert "DOCTYPE" in r_xxe.json()["detail"] or "ENTITY" in r_xxe.json()["detail"]

        # Outside allowed root / path traversal -> HTTP 403
        r_out_prev = client.post(
            "/api/geo/gpx/preview",
            json={"paths": [str(info["outside_photo"])], "gpx_xml": _GPX_11_SAMPLE},
        )
        assert r_out_prev.status_code == 403

        r_out_apply = client.post(
            "/api/geo/gpx/apply",
            json={"paths": [str(info["outside_photo"])], "gpx_xml": _GPX_11_SAMPLE},
        )
        assert r_out_apply.status_code == 403

        # Protected reference folder -> HTTP 403 on apply
        r_prot_apply = client.post(
            "/api/geo/gpx/apply",
            json={"paths": [str(info["prot_photo"])], "gpx_xml": _GPX_11_SAMPLE},
        )
        assert r_prot_apply.status_code == 403
        assert "protected" in r_prot_apply.json()["detail"].lower()
