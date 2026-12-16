"""Unit tests for v8.10.0 Phase B: SFace registration, 5-point Umeyama alignment,
Greedy Centroid-Linkage clustering, and SQLite WAL PeopleStore."""

from __future__ import annotations

import math
import os
import sys

import numpy as np
from PIL import Image
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.ai_embeddings import list_available_models
from backend.face_culling import FaceBox
from backend.face_identity import (
    DEFAULT_FACE_CLUSTER_THRESHOLD,
    SFACE_MODEL_FILENAME,
    PeopleStore,
    align_face_112,
    cluster_face_embeddings,
    estimate_similarity_transform_2d,
)
from backend.text_search import MODEL_CATALOG


class TestSFaceRegistrationAndKps5:
    def test_sface_registered_in_model_catalog_and_excluded_from_similarity(self, tmp_path):
        entry = next((m for m in MODEL_CATALOG if m["id"] == "face-identity-sface"), None)
        assert entry is not None
        assert entry["kind"] == "face"
        assert entry["core"] is False
        assert entry["downloadable"] is True
        assert entry["license"] == "Apache-2.0"
        assert entry["files"][0]["filename"] == SFACE_MODEL_FILENAME
        assert len(entry["files"][0]["sha256"]) == 64

        dummy_sface = tmp_path / SFACE_MODEL_FILENAME
        dummy_sface.write_bytes(b"fake-onnx-header")
        assert list_available_models(str(tmp_path)) == []

    def test_facebox_kps5_roundtrip_and_backwards_compat(self):
        kps = [(0.3, 0.4), (0.6, 0.4), (0.45, 0.55), (0.35, 0.7), (0.55, 0.7)]
        fb = FaceBox(
            x=0.2, y=0.2, w=0.5, h=0.6, conf=0.95,
            left_eye=(0.6, 0.4), right_eye=(0.3, 0.4),
            ear=0.29, eye_sharpness=310.0, eyes_closed=False, kps5=kps,
        )
        d = fb.to_dict()
        assert "kps5" in d and len(d["kps5"]) == 5
        restored = FaceBox.from_dict(d)
        assert restored.kps5 is not None and len(restored.kps5) == 5
        assert restored.kps5[2] == pytest.approx((0.45, 0.55), abs=1e-4)

        # Backwards compatibility: old face:v1 dicts without kps5 load cleanly
        d_old = dict(d)
        del d_old["kps5"]
        restored_old = FaceBox.from_dict(d_old)
        assert restored_old.kps5 is None


