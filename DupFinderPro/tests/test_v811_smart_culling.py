"""Unit & API tests for v8.11.0 Smart Photo Culling:
- face:v3 (eye-contact/gaze, head pose, mouth-open talking, wink, portrait framing)
- quality:v5 (exposure status classification, tilted-horizon detection)
- POST /api/culling/analyze-clutter (guards + results propagation)
- UI markers & CSP hygiene (zero inline onerror=).
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image, ImageDraw
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.face_culling import (
    DEFAULT_MOUTH_OPEN_THRESHOLD,
    FACE_CACHE_ALGO,
    classify_portrait_type,
    compute_gaze_and_pose,
    compute_is_wink,
    compute_mouth_open_ratio,
)
from backend.quality_utils import (
    QUALITY_CACHE_ALGO,
    classify_exposure_status,
    estimate_horizon_tilt,
)
from web_api import server as web_server


class TestFaceV3SmartCulling:
    def test_face_cache_algo_is_v3(self):
        assert FACE_CACHE_ALGO == "face:v3"

    def test_compute_gaze_and_pose_frontal_vs_profile(self):
        # Build synthetic 478-point landmarks
        def _make_pose_pts(nose_x: float, iris_shift_x: float) -> np.ndarray:
            pts = np.zeros((478, 2), dtype=np.float64)
            # Cheeks at x=40 (#234) and x=200 (#454) -> mid=120, half_span=80
            pts[234] = [40.0, 120.0]
            pts[454] = [200.0, 120.0]
            pts[1] = [nose_x, 125.0]
            # Right eye corners #33 (outer) .. #133 (inner) -> mid=80, width=30
            pts[33] = [65.0, 95.0]
            pts[133] = [95.0, 95.0]
            pts[468:473] = [80.0 + iris_shift_x, 95.0]
            # Left eye corners #362 (inner) .. #263 (outer) -> mid=160, width=30
            pts[362] = [145.0, 95.0]
            pts[263] = [175.0, 95.0]
            pts[473:478] = [160.0 + iris_shift_x, 95.0]
            return pts

        frontal = compute_gaze_and_pose(_make_pose_pts(nose_x=122.0, iris_shift_x=1.0))
        assert frontal["head_pose"] == "frontal"
        assert frontal["looking_at_camera"] is True
        assert frontal["looking_away"] is False
        assert frontal["gaze_score"] > 0.7

        profile = compute_gaze_and_pose(_make_pose_pts(nose_x=172.0, iris_shift_x=10.0))
        assert profile["head_pose"] == "profile"
        assert profile["looking_at_camera"] is False
        assert profile["looking_away"] is True
        assert profile["gaze_score"] < 0.35

    def test_compute_mouth_open_ratio_closed_vs_talking(self):
        pts_closed = np.zeros((478, 2), dtype=np.float64)
        pts_closed[61] = [90.0, 170.0]
        pts_closed[291] = [170.0, 170.0]  # mouth_w = 80
        pts_closed[13] = [130.0, 169.0]
        pts_closed[14] = [130.0, 172.0]  # gap = 3 -> ratio = 0.0375
        ratio_closed = compute_mouth_open_ratio(pts_closed)
        assert ratio_closed < DEFAULT_MOUTH_OPEN_THRESHOLD

        pts_open = pts_closed.copy()
        pts_open[13] = [130.0, 158.0]
        pts_open[14] = [130.0, 184.0]  # gap = 26 -> ratio = 0.325
        ratio_open = compute_mouth_open_ratio(pts_open)
        assert ratio_open >= DEFAULT_MOUTH_OPEN_THRESHOLD

    def test_compute_is_wink_asymmetric_vs_symmetric(self):
        # Single eye closed with clear EAR asymmetry (>= 0.06) -> wink
        assert compute_is_wink(left_ear=0.14, right_ear=0.31) is True
        assert compute_is_wink(left_ear=0.32, right_ear=0.15) is True
        # Both eyes closed -> blink, not wink
        assert compute_is_wink(left_ear=0.14, right_ear=0.15) is False
        # Both eyes open -> not wink
        assert compute_is_wink(left_ear=0.29, right_ear=0.30) is False
        # Missing/zero EAR -> False
        assert compute_is_wink(left_ear=0.0, right_ear=0.30) is False

    def test_classify_portrait_type(self):
        assert classify_portrait_type(0, 0.0) == ""
        assert classify_portrait_type(1, 0.16) == "closeup"
        assert classify_portrait_type(1, 0.04) == "single"
        assert classify_portrait_type(2, 0.18) == "group"
        assert classify_portrait_type(5, 0.03) == "group"


class TestQualityV5ExposureAndHorizon:
    def test_quality_cache_algo_is_v5(self):
        assert QUALITY_CACHE_ALGO == "quality:v5"

    def test_classify_exposure_status(self):
        balanced = np.full((128, 128), 128, dtype=np.uint8)
        assert classify_exposure_status(balanced) == "balanced"

        over = np.full((128, 128), 255, dtype=np.uint8)
        assert classify_exposure_status(over) == "overexposed"

        under = np.full((128, 128), 5, dtype=np.uint8)
        assert classify_exposure_status(under) == "underexposed"

        # Backlit: >8% bright (>=245) AND >30% dark (<=45)
        backlit = np.full((100, 100), 120, dtype=np.uint8)
        backlit[:15, :] = 250  # 15% bright sky
        backlit[55:, :] = 20   # 45% dark foreground silhouette
        assert classify_exposure_status(backlit) == "backlit"

    def test_estimate_horizon_tilt_4deg_vs_flat(self):
        def _make_horizon_img(angle_deg: float) -> np.ndarray:
            w, h = 400, 240
            im = Image.new("L", (w, h), 210)
            draw = ImageDraw.Draw(im)
            rad = math.radians(angle_deg)
            # Draw 3 parallel high-contrast horizontal bands tilted by `angle_deg`
            for y_mid in (90, 120, 150):
                dy = math.tan(rad) * (w * 0.5)
                y0 = int(round(y_mid - dy))
                y1 = int(round(y_mid + dy))
                draw.line([(0, y0), (w - 1, y1)], fill=20, width=4)
            return np.asarray(im, dtype=np.uint8)

        flat_tilt = estimate_horizon_tilt(_make_horizon_img(0.0))
        assert flat_tilt == 0.0

        tilted = estimate_horizon_tilt(_make_horizon_img(4.0))
        assert 2.5 <= tilted <= 5.5, f"Expected ~4.0 deg tilt, got {tilted}"


class TestClutterApiAndUiHygiene:
    def test_analyze_clutter_endpoint_guards_and_results_propagation(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
        monkeypatch.setattr(web_server, "PROFILES_DIR", str(tmp_path / "profiles"))
        monkeypatch.setattr(web_server, "VAULT_DIR", str(tmp_path / "vault"))
        monkeypatch.setattr(web_server, "EXPORTS_DIR", str(tmp_path / "exports"))

        photo_dir = tmp_path / "album"
        photo_dir.mkdir()
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()

        p_shot = photo_dir / "screenshot_1.jpg"
        p_clean = photo_dir / "landscape_1.jpg"
        p_out = outside_dir / "secret.jpg"
        Image.new("RGB", (128, 128), (240, 240, 240)).save(p_shot, format="JPEG")
        Image.new("RGB", (128, 128), (60, 140, 90)).save(p_clean, format="JPEG")
        Image.new("RGB", (128, 128), (200, 40, 40)).save(p_out, format="JPEG")

        app = web_server.create_app()
        with TestClient(app) as client:
            ctx = client.app.state.ctx
            ctx.folders = [str(photo_dir)]
            ctx.mode = "all_photos"
            st1 = os.stat(p_shot)
            st2 = os.stat(p_clean)
            ctx.duplicates = [
                {
                    "size": st1.st_size,
                    "is_all_photos": True,
                    "metas": [
                        {"path": str(p_shot), "size": st1.st_size, "mtime": st1.st_mtime, "mtime_ns": st1.st_mtime_ns},
                        {"path": str(p_clean), "size": st2.st_size, "mtime": st2.st_mtime, "mtime_ns": st2.st_mtime_ns},
                    ],
                    "similarity_scores": [100.0, 100.0],
                }
            ]

            # 1. CLIP not ready -> 400
            monkeypatch.setattr(web_server, "is_text_search_ready", lambda *_a, **_kw: False)
            r_400 = client.post("/api/culling/analyze-clutter", json={})
            assert r_400.status_code == 400

            # Enable mocked CLIP readiness
            monkeypatch.setattr(web_server, "is_text_search_ready", lambda *_a, **_kw: True)
            monkeypatch.setattr(web_server, "resolve_model_path", lambda *_a, **_kw: str(tmp_path / "clip.onnx"))

            # 2. Out-of-scope path -> 403
            r_403 = client.post("/api/culling/analyze-clutter", json={"paths": [str(p_out)]})
            assert r_403.status_code == 403

            # 3. Happy path with mocked detect_clutter_batch propagates into GET /api/results
            shot_nk = os.path.normcase(os.path.normpath(str(p_shot)))
            monkeypatch.setattr(
                web_server,
                "detect_clutter_batch",
                lambda paths, **kwargs: {
                    shot_nk: {"clutter_type": "screenshot", "clutter_confidence": 0.91},
                },
            )
            r_ok = client.post("/api/culling/analyze-clutter", json={})
            assert r_ok.status_code == 200
            body = r_ok.json()
            assert body["ok"] is True
            assert body["scanned_files"] == 2
            assert body["flagged_count"] == 1
            assert body["counts_by_type"] == {"screenshot": 1}

            r_res = client.get("/api/results")
            assert r_res.status_code == 200
            metas_by_name = {m["name"]: m for m in r_res.json()["sets"][0]["metas"]}
            assert metas_by_name["screenshot_1.jpg"]["clutter_type"] == "screenshot"
            assert metas_by_name["screenshot_1.jpg"]["clutter_confidence"] == pytest.approx(0.91)
            assert metas_by_name["landscape_1.jpg"]["clutter_type"] == ""

    def test_v811_ui_markers_and_csp_zero_inline_onerror(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "ui_v811.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        from config import APP_VERSION

        app = web_server.create_app()
        with TestClient(app) as client:
            r_html = client.get("/")
            assert r_html.status_code == 200
            html = r_html.text
            assert f"v{APP_VERSION}" in html
            for dom_id in (
                "chip-filter-eye-contact",
                "chip-filter-talking",
                "chip-filter-exposure",
                "chip-filter-tilted",
                "chip-filter-clutter",
                "btn-detect-clutter",
                "opt-smart-select-clutter",
                "opt-smart-select-bad-shots",
                "opt-smart-select-best-portraits",
            ):
                assert f'id="{dom_id}"' in html, f"Missing expected v8.11.0 UI marker #{dom_id}"

        # CSP hygiene: zero inline `onerror=` across web_ui/*
        web_ui_dir = Path(PROJECT_ROOT) / "web_ui"
        offenders: list[str] = []
        for path in [web_ui_dir / "index.html", *sorted(web_ui_dir.glob("*.js"))]:
            if "onerror=" in path.read_text(encoding="utf-8").lower():
                offenders.append(path.name)
        assert offenders == [], f"Forbidden inline onerror= found: {offenders}"

    def test_hybrid_keyword_search_people_and_xmp_tags(self, tmp_path, monkeypatch):
        import queue
        import os
        import threading
        from backend.scanner import DuplicateFinderBackend
        from backend.face_identity import PeopleStore
        from backend import xmp_writer

        photo_dir = tmp_path / "album"
        photo_dir.mkdir()
        p_emma_urlaub = photo_dir / "emma_urlaub.jpg"
        p_emma_auto = photo_dir / "emma_auto.jpg"
        p_lukas_urlaub = photo_dir / "lukas_urlaub.jpg"
        for p, col in (
            (p_emma_urlaub, (180, 120, 60)),
            (p_emma_auto, (80, 90, 190)),
            (p_lukas_urlaub, (90, 170, 90)),
        ):
            Image.new("RGB", (128, 128), col).save(p, format="JPEG")

        people_db = tmp_path / "hybrid_people.db"
        store = PeopleStore(str(people_db))
        v1 = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        v2 = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        store.save_clusters(
            [
                {
                    "person_id": "p_emma",
                    "name": "Emma",
                    "is_named": True,
                    "is_priority": True,
                    "centroid": v1,
                    "members": [
                        {"file_path": str(p_emma_urlaub), "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.95, "eye_sharpness": 200.0, "embedding": v1.tolist()},
                        {"file_path": str(p_emma_auto), "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.94, "eye_sharpness": 190.0, "embedding": v1.tolist()},
                    ],
                },
                {
                    "person_id": "p_lukas",
                    "name": "Lukas",
                    "is_named": True,
                    "is_priority": False,
                    "centroid": v2,
                    "members": [
                        {"file_path": str(p_lukas_urlaub), "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.93, "eye_sharpness": 180.0, "embedding": v2.tolist()},
                    ],
                },
            ]
        )

        # Mock XMP tags per file & disable CLIP so we test pure People + XMP hybrid matching
        tag_map = {
            os.path.normcase(os.path.normpath(str(p_emma_urlaub))): ["dupfinder|Urlaub", "Hochzeit"],
            os.path.normcase(os.path.normpath(str(p_emma_auto))): ["dupfinder|Urlaub", "Auto"],
            os.path.normcase(os.path.normpath(str(p_lukas_urlaub))): ["dupfinder|Urlaub"],
        }
        monkeypatch.setattr(
            xmp_writer,
            "read_xmp_tags",
            lambda p, use_cache=True, **kw: tag_map.get(os.path.normcase(os.path.normpath(p)), []),
        )
        import backend.scanner as sc_mod
        monkeypatch.setattr(sc_mod, "resolve_model_path", lambda _name: None)

        # 1. Pure People query ("Emma") -> returns both Emma photos at 100%, no CLIP needed
        b1 = DuplicateFinderBackend(queue.Queue(), threading.Event())
        res1 = b1.find_by_keywords("Emma", [str(photo_dir)], people_db_path=str(people_db))
        assert len(res1) == 1
        paths1 = {os.path.normpath(m["path"]) for m in res1[0]["metas"]}
        assert paths1 == {os.path.normpath(str(p_emma_urlaub)), os.path.normpath(str(p_emma_auto))}
        assert "People" in (b1.keyword_search_info or {}).get("search_sources", [])

        # 2. Compound People + XMP positive + XMP negative ("Emma +Urlaub -Auto")
        b2 = DuplicateFinderBackend(queue.Queue(), threading.Event())
        res2 = b2.find_by_keywords("Emma +Urlaub -Auto", [str(photo_dir)], people_db_path=str(people_db))
        assert len(res2) == 1
        paths2 = [os.path.normpath(m["path"]) for m in res2[0]["metas"]]
        assert paths2 == [os.path.normpath(str(p_emma_urlaub))]
        assert "People" in (b2.keyword_search_info or {}).get("search_sources", [])
        assert "XMP Tags" in (b2.keyword_search_info or {}).get("search_sources", [])

        # 3. Pure XMP Tag query ("Hochzeit") -> finds tagged photo without CLIP
        b3 = DuplicateFinderBackend(queue.Queue(), threading.Event())
        res3 = b3.find_by_keywords("Hochzeit", [str(photo_dir)], people_db_path=str(people_db))
        assert len(res3) == 1
        assert [os.path.normpath(m["path"]) for m in res3[0]["metas"]] == [os.path.normpath(str(p_emma_urlaub))]

    def test_smart_highlights_v2_prefers_eye_contact_smile_and_excludes_clutter(self):
        from backend.highlight_picker import select_highlights_mmr

        candidates = [
            {
                "path": "C:/shoot/great_portrait.jpg",
                "quality_score": 78.0,
                "sharpness": 320.0,
                "any_eyes_closed": False,
                "any_looking_at_camera": True,
                "any_smiling": True,
                "any_mouth_open": False,
                "is_tilted_horizon": False,
                "exposure_status": "balanced",
                "clutter_type": "",
            },
            {
                "path": "C:/shoot/talking_tilted.jpg",
                "quality_score": 80.0,
                "sharpness": 330.0,
                "any_eyes_closed": False,
                "any_looking_at_camera": False,
                "any_smiling": False,
                "any_mouth_open": True,
                "is_tilted_horizon": True,
                "exposure_status": "overexposed",
                "clutter_type": "",
            },
            {
                "path": "C:/shoot/screenshot.jpg",
                "quality_score": 95.0,
                "sharpness": 600.0,
                "any_eyes_closed": False,
                "clutter_type": "screenshot",
            },
        ]
        embs = np.array(
            [
                [1.0, 0.0, 0.0, 0.0],
                [0.0, 1.0, 0.0, 0.0],
                [0.0, 0.0, 1.0, 0.0],
            ],
            dtype=np.float32,
        )
        picked = select_highlights_mmr(candidates, embs, count=2, diversity=0.5)
        picked_paths = [p["path"] for p in picked]
        # Screenshot clutter must be excluded even with Q95
        assert "C:/shoot/screenshot.jpg" not in picked_paths
        # Great portrait with Smile & Eye Contact beats talking/tilted/overexposed
        assert picked_paths[0] == "C:/shoot/great_portrait.jpg"
        assert "Smile & Eye Contact" in picked[0].get("pick_reason", "")

    def test_auto_tagger_deterministic_face_v3_expression_and_gaze_tags(self, tmp_path, monkeypatch):
        import json
        from backend import auto_tagger as at_mod
        from backend.tag_bank import get_tag_label

        img_p = tmp_path / "portrait_smile.jpg"
        Image.new("RGB", (128, 128), (180, 120, 90)).save(img_p, format="JPEG")
        st = img_p.stat()

        monkeypatch.setattr(
            at_mod,
            "_read_cached_face_summary",
            lambda _p, _s, _m: {
                "face_count": 1,
                "portrait_type": "closeup",
                "any_smiling": True,
                "any_looking_at_camera": True,
                "any_eyes_closed": False,
            },
        )
        slugs = at_mod.extract_deterministic_tags(str(img_p), size=st.st_size, mtime_ns=st.st_mtime_ns)
        assert "portrait" in slugs
        assert "closeup" in slugs
        assert "smiling" in slugs
        assert "eye-contact" in slugs
        assert get_tag_label("smiling", "de") == "Lächelnd"
        assert get_tag_label("eye-contact", "de") == "Blickkontakt"
        assert get_tag_label("closeup", "de") == "Nahaufnahme"

    def test_extended_hybrid_keyword_search_prefix_gear_year_expression_clutter(self, tmp_path, monkeypatch):
        import json
        import os
        import queue
        import threading
        from backend.scanner import DuplicateFinderBackend
        from backend.face_identity import PeopleStore
        from backend.hashing_utils import HashCache
        from backend.face_culling import FACE_CACHE_ALGO
        from backend.quality_utils import EXIF_CACHE_ALGO
        import backend.scanner as sc_mod

        photo_dir = tmp_path / "album"
        photo_dir.mkdir()
        p_chri_smile = photo_dir / "chri_smile.jpg"
        p_unnamed = photo_dir / "unnamed.jpg"
        p_screen = photo_dir / "screen.jpg"
        for p, col in ((p_chri_smile, (180, 120, 90)), (p_unnamed, (80, 90, 140)), (p_screen, (220, 220, 220))):
            Image.new("RGB", (128, 128), col).save(p, format="JPEG")

        people_db = tmp_path / "ext_people.db"
        store = PeopleStore(str(people_db))
        v1 = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        v2 = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        store.save_clusters(
            [
                {
                    "person_id": "p_chri",
                    "name": "Christian",
                    "is_named": True,
                    "is_priority": True,
                    "centroid": v1,
                    "members": [
                        {"file_path": str(p_chri_smile), "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.96, "eye_sharpness": 220.0, "embedding": v1.tolist()},
                    ],
                },
                {
                    "person_id": "p_u2",
                    "name": "Person 2",
                    "is_named": False,
                    "is_priority": False,
                    "centroid": v2,
                    "members": [
                        {"file_path": str(p_unnamed), "face_index": 1, "bbox": [0.2, 0.2, 0.3, 0.3], "conf": 0.90, "eye_sharpness": 180.0, "embedding": v2.tolist()},
                    ],
                },
            ]
        )

        # Seed isolated HashCache with exif:v1 and face:v3
        hc = HashCache(db_path=str(tmp_path / "hc.db"))
        st_c = os.stat(p_chri_smile)
        st_u = os.stat(p_unnamed)
        hc.set_many(
            [
                (str(p_chri_smile), st_c.st_size, st_c.st_mtime_ns, EXIF_CACHE_ALGO, json.dumps({"camera_make": "Nikon", "camera_model": "Nikon Z6 II", "lens_model": "NIKKOR Z 50mm f/1.8 S", "capture_year": 2025, "focal_length_35mm": 50, "fnumber": 1.8, "iso": 1600})),
                (str(p_unnamed), st_u.st_size, st_u.st_mtime_ns, EXIF_CACHE_ALGO, json.dumps({"camera_make": "Canon", "camera_model": "EOS R6", "lens_model": "RF 35mm F1.8", "capture_year": 2023, "focal_length_35mm": 35, "fnumber": 4.0, "iso": 200})),
                (str(p_chri_smile), st_c.st_size, st_c.st_mtime_ns, FACE_CACHE_ALGO, json.dumps({"face_count": 1, "any_smiling": True, "any_looking_at_camera": True, "any_eyes_closed": False})),
                (str(p_unnamed), st_u.st_size, st_u.st_mtime_ns, FACE_CACHE_ALGO, json.dumps({"face_count": 1, "any_smiling": False, "any_looking_at_camera": False, "any_eyes_closed": False})),
            ]
        )
        monkeypatch.setattr(sc_mod, "get_hash_cache", lambda: hc)
        monkeypatch.setattr(sc_mod, "resolve_model_path", lambda _name: None)

        try:
            # 1. Prefix person search ("chri") resolves to Christian and NEVER includes Person 2
            b1 = DuplicateFinderBackend(queue.Queue(), threading.Event())
            r1 = b1.find_by_keywords("chri", [str(photo_dir)], people_db_path=str(people_db))
            assert len(r1) == 1
            assert [os.path.normpath(m["path"]) for m in r1[0]["metas"]] == [os.path.normpath(str(p_chri_smile))]

            # 2. Compound Person + Expression ("Christian +Lächeln")
            b2 = DuplicateFinderBackend(queue.Queue(), threading.Event())
            r2 = b2.find_by_keywords("Christian +Lächeln", [str(photo_dir)], people_db_path=str(people_db))
            assert [os.path.normpath(m["path"]) for m in r2[0]["metas"]] == [os.path.normpath(str(p_chri_smile))]
            assert "Face AI" in (b2.keyword_search_info or {}).get("search_sources", [])

            # 3. Gear + Year ("Nikon +50mm +2025")
            b3 = DuplicateFinderBackend(queue.Queue(), threading.Event())
            r3 = b3.find_by_keywords("Nikon +50mm +2025", [str(photo_dir)], people_db_path=str(people_db))
            assert [os.path.normpath(m["path"]) for m in r3[0]["metas"]] == [os.path.normpath(str(p_chri_smile))]
            assert "EXIF" in (b3.keyword_search_info or {}).get("search_sources", [])

            # 4. Clutter ("Screenshot")
            clutter_map = {os.path.normcase(os.path.normpath(str(p_screen))): {"clutter_type": "screenshot", "clutter_confidence": 0.34}}
            b4 = DuplicateFinderBackend(queue.Queue(), threading.Event())
            r4 = b4.find_by_keywords("Screenshot", [str(photo_dir)], people_db_path=str(people_db), clutter_flags=clutter_map)
            assert [os.path.normpath(m["path"]) for m in r4[0]["metas"]] == [os.path.normpath(str(p_screen))]
            assert "Clutter" in (b4.keyword_search_info or {}).get("search_sources", [])

            # 5. Joined synonym "eyecontact" + EXIF numeric range "<50mm", "f<2.8", "iso>800"
            b5 = DuplicateFinderBackend(queue.Queue(), threading.Event())
            r5 = b5.find_by_keywords("eyecontact, f<2.8, iso>800", [str(photo_dir)], people_db_path=str(people_db))
            assert [os.path.normpath(m["path"]) for m in r5[0]["metas"]] == [os.path.normpath(str(p_chri_smile))]

            b6 = DuplicateFinderBackend(queue.Queue(), threading.Event())
            r6 = b6.find_by_keywords("<50mm", [str(photo_dir)], people_db_path=str(people_db))
            assert [os.path.normpath(m["path"]) for m in r6[0]["metas"]] == [os.path.normpath(str(p_unnamed))]
        finally:
            hc.close()
