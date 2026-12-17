"""Unit & integration tests for DupFinder Pro v8.4.0 / v8.5.0 Face & Eye-Focus Culling ONNX."""

import json
import os
import threading
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFilter

import backend.ai_embeddings as ai_mod
import backend.catalog_bridge as catalog_mod
import backend.commands as commands_mod
import backend.face_culling as fc_mod
import backend.hashing_utils as hashing_mod
import backend.lightroom_bridge as lr_mod
import backend.text_search as text_mod
import config as config_mod
import web_api.server as server_mod
from backend.face_culling import (
    FACE_CACHE_ALGO,
    LANDMARK_MODEL_NAME,
    YUNET_MODEL_NAME,
    FaceMetrics,
    analyze_faces,
    analyze_faces_batch,
    apply_blink_threshold_to_face_dict,
    compute_ear,
    compute_eye_sharpness,
    get_face_culling_status,
)
from backend.hashing_utils import get_hash_cache
from utils.helpers import win_long_path
from web_api.ranking import choose_best_index, flag_blink_metas, flag_eye_focus_metas
from web_api.server import create_app


class TestFaceCullingMathAndSharpness:
    def test_compute_ear_open_and_closed_eyes(self):
        # Canonical order: [outer, top1, top2, inner, bot2, bot1]
        # Open eye: horizontal = 10.0, vertical pairs = 3.5 each -> EAR = (3.5 + 3.5) / 20.0 = 0.35
        open_pts = np.array(
            [
                [0.0, 0.0],
                [3.0, 1.75],
                [7.0, 1.75],
                [10.0, 0.0],
                [7.0, -1.75],
                [3.0, -1.75],
            ],
            dtype=np.float32,
        )
        ear_open = compute_ear(open_pts)
        assert 0.30 <= ear_open <= 0.40
        assert ear_open == pytest.approx(0.35, abs=1e-4)

        # Closed / blinking eye: horizontal = 10.0, vertical pairs = 1.0 each -> EAR = 2.0 / 20.0 = 0.10
        closed_pts = np.array(
            [
                [0.0, 0.0],
                [3.0, 0.5],
                [7.0, 0.5],
                [10.0, 0.0],
                [7.0, -0.5],
                [3.0, -0.5],
            ],
            dtype=np.float32,
        )
        ear_closed = compute_ear(closed_pts)
        assert 0.08 <= ear_closed <= 0.15
        assert ear_closed == pytest.approx(0.10, abs=1e-4)
        assert ear_open > ear_closed

        # Degenerate / malformed arrays safely return 0.0
        assert compute_ear(np.zeros((3, 2), dtype=np.float32)) == 0.0
        assert compute_ear(np.zeros((6,), dtype=np.float32)) == 0.0

    def test_compute_eye_sharpness_checkerboard_vs_blurred(self):
        # High-resolution 512x512 RGB image with crisp checkerboard around the left eye
        sharp_img = Image.new("RGB", (512, 512), color=(128, 128, 128))
        draw = ImageDraw.Draw(sharp_img)
        left_eye = (180.0, 220.0)
        right_eye = (332.0, 220.0)

        # Paint high-contrast 4x4 px checkerboard patch centered on left eye
        cell = 4
        for y in range(160, 280, cell):
            for x in range(120, 240, cell):
                is_dark = ((x // cell) + (y // cell)) % 2 == 0
                color = (10, 10, 10) if is_dark else (245, 245, 245)
                draw.rectangle([x, y, x + cell - 1, y + cell - 1], fill=color)

        blurry_img = sharp_img.filter(ImageFilter.GaussianBlur(radius=8.0))

        sharp_val = compute_eye_sharpness(sharp_img, left_eye, right_eye)
        blurry_val = compute_eye_sharpness(blurry_img, left_eye, right_eye)

        assert sharp_val > 100.0
        assert blurry_val < sharp_val * 0.1
        assert sharp_val > blurry_val * 10.0


class TestFaceCullingPipelineAndCache:
    def test_analyze_faces_no_face_smoke_and_cache(self, tmp_path: Path):
        img_path = tmp_path / "landscape_no_faces.jpg"
        img = Image.new("RGB", (640, 480), color=(90, 140, 200))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 300, 640, 480], fill=(40, 120, 50))
        img.save(img_path, format="JPEG", quality=92)

        status = get_face_culling_status()
        if not status["ready"]:
            pytest.skip("Face culling ONNX models not installed")
        assert status["ready"] is True

        metrics = analyze_faces(str(img_path), blink_ear_threshold=0.20, use_cache=True)
        assert metrics.face_count == 0
        assert metrics.primary_eye_sharpness == 0.0
        assert metrics.any_eyes_closed is False
        assert metrics.all_eyes_closed is False
        assert metrics.faces == []

        # Verify result was cached in HashCache under algo="face:v1"
        st = os.stat(img_path)
        cache = get_hash_cache()
        cached_raw = cache.get(str(img_path), st.st_size, st.st_mtime_ns, FACE_CACHE_ALGO)
        assert cached_raw is not None
        cached_dict = json.loads(cached_raw)
        assert cached_dict["face_count"] == 0
        assert cached_dict["faces"] == []

        # Second call hits cache cleanly
        metrics_cached = analyze_faces(str(img_path), blink_ear_threshold=0.20, use_cache=True)
        assert metrics_cached.face_count == 0

    def test_analyze_faces_batch_cache_hits_and_cancel_event(self, tmp_path: Path, monkeypatch):
        if not get_face_culling_status()["ready"]:
            pytest.skip("Face culling ONNX models not installed")
        paths: list[str] = []
        for idx in range(3):
            p = tmp_path / f"batch_landscape_{idx}.jpg"
            img = Image.new("RGB", (320, 240), color=(70 + idx * 20, 130, 190))
            draw = ImageDraw.Draw(img)
            draw.rectangle([0, 140, 320, 240], fill=(35, 110 + idx * 10, 50))
            img.save(p, format="JPEG", quality=90)
            paths.append(str(p))

        real_decode = fc_mod._decode_rgb_image
        decode_calls: list[str] = []

        def _spy_decode(fp: str):
            decode_calls.append(fp)
            return real_decode(fp)

        monkeypatch.setattr(fc_mod, "_decode_rgb_image", _spy_decode)

        # 1. First batch run: all cache misses -> decodes each image once
        progress_events: list[tuple[int, int]] = []
        res_first = analyze_faces_batch(
            paths,
            blink_ear_threshold=0.20,
            max_workers=2,
            use_cache=True,
            chunk_size=2,
            progress_callback=lambda done, total: progress_events.append((done, total)),
        )
        assert set(res_first.keys()) == set(paths)
        assert all(isinstance(v, FaceMetrics) and v.face_count == 0 for v in res_first.values())
        assert len(decode_calls) == 3
        assert progress_events[-1] == (3, 3)

        # 2. Second batch run: all cache hits -> zero additional decodes
        res_second = analyze_faces_batch(
            paths,
            blink_ear_threshold=0.20,
            max_workers=2,
            use_cache=True,
        )
        assert set(res_second.keys()) == set(paths)
        assert all(isinstance(v, FaceMetrics) and v.face_count == 0 for v in res_second.values())
        assert len(decode_calls) == 3

        # 3. Already-set cancel_event aborts immediately with no decodes
        cancel_ev = threading.Event()
        cancel_ev.set()
        res_cancelled = analyze_faces_batch(
            paths,
            blink_ear_threshold=0.20,
            max_workers=2,
            cancel_event=cancel_ev,
            use_cache=False,
        )
        assert res_cancelled == {}
        assert len(decode_calls) == 3

    def test_win_long_path_integration_smoke(self, tmp_path: Path):
        if not get_face_culling_status()["ready"]:
            pytest.skip("Face culling ONNX models not installed")
        assert hashing_mod.win_long_path is win_long_path
        assert fc_mod.win_long_path is win_long_path

        img_path = tmp_path / "normal_path_photo.jpg"
        img = Image.new("RGB", (256, 256), color=(110, 150, 210))
        img.save(img_path, format="JPEG", quality=92)
        orig_path = str(img_path)

        # Normal path stays unchanged and hashing + face analysis succeed
        fp_full, file_hash = hashing_mod.hash_full_file(orig_path, "xxHash", use_cache=True)
        fp_perc, img_hash = hashing_mod.perceptual_hash_image(orig_path, "dHash", use_cache=True)
        metrics = analyze_faces(orig_path, blink_ear_threshold=0.20, use_cache=True)

        assert fp_full == orig_path
        assert fp_perc == orig_path
        assert isinstance(file_hash, str) and len(file_hash) > 0
        assert img_hash is not None
        assert isinstance(metrics, FaceMetrics)
        assert metrics.face_count == 0

        # Cache keys remain the original path without Windows extended-length \\?\ prefix
        st = os.stat(img_path)
        cache = get_hash_cache()
        assert cache.get(orig_path, st.st_size, st.st_mtime_ns, "full:xxHash") == file_hash
        assert cache.get(orig_path, st.st_size, st.st_mtime_ns, "perceptual:dHash") is not None
        assert cache.get(orig_path, st.st_size, st.st_mtime_ns, FACE_CACHE_ALGO) is not None
        assert cache._conn is not None
        stored_paths = [
            row[0] for row in cache._conn.execute("SELECT DISTINCT path FROM file_hashes").fetchall()
        ]
        assert orig_path in stored_paths
        assert all(not p.startswith("\\\\?\\") for p in stored_paths)

    def test_apply_blink_threshold_dynamic_reevaluation(self):
        raw_meta = {
            "face_count": 2,
            "primary_eye_sharpness": 420.5,
            "any_eyes_closed": False,
            "all_eyes_closed": False,
            "faces": [
                {
                    "x": 0.2,
                    "y": 0.2,
                    "w": 0.3,
                    "h": 0.3,
                    "conf": 0.95,
                    "left_eye": [0.3, 0.3],
                    "right_eye": [0.4, 0.3],
                    "ear": 0.19,
                    "eye_sharpness": 420.5,
                    "eyes_closed": False,
                },
                {
                    "x": 0.6,
                    "y": 0.25,
                    "w": 0.2,
                    "h": 0.2,
                    "conf": 0.91,
                    "left_eye": [0.65, 0.32],
                    "right_eye": [0.75, 0.32],
                    "ear": 0.31,
                    "eye_sharpness": 310.0,
                    "eyes_closed": False,
                },
            ],
        }

        # At threshold 0.15: both faces (0.19 and 0.31) are open
        low_thresh = apply_blink_threshold_to_face_dict(raw_meta, blink_ear_threshold=0.15)
        assert low_thresh["face_count"] == 2
        assert low_thresh["any_eyes_closed"] is False
        assert low_thresh["all_eyes_closed"] is False
        assert [f["eyes_closed"] for f in low_thresh["faces"]] == [False, False]

        # At threshold 0.25: primary face (0.19) blinks, secondary face (0.31) remains open
        high_thresh = apply_blink_threshold_to_face_dict(raw_meta, blink_ear_threshold=0.25)
        assert high_thresh["face_count"] == 2
        assert high_thresh["any_eyes_closed"] is True
        assert high_thresh["all_eyes_closed"] is False
        assert [f["eyes_closed"] for f in high_thresh["faces"]] == [True, False]

        # At threshold 0.35: both faces are flagged closed
        very_high = apply_blink_threshold_to_face_dict(raw_meta, blink_ear_threshold=0.35)
        assert very_high["any_eyes_closed"] is True
        assert very_high["all_eyes_closed"] is True
        assert [f["eyes_closed"] for f in very_high["faces"]] == [True, True]


