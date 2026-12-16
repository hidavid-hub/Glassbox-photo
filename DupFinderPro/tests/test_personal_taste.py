"""Tests for DupFinder Pro v9.6.0 Step 2: Personal Taste Model ("Cull like Me")."""

from __future__ import annotations

import os
import re
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.highlight_picker import select_highlights_mmr
from backend.library_store import LibraryStore
from backend.personal_taste import (
    delete_personal_taste_model,
    get_personal_taste_path,
    get_personal_taste_status,
    load_personal_taste_model,
    release_personal_taste_cache,
    score_library_with_taste_model,
    score_single_embedding_taste,
    train_personal_taste_model,
)


def _make_store_with_synthetic_dataset(
    tmp_path: Path,
    *,
    n_pos: int = 20,
    n_neg: int = 20,
    n_unrated: int = 0,
    model_id: str = "clip-vit-b32",
    dim: int = 512,
    seed: int = 123,
) -> tuple[LibraryStore, list[int], list[int], list[int]]:
    """Creates an isolated LibraryStore + vector index with separable pos/neg/unrated items."""
    rng = np.random.default_rng(seed)
    db_path = tmp_path / "library.db"
    store = LibraryStore(db_path=str(db_path))

    root_dir = tmp_path / "photos"
    root_dir.mkdir(exist_ok=True)
    root = store.add_root(str(root_dir))
    root_id = int(root["id"])

    pos_proto = rng.normal(0.0, 1.0, size=(dim,)).astype(np.float32)
    pos_proto /= np.linalg.norm(pos_proto)
    neg_proto = -pos_proto

    items: list[dict] = []
    vecs: list[np.ndarray] = []

    def _add_item(
        idx: int,
        prefix: str,
        rating: int | None,
        sharpness: float,
        smile: bool,
        eye_contact: bool,
        is_blink: bool,
        proto: np.ndarray,
    ) -> None:
        fpath = str(root_dir / f"{prefix}_{idx:03d}.jpg")
        items.append(
            {
                "root_id": root_id,
                "canonical_path": fpath,
                "filename": f"{prefix}_{idx:03d}.jpg",
                "ext": ".jpg",
                "size_bytes": 100_000 + idx,
                "mtime_ns": 1_700_000_000_000_000_000 + idx * 1_000_000,
                "xmp_rating": rating,
                "sharpness": sharpness,
                "focal_35mm": 85.0 if prefix == "pos" else 28.0,
                "aperture": 1.8 if prefix == "pos" else 8.0,
                "exposure_status": "balanced" if prefix == "pos" else "underexposed",
                "any_smile": 1 if smile else 0,
                "any_eye_contact": 1 if eye_contact else 0,
                "is_blink": 1 if is_blink else 0,
            }
        )
        noise = rng.normal(0.0, 0.15, size=(dim,)).astype(np.float32)
        v = proto + noise
        v /= np.linalg.norm(v)
        vecs.append(v)

    for i in range(n_pos):
        _add_item(
            i,
            "pos",
            rating=5,
            sharpness=240.0 + (i % 5) * 10.0,
            smile=True,
            eye_contact=True,
            is_blink=False,
            proto=pos_proto,
        )
    for i in range(n_neg):
        _add_item(
            i,
            "neg",
            rating=1,
            sharpness=35.0 + (i % 5) * 4.0,
            smile=False,
            eye_contact=False,
            is_blink=True,
            proto=neg_proto,
        )
    for i in range(n_unrated):
        _add_item(
            i,
            "unr",
            rating=None,
            sharpness=25.0 + (i % 5) * 3.0,
            smile=False,
            eye_contact=False,
            is_blink=(i % 2 == 0),
            proto=neg_proto,
        )

    store.upsert_items(items)
    all_rows = store.list_all_items_for_taste()
    by_path = {os.path.normcase(str(r["canonical_path"])): int(r["id"]) for r in all_rows}

    pos_ids: list[int] = []
    neg_ids: list[int] = []
    unr_ids: list[int] = []
    ordered_ids: list[int] = []
    for item in items:
        mid = by_path[os.path.normcase(str(item["canonical_path"]))]
        ordered_ids.append(mid)
        if item["filename"].startswith("pos_"):
            pos_ids.append(mid)
        elif item["filename"].startswith("neg_"):
            neg_ids.append(mid)
        else:
            unr_ids.append(mid)

    mat = np.stack(vecs, axis=0).astype(np.float32)
    store.get_vector_index(model_id).save(ordered_ids, mat)
    return store, pos_ids, neg_ids, unr_ids


