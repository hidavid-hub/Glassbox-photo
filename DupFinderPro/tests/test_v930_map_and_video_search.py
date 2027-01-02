"""Unit, API, Security, and Lazy-Startup tests for v9.3.0 Phase 4:
Interactive Offline World Map, Multi-Scene Video Search & 1-Click Frame Grab.

All tests use isolated `tmp_path` SQLite DBs and deterministic mocks.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import threading

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.library_store import LibraryStore
from backend.video_search import grab_video_frame_as_jpg, index_video_scenes_batch
from web_api import server as web_server

_INLINE_SCRIPT_RE = re.compile(r"<script\b(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE)
_NATIVE_DIALOG_RE = re.compile(r"\bwindow\.(?:alert|confirm|prompt)\s*\(")


class TestWorldMapClusteringAndQuery:
    def test_map_clusters_zoom_levels_and_region_query(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        lib_dir = tmp_path / "geo_lib"
        lib_dir.mkdir()

        store = LibraryStore(tmp_path / "library.db")
        rid = store.add_root(str(lib_dir), label="World Trips")["id"]

        # 2 nearby points in Zurich (~0.45 deg apart), 1 in Tokyo, 1 offline in Paris, 1 non-GPS
        store.upsert_items([
            {
                "canonical_path": str(lib_dir / "zurich_1.jpg"),
                "root_id": rid,
                "filename": "zurich_1.jpg",
                "lat": 47.3769,
                "lon": 8.5417,
                "place_tag": "Zurich, Switzerland",
                "size": 1000,
                "is_offline": False,
            },
            {
                "canonical_path": str(lib_dir / "zurich_2.jpg"),
                "root_id": rid,
                "filename": "zurich_2.jpg",
                "lat": 47.8200,
                "lon": 8.9500,
                "place_tag": "Zurich, Switzerland",
                "size": 1200,
                "is_offline": False,
            },
            {
                "canonical_path": str(lib_dir / "tokyo_1.jpg"),
                "root_id": rid,
                "filename": "tokyo_1.jpg",
                "lat": 35.6762,
                "lon": 139.6503,
                "place_tag": "Tokyo, Japan",
                "size": 1500,
                "is_offline": False,
            },
            {
                "canonical_path": str(lib_dir / "paris_offline.jpg"),
                "root_id": rid,
                "filename": "paris_offline.jpg",
                "lat": 48.8566,
                "lon": 2.3522,
                "place_tag": "Paris, France",
                "size": 1100,
                "is_offline": True,
            },
            {
                "canonical_path": str(lib_dir / "no_gps.jpg"),
                "root_id": rid,
                "filename": "no_gps.jpg",
                "lat": None,
                "lon": None,
                "size": 900,
                "is_offline": False,
            },
        ])

        # Low zoom=2.0 groups Zurich points together, Tokyo separately, excludes offline & non-GPS
        low_z = store.get_map_clusters(zoom=2.0, include_offline=False)
        assert low_z["total_geotagged"] == 3
        assert len(low_z["clusters"]) == 2
        zurich_cl = next(c for c in low_z["clusters"] if "Zurich" in c["label"])
        assert zurich_cl["count"] == 2
        assert zurich_cl["sample_path"]
        assert zurich_cl["lat_min"] < 47.3769 and zurich_cl["lat_max"] > 47.8200
        assert zurich_cl["lon_min"] < 8.5417 and zurich_cl["lon_max"] > 8.9500

        # Higher zoom=10.0 splits the two Zurich points (~0.45 deg apart) into separate clusters
        high_z = store.get_map_clusters(zoom=10.0, include_offline=False)
        assert len(high_z["clusters"]) == 3

        # API: GET /api/library/map + GET /api/library/query?lat_min=... returns ONLY clicked cluster
        app = web_server.create_app()
        with TestClient(app) as client:
            client.app.state.ctx._library_store = store

            r_map = client.get("/api/library/map", params={"zoom": 2.0})
            assert r_map.status_code == 200
            mdata = r_map.json()
            assert mdata["ok"] is True
            assert len(mdata["clusters"]) == 2

            z_cl = next(c for c in mdata["clusters"] if "Zurich" in c["label"])
            r_reg = client.get(
                "/api/library/query",
                params={
                    "lat_min": z_cl["lat_min"],
                    "lat_max": z_cl["lat_max"],
                    "lon_min": z_cl["lon_min"],
                    "lon_max": z_cl["lon_max"],
                },
            )
            assert r_reg.status_code == 200
            reg_data = r_reg.json()
            assert reg_data["total"] == 2
            assert {it["filename"] for it in reg_data["items"]} == {"zurich_1.jpg", "zurich_2.jpg"}


class TestMultiSceneVideoSearchAndCascade:
    def test_video_scene_indexing_search_hybrid_query_cancel_and_cleanup(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        vid_dir = tmp_path / "videos"
        vid_dir.mkdir()
        v1_path = str(vid_dir / "vacation.mp4")
        v2_path = str(vid_dir / "indoor.mp4")
        Path(v1_path).write_bytes(b"fake-mp4-1")
        Path(v2_path).write_bytes(b"fake-mp4-2")

        store = LibraryStore(tmp_path / "library.db")
        rid = store.add_root(str(vid_dir), label="Videos")["id"]
        store.upsert_items([
            {"canonical_path": v1_path, "root_id": rid, "filename": "vacation.mp4", "ext": ".mp4", "media_type": "video", "size": 5000},
            {"canonical_path": v2_path, "root_id": rid, "filename": "indoor.mp4", "ext": ".mp4", "media_type": "video", "size": 4000},
        ])
        id_by_name = {it["filename"]: it["id"] for it in store.query_items(limit=10)["items"]}
        vid1_id = id_by_name["vacation.mp4"]
        vid2_id = id_by_name["indoor.mp4"]

        # Cancel event pre-set -> exits immediately without indexing
        cancel_ev = threading.Event()
        cancel_ev.set()
        res_cancel = index_video_scenes_batch(
            store,
            [(vid1_id, v1_path)],
            cancel_event=cancel_ev,
            frame_sampler=lambda *_a: [(0.0, Image.new("RGB", (32, 32)))],
            embed_fn=lambda _im: np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32),
        )
        assert res_cancel["cancelled"] is True
        assert store.get_video_frame_count() == 0

        # Mocked multi-timestamp sampler & embedder:
        # vacation.mp4 has a sunset frame at 16.5s (red image -> [1,0,0,0]) and blue frame at 2.0s ([0,1,0,0])
        def _fake_sampler(vpath: str, _iv: float, _mf: int, _ce):
            if vpath.endswith("vacation.mp4"):
                return [
                    (2.0, Image.new("RGB", (32, 32), (20, 40, 220))),
                    (16.5, Image.new("RGB", (32, 32), (240, 60, 20))),
                ]
            return [(1.0, Image.new("RGB", (32, 32), (20, 220, 40)))]

        def _fake_embed(im: Image.Image) -> np.ndarray:
            r, g, b = im.getpixel((0, 0))
            if r > 200:
                return np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)  # sunset
            if b > 200:
                return np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
            return np.array([0.0, 0.0, 1.0, 0.0], dtype=np.float32)

        idx_res = index_video_scenes_batch(
            store,
            [(vid1_id, v1_path), (vid2_id, v2_path)],
            frame_sampler=_fake_sampler,
            embed_fn=_fake_embed,
        )
        assert idx_res["cancelled"] is False
        assert idx_res["frames_indexed"] == 3
        assert store.get_video_frame_count() == 3

        # search_video_frames returns vacation.mp4 with best matching timestamp 16.5s
        q_sunset = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        vhits = store.search_video_frames(q_sunset, top_k=10, min_sim=0.2)
        assert vid1_id in vhits
        assert vid2_id not in vhits
        best_score, best_ts = vhits[vid1_id]
        assert best_score > 0.95
        assert best_ts == pytest.approx(16.5, abs=0.05)

        # Hybrid GET /api/library/query?q=sunset&semantic=true&media_type=video
        class _FakeClipEncoder:
            def is_ready(self) -> bool:
                return True

            def encode_query(self, _text: str) -> np.ndarray:
                return q_sunset

            def close(self) -> None:
                pass

        monkeypatch.setattr(web_server, "ClipTextEncoder", _FakeClipEncoder)

        app = web_server.create_app()
        with TestClient(app) as client:
            client.app.state.ctx._library_store = store

            r_q = client.get(
                "/api/library/query",
                params={"q": "sunset", "semantic": "true", "media_type": "video"},
            )
            assert r_q.status_code == 200
            qdata = r_q.json()
            assert qdata["ok"] is True
            assert qdata["semantic_used"] is True
            assert qdata["total"] == 1
            assert qdata["items"][0]["filename"] == "vacation.mp4"
            assert qdata["items"][0]["matched_timestamp_sec"] == pytest.approx(16.5, abs=0.05)

        # delete_missing_for_root & remove_root clean up video_frames rows
        assert store.delete_missing_for_root(rid, seen_paths={v1_path}) == 1
        assert store.get_video_frame_count() == 2
        assert store.remove_root(rid) is True
        assert store.get_video_frame_count() == 0


class TestVideoFrameGrabAndSecurity:
    def test_grab_video_frame_collision_safe_mtime_and_exif(self, tmp_path):
        vid_path = tmp_path / "concert.mp4"
        vid_bytes = b"original-video-payload-never-modified"
        vid_path.write_bytes(vid_bytes)
        fixed_ts = 1715000000.0  # 2024-05-06
        os.utime(vid_path, (fixed_ts, fixed_ts))

        def _fake_decoder(_p: str, _ts: float) -> Image.Image:
            return Image.new("RGB", (320, 180), (210, 110, 50))

        # 85.0s -> 01m25s
        r1 = grab_video_frame_as_jpg(str(vid_path), timestamp_sec=85.0, frame_decoder=_fake_decoder)
        assert r1["filename"] == "concert_frame_01m25s.jpg"
        assert os.path.isfile(r1["saved_path"])
        assert abs(os.stat(r1["saved_path"]).st_mtime - fixed_ts) < 2.0

        with Image.open(r1["saved_path"]) as saved_im:
            assert saved_im.size == (320, 180)
            exif = saved_im.getexif()
            assert 36867 in exif and exif[36867].startswith("2024:05:06")

        # Second grab at same timestamp -> collision-safe `_2.jpg`
        r2 = grab_video_frame_as_jpg(str(vid_path), timestamp_sec=85.0, frame_decoder=_fake_decoder)
        assert r2["filename"] == "concert_frame_01m25s_2.jpg"
        assert os.path.isfile(r2["saved_path"])
        # Source video strictly untouched
        assert vid_path.read_bytes() == vid_bytes

    def test_post_video_grab_frame_endpoint_security_guards(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        allowed_dir = tmp_path / "allowed"
        prot_dir = tmp_path / "protected"
        outside_dir = tmp_path / "outside"
        allowed_dir.mkdir()
        prot_dir.mkdir()
        outside_dir.mkdir()

        v_ok = allowed_dir / "clip.mp4"
        v_prot = prot_dir / "master.mp4"
        v_out = outside_dir / "secret.mp4"
        v_ok.write_bytes(b"mp4-ok")
        v_prot.write_bytes(b"mp4-prot")
        v_out.write_bytes(b"mp4-out")

        monkeypatch.setattr(
            web_server,
            "grab_video_frame_as_jpg",
            lambda p, timestamp_sec=0.0: {
                "saved_path": str(allowed_dir / "clip_frame_00m10s.jpg"),
                "filename": "clip_frame_00m10s.jpg",
                "timestamp_sec": float(timestamp_sec),
                "width": 320,
                "height": 180,
            },
        )

        app = web_server.create_app()
        with TestClient(app) as client:
            ctx = client.app.state.ctx
            ctx.folders = [str(allowed_dir), str(prot_dir)]
            ctx.protected_folders = [str(prot_dir)]

            # 1. Out-of-scope -> 403
            assert client.post("/api/video/grab-frame", json={"path": str(v_out), "timestamp_sec": 10.0}).status_code == 403
            # 2. Protected folder -> 403
            assert client.post("/api/video/grab-frame", json={"path": str(v_prot), "timestamp_sec": 10.0}).status_code == 403
            # 3. Allowed folder -> 200
            r_ok = client.post("/api/video/grab-frame", json={"path": str(v_ok), "timestamp_sec": 10.0})
            assert r_ok.status_code == 200
            assert r_ok.json()["ok"] is True
            assert r_ok.json()["filename"] == "clip_frame_00m10s.jpg"


class TestLazyStartupUiAndZeroCdnHygiene:
    def test_video_search_import_does_not_eagerly_load_av_or_onnxruntime(self):
        code = (
            "import sys; "
            f"sys.path.insert(0, {PROJECT_ROOT!r}); "
            "import backend.video_search; "
            "assert 'av' not in sys.modules, 'av eagerly imported'; "
            "assert 'onnxruntime' not in sys.modules, 'onnxruntime eagerly imported'"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert proc.returncode == 0, f"Lazy import check failed:\n{proc.stderr}"

    def test_capabilities_ui_markers_zero_cdn_map_and_csp_hygiene(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        app = web_server.create_app()
        with TestClient(app) as client:
            r_cap = client.get("/api/capabilities")
            assert r_cap.status_code == 200
            caps = r_cap.json()
            assert caps["world_map"] is True
            assert caps["video_scene_search"] is True
            assert caps["video_frame_grab"] is True

            from config import APP_VERSION

            r_html = client.get("/")
            assert r_html.status_code == 200
            html = r_html.text
            assert f"v{APP_VERSION}" in html
            assert "9.2.1" not in html
            for dom_id in (
                "lib-view-switch",
                "btn-lib-view-map",
                "lib-map-wrap",
                "btn-lib-video-index",
                "lib-video-modal",
                "btn-lib-video-grab",
            ):
                assert f'id="{dom_id}"' in html, f"Missing expected v9.3.0 DOM ID #{dom_id}"

        web_ui_dir = Path(PROJECT_ROOT) / "web_ui"

        # Zero external CDN URLs in web_ui/map.js (only allowlisted ODbL copyright link permitted)
        map_js = web_ui_dir / "map.js"
        assert map_js.is_file(), "web_ui/map.js missing"
        map_text = map_js.read_text(encoding="utf-8").lower().replace("https://www.openstreetmap.org/copyright", "")
        assert "https://" not in map_text and "http://" not in map_text, (
            "External URL found in web_ui/map.js (must be 100% offline)"
        )

        # Static CSP & dialog hygiene across ALL web_ui/*.html and *.js
        html_files = sorted(web_ui_dir.glob("*.html"))
        js_files = sorted(web_ui_dir.glob("*.js"))
        for hf in html_files:
            txt = hf.read_text(encoding="utf-8")
            assert not _INLINE_SCRIPT_RE.search(txt), f"Inline <script> found in {hf.name}"
            assert "onerror=" not in txt.lower(), f"Inline onerror= found in {hf.name}"
        for jf in js_files:
            txt = jf.read_text(encoding="utf-8")
            assert "onerror=" not in txt.lower(), f"Inline onerror= found in {jf.name}"
            assert not _NATIVE_DIALOG_RE.search(txt), f"Forbidden native browser dialog in {jf.name}"