class TestAlignmentAndClustering:
    def test_umeyama_similarity_transform_and_align_112(self):
        dst = np.array(
            [[38.3, 51.7], [73.5, 51.5], [56.0, 71.7], [41.5, 92.4], [70.7, 92.2]],
            dtype=np.float64,
        )
        # Apply known rotation (18 deg), scale (1.6x), and translation (+40, +25)
        theta = math.radians(18.0)
        rot = np.array([[math.cos(theta), -math.sin(theta)], [math.sin(theta), math.cos(theta)]])
        src = (dst @ rot.T) * 1.6 + np.array([40.0, 25.0])

        mat = estimate_similarity_transform_2d(src, dst)
        assert mat is not None
        mapped = src @ mat[:, :2].T + mat[:, 2]
        assert np.allclose(mapped, dst, atol=1e-4)

        img = Image.new("RGB", (320, 240), (80, 120, 160))
        kps_norm = [(float(pt[0] / 320.0), float(pt[1] / 240.0)) for pt in src]
        aligned = align_face_112(img, (0.1, 0.1, 0.5, 0.6), kps_norm)
        assert aligned.size == (112, 112)
        assert aligned.mode == "RGB"

        # Fallback without kps5 also produces 112x112 RGB
        fallback = align_face_112(img, (0.1, 0.1, 0.5, 0.6), None)
        assert fallback.size == (112, 112)

    def test_greedy_centroid_clustering_separates_people_and_preserves_named(self):
        # 3 distinct person directions in 128-D space
        def _unit(seed: int) -> np.ndarray:
            v = np.zeros(16, dtype=np.float32)
            v[seed] = 1.0
            return v

        p_alice = _unit(0)
        p_bob = _unit(1)
        p_carol = _unit(2)

        def _noisy(base: np.ndarray, delta_idx: int, eps: float = 0.08) -> list[float]:
            v = base.copy()
            v[delta_idx] += eps
            v = v / np.linalg.norm(v)
            return v.tolist()

        records = [
            {"file_path": "a1.jpg", "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.96, "eye_sharpness": 400.0, "embedding": _noisy(p_alice, 4)},
            {"file_path": "a2.jpg", "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.94, "eye_sharpness": 380.0, "embedding": _noisy(p_alice, 5)},
            {"file_path": "b1.jpg", "face_index": 0, "bbox": [0.2, 0.1, 0.3, 0.3], "conf": 0.95, "eye_sharpness": 350.0, "embedding": _noisy(p_bob, 6)},
            {"file_path": "b2.jpg", "face_index": 1, "bbox": [0.5, 0.1, 0.3, 0.3], "conf": 0.92, "eye_sharpness": 300.0, "embedding": _noisy(p_bob, 7)},
            {"file_path": "c1.jpg", "face_index": 0, "bbox": [0.1, 0.2, 0.3, 0.3], "conf": 0.91, "eye_sharpness": 290.0, "embedding": _noisy(p_carol, 8)},
        ]

        existing_named = [
            {"person_id": "pid_alice", "name": "Alice", "is_priority": True, "centroid": p_alice},
        ]
        clusters = cluster_face_embeddings(
            records,
            existing_named_centroids=existing_named,
            threshold=DEFAULT_FACE_CLUSTER_THRESHOLD,
        )
        assert len(clusters) == 3

        alice_cl = next(c for c in clusters if c["person_id"] == "pid_alice")
        assert alice_cl["name"] == "Alice"
        assert alice_cl["is_named"] is True
        assert alice_cl["is_priority"] is True
        assert {m["file_path"] for m in alice_cl["members"]} == {"a1.jpg", "a2.jpg"}

        unnamed = [c for c in clusters if not c["is_named"]]
        assert len(unnamed) == 2
        member_sets = [{m["file_path"] for m in c["members"]} for c in unnamed]
        assert {"b1.jpg", "b2.jpg"} in member_sets
        assert {"c1.jpg"} in member_sets


class TestPeopleStoreSQLite:
    def test_people_store_full_lifecycle_rename_priority_merge_unassign_clear(self, tmp_path):
        store = PeopleStore(str(tmp_path / "people.db"))
        v1 = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        v2 = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)

        clusters = [
            {
                "person_id": "p1",
                "name": "Person 1",
                "is_named": False,
                "is_priority": False,
                "centroid": v1,
                "members": [
                    {"file_path": "C:/photos/img1.jpg", "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.95, "eye_sharpness": 400.0, "embedding": v1.tolist()},
                ],
            },
            {
                "person_id": "p2",
                "name": "Person 2",
                "is_named": False,
                "is_priority": False,
                "centroid": v2,
                "members": [
                    {"file_path": "C:/photos/img2.jpg", "face_index": 0, "bbox": [0.2, 0.2, 0.3, 0.3], "conf": 0.92, "eye_sharpness": 350.0, "embedding": v2.tolist()},
                ],
            },
        ]
        summary = store.save_clusters(clusters)
        assert summary == {"people_count": 2, "assigned_faces": 2}

        # Rename & set priority
        renamed = store.rename_person("p1", "  Emma  ")
        assert renamed is not None
        assert renamed["name"] == "Emma"
        assert renamed["is_named"] is True

        prio = store.set_priority("p1", True)
        assert prio is not None and prio["is_priority"] is True

        # Batch file lookup
        by_file = store.get_people_for_files(["C:/photos/img1.jpg", "C:/photos/img2.jpg"])
        k1 = os.path.normcase(os.path.normpath("C:/photos/img1.jpg"))
        assert by_file[k1][0]["name"] == "Emma"
        assert by_file[k1][0]["is_priority"] is True

        # Merge p2 -> p1
        merged = store.merge_people("p2", "p1")
        assert merged is not None
        assert merged["face_count"] == 2
        assert merged["file_count"] == 2
        assert merged["is_priority"] is True
        assert store.get_person("p2") is None

        # Unassign one face
        assert store.unassign_face("C:/photos/img2.jpg", 0) is True
        assert store.get_person("p1")["face_count"] == 1

        # Privacy wipe (Clear All People Data)
        wiped = store.clear_all(clear_hash_cache=False)
        assert wiped["deleted_people"] == 1
        assert wiped["deleted_assignments"] == 1
        assert store.list_people() == []


class TestPhaseCRankingAutoTagAndApi:
    def test_priority_person_culling_beats_bystander_blink_and_respects_catalog(self):
        from web_api.ranking import choose_best_index, explain_best_reason

        # Photo 0: Priority person Emma has OPEN eyes, bystander blinked (any_eyes_closed=True)
        # Photo 1: Priority person Emma BLINKED, bystander has open eyes
        metas = [
            {
                "path": "shot_a.jpg",
                "name": "shot_a.jpg",
                "size": 5_000_000,
                "mtime": 100.0,
                "quality_score": 82.0,
                "face_count": 2,
                "any_eyes_closed": True,
                "primary_eye_sharpness": 410.0,
                "faces": [
                    {"eyes_closed": False, "eye_sharpness": 410.0},
                    {"eyes_closed": True, "eye_sharpness": 120.0},
                ],
                "people": [{"person_id": "p_emma", "name": "Emma", "is_named": True, "is_priority": True, "face_index": 0}],
            },
            {
                "path": "shot_b.jpg",
                "name": "shot_b.jpg",
                "size": 5_000_000,
                "mtime": 101.0,
                "quality_score": 88.0,
                "face_count": 2,
                "any_eyes_closed": True,
                "primary_eye_sharpness": 450.0,
                "faces": [
                    {"eyes_closed": True, "eye_sharpness": 450.0},
                    {"eyes_closed": False, "eye_sharpness": 390.0},
                ],
                "people": [{"person_id": "p_emma", "name": "Emma", "is_named": True, "is_priority": True, "face_index": 0}],
            },
        ]
        best = choose_best_index(metas, "similar")
        assert best == 0
        reason = explain_best_reason(metas, best, "similar")
        assert reason == "Priority Person (Emma): Eyes Open"

        # When both have Emma's eyes open, sharper priority eye wins
        metas[1]["faces"][0]["eyes_closed"] = False
        metas[1]["faces"][0]["eye_sharpness"] = 430.0
        metas[0]["faces"][0]["eye_sharpness"] = 285.0
        best2 = choose_best_index(metas, "similar")
        assert best2 == 1
        assert explain_best_reason(metas, best2, "similar") == "Priority Person (Emma): Eye Sharpness 430 vs 285"

        # Catalog Pick strictly overrides Priority-Person face ranking
        metas[0]["lr_pick"] = 1
        best3 = choose_best_index(metas, "similar")
        assert best3 == 0
        assert explain_best_reason(metas, best3, "similar") == "Won on: Catalog Pick Flag"

    def test_priority_person_highlight_boost_and_autotag_named_only(self, tmp_path):
        from backend.auto_tagger import suggest_tags_batch
        from backend.highlight_picker import select_highlights_mmr

        embs = np.eye(2, dtype=np.float32)
        cands = [
            {
                "path": "plain.jpg",
                "quality_score": 85.0,
                "sharpness": 400.0,
                "mtime": 100.0,
            },
            {
                "path": "emma.jpg",
                "quality_score": 80.0,
                "sharpness": 380.0,
                "mtime": 200.0,
                "people": [{"person_id": "p1", "name": "Emma", "is_named": True, "is_priority": True, "face_index": 0}],
            },
        ]
        picked = select_highlights_mmr(cands, embs, count=1, diversity=0.5, exclude_blinks=False, exclude_blurry=False)
        assert len(picked) == 1
        assert picked[0]["path"] == "emma.jpg"
        assert "Priority: Emma" in picked[0]["pick_reason"]

        # Auto-Tag emits dupfinder|person|Emma for named people and NEVER unnamed Person 1
        img_path = tmp_path / "emma_portrait.jpg"
        Image.new("RGB", (64, 64), (100, 120, 140)).save(img_path, format="JPEG")
        norm_k = os.path.normcase(os.path.normpath(str(img_path)))
        res = suggest_tags_batch(
            [str(img_path)],
            include_location=False,
            include_people=True,
            models_dir=str(tmp_path / "no_models"),
            face_count_map={str(img_path): 0},
            people_map={
                norm_k: [
                    {"person_id": "p1", "name": "Emma", "is_named": True, "is_priority": True, "face_index": 0},
                    {"person_id": "p2", "name": "Person 1", "is_named": False, "is_priority": False, "face_index": 1},
                ]
            },
        )
        tags = [t["tag"] for t in res["items"][0]["auto_tags"]]
        assert "dupfinder|person|Emma" in tags
        assert not any("Person 1" in t for t in tags)

    def test_people_api_endpoints_avatar_and_privacy_wipe(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient
        from web_api import server as web_server

        people_db = tmp_path / "people.db"
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(people_db))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
        monkeypatch.setattr(web_server, "PROFILES_DIR", str(tmp_path / "profiles"))
        monkeypatch.setattr(web_server, "VAULT_DIR", str(tmp_path / "vault"))
        monkeypatch.setattr(web_server, "EXPORTS_DIR", str(tmp_path / "exports"))

        photo_dir = tmp_path / "album"
        photo_dir.mkdir()
        img1 = photo_dir / "a.jpg"
        img2 = photo_dir / "b.jpg"
        Image.new("RGB", (160, 160), (90, 140, 200)).save(img1, format="JPEG")
        Image.new("RGB", (160, 160), (200, 140, 90)).save(img2, format="JPEG")

        store = PeopleStore(str(people_db))
        v1 = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        v2 = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        store.save_clusters(
            [
                {
                    "person_id": "p1",
                    "name": "Person 1",
                    "is_named": False,
                    "is_priority": False,
                    "centroid": v1,
                    "members": [{"file_path": str(img1), "face_index": 0, "bbox": [0.2, 0.2, 0.4, 0.4], "conf": 0.95, "eye_sharpness": 350.0, "embedding": v1.tolist()}],
                },
                {
                    "person_id": "p2",
                    "name": "Person 2",
                    "is_named": False,
                    "is_priority": False,
                    "centroid": v2,
                    "members": [{"file_path": str(img2), "face_index": 0, "bbox": [0.2, 0.2, 0.4, 0.4], "conf": 0.90, "eye_sharpness": 310.0, "embedding": v2.tolist()}],
                },
            ]
        )

        app = web_server.create_app()
        with TestClient(app) as client:
            client.app.state.ctx.folders = [str(photo_dir)]

            # Capabilities & Settings patch
            r_ver = client.get("/api/version")
            assert r_ver.json()["capabilities"]["face_identity"] is True

            r_bad_thresh = client.patch("/api/settings", json={"face_cluster_threshold": 0.95})
            assert r_bad_thresh.status_code == 400

            r_set = client.patch(
                "/api/settings",
                json={"face_identity_enabled": True, "face_cluster_threshold": 0.45, "auto_tag_include_people": True},
            )
            assert r_set.status_code == 200
            assert r_set.json()["face_identity_enabled"] is True

            # List people
            r_list = client.get("/api/people")
            assert r_list.status_code == 200
            assert len(r_list.json()["people"]) == 2

            # Rename & Priority
            r_patch = client.patch("/api/people/p1", json={"name": "Lena", "is_priority": True})
            assert r_patch.status_code == 200
            assert r_patch.json()["person"]["name"] == "Lena"
            assert r_patch.json()["person"]["is_priority"] is True

            # Avatar crop returns 96x96 JPEG
            r_av = client.get("/api/people/p1/avatar")
            assert r_av.status_code == 200
            assert r_av.headers["content-type"] == "image/jpeg"
            assert len(r_av.content) > 200

            # Merge p2 -> p1
            r_merge = client.post("/api/people/merge", json={"source_person_id": "p2", "target_person_id": "p1"})
            assert r_merge.status_code == 200
            assert r_merge.json()["person"]["face_count"] == 2

            # Unassign out-of-scope blocked with 403
            r_unassign_403 = client.post("/api/people/unassign", json={"path": "C:/Windows/win.ini", "face_index": 0})
            assert r_unassign_403.status_code == 403

            # Unassign in-scope succeeds
            r_unassign = client.post("/api/people/unassign", json={"path": str(img2), "face_index": 0})
            assert r_unassign.status_code == 200
            assert r_unassign.json()["removed"] is True

            # Privacy wipe
            r_del = client.delete("/api/people")
            assert r_del.status_code == 200
            assert r_del.json()["deleted_people"] == 1
            assert client.get("/api/people").json()["people"] == []

    def test_smile_detection_and_auto_match_known_people(self, tmp_path, monkeypatch):
        from backend.face_culling import (
            DEFAULT_SMILE_THRESHOLD,
            LEFT_EYE_INDICES,
            RIGHT_EYE_INDICES,
            compute_smile_score,
        )
        from backend import face_identity as fi_mod

        # Build synthetic 478-point landmarks: eyes at x=80 and x=180 (eye_dist = 100)
        def _make_landmarks(mouth_w: float, corner_lift_px: float) -> np.ndarray:
            pts = np.zeros((478, 2), dtype=np.float32)
            for idx in RIGHT_EYE_INDICES:
                pts[idx] = [80.0, 100.0]
            for idx in LEFT_EYE_INDICES:
                pts[idx] = [180.0, 100.0]
            cx, cy = 130.0, 170.0
            pts[13] = [cx, cy - 2.0]
            pts[14] = [cx, cy + 2.0]
            pts[61] = [cx - mouth_w * 0.5, cy - corner_lift_px]
            pts[291] = [cx + mouth_w * 0.5, cy - corner_lift_px]
            return pts

        neutral_score = compute_smile_score(_make_landmarks(mouth_w=70.0, corner_lift_px=-1.0))
        smile_score = compute_smile_score(_make_landmarks(mouth_w=102.0, corner_lift_px=9.0))
        assert neutral_score < DEFAULT_SMILE_THRESHOLD
        assert smile_score >= DEFAULT_SMILE_THRESHOLD

        # Auto-match known named people on newly scanned files (no unnamed clusters created)
        people_db = tmp_path / "auto_match_people.db"
        store = PeopleStore(str(people_db))
        v_emma = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        v_stranger = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        store.save_clusters(
            [
                {
                    "person_id": "p_emma",
                    "name": "Emma",
                    "is_named": True,
                    "is_priority": True,
                    "centroid": v_emma,
                    "members": [],
                }
            ]
        )

        monkeypatch.setattr(fi_mod, "is_face_identity_ready", lambda _m=None: True)
        monkeypatch.setattr(
            fi_mod,
            "extract_face_embeddings_batch",
            lambda paths, **kwargs: [
                {"file_path": paths[0], "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.95, "eye_sharpness": 320.0, "embedding": v_emma.tolist()},
                {"file_path": paths[1], "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.92, "eye_sharpness": 280.0, "embedding": v_stranger.tolist()},
            ],
        )

        matched = fi_mod.match_known_people_for_files(
            ["C:/new_scan/emma_new.jpg", "C:/new_scan/stranger.jpg"],
            threshold=0.42,
            db_path=str(people_db),
        )
        assert matched == 1
        by_file = store.get_people_for_files(["C:/new_scan/emma_new.jpg", "C:/new_scan/stranger.jpg"])
        k_emma = os.path.normcase(os.path.normpath("C:/new_scan/emma_new.jpg"))
        k_stranger = os.path.normcase(os.path.normpath("C:/new_scan/stranger.jpg"))
        assert by_file[k_emma][0]["name"] == "Emma"
        assert k_stranger not in by_file
        assert len(store.list_people()) == 1

    def test_all_photos_scan_mode_avatar_zoom_and_context_autotag(self, tmp_path, monkeypatch):
        import io
        import time
        from PIL import Image
        from fastapi.testclient import TestClient
        import web_api.server as srv_mod

        img_dir = tmp_path / "photos"
        img_dir.mkdir()
        p1 = img_dir / "alpha.jpg"
        p2 = img_dir / "beta.jpg"
        Image.new("RGB", (320, 240), (220, 40, 40)).save(p1, format="JPEG")
        Image.new("RGB", (320, 240), (40, 180, 60)).save(p2, format="JPEG")

        people_db = tmp_path / "people_ux.db"
        monkeypatch.setattr(srv_mod, "PEOPLE_DB", str(people_db))
        monkeypatch.setattr(srv_mod, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(srv_mod, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        app = srv_mod.create_app()
        with TestClient(app) as client:
            # 1. UI markers for Right-Click Auto-Tag, Identify Faces, and All Photos mode button
            r_html = client.get("/")
            assert r_html.status_code == 200
            html = r_html.text
            assert 'data-ctx="auto-tag"' in html
            assert 'data-ctx="identify-faces"' in html
            assert 'id="mode-btn-all-photos"' in html
            assert 'data-mode="all_photos"' in html

            # 2. All Photos scan mode loads all images without duplicate filtering
            r_start = client.post(
                "/api/scan/start",
                json={"folders": [str(img_dir)], "mode": "all_photos"},
            )
            assert r_start.status_code == 200

            deadline = time.monotonic() + 15.0
            finished = False
            while time.monotonic() < deadline:
                st = client.get("/api/status").json()
                if not st.get("scanning"):
                    finished = True
                    break
                time.sleep(0.05)
            assert finished is True

            res = client.get("/api/results").json()
            assert res["mode"] == "all_photos"
            assert len(res["sets"]) == 1
            assert res["sets"][0]["is_all_photos"] is True
            assert res["sets"][0]["wasted_space"] == 0
            assert res["total_wasted_space"] == 0
            returned_paths = {os.path.normpath(m["path"]) for m in res["sets"][0]["metas"]}
            assert os.path.normpath(str(p1)) in returned_paths
            assert os.path.normpath(str(p2)) in returned_paths

            # 3. High-res 224x224 avatar endpoint for People Manager hover zoom
            store = PeopleStore(str(people_db))
            store.save_clusters(
                [
                    {
                        "person_id": "p_zoom",
                        "name": "Clara",
                        "is_named": True,
                        "is_priority": False,
                        "centroid": np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32),
                        "cover_path": str(p1),
                        "cover_bbox": [0.2, 0.2, 0.4, 0.4],
                        "members": [
                            {
                                "file_path": str(p1),
                                "face_index": 0,
                                "bbox": [0.2, 0.2, 0.4, 0.4],
                                "conf": 0.95,
                                "eye_sharpness": 240.0,
                                "embedding": [1.0, 0.0, 0.0, 0.0],
                            }
                        ],
                    }
                ]
            )
            r_av_default = client.get("/api/people/p_zoom/avatar")
            assert r_av_default.status_code == 200
            with Image.open(io.BytesIO(r_av_default.content)) as im_def:
                assert im_def.size == (96, 96)

            r_av_zoom = client.get("/api/people/p_zoom/avatar?size=224")
            assert r_av_zoom.status_code == 200
            with Image.open(io.BytesIO(r_av_zoom.content)) as im_zoom:
                assert im_zoom.size == (224, 224)

    def test_identify_photo_endpoint_guards_and_nondestructive_matching(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient
        from backend import face_identity as fi_mod
        from web_api import server as web_server

        people_db = tmp_path / "identify_people.db"
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(people_db))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
        monkeypatch.setattr(web_server, "PROFILES_DIR", str(tmp_path / "profiles"))
        monkeypatch.setattr(web_server, "VAULT_DIR", str(tmp_path / "vault"))
        monkeypatch.setattr(web_server, "EXPORTS_DIR", str(tmp_path / "exports"))

        photo_dir = tmp_path / "album"
        photo_dir.mkdir()
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()

        img_seed = photo_dir / "seed.jpg"
        img_target = photo_dir / "group_shot.jpg"
        img_outside = outside_dir / "secret.jpg"
        Image.new("RGB", (200, 200), (100, 120, 140)).save(img_seed, format="JPEG")
        Image.new("RGB", (200, 200), (140, 100, 120)).save(img_target, format="JPEG")
        Image.new("RGB", (200, 200), (200, 80, 80)).save(img_outside, format="JPEG")

        # Seed PeopleStore with 1 named person (Emma) + 1 existing unnamed person (Person 1)
        v_emma = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        v_prev_unnamed = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        v_new_guest = np.array([0.0, 0.0, 1.0, 0.0], dtype=np.float32)

        store = PeopleStore(str(people_db))
        store.save_clusters(
            [
                {
                    "person_id": "p_emma",
                    "name": "Emma",
                    "is_named": True,
                    "is_priority": True,
                    "centroid": v_emma,
                    "members": [
                        {
                            "file_path": str(img_seed),
                            "face_index": 0,
                            "bbox": [0.1, 0.1, 0.3, 0.3],
                            "conf": 0.96,
                            "eye_sharpness": 350.0,
                            "embedding": v_emma.tolist(),
                        }
                    ],
                },
                {
                    "person_id": "p_prev_unnamed",
                    "name": "Person 1",
                    "is_named": False,
                    "is_priority": False,
                    "centroid": v_prev_unnamed,
                    "members": [
                        {
                            "file_path": str(img_seed),
                            "face_index": 1,
                            "bbox": [0.5, 0.1, 0.3, 0.3],
                            "conf": 0.91,
                            "eye_sharpness": 290.0,
                            "embedding": v_prev_unnamed.tolist(),
                        }
                    ],
                },
            ]
        )

        monkeypatch.setattr(
            web_server,
            "get_face_identity_status",
            lambda _m=None: {"ready": True, "sface_installed": True, "yunet_installed": True, "onnx_available": True},
        )
        monkeypatch.setattr(
            fi_mod,
            "extract_face_embeddings_batch",
            lambda paths, **kwargs: [
                {
                    "file_path": paths[0],
                    "face_index": 0,
                    "bbox": [0.1, 0.2, 0.25, 0.35],
                    "conf": 0.95,
                    "eye_sharpness": 340.0,
                    "embedding": v_emma.tolist(),
                },
                {
                    "file_path": paths[0],
                    "face_index": 1,
                    "bbox": [0.6, 0.2, 0.25, 0.35],
                    "conf": 0.93,
                    "eye_sharpness": 310.0,
                    "embedding": v_new_guest.tolist(),
                },
            ],
        )

        app = web_server.create_app()
        with TestClient(app) as client:
            client.app.state.ctx.folders = [str(photo_dir)]

            # 1. Disabled setting -> 400
            r_disabled = client.post("/api/people/identify-photo", json={"path": str(img_target)})
            assert r_disabled.status_code == 400

            # Enable Face Identity
            r_en = client.patch("/api/settings", json={"face_identity_enabled": True})
            assert r_en.status_code == 200

            # 2. Out-of-scope path -> 403
            r_403 = client.post("/api/people/identify-photo", json={"path": str(img_outside)})
            assert r_403.status_code == 403

            # 3. Non-destructive identification on in-scope photo
            r_ok = client.post("/api/people/identify-photo", json={"path": str(img_target)})
            assert r_ok.status_code == 200
            data = r_ok.json()
            assert data["ok"] is True
            assert data["faces_detected"] == 2
            assert data["matched_known"] == 1
            assert data["new_people"] == 1

            faces_by_idx = {f["face_index"]: f for f in data["faces"]}
            assert faces_by_idx[0]["person_id"] == "p_emma"
            assert faces_by_idx[0]["name"] == "Emma"
            assert faces_by_idx[0]["is_new"] is False

            assert faces_by_idx[1]["is_new"] is True
            assert faces_by_idx[1]["is_named"] is False
            new_pid = faces_by_idx[1]["person_id"]
            assert new_pid not in ("p_emma", "p_prev_unnamed")

            # Prior unnamed cluster MUST still exist alongside Emma and the newly created person
            people_ids = {p["person_id"] for p in data["people"]}
            assert people_ids == {"p_emma", "p_prev_unnamed", new_pid}
            assert len(store.list_people()) == 3

    def test_people_cluster_endpoint_guards_and_happy_path(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient
        from web_api import server as web_server

        people_db = tmp_path / "cluster_people.db"
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(people_db))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
        monkeypatch.setattr(web_server, "PROFILES_DIR", str(tmp_path / "profiles"))
        monkeypatch.setattr(web_server, "VAULT_DIR", str(tmp_path / "vault"))
        monkeypatch.setattr(web_server, "EXPORTS_DIR", str(tmp_path / "exports"))

        photo_dir = tmp_path / "album"
        photo_dir.mkdir()
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()
        img1 = photo_dir / "p1.jpg"
        img2 = photo_dir / "p2.jpg"
        img_out = outside_dir / "secret.jpg"
        Image.new("RGB", (160, 160), (90, 120, 180)).save(img1, format="JPEG")
        Image.new("RGB", (160, 160), (180, 120, 90)).save(img2, format="JPEG")
        Image.new("RGB", (160, 160), (200, 40, 40)).save(img_out, format="JPEG")

        monkeypatch.setattr(
            web_server,
            "get_face_identity_status",
            lambda _m=None: {"ready": True, "sface_installed": True, "yunet_installed": True, "onnx_available": True},
        )
        v_a = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        v_b = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        monkeypatch.setattr(
            web_server,
            "extract_face_embeddings_batch",
            lambda paths, **kwargs: [
                {"file_path": str(img1), "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.95, "eye_sharpness": 360.0, "embedding": v_a.tolist()},
                {"file_path": str(img2), "face_index": 0, "bbox": [0.2, 0.2, 0.3, 0.3], "conf": 0.94, "eye_sharpness": 340.0, "embedding": v_b.tolist()},
            ],
        )

        app = web_server.create_app()
        with TestClient(app) as client:
            client.app.state.ctx.folders = [str(photo_dir)]

            # 1. Disabled setting -> 400
            r_dis = client.post("/api/people/cluster", json={})
            assert r_dis.status_code == 400

            assert client.patch("/api/settings", json={"face_identity_enabled": True}).status_code == 200

            # 2. Out-of-range threshold -> 400
            assert client.post("/api/people/cluster", json={"threshold": 0.20}).status_code == 400
            assert client.post("/api/people/cluster", json={"threshold": 0.85}).status_code == 400

            # 3. Out-of-scope explicit path -> 403
            r_403 = client.post("/api/people/cluster", json={"paths": [str(img_out)]})
            assert r_403.status_code == 403

            # 4. Happy path with explicit in-scope paths
            r_ok = client.post(
                "/api/people/cluster",
                json={"paths": [str(img1), str(img2)], "threshold": 0.42},
            )
            assert r_ok.status_code == 200
            data = r_ok.json()
            assert data["ok"] is True
            assert data["scanned_files"] == 2
            assert data["assigned_faces"] == 2
            assert data["people_count"] == 2
            assert len(data["people"]) == 2

    def test_people_store_cover_rotation_get_person_and_shared_instance(self, tmp_path):
        from backend.face_identity import get_people_store

        db_path = str(tmp_path / "shared_people.db")
        s1 = get_people_store(db_path)
        s2 = get_people_store(db_path)
        assert s1 is s2

        v1 = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        v2 = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        s1.save_clusters(
            [
                {
                    "person_id": "p_named",
                    "name": "Maya",
                    "is_named": True,
                    "is_priority": True,
                    "centroid": v1,
                    "members": [
                        {"file_path": "C:/shoot/sharp.jpg", "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.96, "eye_sharpness": 500.0, "embedding": v1.tolist()},
                        {"file_path": "C:/shoot/backup.jpg", "face_index": 0, "bbox": [0.2, 0.2, 0.4, 0.4], "conf": 0.90, "eye_sharpness": 200.0, "embedding": v1.tolist()},
                    ],
                },
                {
                    "person_id": "p_unnamed",
                    "name": "Person 1",
                    "is_named": False,
                    "is_priority": False,
                    "centroid": v2,
                    "members": [
                        {"file_path": "C:/shoot/solo.jpg", "face_index": 0, "bbox": [0.3, 0.3, 0.2, 0.2], "conf": 0.88, "eye_sharpness": 180.0, "embedding": v2.tolist()},
                    ],
                },
            ]
        )

        # Targeted get_person lookup
        maya = s1.get_person("p_named")
        assert maya is not None
        assert maya["name"] == "Maya"
        assert maya["face_count"] == 2
        assert os.path.normcase(os.path.normpath(maya["cover_path"])) == os.path.normcase(os.path.normpath("C:/shoot/sharp.jpg"))
        assert s1.get_person("nonexistent_id") is None

        # Unassigning current cover rotates cover_path/cover_bbox to remaining face
        assert s1.unassign_face("C:/shoot/sharp.jpg", 0) is True
        maya_after = s1.get_person("p_named")
        assert maya_after is not None
        assert maya_after["face_count"] == 1
        assert os.path.normcase(os.path.normpath(maya_after["cover_path"])) == os.path.normcase(os.path.normpath("C:/shoot/backup.jpg"))
        assert maya_after["cover_bbox"] == pytest.approx([0.2, 0.2, 0.4, 0.4], abs=1e-4)

        # Unassigning last face of named person clears cover_path/cover_bbox to None (person stays)
        assert s1.unassign_face("C:/shoot/backup.jpg", 0) is True
        maya_empty = s1.get_person("p_named")
        assert maya_empty is not None
        assert maya_empty["face_count"] == 0
        assert maya_empty["cover_path"] is None
        assert maya_empty["cover_bbox"] is None

        # Unassigning last face of unnamed person deletes the unnamed person row
        assert s1.unassign_face("C:/shoot/solo.jpg", 0) is True
        assert s1.get_person("p_unnamed") is None

    def test_exif_orientation6_avatar_crop_and_lru_cache(self, tmp_path, monkeypatch):
        import io
        from fastapi.testclient import TestClient
        from web_api import server as web_server

        people_db = tmp_path / "exif_avatar.db"
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(people_db))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        photo_dir = tmp_path / "portraits"
        photo_dir.mkdir()
        rot_img = photo_dir / "portrait_orient6.jpg"

        # Create landscape 400x200 image with EXIF Orientation=6 (90 deg CW -> portrait 200x400).
        # Paint the left half (x < 200 in raw landscape -> top half in transposed portrait) bright red,
        # and the right half (x >= 200 -> bottom half in transposed portrait) bright blue.
        raw_im = Image.new("RGB", (400, 200), (20, 40, 230))
        red_block = Image.new("RGB", (200, 200), (235, 25, 25))
        raw_im.paste(red_block, (0, 0))
        exif = raw_im.getexif()
        exif[274] = 6  # Orientation: Rotate 90 CW
        raw_im.save(rot_img, format="JPEG", exif=exif.tobytes(), quality=95)

        # In transposed portrait (200x400), top half (y in 0.05..0.40) is RED.
        v1 = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        store = PeopleStore(str(people_db))
        store.save_clusters(
            [
                {
                    "person_id": "p_rot",
                    "name": "Rotated Portrait",
                    "is_named": True,
                    "is_priority": False,
                    "centroid": v1,
                    "members": [
                        {
                            "file_path": str(rot_img),
                            "face_index": 0,
                            "bbox": [0.25, 0.10, 0.50, 0.25],
                            "conf": 0.97,
                            "eye_sharpness": 300.0,
                            "embedding": v1.tolist(),
                        }
                    ],
                }
            ]
        )

        app = web_server.create_app()
        with TestClient(app) as client:
            ctx = client.app.state.ctx
            ctx.folders = [str(photo_dir)]

            r1 = client.get("/api/people/p_rot/avatar?size=224")
            assert r1.status_code == 200
            assert r1.headers["content-type"] == "image/jpeg"
            with Image.open(io.BytesIO(r1.content)) as av:
                assert av.size == (224, 224)
                px_r, _px_g, px_b = av.getpixel((112, 112))
                assert px_r > 180 and px_b < 80, f"Expected transposed red top crop, got {(px_r, _px_g, px_b)}"

            # Verify LRU cache was populated and serves subsequent identical call without re-opening disk
            assert len(ctx._avatar_cache) == 1
            monkeypatch.setattr(
                web_server,
                "open_image_safe",
                lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Avatar LRU cache miss")),
            )
            r2 = client.get("/api/people/p_rot/avatar?size=224")
            assert r2.status_code == 200
            assert r2.content == r1.content

    def test_all_photos_empty_folder_and_multi_subfolder_no_cloned_folders(self, tmp_path, monkeypatch):
        import time
        from fastapi.testclient import TestClient
        from web_api import server as web_server

        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "ap_edge.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        empty_dir = tmp_path / "empty_folder"
        empty_dir.mkdir()

        multi_root = tmp_path / "multi_album"
        sub_a = multi_root / "day1"
        sub_b = multi_root / "day2"
        sub_a.mkdir(parents=True)
        sub_b.mkdir(parents=True)
        Image.new("RGB", (160, 120), (220, 50, 50)).save(sub_a / "a.jpg", format="JPEG")
        Image.new("RGB", (160, 120), (50, 200, 80)).save(sub_b / "b.jpg", format="JPEG")

        def _run_all_photos(client: TestClient, folder: str) -> dict:
            assert client.post("/api/scan/start", json={"folders": [folder], "mode": "all_photos"}).status_code == 200
            deadline = time.monotonic() + 15.0
            finished = False
            while time.monotonic() < deadline:
                if not client.get("/api/status").json().get("scanning"):
                    finished = True
                    break
                time.sleep(0.05)
            assert finished is True
            return client.get("/api/results").json()

        app = web_server.create_app()
        with TestClient(app) as client:
            # 1. Empty folder -> sets == [], total_wasted_space == 0
            res_empty = _run_all_photos(client, str(empty_dir))
            assert res_empty["mode"] == "all_photos"
            assert res_empty["sets"] == []
            assert res_empty["total_wasted_space"] == 0

            # 2. Multiple subfolders -> wasted_space == 0 and cloned_folders == []
            res_multi = _run_all_photos(client, str(multi_root))
            assert len(res_multi["sets"]) == 1
            assert res_multi["sets"][0]["wasted_space"] == 0
            assert res_multi["total_wasted_space"] == 0
            assert res_multi["dashboard_stats"]["cloned_folders"] == []

    def test_v810_ui_markers_and_zero_inline_onerror_csp_hygiene(self, tmp_path, monkeypatch):
        from pathlib import Path
        from fastapi.testclient import TestClient
        from web_api import server as web_server

        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "ui_hygiene.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        app = web_server.create_app()
        with TestClient(app) as client:
            r_html = client.get("/")
            assert r_html.status_code == 200
            html = r_html.text
            for dom_id in (
                "chip-filter-smiling",
                "chip-filter-gear",
                "input-people-search",
                "chk-people-unnamed-only",
                "face-assign-modal",
            ):
                assert f'id="{dom_id}"' in html, f"Missing expected UI marker #{dom_id}"
            # Verify All Photos is positioned first (left) in the SEARCH bar
            assert html.index('id="mode-btn-all-photos"') < html.index('data-mode="reverse"')

        # CSP hygiene: zero inline `onerror=` attributes in web_ui/*.js and web_ui/index.html
        web_ui_dir = Path(PROJECT_ROOT) / "web_ui"
        offenders: list[str] = []
        for path in [web_ui_dir / "index.html", *sorted(web_ui_dir.glob("*.js"))]:
            text = path.read_text(encoding="utf-8")
            if "onerror=" in text.lower():
                offenders.append(path.name)
        assert offenders == [], f"Forbidden inline onerror= found (blocked by CSP script-src 'self'): {offenders}"

    def test_assign_train_face_endpoint_and_face_crop(self, tmp_path, monkeypatch):
        import io
        from fastapi.testclient import TestClient
        from web_api import server as web_server

        people_db = tmp_path / "assign_train.db"
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(people_db))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        photo_dir = tmp_path / "album"
        photo_dir.mkdir()
        img_a = photo_dir / "a.jpg"
        Image.new("RGB", (240, 240), (120, 180, 90)).save(img_a, format="JPEG")

        v_emma = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        v_face = np.array([0.6, 0.8, 0.0, 0.0], dtype=np.float32)
        store = PeopleStore(str(people_db))
        store.save_clusters(
            [
                {
                    "person_id": "p_emma",
                    "name": "Emma",
                    "is_named": True,
                    "is_priority": True,
                    "centroid": v_emma,
                    "members": [
                        {
                            "file_path": str(img_a),
                            "face_index": 1,
                            "bbox": [0.1, 0.1, 0.2, 0.2],
                            "conf": 0.95,
                            "eye_sharpness": 200.0,
                            "embedding": v_emma.tolist(),
                        }
                    ],
                },
                {
                    "person_id": "p_wrong",
                    "name": "Person 2",
                    "is_named": False,
                    "is_priority": False,
                    "centroid": v_face,
                    "members": [
                        {
                            "file_path": str(img_a),
                            "face_index": 0,
                            "bbox": [0.4, 0.4, 0.3, 0.3],
                            "conf": 0.92,
                            "eye_sharpness": 180.0,
                            "embedding": v_face.tolist(),
                        }
                    ],
                },
            ]
        )

        app = web_server.create_app()
        with TestClient(app) as client:
            client.app.state.ctx.folders = [str(photo_dir)]

            # Out-of-scope rejected with 403
            r_403 = client.post(
                "/api/people/assign",
                json={"path": "C:/Windows/win.ini", "face_index": 0, "person_id": "p_emma"},
            )
            assert r_403.status_code == 403

            # Re-assign face 0 from p_wrong -> p_emma (trains centroid & deletes empty unnamed p_wrong)
            r_assign = client.post(
                "/api/people/assign",
                json={"path": str(img_a), "face_index": 0, "person_id": "p_emma"},
            )
            assert r_assign.status_code == 200
            data = r_assign.json()
            assert data["ok"] is True
            assert data["person"]["person_id"] == "p_emma"
            assert data["person"]["face_count"] == 2
            assert store.get_person("p_wrong") is None

            # Verify centroid of p_emma was retrained toward v_face
            named = {row["person_id"]: row["centroid"] for row in store.get_named_centroids()}
            assert named["p_emma"][1] > 0.30

            # Assign face 0 to a brand new named person
            r_new = client.post(
                "/api/people/assign",
                json={"path": str(img_a), "face_index": 0, "new_person_name": "Lukas"},
            )
            assert r_new.status_code == 200
            assert r_new.json()["person"]["name"] == "Lukas"
            assert r_new.json()["person"]["is_named"] is True

            # Face-crop endpoint returns crisp 144x144 JPEG
            r_crop = client.get(f"/api/people/face-crop?path={img_a}&bbox=0.4,0.4,0.3,0.3&size=144")
            assert r_crop.status_code == 200
            with Image.open(io.BytesIO(r_crop.content)) as im:
                assert im.size == (144, 144)

    def test_assign_face_propagate_similar_fixes_misclassified_cluster_safely(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient
        from web_api import server as web_server

        people_db = tmp_path / "prop_similar.db"
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(people_db))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        photo_dir = tmp_path / "group_shoot"
        photo_dir.mkdir()
        p1, p2, p3, p4 = [photo_dir / f"img_{i}.jpg" for i in range(4)]
        for p in (p1, p2, p3, p4):
            Image.new("RGB", (128, 128), (120, 120, 120)).save(p, format="JPEG")

        v_anya = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        v_ben = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        store = PeopleStore(str(people_db))
        store.save_clusters(
            [
                {
                    "person_id": "p_anya",
                    "name": "Anya",
                    "is_named": True,
                    "is_priority": False,
                    "centroid": v_anya,
                    "members": [
                        {"file_path": str(p1), "face_index": 0, "bbox": [0.1, 0.1, 0.2, 0.2], "conf": 0.96, "eye_sharpness": 200.0, "embedding": v_anya.tolist()},
                        {"file_path": str(p2), "face_index": 0, "bbox": [0.1, 0.1, 0.2, 0.2], "conf": 0.95, "eye_sharpness": 200.0, "embedding": v_anya.tolist()},
                        # Two misclassified faces of Ben sitting inside Anya's cluster
                        {"file_path": str(p1), "face_index": 1, "bbox": [0.5, 0.1, 0.2, 0.2], "conf": 0.94, "eye_sharpness": 190.0, "embedding": v_ben.tolist()},
                        {"file_path": str(p3), "face_index": 0, "bbox": [0.2, 0.2, 0.2, 0.2], "conf": 0.93, "eye_sharpness": 180.0, "embedding": v_ben.tolist()},
                    ],
                },
                {
                    "person_id": "p_unnamed5",
                    "name": "Person 5",
                    "is_named": False,
                    "is_priority": False,
                    "centroid": v_ben,
                    "members": [
                        # Another face of Ben in an unnamed cluster
                        {"file_path": str(p4), "face_index": 0, "bbox": [0.2, 0.2, 0.2, 0.2], "conf": 0.92, "eye_sharpness": 185.0, "embedding": v_ben.tolist()},
                    ],
                },
            ]
        )

        app = web_server.create_app()
        with TestClient(app) as client:
            client.app.state.ctx.folders = [str(photo_dir)]
            assert 'id="chk-face-assign-propagate"' in client.get("/").text

            r = client.post(
                "/api/people/assign",
                json={
                    "path": str(p1),
                    "face_index": 1,
                    "new_person_name": "Ben",
                    "propagate_similar": True,
                },
            )
            assert r.status_code == 200
            data = r.json()
            assert data["ok"] is True
            assert data["person"]["name"] == "Ben"
            assert data["propagated_count"] == 2
            assert data["person"]["face_count"] == 3
            # Anya keeps her 2 true faces untouched
            anya_after = store.get_person("p_anya")
            assert anya_after is not None and anya_after["face_count"] == 2
            # Empty unnamed cluster cleaned up automatically
            assert store.get_person("p_unnamed5") is None

    def test_remove_unassign_persists_ignore_and_prevents_duplicate_person_in_same_photo(self, tmp_path, monkeypatch):
        from backend import face_identity as fi_mod

        people_db = tmp_path / "ignore_faces.db"
        photo_dir = tmp_path / "shoot"
        photo_dir.mkdir()
        p1 = photo_dir / "group.jpg"
        Image.new("RGB", (128, 128), (120, 120, 120)).save(p1, format="JPEG")

        v_chri = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        store = PeopleStore(str(people_db))
        store.save_clusters(
            [
                {
                    "person_id": "p_chri",
                    "name": "Christian",
                    "is_named": True,
                    "is_priority": True,
                    "centroid": v_chri,
                    "members": [
                        {"file_path": str(p1), "face_index": 0, "bbox": [0.1, 0.1, 0.2, 0.2], "conf": 0.96, "eye_sharpness": 200.0, "embedding": v_chri.tolist()},
                        {"file_path": str(p1), "face_index": 1, "bbox": [0.5, 0.1, 0.2, 0.2], "conf": 0.94, "eye_sharpness": 190.0, "embedding": v_chri.tolist()},
                    ],
                }
            ]
        )

        # Mock embedding extraction returning both faces matching v_chri
        monkeypatch.setattr(fi_mod, "is_face_identity_ready", lambda _m=None: True)
        monkeypatch.setattr(
            fi_mod,
            "extract_face_embeddings_batch",
            lambda paths, **kw: [
                {"file_path": str(p1), "face_index": 0, "bbox": [0.1, 0.1, 0.2, 0.2], "conf": 0.96, "eye_sharpness": 200.0, "embedding": v_chri.tolist()},
                {"file_path": str(p1), "face_index": 1, "bbox": [0.5, 0.1, 0.2, 0.2], "conf": 0.94, "eye_sharpness": 190.0, "embedding": v_chri.tolist()},
            ],
        )

        # User clicks Remove on Face #2 (face_index=1)
        assert store.unassign_face(str(p1), 1) is True

        # Re-opening Assign & Train Faces must NOT re-assign Face #2 back to Christian!
        res = fi_mod.identify_faces_in_photo(str(p1), db_path=str(people_db))
        f0 = next(f for f in res["faces"] if f["face_index"] == 0)
        f1 = next(f for f in res["faces"] if f["face_index"] == 1)
        assert f0["person_id"] == "p_chri"
        assert f1["person_id"] == ""
        assert f1.get("is_ignored") is True

        # Auto-match on subsequent scan also respects ignored_faces
        assert fi_mod.match_known_people_for_files([str(p1)], db_path=str(people_db)) == 0
        # And manual Save & Train on Face #2 clears the ignore marker cleanly
        assigned = store.assign_face(str(p1), 1, new_person_name="Tim")
        assert assigned is not None and assigned["person"]["name"] == "Tim"





