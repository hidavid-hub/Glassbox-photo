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
