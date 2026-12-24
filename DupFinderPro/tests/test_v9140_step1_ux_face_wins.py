"""Tests for GlassBox Photo v9.14.0 (Schritt 1) — Persistent Unstack, Re-Match Unnamed Faces & Live Review."""

from __future__ import annotations

from pathlib import Path
import numpy as np
from fastapi.testclient import TestClient
import pytest

from backend.face_identity import DEFAULT_FACE_MATCH_THRESHOLD, PeopleStore
from backend.library_stacks import cluster_library_stacks
from backend.library_store import LibraryStore
from config import APP_VERSION, WEB_UI_DIR
import web_api.server as web_server


def _unit(v: list[float]) -> np.ndarray:
    arr = np.asarray(v, dtype=np.float32)
    return arr / np.linalg.norm(arr)


def test_persistent_stack_exclusions_store_clustering_and_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """stack_exclusions persists in library.db, detaches items from stacks, and resets cleanly."""
    photo_dir = tmp_path / "shoot"
    photo_dir.mkdir()
    p1 = photo_dir / "IMG_01.jpg"
    p2 = photo_dir / "IMG_02.jpg"
    p3 = photo_dir / "IMG_03.jpg"
    for p in (p1, p2, p3):
        p.write_bytes(b"fake-jpg")

    store = LibraryStore(db_path=tmp_path / "library.db")
    rid = store.add_root(str(photo_dir))["id"]
    items = [
        {"id": 1, "root_id": rid, "canonical_path": str(p1), "path": str(p1), "filename": p1.name, "ext": ".jpg", "media_type": "image", "size": 8, "mtime": 1000.0},
        {"id": 2, "root_id": rid, "canonical_path": str(p2), "path": str(p2), "filename": p2.name, "ext": ".jpg", "media_type": "image", "size": 8, "mtime": 1001.0},
        {"id": 3, "root_id": rid, "canonical_path": str(p3), "path": str(p3), "filename": p3.name, "ext": ".jpg", "media_type": "image", "size": 8, "mtime": 1002.0},
    ]
    store.upsert_items(items)

    # Pure engine test: 3 identical embeddings form 1 stack of 3; excluding p2 leaves stack of 2 + 1 single
    vec = _unit([1.0, 0.0, 0.0, 0.0])
    embs = np.vstack([vec, vec, vec])
    full_res = cluster_library_stacks(items, embs, mode="visual", sensitivity="balanced")
    assert full_res["stack_count"] == 1
    assert full_res["stacked_items"] == 3

    excl_res = cluster_library_stacks(items, embs, mode="visual", sensitivity="balanced", excluded_paths={str(p2)})
    assert excl_res["stack_count"] == 1
    assert excl_res["stacked_items"] == 2
    singles = [e["item"]["path"] for e in excl_res["entries"] if e["kind"] == "single"]
    assert singles == [str(p2)]

    # API persistence & reset test
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    monkeypatch.setattr(web_server.AppContext, "get_library_store", lambda self: store)

    app = web_server.create_app(initial_folders=[str(photo_dir)])
    with TestClient(app) as client:
        r_add = client.post("/api/library/stacks/unstack", json={"path": str(p2)})
        assert r_add.status_code == 200
        assert r_add.json()["excluded_count"] == 1

        r_list = client.get("/api/library/stacks/unstacked")
        assert r_list.status_code == 200
        assert r_list.json()["count"] == 1

        r_stacks = client.post("/api/library/stacks", json={"mode": "burst", "sensitivity": "balanced"})
        assert r_stacks.status_code == 200
        assert r_stacks.json()["excluded_count"] == 1

        r_clear = client.delete("/api/library/stacks/unstack")
        assert r_clear.status_code == 200
        assert r_clear.json()["cleared"] == 1
        assert r_clear.json()["excluded_count"] == 0


