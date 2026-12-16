"""Unit, API, and Security tests for DupFinder Pro v9.5.0 Step 1:
- 100k+ Query Scaling (Vector argpartition + SQL GROUP BY Map Clustering)
- Unified Header Job Status (/api/jobs/status)
- Reverse Face Search ("Find Person by Photo": engine + endpoints + scope security)
- UI Markers & Static CSP Hygiene.
"""

from __future__ import annotations

import base64
import io
import os
from pathlib import Path
import re
import sys

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.face_identity import PeopleStore, reverse_search_faces_from_image
from backend.library_store import LibraryStore
from web_api import server as web_server

_INLINE_SCRIPT_RE = re.compile(r"<script\b(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE)
_NATIVE_DIALOG_RE = re.compile(r"\bwindow\.(?:alert|confirm|prompt)\s*\(")


def _unit_vec(dim: int, hot: int, jitter: float = 0.0, jitter_idx: int = 0) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    v[hot] = 1.0
    if jitter != 0.0:
        v[jitter_idx] += jitter
    return (v / float(np.linalg.norm(v))).astype(np.float32)


class TestScalingArgpartitionAndSqlMapClustering:
    def test_vector_index_argpartition_matches_exact_bruteforce_top5(self, tmp_path):
        rng = np.random.default_rng(42)
        n, dim = 500, 512
        raw = rng.standard_normal((n, dim)).astype(np.float32)
        raw /= np.linalg.norm(raw, axis=1, keepdims=True)
        q = rng.standard_normal(dim).astype(np.float32)
        q /= np.linalg.norm(q)

        store = LibraryStore(tmp_path / "library.db")
        ids = list(range(1, n + 1))
        assert store.vectors.save(ids, raw) == n

        # Reference brute-force cosine similarity using float16-quantized rows (matching stored precision)
        stored_f16 = raw.astype(np.float16).astype(np.float32)
        sims = stored_f16 @ q
        expected_top5 = [ids[i] for i in np.argsort(-sims)[:5]]

        hits = store.vectors.search(q, top_k=5, min_sim=-1.0)
        assert len(hits) == 5
        assert [mid for mid, _ in hits] == expected_top5
        scores = [sc for _, sc in hits]
        assert scores == sorted(scores, reverse=True)

    def test_sql_group_by_map_clustering_zoom_and_offline_isolation(self, tmp_path):
        store = LibraryStore(tmp_path / "library.db")
        lib_dir = tmp_path / "geo"
        lib_dir.mkdir()
        rid = store.add_root(str(lib_dir), label="Geo")["id"]

        store.upsert_items([
            {
                "canonical_path": str(lib_dir / "zh_a.jpg"),
                "root_id": rid,
                "filename": "zh_a.jpg",
                "lat": 47.3769,
                "lon": 8.5417,
                "place_tag": "Zurich, Switzerland",
                "size": 1000,
                "is_offline": False,
            },
            {
                "canonical_path": str(lib_dir / "zh_b.jpg"),
                "root_id": rid,
                "filename": "zh_b.jpg",
                "lat": 47.4000,
                "lon": 8.5600,
                "place_tag": "Zurich, Switzerland",
                "size": 1100,
                "is_offline": False,
            },
            {
                "canonical_path": str(lib_dir / "tk_a.jpg"),
                "root_id": rid,
                "filename": "tk_a.jpg",
                "lat": 35.6762,
                "lon": 139.6503,
                "place_tag": "Tokyo, Japan",
                "size": 1200,
                "is_offline": False,
            },
            {
                "canonical_path": str(lib_dir / "paris_offline.jpg"),
                "root_id": rid,
                "filename": "paris_offline.jpg",
                "lat": 48.8566,
                "lon": 2.3522,
                "place_tag": "Paris, France",
                "size": 900,
                "is_offline": True,
            },
        ])

        low = store.get_map_clusters(zoom=2.0, include_offline=False)
        assert low["total_geotagged"] == 3
        assert len(low["clusters"]) == 2
        assert all("Paris" not in c["label"] for c in low["clusters"])

        zh = next(c for c in low["clusters"] if "Zurich" in c["label"])
        assert zh["count"] == 2
        assert zh["sample_path"]
        assert zh["lat_min"] < 47.3769 and zh["lat_max"] > 47.4000
        assert zh["lon_min"] < 8.5417 and zh["lon_max"] > 8.5600

        # Zoom 14 splits points ~0.023 deg apart into distinct clusters
        high = store.get_map_clusters(zoom=14.0, include_offline=False)
        assert high["total_geotagged"] == 3
        assert len(high["clusters"]) == 3


class TestReverseFaceSearchEngine:
    def test_zero_face_multi_face_picker_and_scoped_matching(self, tmp_path):
        store = PeopleStore(str(tmp_path / "people.db"))
        allowed_dir = tmp_path / "allowed"
        secret_dir = tmp_path / "outside"
        allowed_dir.mkdir()
        secret_dir.mkdir()

        p_emma_1 = str(allowed_dir / "emma_1.jpg")
        p_emma_2 = str(allowed_dir / "emma_2.jpg")
        p_secret = str(secret_dir / "emma_secret.jpg")

        v_emma = _unit_vec(128, 0)
        v_emma_near = _unit_vec(128, 0, jitter=0.15, jitter_idx=5)
        v_bob = _unit_vec(128, 1)

        store.save_clusters([
            {
                "person_id": "p_emma",
                "name": "Emma",
                "is_named": True,
                "is_priority": True,
                "centroid": v_emma,
                "members": [
                    {"file_path": p_emma_1, "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.96, "eye_sharpness": 350.0, "embedding": v_emma.tolist()},
                    {"file_path": p_emma_2, "face_index": 0, "bbox": [0.2, 0.2, 0.25, 0.3], "conf": 0.94, "eye_sharpness": 310.0, "embedding": v_emma_near.tolist()},
                    {"file_path": p_secret, "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.97, "eye_sharpness": 400.0, "embedding": v_emma.tolist()},
                ],
            },
            {
                "person_id": "p_bob",
                "name": "Bob",
                "is_named": True,
                "is_priority": False,
                "centroid": v_bob,
                "members": [
                    {"file_path": str(allowed_dir / "bob_1.jpg"), "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.92, "eye_sharpness": 280.0, "embedding": v_bob.tolist()},
                ],
            },
        ])

        img = Image.new("RGB", (320, 240), (110, 140, 170))

        # 1. 0-face image -> needs_face_selection is False, matches == []
        r0 = reverse_search_faces_from_image(
            img,
            store,
            detector_fn=lambda _im: [],
            embedder_fn=lambda _crop: v_emma,
        )
        assert r0["needs_face_selection"] is False
        assert r0["matches"] == []

        # 2. 2-face group photo (face_index=None) -> needs_face_selection is True with 2 crop_data_urls
        two_faces = [
            {"bbox": [0.05, 0.10, 0.30, 0.45], "conf": 0.95},
            {"bbox": [0.55, 0.12, 0.30, 0.45], "conf": 0.93},
        ]
        r_pick = reverse_search_faces_from_image(
            img,
            store,
            face_index=None,
            detector_fn=lambda _im: two_faces,
            embedder_fn=lambda _crop: v_emma,
        )
        assert r_pick["needs_face_selection"] is True
        assert len(r_pick["faces"]) == 2
        for f in r_pick["faces"]:
            assert str(f["crop_data_url"]).startswith("data:image/jpeg;base64,")

        # 3. Selected face_index=1 -> matches Emma, strictly enforces allowed_path_predicate (excludes p_secret!)
        allowed_norm = os.path.normcase(os.path.normpath(str(allowed_dir)))
        r_match = reverse_search_faces_from_image(
            img,
            store,
            allowed_path_predicate=lambda p: os.path.normcase(os.path.normpath(p)).startswith(allowed_norm),
            face_index=1,
            threshold=0.40,
            detector_fn=lambda _im: two_faces,
            embedder_fn=lambda _crop: v_emma,
        )
        assert r_match["needs_face_selection"] is False
        assert r_match["best_person"] is not None
        assert r_match["best_person"]["person_id"] == "p_emma"
        assert r_match["best_person"]["name"] == "Emma"

        matched_paths = [os.path.normpath(m["path"]) for m in r_match["matches"]]
        assert os.path.normpath(p_secret) not in matched_paths
        assert set(matched_paths) == {os.path.normpath(p_emma_1), os.path.normpath(p_emma_2)}
        assert r_match["matches"][0]["similarity_pct"] >= r_match["matches"][1]["similarity_pct"]
        assert len(r_match["matches"][0]["face_bbox"]) == 4


class TestStep1FastApiEndpointsAndUiHygiene:
    def test_capabilities_unified_jobs_status_and_reverse_face_endpoints(self, tmp_path, monkeypatch):
        ppl_db = tmp_path / "people.db"
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(ppl_db))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        allowed_dir = tmp_path / "album"
        outside_dir = tmp_path / "outside"
        allowed_dir.mkdir()
        outside_dir.mkdir()
        p_ok = allowed_dir / "portrait.jpg"
        p_out = outside_dir / "secret.jpg"
        Image.new("RGB", (128, 128), (120, 150, 180)).save(p_ok, format="JPEG")
        Image.new("RGB", (128, 128), (200, 40, 40)).save(p_out, format="JPEG")

        buf = io.BytesIO()
        Image.new("RGB", (64, 64), (100, 120, 140)).save(buf, format="JPEG")
        valid_b64 = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

        app = web_server.create_app()
        with TestClient(app) as client:
            ctx = client.app.state.ctx
            ctx.folders = [str(allowed_dir)]

            # 1. Capabilities
            r_cap = client.get("/api/capabilities")
            assert r_cap.status_code == 200
            caps = r_cap.json()
            assert caps["reverse_face_search"] is True
            assert caps["unified_jobs_status"] is True

            # 2. GET /api/jobs/status: idle -> active=False, jobs=[]
            r_idle = client.get("/api/jobs/status")
            assert r_idle.status_code == 200
            assert r_idle.json()["active"] is False
            assert r_idle.json()["jobs"] == []

            # Simulate all 3 active background jobs
            with ctx._library_sync_lock:
                ctx._library_sync_status["running"] = True
                ctx._library_sync_status["phase"] = "indexing"
                ctx._library_sync_status["processed"] = 10
                ctx._library_sync_status["total"] = 50
            with ctx._ocr_lock:
                ctx._ocr_status["running"] = True
                ctx._ocr_status["processed"] = 4
                ctx._ocr_status["total"] = 20
            with ctx._video_index_lock:
                ctx._video_index_status["running"] = True
                ctx._video_index_status["processed"] = 2
                ctx._video_index_status["total"] = 8

            r_busy = client.get("/api/jobs/status")
            assert r_busy.status_code == 200
            bdata = r_busy.json()
            assert bdata["active"] is True
            assert len(bdata["jobs"]) == 3
            assert {j["id"] for j in bdata["jobs"]} == {"library_sync", "ocr_batch", "video_index"}
            assert all(j.get("cancel_url", "").startswith("/api/") for j in bdata["jobs"])

            # Reset simulated job states
            with ctx._library_sync_lock:
                ctx._library_sync_status["running"] = False
            with ctx._ocr_lock:
                ctx._ocr_status["running"] = False
            with ctx._video_index_lock:
                ctx._video_index_status["running"] = False

            # 3. POST /api/people/reverse-search guards
            assert client.post("/api/people/reverse-search", json={}).status_code == 400
            huge_b64 = "A" * (36 * 1024 * 1024)
            assert client.post("/api/people/reverse-search", json={"image_b64": huge_b64}).status_code == 413
            assert client.post("/api/people/reverse-search", json={"path": str(p_out)}).status_code == 403

            monkeypatch.setattr(
                web_server,
                "reverse_search_faces_from_image",
                lambda *_a, **_kw: {
                    "ok": True,
                    "needs_face_selection": False,
                    "selected_face_index": 0,
                    "faces": [{"face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.95, "crop_data_url": valid_b64}],
                    "best_person": None,
                    "matches": [{"path": str(p_ok), "face_index": 0, "similarity_pct": 88.5, "face_bbox": [0.1, 0.1, 0.3, 0.3]}],
                    "matched_count": 1,
                },
            )
            r_rev = client.post("/api/people/reverse-search", json={"image_b64": valid_b64})
            assert r_rev.status_code == 200
            assert r_rev.json()["ok"] is True
            assert r_rev.json()["matched_count"] == 1

            # 4. POST /api/people/reverse-search/save guards & happy path
            assert client.post(
                "/api/people/reverse-search/save",
                json={"name": "Intruder", "paths": [str(p_out)]},
            ).status_code == 403

            # Seed an existing face assignment on p_ok so save can assign/create named person cleanly
            store = PeopleStore(str(ppl_db))
            v1 = _unit_vec(128, 2)
            store.save_clusters([
                {
                    "person_id": "p_tmp",
                    "name": "Person 1",
                    "is_named": False,
                    "is_priority": False,
                    "centroid": v1,
                    "members": [
                        {"file_path": str(p_ok), "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.95, "eye_sharpness": 300.0, "embedding": v1.tolist()},
                    ],
                }
            ])
            r_save = client.post(
                "/api/people/reverse-search/save",
                json={"name": "Sophia", "paths": [str(p_ok)]},
            )
            assert r_save.status_code == 200
            sdata = r_save.json()
            assert sdata["ok"] is True
            assert sdata["name"] == "Sophia"
            assert sdata["assigned_count"] == 1
            assert sdata["person_id"]

    def test_step1_ui_markers_and_static_csp_hygiene(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        app = web_server.create_app()
        with TestClient(app) as client:
            r_html = client.get("/")
            assert r_html.status_code == 200
            html = r_html.text
            for dom_id in (
                "header-job-pill",
                "btn-header-job-cancel",
                "btn-people-reverse-face",
                "btn-lib-reverse-face",
                "reverse-face-modal",
                "rev-face-dropzone",
                "rev-face-picker",
                "rev-face-results",
            ):
                assert f'id="{dom_id}"' in html, f"Missing expected Step 1 DOM ID #{dom_id}"

        web_ui_dir = Path(PROJECT_ROOT) / "web_ui"
        for hf in sorted(web_ui_dir.glob("*.html")):
            txt = hf.read_text(encoding="utf-8")
            assert not _INLINE_SCRIPT_RE.search(txt), f"Inline <script> found in {hf.name}"
            assert "onerror=" not in txt.lower(), f"Inline onerror= found in {hf.name}"
        for jf in sorted(web_ui_dir.glob("*.js")):
            txt = jf.read_text(encoding="utf-8")
            assert "onerror=" not in txt.lower(), f"Inline onerror= found in {jf.name}"
            assert not _NATIVE_DIALOG_RE.search(txt), f"Forbidden native dialog found in {jf.name}"