class TestFaceModelsCatalogAndDropdownExclusion:
    def test_face_models_excluded_from_visual_similarity_dropdown(self, tmp_path: Path):
        # 1. Verify against actual project models directory
        real_names = {m["name"] for m in ai_mod.list_available_models()}
        assert YUNET_MODEL_NAME not in real_names
        assert LANDMARK_MODEL_NAME not in real_names

        # 2. Verify against isolated temp dir containing both face models + a vision model
        (tmp_path / YUNET_MODEL_NAME).write_bytes(b"dummy-yunet")
        (tmp_path / LANDMARK_MODEL_NAME).write_bytes(b"dummy-landmark")
        (tmp_path / "mobilenetv2-12.onnx").write_bytes(b"dummy-vision")

        isolated_names = {m["name"] for m in ai_mod.list_available_models(str(tmp_path))}
        assert "mobilenetv2-12.onnx" in isolated_names
        assert YUNET_MODEL_NAME not in isolated_names
        assert LANDMARK_MODEL_NAME not in isolated_names

    def test_model_catalog_contains_face_culling_entry(self):
        catalog = text_mod.get_model_catalog()
        face_entries = [entry for entry in catalog if entry["id"] == "face-culling-onnx"]
        assert len(face_entries) == 1
        entry = face_entries[0]
        assert entry["kind"] == "face"
        assert YUNET_MODEL_NAME in entry["files"]
        assert LANDMARK_MODEL_NAME in entry["files"]