def test_train_dual_ridge_cv_top_traits_and_scoring(tmp_path: Path):
    release_personal_taste_cache()
    app_dir = str(tmp_path / "app")
    store, pos_ids, neg_ids, _ = _make_store_with_synthetic_dataset(
        tmp_path,
        n_pos=20,
        n_neg=20,
        model_id="clip-vit-b32",
        dim=512,
    )

    status = train_personal_taste_model(
        store,
        model_id="clip-vit-b32",
        use_unrated_background=False,
        app_dir=app_dir,
    )
    assert status["trained"] is True
    assert status["pos_count"] == 20
    assert status["neg_count"] == 20
    assert status["sample_count"] == 40
    assert status["cv_accuracy"] >= 0.85
    assert isinstance(status["top_traits"], list) and len(status["top_traits"]) >= 1
    assert status["used_background_fallback"] is False

    scores = score_library_with_taste_model(
        store,
        model_id="clip-vit-b32",
        app_dir=app_dir,
    )
    assert len(scores) == 40
    pos_scores = [scores[mid] for mid in pos_ids]
    neg_scores = [scores[mid] for mid in neg_ids]
    assert min(pos_scores) > max(neg_scores)
    assert all(0.0 <= s <= 100.0 for s in scores.values())

    updated = store.update_taste_scores_batch(scores)
    assert updated == 40

    queried = store.query_items(sort="taste_desc", limit=40)
    returned_ids = [int(it["id"]) for it in queried["items"]]
    assert set(returned_ids[:20]) == set(pos_ids)
    assert set(returned_ids[20:]) == set(neg_ids)

    # Also verify single-embedding scoring helper works & handles dim mismatch cleanly
    mdl = load_personal_taste_model(model_id="clip-vit-b32", app_dir=app_dir)
    assert mdl is not None
    vec_ids, vec_mat = store.get_vector_index("clip-vit-b32").load_all()
    single = score_single_embedding_taste(vec_mat[0], {"sharpness": 240.0, "any_smile": True}, mdl)
    assert single is not None and 0.0 <= single <= 100.0
    assert score_single_embedding_taste(np.ones(16, dtype=np.float32), {}, mdl) is None


def test_insufficient_samples_and_background_fallback(tmp_path: Path):
    release_personal_taste_cache()
    app_dir = str(tmp_path / "app")

    # 1) <15 positives -> ValueError mentioning counts
    store_small, _, _, _ = _make_store_with_synthetic_dataset(
        tmp_path / "small",
        n_pos=10,
        n_neg=20,
        model_id="clip-vit-b32",
    )
    with pytest.raises(ValueError, match=r"10 positive"):
        train_personal_taste_model(
            store_small,
            model_id="clip-vit-b32",
            use_unrated_background=True,
            app_dir=app_dir,
        )

    # 2) 16 positives, 0 explicit rejects, 25 unrated/blink photos
    store_bg, _, _, _ = _make_store_with_synthetic_dataset(
        tmp_path / "bg",
        n_pos=16,
        n_neg=0,
        n_unrated=25,
        model_id="clip-vit-b32",
    )
    # With use_unrated_background=False -> raises ValueError
    with pytest.raises(ValueError, match=r"0 negative"):
        train_personal_taste_model(
            store_bg,
            model_id="clip-vit-b32",
            use_unrated_background=False,
            app_dir=app_dir,
        )

    # With use_unrated_background=True -> succeeds with used_background_fallback=True
    status = train_personal_taste_model(
        store_bg,
        model_id="clip-vit-b32",
        use_unrated_background=True,
        app_dir=app_dir,
    )
    assert status["trained"] is True
    assert status["used_background_fallback"] is True
    assert status["pos_count"] == 16
    assert status["neg_count"] >= 15
    assert status["cv_accuracy"] >= 0.85


