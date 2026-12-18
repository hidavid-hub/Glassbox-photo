"""Tests for Library Similar Photo & Time-Burst Stacks."""

from __future__ import annotations

import numpy as np
from fastapi.testclient import TestClient

from backend.library_stacks import cluster_library_stacks
from backend.library_store import LibraryStore
from web_api.server import create_app


def _unit(vals: list[float]) -> np.ndarray:
    arr = np.asarray(vals, dtype=np.float32)
    return arr / np.linalg.norm(arr)


def test_cluster_visual_mode_picks_best_cover_and_preserves_order() -> None:
    items = [
        {"id": 1, "path": "/a/p1.jpg", "quality_score": 60.0, "sharpness": 100.0, "exif_ts": 1000.0},
        {"id": 2, "path": "/a/p2.jpg", "quality_score": 88.0, "sharpness": 240.0, "exif_ts": 2000.0},
        {"id": 3, "path": "/a/p3.jpg", "quality_score": 92.0, "sharpness": 300.0, "exif_ts": 5000.0},
        {"id": 4, "path": "/a/p4.jpg", "quality_score": 70.0, "sharpness": 120.0, "exif_ts": 9000.0},
    ]
    # p1 and p3 are visually almost identical; p2 is distinct; p4 has no embedding
    emb = np.vstack(
        [
            _unit([1.0, 0.05, 0.0, 0.0]),
            _unit([0.0, 1.0, 0.0, 0.0]),
            _unit([0.995, 0.06, 0.0, 0.0]),
            np.zeros(4, dtype=np.float32),
        ]
    )

    res = cluster_library_stacks(items, emb, mode="visual", sensitivity="balanced", only_stacks=False)
    assert res["stack_count"] == 1
    assert res["stacked_items"] == 2
    assert res["single_count"] == 2
    assert len(res["entries"]) == 3
    # Stack sits at position 0 (min index of p1=0, p3=2) and picks p3 as cover (higher quality)
    first = res["entries"][0]
    assert first["kind"] == "stack"
    assert first["count"] == 2
    assert first["items"][0]["id"] == 3
    assert first["items"][1]["id"] == 1
    assert res["entries"][1]["kind"] == "single" and res["entries"][1]["item"]["id"] == 2
    assert res["entries"][2]["kind"] == "single" and res["entries"][2]["item"]["id"] == 4

    only = cluster_library_stacks(items, emb, mode="visual", sensitivity="balanced", only_stacks=True)
    assert only["stack_count"] == 1
    assert only["single_count"] == 0
    assert len(only["entries"]) == 1


def test_cluster_burst_mode_respects_time_window() -> None:
    # Three visually similar photos: p1 & p2 taken 20s apart, p3 taken 2 hours later
    items = [
        {"id": 10, "path": "/b/1.jpg", "quality_score": 70.0, "exif_ts": 10_000.0},
        {"id": 11, "path": "/b/2.jpg", "quality_score": 85.0, "exif_ts": 10_020.0},
        {"id": 12, "path": "/b/3.jpg", "quality_score": 90.0, "exif_ts": 17_200.0},
    ]
    emb = np.vstack(
        [
            _unit([1.0, 0.0, 0.0, 0.0]),
            _unit([0.98, 0.12, 0.0, 0.0]),
            _unit([0.99, 0.08, 0.0, 0.0]),
        ]
    )

    burst = cluster_library_stacks(items, emb, mode="burst", sensitivity="balanced", time_window_sec=120)
    assert burst["stack_count"] == 1
    assert burst["stacked_items"] == 2
    assert burst["single_count"] == 1
    stk = [e for e in burst["entries"] if e["kind"] == "stack"][0]
    assert {it["id"] for it in stk["items"]} == {10, 11}
    assert stk["items"][0]["id"] == 11  # higher quality cover

    visual = cluster_library_stacks(items, emb, mode="visual", sensitivity="balanced")
    assert visual["stack_count"] == 1
    assert visual["stacked_items"] == 3