class TestFaceCullingRankingAndFlags:
    def test_open_portrait_beats_blinked_photo_with_higher_quality_score(self):
        metas = [
            {
                "name": "burst_01_blink.jpg",
                "quality_score": 88.5,
                "face_count": 1,
                "any_eyes_closed": True,
                "primary_eye_sharpness": 500.0,
                "resolution": (4000, 3000),
                "size": 5_000_000,
                "mtime": 1000.0,
            },
            {
                "name": "burst_02_open.jpg",
                "quality_score": 85.0,
                "face_count": 1,
                "any_eyes_closed": False,
                "primary_eye_sharpness": 420.0,
                "resolution": (4000, 3000),
                "size": 4_900_000,
                "mtime": 1001.0,
            },
        ]
        best_idx = choose_best_index(metas, mode="similar")
        assert best_idx == 1
        assert flag_blink_metas(metas, best_idx) == [True, False]
        assert flag_eye_focus_metas(metas, best_idx) == [False, True]

    def test_sharper_eye_wins_between_two_open_portraits(self):
        metas = [
            {
                "name": "portrait_soft_eyes.jpg",
                "quality_score": 90.0,
                "face_count": 1,
                "any_eyes_closed": False,
                "primary_eye_sharpness": 180.0,
                "resolution": (4000, 3000),
                "size": 5_200_000,
                "mtime": 1000.0,
            },
            {
                "name": "portrait_crisp_eyes.jpg",
                "quality_score": 84.0,
                "face_count": 1,
                "any_eyes_closed": False,
                "primary_eye_sharpness": 640.0,
                "resolution": (4000, 3000),
                "size": 4_800_000,
                "mtime": 1001.0,
            },
        ]
        best_idx = choose_best_index(metas, mode="similar")
        assert best_idx == 1
        assert flag_blink_metas(metas, best_idx) == [False, False]
        assert flag_eye_focus_metas(metas, best_idx) == [False, True]

    @pytest.mark.parametrize(
        "protection_fields",
        [
            {"lr_rating": 5},
            {"lr_pick": 1},
            {"is_published": True},
        ],
    )
    def test_catalog_protection_still_overrides_face_culling(self, protection_fields):
        protected_blinked = {
            "name": "catalog_keeper.jpg",
            "quality_score": 80.0,
            "face_count": 1,
            "any_eyes_closed": True,
            "primary_eye_sharpness": 120.0,
            "resolution": (4000, 3000),
            "size": 4_500_000,
            "mtime": 1000.0,
            **protection_fields,
        }
        unrated_open_sharp = {
            "name": "unrated_sharp.jpg",
            "quality_score": 92.0,
            "face_count": 1,
            "any_eyes_closed": False,
            "primary_eye_sharpness": 750.0,
            "resolution": (4000, 3000),
            "size": 5_000_000,
            "mtime": 1001.0,
        }
        metas = [protected_blinked, unrated_open_sharp]
        best_idx = choose_best_index(metas, mode="similar")
        assert best_idx == 0

    def test_sleeping_series_protection_does_not_flag_blinks(self):
        metas = [
            {
                "name": "baby_sleep_01.jpg",
                "quality_score": 88.0,
                "face_count": 1,
                "any_eyes_closed": True,
                "primary_eye_sharpness": 310.0,
                "resolution": (4000, 3000),
                "size": 4_500_000,
                "mtime": 1000.0,
            },
            {
                "name": "baby_sleep_02.jpg",
                "quality_score": 82.0,
                "face_count": 1,
                "any_eyes_closed": True,
                "primary_eye_sharpness": 240.0,
                "resolution": (4000, 3000),
                "size": 4_300_000,
                "mtime": 1001.0,
            },
            {
                "name": "baby_sleep_03.jpg",
                "quality_score": 79.0,
                "face_count": 1,
                "any_eyes_closed": True,
                "primary_eye_sharpness": 190.0,
                "resolution": (4000, 3000),
                "size": 4_100_000,
                "mtime": 1002.0,
            },
        ]
        best_idx = choose_best_index(metas, mode="similar")
        blink_flags = flag_blink_metas(metas, best_idx)
        assert len(blink_flags) == 3
        assert all(not b for b in blink_flags)

        # No open-eyed portrait exists, so eye-focus flag is also False for all
        eye_focus_flags = flag_eye_focus_metas(metas, best_idx)
        assert eye_focus_flags == [False, False, False]

    def test_flag_eye_focus_marks_sharpest_open_portrait_only(self):
        metas = [
            {
                "name": "blink_super_sharp.jpg",
                "face_count": 1,
                "any_eyes_closed": True,
                "primary_eye_sharpness": 999.0,
            },
            {
                "name": "open_medium.jpg",
                "face_count": 1,
                "any_eyes_closed": False,
                "primary_eye_sharpness": 320.0,
            },
            {
                "name": "open_sharpest.jpg",
                "face_count": 1,
                "any_eyes_closed": False,
                "primary_eye_sharpness": 580.0,
            },
            {
                "name": "no_face.jpg",
                "face_count": 0,
                "any_eyes_closed": False,
                "primary_eye_sharpness": 0.0,
            },
        ]
        flags = flag_eye_focus_metas(metas, best_idx=2)
        assert flags == [False, False, True, False]