def test_model_isolation_and_allow_pickle_false(tmp_path: Path):
    release_personal_taste_cache()
    app_dir = str(tmp_path / "app")

    store_clip, _, _, _ = _make_store_with_synthetic_dataset(
        tmp_path / "clip",
        n_pos=18,
        n_neg=18,
        model_id="clip-vit-b32",
        dim=512,
        seed=11,
    )
    store_siglip, _, _, _ = _make_store_with_synthetic_dataset(
        tmp_path / "siglip",
        n_pos=18,
        n_neg=18,
        model_id="siglip2-base",
        dim=768,
        seed=22,
    )

    train_personal_taste_model(store_clip, model_id="clip-vit-b32", app_dir=app_dir)
    train_personal_taste_model(store_siglip, model_id="siglip2-base", app_dir=app_dir)

    p_clip = Path(get_personal_taste_path("clip-vit-b32", app_dir=app_dir))
    p_siglip = Path(get_personal_taste_path("siglip2-base", app_dir=app_dir))
    assert p_clip != p_siglip
    assert p_clip.is_file()
    assert p_siglip.is_file()

    # Verify both .npz files load strictly with allow_pickle=False
    with np.load(p_clip, allow_pickle=False) as z1:
        assert z1["w_visual"].shape == (512,)
    with np.load(p_siglip, allow_pickle=False) as z2:
        assert z2["w_visual"].shape == (768,)

    # Reload from disk (bypassing cache)
    release_personal_taste_cache()
    m1 = load_personal_taste_model("clip-vit-b32", app_dir=app_dir)
    m2 = load_personal_taste_model("siglip2-base", app_dir=app_dir)
    assert m1 is not None and m1["visual_dim"] == 512
    assert m2 is not None and m2["visual_dim"] == 768

    # Deleting clip model must NOT delete siglip model
    assert delete_personal_taste_model("clip-vit-b32", app_dir=app_dir) is True
    assert not p_clip.exists()
    assert p_siglip.is_file()
    assert get_personal_taste_status("clip-vit-b32", app_dir=app_dir)["trained"] is False
    assert get_personal_taste_status("siglip2-base", app_dir=app_dir)["trained"] is True


def test_highlights_mmr_personal_taste_weight_respects_blink_and_blur_guards():
    # 5 orthogonal candidates: 1 blink (taste 99), 1 blurry (taste 99), 3 sharp open-eye (taste 95, 60, 20)
    embs = np.eye(5, dtype=np.float32)
    candidates = [
        {
            "path": "blink_fav.jpg",
            "sharpness": 300.0,
            "any_eyes_closed": True,
            "is_blurry": False,
            "taste_score": 99.0,
        },
        {
            "path": "blur_fav.jpg",
            "sharpness": 8.0,
            "any_eyes_closed": False,
            "is_blurry": True,
            "taste_score": 99.0,
        },
        {
            "path": "sharp_low_taste.jpg",
            "sharpness": 200.0,
            "any_eyes_closed": False,
            "is_blurry": False,
            "taste_score": 20.0,
        },
        {
            "path": "sharp_mid_taste.jpg",
            "sharpness": 200.0,
            "any_eyes_closed": False,
            "is_blurry": False,
            "taste_score": 60.0,
        },
        {
            "path": "sharp_high_taste.jpg",
            "sharpness": 200.0,
            "any_eyes_closed": False,
            "is_blurry": False,
            "taste_score": 95.0,
        },
    ]

    picks = select_highlights_mmr(
        candidates,
        embs,
        count=2,
        diversity=0.5,
        exclude_blinks=True,
        exclude_blurry=True,
        personal_taste_weight=0.35,
    )
    picked_paths = [p["path"] for p in picks]
    assert "blink_fav.jpg" not in picked_paths
    assert "blur_fav.jpg" not in picked_paths
    assert picked_paths[0] == "sharp_high_taste.jpg"
    assert picked_paths[1] == "sharp_mid_taste.jpg"


