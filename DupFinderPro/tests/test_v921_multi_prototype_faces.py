"""Unit, Migration, and API tests for v9.2.1 Phase 1.5:
Multi-Prototype Face Identity (3-5 Sub-Centroids per Person).

All tests use isolated `tmp_path` SQLite DBs — never touching the user's real `people.db`.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sqlite3
import sys

from fastapi.testclient import TestClient
import numpy as np
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend import face_identity as fi_mod
from backend.face_identity import (
    DEFAULT_FACE_CLUSTER_THRESHOLD,
    MAX_PERSON_PROTOTYPES,
    PeopleStore,
    cluster_face_embeddings,
    compute_multi_prototypes,
    match_known_people_for_files,
)
from web_api import server as web_server

_NATIVE_DIALOG_RE = re.compile(r"\bwindow\.(?:alert|confirm|prompt)\s*\(")


def _unit_vec(dim: int, hot: int, jitter: float = 0.0, jitter_idx: int = 0) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    v[hot] = 1.0
    if jitter != 0.0:
        v[jitter_idx] += jitter
    return (v / float(np.linalg.norm(v))).astype(np.float32)


class TestComputeMultiPrototypes:
    def test_empty_and_small_inputs(self):
        assert compute_multi_prototypes([]) == []

        v1 = _unit_vec(16, 0)
        res1 = compute_multi_prototypes([v1])
        assert len(res1) == 1
        assert res1[0][1] == 1
        assert float(np.linalg.norm(res1[0][0])) == pytest.approx(1.0, abs=1e-4)

        v2 = _unit_vec(16, 0, jitter=0.05, jitter_idx=1)
        res2 = compute_multi_prototypes([v1, v2])
        assert len(res2) == 1
        assert res2[0][1] == 2

    def test_tight_single_cluster_stops_early_at_1_prototype(self):
        vecs = [_unit_vec(16, 0, jitter=0.02 * (i + 1), jitter_idx=(i % 5) + 1) for i in range(12)]
        protos = compute_multi_prototypes(vecs, max_prototypes=5)
        assert len(protos) == 1
        assert protos[0][1] == 12

    def test_distinct_2_and_3_clusters_and_max_cap(self):
        # 2 distinct clusters: frontal (axis 0) + profile (axis 1)
        c2 = (
            [_unit_vec(16, 0, jitter=0.02 * i, jitter_idx=8) for i in range(6)]
            + [_unit_vec(16, 1, jitter=0.02 * i, jitter_idx=9) for i in range(4)]
        )
        p2 = compute_multi_prototypes(c2, max_prototypes=5)
        assert len(p2) == 2
        assert sum(cnt for _, cnt in p2) == 10
        assert p2[0][1] >= p2[1][1]
        for vec, _ in p2:
            assert float(np.linalg.norm(vec)) == pytest.approx(1.0, abs=1e-4)

        # 3 distinct clusters: frontal (0) + profile (1) + glasses (2)
        c3 = (
            [_unit_vec(16, 0, jitter=0.02 * i, jitter_idx=8) for i in range(5)]
            + [_unit_vec(16, 1, jitter=0.02 * i, jitter_idx=9) for i in range(4)]
            + [_unit_vec(16, 2, jitter=0.02 * i, jitter_idx=10) for i in range(3)]
        )
        p3 = compute_multi_prototypes(c3, max_prototypes=5)
        assert len(p3) == 3
        assert sum(cnt for _, cnt in p3) == 12

        # 8 distinct orthogonal axes -> capped at max_prototypes=5
        c8 = [_unit_vec(16, axis) for axis in range(8)]
        p_capped = compute_multi_prototypes(c8, max_prototypes=MAX_PERSON_PROTOTYPES)
        assert len(p_capped) <= MAX_PERSON_PROTOTYPES


class TestMultiPrototypeMatchingAndMigration:
    def test_multi_prototype_beats_single_centroid_and_enforces_unique_per_photo(self, tmp_path, monkeypatch):
        db_path = str(tmp_path / "mp_people.db")
        store = PeopleStore(db_path)

        v_frontal = _unit_vec(16, 0)
        v_profile = _unit_vec(16, 1)  # orthogonal to frontal (cos sim = 0.0)

        # Create named person with 15 frontal embeddings
        members = [
            {
                "file_path": f"C:/shoot/frontal_{i:02d}.jpg",
                "face_index": 0,
                "bbox": [0.1, 0.1, 0.3, 0.3],
                "conf": 0.96,
                "eye_sharpness": 350.0,
                "embedding": _unit_vec(16, 0, jitter=0.01 * (i % 5), jitter_idx=4).tolist(),
            }
            for i in range(15)
        ]
        store.save_clusters([
            {
                "person_id": "p_emma",
                "name": "Emma",
                "is_named": True,
                "is_priority": True,
                "centroid": v_frontal,
                "members": members,
            }
        ])

        # Manually train 1 profile embedding via assign_face() -> adds distinct `source='manual'` prototype
        assigned = store.assign_face(
            file_path="C:/shoot/profile_train.jpg",
            face_index=0,
            target_person_id="p_emma",
            embedding=v_profile,
            bbox=[0.2, 0.2, 0.3, 0.3],
            conf=0.95,
            eye_sharpness=310.0,
        )
        assert assigned is not None

        protos = store.get_person_prototypes("p_emma")
        assert len(protos) >= 2
        assert max(float(np.dot(v_profile, pv)) for pv in protos) > 0.95

        # Verify single global mean centroid would FAIL to match v_profile (sim ~ 1/16 << 0.42)
        named_centroids = store.get_named_centroids()
        emma_entry = next(c for c in named_centroids if c["person_id"] == "p_emma")
        single_centroid_sim = float(np.dot(v_profile, emma_entry["centroid"]))
        assert single_centroid_sim < DEFAULT_FACE_CLUSTER_THRESHOLD

        # Multi-prototype clustering MUST match a new profile embedding to Emma!
        v_profile_test = _unit_vec(16, 1, jitter=0.04, jitter_idx=6)
        clusters = cluster_face_embeddings(
            [
                {
                    "file_path": "C:/shoot/new_profile.jpg",
                    "face_index": 0,
                    "bbox": [0.2, 0.2, 0.3, 0.3],
                    "conf": 0.94,
                    "eye_sharpness": 320.0,
                    "embedding": v_profile_test.tolist(),
                },
            ],
            existing_named_centroids=named_centroids,
            threshold=DEFAULT_FACE_CLUSTER_THRESHOLD,
        )
        emma_cl = next(c for c in clusters if c["person_id"] == "p_emma")
        assert any(m["file_path"] == "C:/shoot/new_profile.jpg" for m in emma_cl["members"])

        # identify_faces_in_photo: `used_pids_in_photo` prevents assigning Emma twice in one photo
        monkeypatch.setattr(fi_mod, "is_face_identity_ready", lambda _m=None: True)
        monkeypatch.setattr(
            fi_mod,
            "extract_face_embeddings_batch",
            lambda paths, **kwargs: [
                {
                    "file_path": paths[0],
                    "face_index": 0,
                    "bbox": [0.2, 0.2, 0.3, 0.3],
                    "conf": 0.95,
                    "eye_sharpness": 330.0,
                    "embedding": v_profile_test.tolist(),
                },
                {
                    "file_path": paths[0],
                    "face_index": 1,
                    "bbox": [0.6, 0.2, 0.25, 0.3],
                    "conf": 0.92,
                    "eye_sharpness": 290.0,
                    "embedding": v_frontal.tolist(),
                },
            ],
        )
        id_res = fi_mod.identify_faces_in_photo(
            "C:/shoot/two_faces_same_photo.jpg",
            threshold=DEFAULT_FACE_CLUSTER_THRESHOLD,
            db_path=db_path,
        )
        assert id_res["faces_detected"] == 2
        pids_in_photo = [f["person_id"] for f in id_res["faces"]]
        assert "p_emma" in pids_in_photo
        assert len(set(pids_in_photo)) == 2, f"Same person assigned twice in one photo: {pids_in_photo}"

        # match_known_people_for_files also matches a new profile shot via multi-prototypes
        monkeypatch.setattr(
            fi_mod,
            "extract_face_embeddings_batch",
            lambda paths, **kwargs: [
                {
                    "file_path": paths[0],
                    "face_index": 0,
                    "bbox": [0.2, 0.2, 0.3, 0.3],
                    "conf": 0.95,
                    "eye_sharpness": 330.0,
                    "embedding": v_profile_test.tolist(),
                }
            ],
        )
        matched = match_known_people_for_files(
            ["C:/shoot/auto_match_profile.jpg"],
            threshold=DEFAULT_FACE_CLUSTER_THRESHOLD,
            db_path=db_path,
        )
        assert matched == 1
        by_file = store.get_people_for_files(["C:/shoot/auto_match_profile.jpg"])
        k_auto = os.path.normcase(os.path.normpath("C:/shoot/auto_match_profile.jpg"))
        assert by_file[k_auto][0]["person_id"] == "p_emma"

    def test_legacy_people_db_auto_migration_without_embedding_or_prototypes_table(self, tmp_path):
        db_path = tmp_path / "legacy_people.db"
        v_legacy = _unit_vec(16, 3)

        # Create pre-v9.2.1 schema WITHOUT `face_assignments.embedding` and WITHOUT `person_prototypes`
        with sqlite3.connect(str(db_path)) as conn:
            conn.executescript(
                """
                CREATE TABLE persons (
                    person_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    is_named INTEGER NOT NULL DEFAULT 0,
                    is_priority INTEGER NOT NULL DEFAULT 0,
                    centroid BLOB NOT NULL,
                    cover_path TEXT,
                    cover_bbox TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE face_assignments (
                    assignment_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT NOT NULL,
                    norm_path TEXT NOT NULL,
                    face_index INTEGER NOT NULL,
                    person_id TEXT NOT NULL REFERENCES persons(person_id) ON DELETE CASCADE,
                    bbox TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.0,
                    sharpness REAL NOT NULL DEFAULT 0.0,
                    UNIQUE(norm_path, face_index)
                );
                """
            )
            conn.execute(
                "INSERT INTO persons VALUES (?, ?, 1, 0, ?, NULL, NULL, 100.0, 100.0)",
                ("p_legacy", "Legacy Person", v_legacy.tobytes()),
            )

        store = PeopleStore(str(db_path))
        people = store.list_people()
        assert len(people) == 1
        assert people[0]["person_id"] == "p_legacy"
        assert people[0]["prototype_count"] >= 1

        protos = store.get_person_prototypes("p_legacy")
        assert len(protos) == 1
        assert np.allclose(protos[0], v_legacy, atol=1e-4)

    def test_merge_and_unassign_prototype_consistency_and_ignored_faces(self, tmp_path):
        db_path = str(tmp_path / "merge_unassign.db")
        store = PeopleStore(db_path)

        v1 = _unit_vec(16, 0)
        v2 = _unit_vec(16, 1)
        store.save_clusters([
            {
                "person_id": "p1",
                "name": "Alice",
                "is_named": True,
                "is_priority": False,
                "centroid": v1,
                "members": [
                    {"file_path": "C:/a/1a.jpg", "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.95, "eye_sharpness": 300.0, "embedding": v1.tolist()},
                    {"file_path": "C:/a/1b.jpg", "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.94, "eye_sharpness": 295.0, "embedding": _unit_vec(16, 0, jitter=0.02, jitter_idx=4).tolist()},
                ],
            },
            {
                "person_id": "p2",
                "name": "Person 2",
                "is_named": False,
                "is_priority": False,
                "centroid": v2,
                "members": [
                    {"file_path": "C:/a/2a.jpg", "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.92, "eye_sharpness": 280.0, "embedding": v2.tolist()},
                ],
            },
        ])

        merged = store.merge_people("p2", "p1")
        assert merged is not None
        assert merged["face_count"] == 3
        assert len(store.get_person_prototypes("p1")) >= 2

        # Unassigning C:/a/2a.jpg updates prototypes & records in ignored_faces
        assert store.unassign_face("C:/a/2a.jpg", 0) is True
        assert len(store.get_person_prototypes("p1")) == 1
        with sqlite3.connect(db_path) as conn:
            ign = conn.execute("SELECT COUNT(*) FROM ignored_faces").fetchone()[0]
            assert ign == 1


class TestMultiPrototypeApiAndUiHygiene:
    def test_capabilities_rebuild_prototypes_people_list_and_ui_hygiene(self, tmp_path, monkeypatch):
        people_db = tmp_path / "api_mp_people.db"
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(people_db))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
        monkeypatch.setattr(web_server, "PROFILES_DIR", str(tmp_path / "profiles"))
        monkeypatch.setattr(web_server, "VAULT_DIR", str(tmp_path / "vault"))
        monkeypatch.setattr(web_server, "EXPORTS_DIR", str(tmp_path / "exports"))

        v1 = _unit_vec(16, 0)
        v2 = _unit_vec(16, 1)
        store = PeopleStore(str(people_db))
        store.save_clusters([
            {
                "person_id": "p_clara",
                "name": "Clara",
                "is_named": True,
                "is_priority": True,
                "centroid": v1,
                "members": [
                    {"file_path": "C:/album/c1.jpg", "face_index": 0, "bbox": [0.1, 0.1, 0.3, 0.3], "conf": 0.96, "eye_sharpness": 350.0, "embedding": v1.tolist()},
                    {"file_path": "C:/album/c2.jpg", "face_index": 0, "bbox": [0.2, 0.2, 0.3, 0.3], "conf": 0.94, "eye_sharpness": 320.0, "embedding": _unit_vec(16, 0, jitter=0.02, jitter_idx=5).tolist()},
                    {"file_path": "C:/album/c3.jpg", "face_index": 0, "bbox": [0.2, 0.2, 0.3, 0.3], "conf": 0.93, "eye_sharpness": 310.0, "embedding": v2.tolist()},
                ],
            }
        ])

        app = web_server.create_app()
        with TestClient(app) as client:
            # 1. GET /api/capabilities includes face_multi_prototype: True
            r_cap = client.get("/api/capabilities")
            assert r_cap.status_code == 200
            assert r_cap.json()["face_multi_prototype"] is True

            # 2. POST /api/people/rebuild-prototypes
            r_reb = client.post("/api/people/rebuild-prototypes", json={})
            assert r_reb.status_code == 200
            reb = r_reb.json()
            assert reb["ok"] is True
            assert reb["persons_updated"] == 1
            assert reb["total_prototypes"] >= 2

            # 3. GET /api/people includes prototype_count
            r_list = client.get("/api/people")
            assert r_list.status_code == 200
            people = r_list.json()["people"]
            assert len(people) == 1
            assert people[0]["prototype_count"] >= 2

            # 4. GET / contains current APP_VERSION and #btn-people-rebuild-protos
            from config import APP_VERSION

            r_html = client.get("/")
            assert r_html.status_code == 200
            html = r_html.text
            assert f"v{APP_VERSION}" in html
            assert "9.2.0" not in html
            assert 'id="btn-people-rebuild-protos"' in html

        # 5. Static hygiene across all web_ui/*
        web_ui_dir = Path(PROJECT_ROOT) / "web_ui"
        files = [*sorted(web_ui_dir.glob("*.html")), *sorted(web_ui_dir.glob("*.js"))]
        onerror_hits = [p.name for p in files if "onerror=" in p.read_text(encoding="utf-8").lower()]
        dialog_hits = [p.name for p in files if _NATIVE_DIALOG_RE.search(p.read_text(encoding="utf-8"))]
        assert onerror_hits == [], f"Inline onerror= found: {onerror_hits}"
        assert dialog_hits == [], f"Forbidden native dialog found: {dialog_hits}"