def test_rematch_unnamed_faces_multi_prototype_and_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """rematch_unnamed_faces matches unnamed clusters against learned multi-prototypes best-first."""
    people_db = tmp_path / "people.db"
    store = PeopleStore(db_path=str(people_db))

    v_front = _unit([1.0, 0.0, 0.0, 0.0])
    v_profile = _unit([0.0, 1.0, 0.0, 0.0])
    # Matches Alice's profile prototype (0.95), NOT frontal centroid (0.0)
    v_match_profile = _unit([0.05, 0.95, 0.0, 0.0])
    # Group photo: face 0 is weaker match (0.55) to v_profile, face 1 is stronger (0.92) -> face 1 wins
    v_grp_weak = _unit([0.0, 0.55, float(np.sqrt(1.0 - 0.55**2)), 0.0])
    v_grp_strong = _unit([0.0, 0.92, 0.0, float(np.sqrt(1.0 - 0.92**2))])
    # Unrelated stranger (orthogonal)
    v_stranger = _unit([0.0, 0.0, 0.0, 1.0])

    p_f1 = str(tmp_path / "alice_front.jpg")
    p_f2 = str(tmp_path / "alice_prof.jpg")
    p_u1 = str(tmp_path / "unnamed_prof.jpg")
    p_grp = str(tmp_path / "group_shot.jpg")
    p_str = str(tmp_path / "stranger.jpg")

    # Train Alice with both frontal & profile multi-prototypes
    a1 = store.assign_face(p_f1, 0, new_person_name="Alice", embedding=v_front, bbox=[0.1, 0.1, 0.2, 0.2])
    assert a1 is not None
    alice_pid = a1["person"]["person_id"]
    store.assign_face(p_f2, 0, target_person_id=alice_pid, embedding=v_profile, bbox=[0.1, 0.1, 0.2, 0.2])

    # Create unnamed clusters
    store.save_clusters(
        [
            {
                "person_id": "u_1",
                "name": "Person 1",
                "is_named": False,
                "is_priority": False,
                "centroid": v_match_profile,
                "members": [{"file_path": p_u1, "face_index": 0, "bbox": [0.1, 0.1, 0.2, 0.2], "conf": 0.95, "eye_sharpness": 50.0, "embedding": v_match_profile.tolist()}],
            },
            {
                "person_id": "u_2",
                "name": "Person 2",
                "is_named": False,
                "is_priority": False,
                "centroid": v_grp_weak,
                "members": [{"file_path": p_grp, "face_index": 0, "bbox": [0.1, 0.1, 0.2, 0.2], "conf": 0.95, "eye_sharpness": 50.0, "embedding": v_grp_weak.tolist()}],
            },
            {
                "person_id": "u_3",
                "name": "Person 3",
                "is_named": False,
                "is_priority": False,
                "centroid": v_grp_strong,
                "members": [{"file_path": p_grp, "face_index": 1, "bbox": [0.5, 0.1, 0.2, 0.2], "conf": 0.95, "eye_sharpness": 50.0, "embedding": v_grp_strong.tolist()}],
            },
            {
                "person_id": "u_4",
                "name": "Person 4",
                "is_named": False,
                "is_priority": False,
                "centroid": v_stranger,
                "members": [{"file_path": p_str, "face_index": 0, "bbox": [0.1, 0.1, 0.2, 0.2], "conf": 0.95, "eye_sharpness": 50.0, "embedding": v_stranger.tolist()}],
            },
        ]
    )

    monkeypatch.setattr(web_server, "PEOPLE_DB", str(people_db))
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    lib_store = LibraryStore(db_path=tmp_path / "library.db")
    monkeypatch.setattr(web_server.AppContext, "get_library_store", lambda self: lib_store)

    app = web_server.create_app()
    with TestClient(app) as client:
        r = client.post("/api/people/rematch-unnamed", json={"threshold": DEFAULT_FACE_MATCH_THRESHOLD})
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["matched_faces"] == 2
        assert body["affected_photos"] == 2
        assert body["affected_people"] == 1
        assert body["remaining_unnamed"] == 2  # u_2 (weaker face in group) + u_4 (stranger)

    pf = store.get_people_for_files([p_u1, p_grp, p_str])
    grp_faces = next(v for k, v in pf.items() if k.endswith("group_shot.jpg"))
    alice_grp = [f for f in grp_faces if f["name"] == "Alice"]
    assert len(alice_grp) == 1
    assert alice_grp[0]["face_index"] == 1  # Best-first selected strong match


def test_v9140_ui_and_release_workflow_contracts():
    """Verifies Step 1 UI IDs, live Review people updater, and release.yml dual-build."""
    ui_dir = Path(WEB_UI_DIR)
    assert tuple(int(p) for p in APP_VERSION.split(".")[:3]) >= (9, 14, 0)

    index_html = (ui_dir / "index.html").read_text(encoding="utf-8")
    assert 'id="btn-lib-reset-unstacked"' in index_html
    assert 'id="btn-people-rematch-unnamed"' in index_html

    review_js = (ui_dir / "review.js").read_text(encoding="utf-8")
    assert "updatePhotoPeople(" in review_js

    app_js = (ui_dir / "app.js").read_text(encoding="utf-8")
    assert "btnPeopleRematchUnnamed" in app_js
    assert "updatePhotoPeople(" in app_js

    release_yml = (Path(WEB_UI_DIR).parent.parent / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "- both" in release_yml
    assert "build_exe.py --models $mode --zip" in release_yml