def test_taste_api_endpoints_end_to_end(tmp_path: Path, monkeypatch):
    import web_api.server as srv

    release_personal_taste_cache()
    isolated_app_dir = str(tmp_path / "app_dir")
    os.makedirs(isolated_app_dir, exist_ok=True)
    monkeypatch.setattr(srv, "APP_DIR", isolated_app_dir)

    # Start with an empty store to verify 400 on insufficient samples
    empty_store = LibraryStore(
        db_path=str(tmp_path / "empty_lib.db"),
    )
    populated_store, pos_ids, neg_ids, _ = _make_store_with_synthetic_dataset(
        tmp_path / "pop",
        n_pos=20,
        n_neg=20,
        model_id="clip-vit-b32",
        dim=512,
    )

    active_store = {"current": empty_store}
    app = srv.create_app()
    monkeypatch.setattr(
        srv.AppContext,
        "get_library_store",
        lambda self: active_store["current"],
    )

    client = TestClient(app)

    # 1) Capabilities
    r_cap = client.get("/api/capabilities")
    assert r_cap.status_code == 200
    assert r_cap.json()["personal_taste"] is True

    # 2) Status before training
    r_stat0 = client.get("/api/taste/status", params={"model_id": "clip-vit-b32"})
    assert r_stat0.status_code == 200
    d0 = r_stat0.json()
    assert d0["ok"] is True
    assert d0["trained"] is False

    # 3) Train with insufficient samples -> HTTP 400
    r_fail = client.post(
        "/api/taste/train",
        json={"model_id": "clip-vit-b32", "use_unrated_background": True},
    )
    assert r_fail.status_code == 400

    # 4) Train with valid data -> HTTP 200
    active_store["current"] = populated_store
    r_ok = client.post(
        "/api/taste/train",
        json={"model_id": "clip-vit-b32", "use_unrated_background": False},
    )
    assert r_ok.status_code == 200
    d_ok = r_ok.json()
    assert d_ok["ok"] is True
    assert d_ok["trained"] is True
    assert d_ok["scored_count"] == 40
    assert d_ok["cv_accuracy"] > 0.7

    # 5) Query sorted by taste_desc
    r_q = client.get("/api/library/query", params={"sort": "taste_desc", "limit": 40})
    assert r_q.status_code == 200
    q_items = r_q.json()["items"]
    assert len(q_items) == 40
    taste_scores = [it["taste_score"] for it in q_items]
    assert all(sc is not None for sc in taste_scores)
    assert taste_scores == sorted(taste_scores, reverse=True)
    assert set(int(it["id"]) for it in q_items[:20]) == set(pos_ids)
    assert set(int(it["id"]) for it in q_items[20:]) == set(neg_ids)

    # 6) Delete model -> trained=False and taste_score cleared in library.db
    r_del = client.delete("/api/taste/model", params={"model_id": "clip-vit-b32"})
    assert r_del.status_code == 200
    assert r_del.json()["ok"] is True
    assert r_del.json()["deleted"] is True

    r_stat1 = client.get("/api/taste/status", params={"model_id": "clip-vit-b32"})
    assert r_stat1.status_code == 200
    assert r_stat1.json()["trained"] is False

    r_q2 = client.get("/api/library/query", params={"sort": "taste_desc", "limit": 40})
    assert r_q2.status_code == 200
    assert all(it["taste_score"] is None for it in r_q2.json()["items"])


def test_personal_taste_ui_and_csp_hygiene():
    web_ui_dir = Path(__file__).resolve().parent.parent / "web_ui"
    index_html = (web_ui_dir / "index.html").read_text(encoding="utf-8")
    app_js = (web_ui_dir / "app.js").read_text(encoding="utf-8")
    library_js = (web_ui_dir / "library.js").read_text(encoding="utf-8")
    compare_js = (web_ui_dir / "compare.js").read_text(encoding="utf-8")

    combined = "\n".join([index_html, app_js, library_js, compare_js])
    assert "taste_desc" in index_html
    assert "btn-taste-train" in index_html
    assert "btn-taste-reset" in index_html
    assert "Taste Match" in combined

    # Strict CSP & non-blocking UI hygiene across all web_ui HTML/JS files
    inline_handler_re = re.compile(r"""\bon(?:click|error)\s*=\s*["']""", re.IGNORECASE)
    modal_dialog_re = re.compile(r"\bwindow\.(?:alert|confirm|prompt)\s*\(")
    for asset in web_ui_dir.iterdir():
        if asset.suffix.lower() not in (".html", ".js"):
            continue
        text = asset.read_text(encoding="utf-8")
        assert not inline_handler_re.search(text), f"Inline event handler found in {asset.name}"
        assert not modal_dialog_re.search(text), f"Blocking window dialog found in {asset.name}"
