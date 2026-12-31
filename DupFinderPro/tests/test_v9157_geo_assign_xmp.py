"""Tests for GlassBox Photo v9.15.7: XMP GPS Writer/Reader, Offline City Search & API."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import backend.geo_tagger as geo_mod
import config as config_mod
import web_api.server as server_mod
from backend.geo_tagger import reverse_geocode, search_cities_offline
from backend.library_store import LibraryStore
from backend.xmp_writer import (
    format_xmp_gps_coord,
    parse_xmp_gps_coord,
    read_xmp_metadata,
    read_xmp_tags,
    write_xmp_gps,
)
from web_api.server import create_app


# ---------------------------------------------------------------------------
# 1. Coordinate formatting & parsing (all 4 hemispheres)
# ---------------------------------------------------------------------------


class TestXmpGpsCoordHelpers:
    @pytest.mark.parametrize(
        "value,is_lat,expected",
        [
            (48.7758, True, "48,46.5480N"),
            (-33.8688, True, "33,52.1280S"),
            (13.4050, False, "13,24.3000E"),
            (-122.4194, False, "122,25.1640W"),
            (0.0, True, "0,00.0000N"),
            (0.0, False, "0,00.0000E"),
            (90.0, True, "90,00.0000N"),
            (-90.0, True, "90,00.0000S"),
            (180.0, False, "180,00.0000E"),
            (-180.0, False, "180,00.0000W"),
        ],
    )
    def test_format_and_parse_all_four_hemispheres(self, value: float, is_lat: bool, expected: str):
        formatted = format_xmp_gps_coord(value, is_lat=is_lat)
        assert formatted == expected
        parsed = parse_xmp_gps_coord(formatted)
        assert parsed is not None
        assert abs(parsed - value) < 1e-4

    def test_parse_dms_decimal_and_ref_fallback(self):
        # DMS format
        dms = parse_xmp_gps_coord("48,46,32.88N")
        assert dms is not None
        assert abs(dms - 48.7758) < 1e-4

        # DDM without trailing letter, using ref
        south = parse_xmp_gps_coord("33,52.1280", ref="S")
        assert south is not None
        assert abs(south - (-33.8688)) < 1e-4

        west = parse_xmp_gps_coord("122,25.1640", ref="W")
        assert west is not None
        assert abs(west - (-122.4194)) < 1e-4

        # Plain decimal strings
        assert parse_xmp_gps_coord("-122.4194") == pytest.approx(-122.4194, abs=1e-5)
        assert parse_xmp_gps_coord("48.7758") == pytest.approx(48.7758, abs=1e-5)

        # Invalid inputs
        assert parse_xmp_gps_coord("") is None
        assert parse_xmp_gps_coord("not-a-coord") is None
        assert parse_xmp_gps_coord("95,00.0000N") is None
        assert parse_xmp_gps_coord("185,00.0000E") is None

    def test_format_rejects_out_of_range_and_non_finite(self):
        with pytest.raises(ValueError):
            format_xmp_gps_coord(91.0, is_lat=True)
        with pytest.raises(ValueError):
            format_xmp_gps_coord(-181.0, is_lat=False)
        with pytest.raises(ValueError):
            format_xmp_gps_coord(float("nan"), is_lat=True)
        with pytest.raises(ValueError):
            format_xmp_gps_coord(True, is_lat=True)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 2. XMP GPS write/read/clear preserving darktable:history, ratings, labels, tags
# ---------------------------------------------------------------------------


_RICH_DARKTABLE_XMP = """<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="XMP Core 4.4.0-Exiv2">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:dc="http://purl.org/dc/elements/1.1/"
    xmlns:lr="http://ns.adobe.com/lightroom/1.0/"
    xmlns:darktable="http://darktable.sf.net/"
    xmp:Rating="4"
    xmp:Label="Green">
   <dc:subject>
    <rdf:Bag>
     <rdf:li>architecture</rdf:li>
    </rdf:Bag>
   </dc:subject>
   <lr:hierarchicalSubject>
    <rdf:Bag>
     <rdf:li>travel|architecture</rdf:li>
    </rdf:Bag>
   </lr:hierarchicalSubject>
   <darktable:history>
    <rdf:Seq>
     <rdf:li darktable:num="0" darktable:operation="exposure" darktable:enabled="1"/>
    </rdf:Seq>
   </darktable:history>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>