def test_api_library_stacks_endpoint(tmp_path) -> None:
    db_path = tmp_path / "library.db"
    store = LibraryStore(db_path)
    root_dir = tmp_path / "photos"
    root_dir.mkdir()
    p1 = root_dir / "a.jpg"
    p2 = root_dir / "b.jpg"
    p3 = root_dir / "c.jpg"
    for p in (p1, p2, p3):
        p.write_bytes(b"\xff\xd8\xff\xd9")

    root = store.add_root(str(root_dir))
    rid = int(root["id"])
    store.upsert_items(
        [
            {
                "root_id": rid,
                "canonical_path": str(p1),
                "filename": "a.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "size": 100,
                "mtime": 1000.0,
                "exif_ts": 1000.0,
                "quality_score": 72.0,
            },
            {
                "root_id": rid,
                "canonical_path": str(p2),
                "filename": "b.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "size": 100,
                "mtime": 1015.0,
                "exif_ts": 1015.0,
                "quality_score": 91.0,
            },
            {
                "root_id": rid,
                "canonical_path": str(p3),
                "filename": "c.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "size": 100,
                "mtime": 5000.0,
                "exif_ts": 5000.0,
                "quality_score": 80.0,
            },
        ]
    )
    q = store.query_items(limit=10)
    id_by_name = {it["filename"]: int(it["id"]) for it in q["items"]}
    store.vectors.save(
        [id_by_name["a.jpg"], id_by_name["b.jpg"], id_by_name["c.jpg"]],
        np.vstack(
            [
                _unit([1.0, 0.02, 0.0, 0.0]),
                _unit([0.99, 0.04, 0.0, 0.0]),
                _unit([0.0, 0.0, 1.0, 0.0]),
            ]
        ),
    )

    app = create_app()
    app.state.ctx._library_store = store
    client = TestClient(app)

    resp = client.post(
        "/api/library/stacks",
        json={"mode": "visual", "stack_sensitivity": "balanced", "only_stacks": False},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["stack_count"] == 1
    assert body["stacked_items"] == 2
    assert body["single_count"] == 1
    stk = [e for e in body["entries"] if e["kind"] == "stack"][0]
    assert stk["items"][0]["filename"] == "b.jpg"

    resp_burst = client.post(
        "/api/library/stacks",
        json={"mode": "burst", "stack_sensitivity": "balanced", "time_window_sec": 60, "only_stacks": True},
    )
    assert resp_burst.status_code == 200
    bbody = resp_burst.json()
    assert bbody["stack_count"] == 1
    assert len(bbody["entries"]) == 1


def test_siglip2_and_lite_mobilenet_vector_resolution_and_stack_fallback(tmp_path) -> None:
    import base64
    from backend.hashing_utils import HashCache
    from backend.library_sync import (
        LibrarySyncWorker,
        resolve_active_library_vector_model,
        resolve_library_vision_model,
    )

    assert resolve_library_vision_model("siglip2-base-multilingual") == "siglip2-base-vision-int8.onnx"
    assert resolve_library_vision_model("mobilenetv2-12") == "mobilenetv2-12.onnx"
    assert resolve_library_vision_model("clip-vit-b32") == "clip-vit-b32-vision-int8.onnx"

    # Lite directory with only mobilenetv2-12.onnx -> resolves to mobilenetv2-12
    lite_models = tmp_path / "lite_models"
    lite_models.mkdir()
    (lite_models / "mobilenetv2-12.onnx").write_bytes(b"fake-onnx")
    assert resolve_active_library_vector_model("auto", models_dir=str(lite_models)) == "mobilenetv2-12"

    # Sync worker builds isolated siglip2-base-multilingual index from cached SigLIP 2 embeddings
    db_path = tmp_path / "lib_sig.db"
    store = LibraryStore(db_path)
    cache = HashCache(str(tmp_path / "cache_sig.db"))
    photos = tmp_path / "sig_photos"
    photos.mkdir()
    f1 = photos / "s1.jpg"
    f2 = photos / "s2.jpg"
    from PIL import Image

    Image.new("RGB", (16, 16), (120, 80, 40)).save(str(f1), format="JPEG")
    Image.new("RGB", (16, 16), (122, 82, 42)).save(str(f2), format="JPEG")

    v1 = _unit([1.0] + [0.0] * 767).astype(np.float16)
    v2 = _unit([0.99, 0.05] + [0.0] * 766).astype(np.float16)
    st1, st2 = f1.stat(), f2.stat()
    cache.set(
        str(f1),
        st1.st_size,
        st1.st_mtime_ns,
        "embed:onnx:siglip2-base-vision-int8.onnx",
        "16x16|" + base64.b64encode(v1.tobytes()).decode("ascii"),
    )
    cache.set(
        str(f2),
        st2.st_size,
        st2.st_mtime_ns,
        "embed:onnx:siglip2-base-vision-int8.onnx",
        "16x16|" + base64.b64encode(v2.tobytes()).decode("ascii"),
    )

    store.add_root(str(photos))
    worker = LibrarySyncWorker(store=store, hash_cache=cache)
    summary = worker.sync(compute_clip=False, model_id="siglip2-base-multilingual", models_dir=str(lite_models))
    assert summary["vectors_indexed"] == 2
    assert summary["model_id"] == "siglip2-base-multilingual"
    assert store.get_vector_index("siglip2-base-multilingual").count() == 2

    # Stack endpoint finds stacks via fallback even when CLIP index is empty
    app = create_app()
    app.state.ctx._library_store = store
    client = TestClient(app)
    resp = client.post("/api/library/stacks", json={"mode": "visual", "stack_sensitivity": "balanced"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["stack_count"] == 1
    assert body["model_id"] == "siglip2-base-multilingual"
    cache.close()


def test_stale_non_empty_clip_index_falls_back_to_higher_coverage_siglip2_in_lite_exe(
    tmp_path: Path, monkeypatch
) -> None:
    """Regression: when `library_clip.npy` exists with older unrelated IDs while newer folders
    were synced into `library_vec_siglip2-base-multilingual.npy`, a Lite `.exe` (where SigLIP 2
    ONNX is not present in `_internal/models`) must pick `siglip2-base-multilingual` by candidate
    coverage instead of getting stuck on the stale non-empty `clip-vit-b32` index (`0 stacks`).
    """
    from fastapi.testclient import TestClient
    from PIL import Image
    from backend.library_store import LibraryStore
    from backend.library_sync import LibrarySyncWorker
    from backend.hashing_utils import HashCache
    import web_api.server as server_mod

    photos = tmp_path / "active_folder"
    photos.mkdir()
    for name in ("shot1.jpg", "shot2.jpg"):
        Image.new("RGB", (64, 64), (110, 150, 190)).save(photos / name, format="JPEG")

    lite_only_models = tmp_path / "lite_models"
    lite_only_models.mkdir()
    (lite_only_models / "mobilenetv2-12.onnx").write_bytes(b"stub")
    monkeypatch.setattr(server_mod, "MODELS_DIR", str(lite_only_models))

    store = LibraryStore(tmp_path / "library.db")
    cache = HashCache(str(tmp_path / "hash_cache.db"))
    try:
        store.add_root(str(photos))
        worker = LibrarySyncWorker(store=store, hash_cache=cache)
        worker.sync(compute_clip=False, models_dir=str(lite_only_models))

        online_ids = [mid for mid, _ in store.get_all_online_id_paths()]
        assert len(online_ids) == 2

        # 1. Seed a NON-EMPTY stale `clip-vit-b32` (`library_clip.npy`) with old deleted/other IDs!
        stale_mat = np.ones((3, 512), dtype=np.float32)
        store.get_vector_index("clip-vit-b32").save([9001, 9002, 9003], stale_mat)

        # 2. Seed `siglip2-base-multilingual` with 100% coverage of the active folder's IDs!
        v = np.zeros((2, 768), dtype=np.float32)
        v[0, 0] = 1.0
        v[1, 0] = 0.995
        v[1, 1] = 0.099
        store.get_vector_index("siglip2-base-multilingual").save(online_ids, v)

        app = server_mod.create_app()
        app.state.ctx._library_store = store
        with TestClient(app) as client:
            resp = client.post("/api/library/stacks", json={"mode": "visual", "stack_sensitivity": "balanced"})
            assert resp.status_code == 200
            body = resp.json()
            assert body["used_embeddings"] == 2
            assert body["stack_count"] == 1
            assert body["model_id"] == "siglip2-base-multilingual"
    finally:
        cache.close()


def test_frozen_exe_resolve_models_dir_persists_user_models_across_rebuilds(tmp_path: Path) -> None:
    """Verifies that frozen `.exe` builds use `~/.GlassBoxPhoto/models` seeded from `_internal/models`
    so user-downloaded AI models are never wiped when rebuilding or updating the `.exe`.
    """
    from pathlib import Path
    from config import resolve_models_dir

    app_dir = tmp_path / ".GlassBoxPhoto"
    bundled_v1 = tmp_path / "dist_v1" / "_internal" / "models"
    bundled_v1.mkdir(parents=True)
    (bundled_v1 / "mobilenetv2-12.onnx").write_bytes(b"lite-bundled-v1")
    (bundled_v1 / "world_countries_110m.geojson").write_bytes(b"{}")

    # Unfrozen dev mode keeps bundled_dir directly
    assert resolve_models_dir(str(app_dir), str(bundled_v1), is_frozen=False) == str(bundled_v1)

    # First frozen launch seeds `~/.GlassBoxPhoto/models`
    user_models = Path(resolve_models_dir(str(app_dir), str(bundled_v1), is_frozen=True))
    assert user_models == app_dir / "models"
    assert (user_models / "mobilenetv2-12.onnx").read_bytes() == b"lite-bundled-v1"

    # Simulate user downloading SigLIP 2 via Model Manager
    (user_models / "siglip2-base-vision-int8.onnx").write_bytes(b"user-downloaded-siglip2")

    # Simulate `.exe` upgrade/rebuild wiping `dist_v1` and creating fresh Lite `dist_v2`
    bundled_v2 = tmp_path / "dist_v2" / "_internal" / "models"
    bundled_v2.mkdir(parents=True)
    (bundled_v2 / "mobilenetv2-12.onnx").write_bytes(b"lite-bundled-v2")

    user_models_after = Path(resolve_models_dir(str(app_dir), str(bundled_v2), is_frozen=True))
    assert user_models_after == user_models
    assert (user_models_after / "siglip2-base-vision-int8.onnx").read_bytes() == b"user-downloaded-siglip2"


def test_frozen_user_data_subdirs_taste_coverage_and_siglip2_video_status(
    tmp_path, monkeypatch
) -> None:
    """Verifies frozen `profiles`/`sessions`/`exports` persistence, Personal Taste coverage-aware
    vector selection in Lite `.exe`, and `/api/video/index-status` reporting SigLIP 2 frames.
    """
    from pathlib import Path
    from fastapi.testclient import TestClient
    from PIL import Image
    from config import resolve_user_data_subdir
    from backend.library_store import LibraryStore
    from backend.library_sync import LibrarySyncWorker
    from backend.hashing_utils import HashCache
    import web_api.server as server_mod

    # 1. Frozen user data subdirs migrate legacy `<exe_dir>/profiles` once into `~/.GlassBoxPhoto/profiles`
    app_dir = tmp_path / ".GlassBoxPhoto"
    exe_dir = tmp_path / "dist" / "GlassBoxPhoto"
    (exe_dir / "profiles").mkdir(parents=True)
    (exe_dir / "profiles" / "MyPreset.json").write_text('{"mode":"similar"}', encoding="utf-8")

    assert resolve_user_data_subdir(str(app_dir), str(exe_dir), "profiles", is_frozen=False) == str(
        exe_dir / "profiles"
    )
    migrated = Path(resolve_user_data_subdir(str(app_dir), str(exe_dir), "profiles", is_frozen=True))
    assert migrated == app_dir / "profiles"
    assert (migrated / "MyPreset.json").read_text(encoding="utf-8") == '{"mode":"similar"}'

    # 2. Personal Taste ("Cull like Me") & Video Index Status in Lite `.exe` with SigLIP 2 vectors/frames
    photos = tmp_path / "taste_folder"
    photos.mkdir()
    for idx in range(30):
        Image.new("RGB", (32, 32), (40 + idx * 5, 100, 160)).save(photos / f"img_{idx:02d}.jpg", format="JPEG")
    vid = photos / "clip.mp4"
    vid.write_bytes(b"stub-video")

    lite_models = tmp_path / "lite_models_only"
    lite_models.mkdir()
    (lite_models / "mobilenetv2-12.onnx").write_bytes(b"stub")
    monkeypatch.setattr(server_mod, "MODELS_DIR", str(lite_models))
    monkeypatch.setattr(server_mod, "APP_DIR", str(app_dir))
    monkeypatch.setattr(server_mod, "SETTINGS_FILE", str(app_dir / "settings.json"))
    monkeypatch.setattr(server_mod, "PEOPLE_DB", str(app_dir / "people.db"))
    monkeypatch.setattr(server_mod, "LAST_SESSION_FILE", str(app_dir / "sessions" / "last_session.json"))

    store = LibraryStore(tmp_path / "taste_lib.db")
    cache = HashCache(str(tmp_path / "taste_cache.db"))
    try:
        store.add_root(str(photos))
        LibrarySyncWorker(store=store, hash_cache=cache).sync(compute_clip=False, models_dir=str(lite_models))

        img_ids = [mid for mid, p in store.get_all_online_id_paths() if p.lower().endswith(".jpg")]
        vid_ids = [mid for mid, _ in store.get_all_online_video_id_paths()]
        assert len(img_ids) == 30 and len(vid_ids) == 1

        # Mark 15 winners & 15 rejects so Personal Taste has >=15 positives and >=15 negatives
        online_paths = [p for _, p in store.get_all_online_id_paths() if p.lower().endswith(".jpg")]
        store.replace_survey_marks(online_paths[:15], online_paths[15:30])

        # Stale `clip-vit-b32` index (unrelated IDs) + full `mobilenetv2-12` Lite index (1000-D)
        store.get_vector_index("clip-vit-b32").save([9991, 9992], np.ones((2, 512), dtype=np.float32))
        rng = np.random.default_rng(42)
        lite_mat = rng.normal(size=(30, 1000)).astype(np.float32)
        lite_mat[:15, 0] += 3.0
        lite_mat[15:, 0] -= 3.0
        store.get_vector_index("mobilenetv2-12").save(img_ids, lite_mat)

        # Store 4 video scene frames under `siglip2-base-multilingual`
        store.upsert_video_frames(
            vid_ids[0],
            [(float(i * 5), np.ones(768, dtype=np.float32)) for i in range(4)],
            model_id="siglip2-base-multilingual",
        )

        app = server_mod.create_app()
        app.state.ctx._library_store = store
        with TestClient(app) as client:
            r_train = client.post("/api/taste/train", json={"use_unrated_background": True})
            assert r_train.status_code == 200, r_train.text
            t_body = r_train.json()
            assert t_body["trained"] is True
            assert t_body["model_id"] == "mobilenetv2-12"

            r_st = client.get("/api/taste/status")
            assert r_st.status_code == 200
            assert r_st.json()["trained"] is True
            assert r_st.json()["model_id"] == "mobilenetv2-12"

            r_vid = client.get("/api/video/index-status")
            assert r_vid.status_code == 200
            assert r_vid.json()["total_frames_in_db"] == 4
    finally:
        cache.close()