class TestFaceCullingSettingsApi:
    def test_patch_settings_face_culling_persistence_and_validation(self, tmp_path, monkeypatch):
        settings_file = tmp_path / "settings.json"
        vault_dir = tmp_path / "vault"
        vault_meta = vault_dir / "metadata.json"

        monkeypatch.setattr(server_mod, "SETTINGS_FILE", str(settings_file))
        monkeypatch.setattr(config_mod, "SETTINGS_FILE", str(settings_file))
        monkeypatch.setattr(server_mod, "VAULT_DIR", str(vault_dir))
        monkeypatch.setattr(server_mod, "VAULT_METADATA", str(vault_meta))
        monkeypatch.setattr(commands_mod, "VAULT_DIR", str(vault_dir))
        monkeypatch.setattr(commands_mod, "VAULT_METADATA", str(vault_meta))
        monkeypatch.setattr(server_mod, "EXPORTS_DIR", str(tmp_path / "exports"))
        monkeypatch.setattr(server_mod, "PROFILES_DIR", str(tmp_path / "profiles"))
        monkeypatch.setattr(server_mod, "SESSIONS_DIR", str(tmp_path / "sessions"))
        monkeypatch.setattr(server_mod, "LAST_SESSION_FILE", str(tmp_path / "sessions" / "last_session.json"))
        monkeypatch.setattr(config_mod, "INSTANCE_LOCK_FILE", str(tmp_path / "instance.json"))
        monkeypatch.setattr(server_mod, "LOG_FILE", str(tmp_path / "app.log"))
        monkeypatch.setattr(config_mod, "LOG_FILE", str(tmp_path / "app.log"))
        monkeypatch.setattr(lr_mod, "LIGHTROOM_REJECTS_FILE", str(tmp_path / "lr_rejects.json"))
        monkeypatch.setattr(catalog_mod, "LIGHTROOM_REJECTS_FILE", str(tmp_path / "lr_rejects.json"))

        app = create_app()
        with TestClient(app) as client:
            # Valid update -> 200 and persisted
            r_ok = client.patch(
                "/api/settings",
                json={"face_culling_enabled": True, "blink_ear_threshold": 0.24},
            )
            assert r_ok.status_code == 200
            data = r_ok.json()
            assert data["face_culling_enabled"] is True
            assert data["blink_ear_threshold"] == pytest.approx(0.24, abs=1e-4)

            assert settings_file.is_file()
            saved_on_disk = json.loads(settings_file.read_text(encoding="utf-8"))
            assert saved_on_disk["face_culling_enabled"] is True
            assert saved_on_disk["blink_ear_threshold"] == pytest.approx(0.24, abs=1e-4)

            # Out-of-range thresholds -> 400
            r_too_high = client.patch("/api/settings", json={"blink_ear_threshold": 0.50})
            assert r_too_high.status_code == 400

            r_too_low = client.patch("/api/settings", json={"blink_ear_threshold": 0.05})
            assert r_too_low.status_code == 400

        # Fresh app reloads persisted values from disk
        fresh_app = create_app()
        with TestClient(fresh_app) as fresh_client:
            reloaded = fresh_client.get("/api/settings").json()
            assert reloaded["face_culling_enabled"] is True
            assert reloaded["blink_ear_threshold"] == pytest.approx(0.24, abs=1e-4)