"""


class TestXmpGpsWriterReader:
    def test_write_gps_preserves_darktable_history_rating_label_tags_and_roundtrips(self, tmp_path: Path):
        img = tmp_path / "berlin_trip.jpg"
        img.write_bytes(b"\xff\xd8\xff\xd9")
        sidecar = tmp_path / "berlin_trip.jpg.xmp"
        sidecar.write_text(_RICH_DARKTABLE_XMP, encoding="utf-8")

        res = write_xmp_gps(str(img), 52.5200, 13.4050)
        assert res["ok"] is True
        assert res["cleared"] is False
        assert os.path.normcase(res["sidecar_path"]) == os.path.normcase(str(sidecar))
        assert res["gps_lat"] == pytest.approx(52.5200, abs=1e-6)
        assert res["gps_lon"] == pytest.approx(13.4050, abs=1e-6)

        raw_xml = sidecar.read_text(encoding="utf-8")
        assert 'GPSVersionID="2.2.0.0"' in raw_xml
        assert 'GPSLatitudeRef="N"' in raw_xml
        assert 'GPSLongitudeRef="E"' in raw_xml
        assert "darktable:history" in raw_xml
        assert 'operation="exposure"' in raw_xml

        meta = read_xmp_metadata(str(img))
        assert meta["gps_lat"] == pytest.approx(52.5200, abs=1e-4)
        assert meta["gps_lon"] == pytest.approx(13.4050, abs=1e-4)
        assert meta["rating"] == 4
        assert meta["label"] == "Green"
        assert meta["xmp_edited"] is True
        assert meta["edit_source"] == "darktable XMP"
        assert "travel|architecture" in read_xmp_tags(str(img), use_cache=False)

        # Clear GPS and confirm all other metadata remains intact
        clear_res = write_xmp_gps(str(img), None, None, clear=True)
        assert clear_res["ok"] is True
        assert clear_res["cleared"] is True
        assert clear_res["gps_lat"] is None
        assert clear_res["gps_lon"] is None

        meta_after = read_xmp_metadata(str(img))
        assert meta_after["gps_lat"] is None
        assert meta_after["gps_lon"] is None
        assert meta_after["rating"] == 4
        assert meta_after["label"] == "Green"
        assert meta_after["xmp_edited"] is True
        assert "travel|architecture" in read_xmp_tags(str(img), use_cache=False)

    def test_clear_without_existing_sidecar_is_noop(self, tmp_path: Path):
        img = tmp_path / "no_sidecar.jpg"
        img.write_bytes(b"\xff\xd8\xff\xd9")
        res = write_xmp_gps(str(img), None, None, clear=True)
        assert res["ok"] is True
        assert res["cleared"] is True
        assert not (tmp_path / "no_sidecar.jpg.xmp").exists()


# ---------------------------------------------------------------------------
# 3. Offline city search & reverse geocode
# ---------------------------------------------------------------------------


class TestOfflineCitySearch:
    def test_search_cities_offline_berlin(self):
        hits = search_cities_offline("Berlin", limit=8)
        assert len(hits) >= 1
        top = hits[0]
        assert top["city"].lower().startswith("berlin")
        assert "Germany" in [h["country"] for h in hits]
        assert "label" in top and ", " in top["label"]
        assert -90.0 <= top["lat"] <= 90.0
        assert -180.0 <= top["lon"] <= 180.0
        # Ensure geo index is cached in memory (no repeated gzip reads)
        assert len(geo_mod._GEO_CACHE) >= 1

    def test_reverse_geocode_berlin(self):
        res = reverse_geocode(52.5200, 13.4050)
        assert res is not None
        assert res["city"] == "Berlin"
        assert res["country"] == "Germany"
        assert res["label"] == "Berlin, Germany"


# ---------------------------------------------------------------------------
# 4. FastAPI Endpoints: /api/geo/search, /api/geo/reverse, /api/xmp/gps
# ---------------------------------------------------------------------------


@pytest.fixture
def geo_api_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    app_dir = tmp_path / "appdata"
    app_dir.mkdir(parents=True, exist_ok=True)
    lib_db = app_dir / "library.db"
    settings_file = app_dir / "settings.json"
    sessions_dir = app_dir / "sessions"
    profiles_dir = app_dir / "profiles"
    exports_dir = app_dir / "exports"
    vault_dir = app_dir / "vault"

    monkeypatch.setattr(server_mod, "APP_DIR", str(app_dir))
    monkeypatch.setattr(config_mod, "APP_DIR", str(app_dir))
    monkeypatch.setattr(server_mod, "SETTINGS_FILE", str(settings_file))
    monkeypatch.setattr(config_mod, "SETTINGS_FILE", str(settings_file))
    monkeypatch.setattr(server_mod, "SESSIONS_DIR", str(sessions_dir))
    monkeypatch.setattr(server_mod, "LAST_SESSION_FILE", str(sessions_dir / "last_session.json"))
    monkeypatch.setattr(server_mod, "PROFILES_DIR", str(profiles_dir))
    monkeypatch.setattr(server_mod, "EXPORTS_DIR", str(exports_dir))
    monkeypatch.setattr(server_mod, "VAULT_DIR", str(vault_dir))
    monkeypatch.setattr(server_mod, "VAULT_METADATA", str(vault_dir / "metadata.json"))
    monkeypatch.setattr(server_mod, "LOG_FILE", str(app_dir / "app.log"))
    monkeypatch.setattr(config_mod, "LOG_FILE", str(app_dir / "app.log"))
    monkeypatch.setattr(config_mod, "INSTANCE_LOCK_FILE", str(app_dir / "instance.json"))

    allowed_dir = tmp_path / "photos"
    allowed_dir.mkdir()
    protected_dir = tmp_path / "protected"
    protected_dir.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()

    photo = allowed_dir / "street.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xd9")
    prot_photo = protected_dir / "master.jpg"
    prot_photo.write_bytes(b"\xff\xd8\xff\xd9")
    outside_photo = outside_dir / "secret.jpg"
    outside_photo.write_bytes(b"\xff\xd8\xff\xd9")

    app = create_app()
    with TestClient(app) as client:
        ctx = app.state.ctx
        ctx._library_store = LibraryStore(db_path=lib_db)
        lib_store = ctx.get_library_store()
        root_row = lib_store.add_root(str(allowed_dir), label="Photos")
        lib_store.upsert_items(
            [
                {
                    "canonical_path": str(photo),
                    "root_id": root_row["id"],
                    "filename": photo.name,
                    "ext": ".jpg",
                    "media_type": "image",
                    "mtime": time.time(),
                    "size": 4,
                }
            ]
        )
        with ctx.lock:
            ctx.folders = [str(allowed_dir), str(protected_dir)]
            ctx.protected_folders = [str(protected_dir)]

        yield client, {
            "ctx": ctx,
            "photo": photo,
            "prot_photo": prot_photo,
            "outside_photo": outside_photo,
        }


class TestGeoAndXmpGpsApi:
    def test_geo_search_and_reverse_endpoints(self, geo_api_client):
        client, _info = geo_api_client

        r_search = client.get("/api/geo/search", params={"q": "Berlin", "limit": 5})
        assert r_search.status_code == 200
        body = r_search.json()
        assert body["ok"] is True
        assert len(body["results"]) >= 1
        assert any(item["city"] == "Berlin" and item["country"] == "Germany" for item in body["results"])

        r_rev = client.get("/api/geo/reverse", params={"lat": 52.5200, "lon": 13.4050})
        assert r_rev.status_code == 200
        rev = r_rev.json()
        assert rev["ok"] is True
        assert rev["city"] == "Berlin"
        assert rev["country"] == "Germany"
        assert rev["label"] == "Berlin, Germany"

    def test_post_xmp_gps_writes_sidecar_and_updates_library_db(self, geo_api_client):
        client, info = geo_api_client
        photo = info["photo"]
        ctx = info["ctx"]

        resp = client.post(
            "/api/xmp/gps",
            json={
                "paths": [str(photo)],
                "gps_lat": 52.5200,
                "gps_lon": 13.4050,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["updated"] == 1
        assert data["city"] == "Berlin"
        assert data["country"] == "Germany"
        assert data["label"] == "Berlin, Germany"
        assert data["cleared"] is False
        assert data["errors"] == []

        # Verify XMP sidecar on disk
        meta = read_xmp_metadata(str(photo))
        assert meta["gps_lat"] == pytest.approx(52.5200, abs=1e-4)
        assert meta["gps_lon"] == pytest.approx(13.4050, abs=1e-4)

        # Verify library.db mirrored lat/lon/place_tag
        items_map = ctx.get_library_store().get_items_by_paths([str(photo)])
        db_item = next(iter(items_map.values()), None)
        assert db_item is not None
        assert db_item["lat"] == pytest.approx(52.5200, abs=1e-5)
        assert db_item["lon"] == pytest.approx(13.4050, abs=1e-5)
        assert db_item["place_tag"] == "Berlin, Germany"

        # Clear GPS via API
        resp_clear = client.post(
            "/api/xmp/gps",
            json={"paths": [str(photo)], "clear": True},
        )
        assert resp_clear.status_code == 200
        cdata = resp_clear.json()
        assert cdata["ok"] is True
        assert cdata["cleared"] is True
        assert cdata["gps_lat"] is None
        assert cdata["gps_lon"] is None

        meta_after = read_xmp_metadata(str(photo))
        assert meta_after["gps_lat"] is None
        assert meta_after["gps_lon"] is None

        items_after = ctx.get_library_store().get_items_by_paths([str(photo)])
        db_after = next(iter(items_after.values()), None)
        assert db_after is not None
        assert db_after["lat"] is None
        assert db_after["lon"] is None
        assert db_after["place_tag"] == ""

    def test_post_xmp_gps_security_and_validation_guards(self, geo_api_client):
        client, info = geo_api_client

        # 403 outside allowed scope
        r_out = client.post(
            "/api/xmp/gps",
            json={
                "paths": [str(info["outside_photo"])],
                "gps_lat": 52.52,
                "gps_lon": 13.405,
            },
        )
        assert r_out.status_code == 403

        # 403 protected folder
        r_prot = client.post(
            "/api/xmp/gps",
            json={
                "paths": [str(info["prot_photo"])],
                "gps_lat": 52.52,
                "gps_lon": 13.405,
            },
        )
        assert r_prot.status_code == 403
        assert "protected" in r_prot.json()["detail"].lower()

        # 400 out-of-range coordinates
        r_bad_lat = client.post(
            "/api/xmp/gps",
            json={
                "paths": [str(info["photo"])],
                "gps_lat": 95.0,
                "gps_lon": 13.405,
            },
        )
        assert r_bad_lat.status_code == 400

        r_bad_lon = client.post(
            "/api/xmp/gps",
            json={
                "paths": [str(info["photo"])],
                "gps_lat": 52.52,
                "gps_lon": -190.0,
            },
        )
        assert r_bad_lon.status_code == 400

        # 400 missing coordinates when clear=False
        r_missing = client.post(
            "/api/xmp/gps",
            json={"paths": [str(info["photo"])]},
        )
        assert r_missing.status_code == 400


def test_library_sync_preserves_xmp_gps_on_map(tmp_path: Path):
    """After assigning GPS to .xmp on a GPS-less photo, a full LibrarySyncWorker re-sync must keep lat/lon on the map."""
    from PIL import Image
    from backend.library_store import LibraryStore
    from backend.library_sync import LibrarySyncWorker
    from backend.xmp_writer import write_xmp_gps

    shoot = tmp_path / "sony_no_gps"
    shoot.mkdir()
    img = shoot / "DSC01001.jpg"
    Image.new("RGB", (64, 64), (80, 120, 160)).save(img, format="JPEG")

    store = LibraryStore(str(tmp_path / "lib_gps_sync.db"))
    root = store.add_root(str(shoot), "Sony Shoot")
    worker = LibrarySyncWorker(store)
    worker.sync(root_id=int(root["id"]))

    before_items = store.get_items_by_paths([str(img)])
    assert len(before_items) == 1 and next(iter(before_items.values()))["lat"] is None

    write_xmp_gps(str(img), 47.3769, 8.5417)
    worker.sync(root_id=int(root["id"]))

    after_items = store.get_items_by_paths([str(img)])
    assert len(after_items) == 1
    after = next(iter(after_items.values()))
    assert after["lat"] is not None and abs(after["lat"] - 47.3769) < 0.001
    assert after["lon"] is not None and abs(after["lon"] - 8.5417) < 0.001
    clusters = store.get_map_clusters(zoom=4)
    assert clusters["total_geotagged"] >= 1
    assert len(clusters["clusters"]) >= 1


def test_existing_embedded_exif_gps_is_preserved_and_synced_to_xmp(tmp_path: Path, monkeypatch):
    """Smartphone JPGs with embedded EXIF GPS must NOT be overwritten; original GPS is preserved and synced to .xmp."""
    from fastapi.testclient import TestClient
    from PIL import Image
    import web_api.server as srv
    from backend.library_store import LibraryStore
    from backend.xmp_writer import read_xmp_metadata

    shoot = tmp_path / "phone_trip"
    shoot.mkdir()
    phone_jpg = shoot / "phone_munich.jpg"
    im = Image.new("RGB", (64, 64), (120, 140, 160))
    exif = im.getexif()
    # Embed Munich GPS (48° 8' 6.36" N, 11° 34' 55.20" E -> ~48.1351, 11.5820)
    exif[0x8825] = {
        1: "N",
        2: (48.0, 8.0, 6.36),
        3: "E",
        4: (11.0, 34.0, 55.2),
    }
    im.save(phone_jpg, format="JPEG", exif=exif.tobytes())

    monkeypatch.setattr(srv, "APP_DIR", str(tmp_path))
    monkeypatch.setattr(srv, "SETTINGS_FILE", str(tmp_path / "settings.json"))

    app = srv.create_app()
    store = LibraryStore(str(tmp_path / "lib_phone.db"))
    monkeypatch.setattr(app.state.ctx, "get_library_store", lambda: store)
    store.add_root(str(shoot), "Phone Trip")
    app.state.ctx.invalidate_allowed_roots_cache()

    client = TestClient(app)
    # Try to overwrite Munich with Berlin (52.5200, 13.4050)
    r = client.post(
        "/api/xmp/gps",
        json={"paths": [str(phone_jpg)], "gps_lat": 52.5200, "gps_lon": 13.4050, "clear": False},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["updated"] == 0
    assert body["preserved_existing_gps"] == 1
    assert body["preserved_files"] == ["phone_munich.jpg"]
    assert "preserved" in body["notice"].lower()

    # Verify the .xmp sidecar received the ORIGINAL Munich GPS, NOT Berlin!
    meta = read_xmp_metadata(str(phone_jpg), use_cache=False)
    assert meta["gps_lat"] is not None and abs(meta["gps_lat"] - 48.1351) < 0.01
    assert meta["gps_lon"] is not None and abs(meta["gps_lon"] - 11.5820) < 0.01
