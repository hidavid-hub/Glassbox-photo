"""Unit & API tests for v8.10.0 Phase A: Gear & Lens Analytics + Zero-Clutter Auto-Tag menu."""

from __future__ import annotations

import os
import sys

from fastapi.testclient import TestClient
from PIL import Image
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.gear_analytics import (
    aggregate_gear_analytics,
    bucket_aperture,
    bucket_focal_length,
    bucket_iso,
    classify_media_format,
    normalize_lens_name,
)
from backend.quality_utils import (
    EXIF_CACHE_ALGO,
    extract_exif_summary,
    extract_gear_exif_fast,
)
from web_api import server as web_server


def _save_jpeg_with_exif(
    path,
    *,
    make: str = "Nikon",
    model: str = "Z6 II",
    lens: str = "NIKKOR Z 50mm f/1.8 S",
    dt: str = "2025:06:15 14:22:10",
    fl: float = 50.0,
    fl35: int = 50,
    fnum: float = 1.8,
    iso: int = 400,
) -> str:
    img = Image.new("RGB", (128, 96), (90, 120, 150))
    exif = img.getexif()
    exif[271] = make
    exif[272] = model
    exif[306] = dt
    # Sub-EXIF IFD (0x8769)
    exif_ifd = exif.get_ifd(0x8769)
    exif_ifd[36867] = dt
    exif_ifd[37386] = fl
    exif_ifd[41989] = fl35
    exif_ifd[33437] = fnum
    exif_ifd[34855] = iso
    exif_ifd[42036] = lens
    img.save(path, format="JPEG", exif=exif.tobytes())
    return str(path)


@pytest.fixture()
def gear_client(tmp_path, monkeypatch):
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    monkeypatch.setattr(web_server, "PROFILES_DIR", str(tmp_path / "profiles"))
    monkeypatch.setattr(web_server, "VAULT_DIR", str(tmp_path / "vault"))
    monkeypatch.setattr(web_server, "EXPORTS_DIR", str(tmp_path / "exports"))
    app = web_server.create_app()
    with TestClient(app) as client:
        yield client


class TestGearAnalyticsUnit:
    def test_extract_gear_exif_fast_and_summary_include_lens_and_35mm(self, tmp_path):
        p = _save_jpeg_with_exif(
            tmp_path / "portrait.jpg",
            make="Sony",
            model="ILCE-7M4",
            lens="FE 85mm F1.4 GM",
            dt="2024:09:20 18:05:00",
            fl=85.0,
            fl35=85,
            fnum=1.4,
            iso=320,
        )
        fast = extract_gear_exif_fast(p)
        assert fast["camera"] == "Sony ILCE-7M4"
        assert fast["lens_model"] == "FE 85mm F1.4 GM"
        assert fast["focal_length_mm"] == pytest.approx(85.0)
        assert fast["focal_length_35mm"] == pytest.approx(85.0)
        assert fast["fnumber"] == pytest.approx(1.4)
        assert fast["iso"] == 320
        assert fast["date_taken"] == "2024:09:20 18:05:00"

        summary = extract_exif_summary(p)
        assert summary["lens_model"] == "FE 85mm F1.4 GM"
        assert summary["focal_length_35mm"] == "85 mm"
        assert EXIF_CACHE_ALGO == "exif:v1"

    def test_bucketing_helpers(self):
        assert normalize_lens_name("  RF 24-70mm   F2.8L \x00 ") == "RF 24-70mm F2.8L"
        assert normalize_lens_name(None) == "Unknown Lens"

        assert bucket_focal_length(16.0) == "<24mm"
        assert bucket_focal_length(35.0) == "24–35mm"
        assert bucket_focal_length(50.0) == "36–50mm"
        assert bucket_focal_length(85.0) == "51–85mm"
        assert bucket_focal_length(135.0) == "86–135mm"
        assert bucket_focal_length(200.0) == "136–200mm"
        assert bucket_focal_length(400.0) == ">200mm"

        assert bucket_aperture(1.4) == "≤f/1.8"
        assert bucket_aperture(2.8) == "f/2–2.8"
        assert bucket_aperture(4.0) == "f/3.2–4"
        assert bucket_aperture(5.6) == "f/4.5–5.6"
        assert bucket_aperture(8.0) == "f/6.3–8"
        assert bucket_aperture(11.0) == "f/9–11"
        assert bucket_aperture(16.0) == "≥f/13"

        assert bucket_iso(100) == "≤200"
        assert bucket_iso(640) == "201–800"
        assert bucket_iso(1600) == "801–3200"
        assert bucket_iso(6400) == "3201–6400"
        assert bucket_iso(12800) == ">6400"

        assert classify_media_format("a.cr3") == "RAW"
        assert classify_media_format("a.JPG") == "JPEG"
        assert classify_media_format("a.heic") == "HEIC"
        assert classify_media_format("a.mp4") == "Video"
        assert classify_media_format("a.flac") == "Audio"

    def test_aggregate_gear_analytics_metrics_and_histograms(self):
        items = [
            {
                "path": "C:/photos/a.arw",
                "size": 20_000_000,
                "sharpness": 500.0,
                "is_blurry": False,
                "is_blink": False,
                "face_count": 1,
                "is_best": True,
                "camera": "Sony A7 IV",
                "lens_model": "FE 50mm F1.4",
                "focal_length_35mm": 50.0,
                "fnumber": 1.4,
                "iso": 100,
                "date_taken": "2024:05:01 12:00:00",
            },
            {
                "path": "C:/photos/b.jpg",
                "size": 5_000_000,
                "sharpness": 100.0,
                "is_blurry": True,
                "is_blink": True,
                "face_count": 1,
                "is_best": False,
                "camera": "Sony A7 IV",
                "lens_model": "FE 50mm F1.4",
                "focal_length_35mm": 50.0,
                "fnumber": 2.8,
                "iso": 1600,
                "date_taken": "2024:05:01 12:00:02",
            },
            {
                "path": "C:/photos/c.heic",
                "size": 3_000_000,
                "sharpness": 420.0,
                "is_blurry": False,
                "is_blink": False,
                "face_count": 0,
                "is_best": True,
                "camera": "Apple iPhone 15 Pro",
                "lens_model": "iPhone Main 24mm",
                "focal_length_35mm": 24.0,
                "fnumber": 1.8,
                "iso": 200,
                "date_taken": "2025:01:10 09:00:00",
            },
        ]
        res = aggregate_gear_analytics(items, duplicate_waste_bytes=5_000_000)
        assert res["summary"]["total_files"] == 3
        assert res["summary"]["exif_files"] == 3
        assert res["summary"]["unique_lenses"] == 2
        assert res["summary"]["unique_cameras"] == 2
        assert res["summary"]["total_bytes"] == 28_000_000
        assert res["summary"]["duplicate_waste_bytes"] == 5_000_000
        assert res["summary"]["waste_pct"] == pytest.approx(17.9, abs=0.2)

        top_lens = res["lenses"][0]
        assert top_lens["name"] == "FE 50mm F1.4"
        assert top_lens["photo_count"] == 2
        assert top_lens["median_sharpness"] == pytest.approx(300.0)
        assert top_lens["blurry_rate_pct"] == pytest.approx(50.0)
        assert top_lens["blink_rate_pct"] == pytest.approx(50.0)
        assert top_lens["best_keeper_rate_pct"] == pytest.approx(50.0)

        fl_map = {b["label"]: b["count"] for b in res["histograms"]["focal_length"]}
        assert fl_map["36–50mm"] == 2
        assert fl_map["24–35mm"] == 1

        yr_map = {b["label"]: b["count"] for b in res["storage"]["by_year"]}
        assert yr_map["2024"] == 2
        assert yr_map["2025"] == 1


class TestGearAnalyticsApi:
    def test_capabilities_and_gear_analytics_endpoint(self, gear_client, tmp_path):
        r_ver = gear_client.get("/api/version")
        assert r_ver.status_code == 200
        assert r_ver.json()["capabilities"].get("gear_analytics") is True

        # Empty state before scan
        r_empty = gear_client.get("/api/analytics/gear")
        assert r_empty.status_code == 200
        assert r_empty.json()["has_data"] is False

        # Populate active sets with real JPEGs containing EXIF lens/camera data
        p1 = _save_jpeg_with_exif(
            tmp_path / "shot_1.jpg",
            make="Canon",
            model="EOS R6",
            lens="RF 35mm F1.8 MACRO IS STM",
            dt="2025:03:12 10:00:00",
            fl=35.0,
            fl35=35,
            fnum=2.0,
            iso=200,
        )
        p2 = _save_jpeg_with_exif(
            tmp_path / "shot_2.jpg",
            make="Canon",
            model="EOS R6",
            lens="RF 35mm F1.8 MACRO IS STM",
            dt="2025:03:12 10:00:02",
            fl=35.0,
            fl35=35,
            fnum=2.0,
            iso=200,
        )
        st1 = os.stat(p1)
        st2 = os.stat(p2)
        ctx = gear_client.app.state.ctx
        ctx.folders = [str(tmp_path)]
        ctx.mode = "similar"
        ctx.duplicates = [
            {
                "size": st1.st_size,
                "metas": [
                    {"path": p1, "size": st1.st_size, "mtime": st1.st_mtime, "mtime_ns": st1.st_mtime_ns, "sharpness": 450.0, "quality_score": 88.0},
                    {"path": p2, "size": st2.st_size, "mtime": st2.st_mtime, "mtime_ns": st2.st_mtime_ns, "sharpness": 120.0, "quality_score": 65.0},
                ],
                "similarity_scores": [100.0, 96.0],
            }
        ]

        r_gear = gear_client.get("/api/analytics/gear")
        assert r_gear.status_code == 200
        data = r_gear.json()
        assert data["ok"] is True
        assert data["has_data"] is True
        assert data["summary"]["total_files"] == 2
        assert data["summary"]["unique_lenses"] == 1
        assert data["lenses"][0]["name"] == "RF 35mm F1.8 MACRO IS STM"
        assert data["cameras"][0]["name"] == "Canon EOS R6"

        # Second call exercises cached exif:v1 path and returns identical counts
        r_gear_2 = gear_client.get("/api/analytics/gear")
        assert r_gear_2.status_code == 200
        assert r_gear_2.json()["summary"] == data["summary"]

        # GET /api/results attaches normalized camera_model & lens_model from exif:v1 cache
        r_res = gear_client.get("/api/results")
        assert r_res.status_code == 200
        metas = r_res.json()["sets"][0]["metas"]
        assert len(metas) == 2
        for m in metas:
            assert m["camera_model"] == "Canon EOS R6"
            assert m["lens_model"] == "RF 35mm F1.8 MACRO IS STM"

        # Verify UI HTML contains Gear & Storage subtab and Auto-Tag toolbar button
        r_html = gear_client.get("/")
        assert r_html.status_code == 200
        assert "btn-dash-tab-gear" in r_html.text
        assert 'id="btn-auto-tag"' in r_html.text

    def test_hash_cache_get_many_chunked_batch_lookup(self, tmp_path):
        from backend.hashing_utils import HashCache

        cache = HashCache(db_path=str(tmp_path / "batch_cache.db"))
        try:
            # Insert >400 entries to exercise SQLite chunking boundary (chunk=400)
            total = 450
            entries = [
                (f"C:/photos/img_{i:04d}.jpg", 1000 + i, 2000 + i, EXIF_CACHE_ALGO, f'{{"idx": {i}}}')
                for i in range(total)
            ]
            cache.set_many(entries)

            # Query all valid keys + 1 stale size key + 1 missing path
            query_keys = [(p, sz, mt) for p, sz, mt, _, _ in entries]
            query_keys.append(("C:/photos/img_0000.jpg", 999999, 2000))  # mismatched size
            query_keys.append(("C:/photos/does_not_exist.jpg", 123, 456))

            found = cache.get_many(EXIF_CACHE_ALGO, query_keys)
            assert len(found) == total
            assert found[("C:/photos/img_0000.jpg", 1000, 2000)] == '{"idx": 0}'
            assert found[("C:/photos/img_0449.jpg", 1449, 2449)] == '{"idx": 449}'
            assert ("C:/photos/img_0000.jpg", 999999, 2000) not in found
            assert ("C:/photos/does_not_exist.jpg", 123, 456) not in found
            assert cache.get_many(EXIF_CACHE_ALGO, []) == {}
        finally:
            cache.close()

    def test_gear_analytics_blurry_blink_and_keeper_pct_in_all_photos_and_similar(self, gear_client, tmp_path):
        # 4 photos from the same lens in all_photos mode:
        # 2 sharp & open eyes (keepers), 1 intrinsically blurry (sharpness=30 < 65), 1 blink (any_eyes_closed=True)
        paths = []
        for idx in range(4):
            p = _save_jpeg_with_exif(
                tmp_path / f"ap_{idx}.jpg",
                make="Nikon",
                model="Nikon 1 J5",
                lens="1 NIKKOR VR 10-30mm f/3.5-5.6",
                dt=f"2025:06:10 12:00:0{idx}",
                fl=18.0,
                fl35=48,
                fnum=4.5,
                iso=160,
            )
            paths.append((p, os.stat(p)))

        ctx = gear_client.app.state.ctx
        ctx.folders = [str(tmp_path)]
        ctx.mode = "all_photos"
        ctx.duplicates = [
            {
                "size": paths[0][1].st_size,
                "is_all_photos": True,
                "metas": [
                    {"path": paths[0][0], "size": paths[0][1].st_size, "mtime": paths[0][1].st_mtime, "mtime_ns": paths[0][1].st_mtime_ns, "sharpness": 350.0, "any_eyes_closed": False},
                    {"path": paths[1][0], "size": paths[1][1].st_size, "mtime": paths[1][1].st_mtime, "mtime_ns": paths[1][1].st_mtime_ns, "sharpness": 290.0, "any_eyes_closed": False},
                    {"path": paths[2][0], "size": paths[2][1].st_size, "mtime": paths[2][1].st_mtime, "mtime_ns": paths[2][1].st_mtime_ns, "sharpness": 30.0, "any_eyes_closed": False},
                    {"path": paths[3][0], "size": paths[3][1].st_size, "mtime": paths[3][1].st_mtime, "mtime_ns": paths[3][1].st_mtime_ns, "sharpness": 310.0, "any_eyes_closed": True},
                ],
                "similarity_scores": [100.0] * 4,
            }
        ]

        r = gear_client.get("/api/analytics/gear")
        assert r.status_code == 200
        lens = r.json()["lenses"][0]
        assert lens["name"] == "1 NIKKOR VR 10-30mm f/3.5-5.6"
        assert lens["photo_count"] == 4
        assert lens["blurry_rate_pct"] == pytest.approx(25.0, abs=0.2)
        assert lens["blink_rate_pct"] == pytest.approx(25.0, abs=0.2)
        assert lens["best_keeper_rate_pct"] == pytest.approx(50.0, abs=0.2)
        insights = r.json()["insights"]
        assert insights["blurry_count"] == 1
        assert insights["blurry_bytes"] == paths[2][1].st_size
        assert insights["blink_count"] == 1
        assert insights["clutter_count"] == 0
