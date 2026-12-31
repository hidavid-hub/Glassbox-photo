"""Automated tests for DupFinder Pro v9.8.0 Library Parity & CPU-Fast VLMs."""

from __future__ import annotations

import os
import re
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from backend.library_store import LibraryStore
from backend.vlm_copilot import CURATED_VLM_MODELS


def _seed_diverse_library(tmp_path: Path) -> tuple[LibraryStore, int, Path]:
    """Creates an isolated LibraryStore seeded with diverse EXIF, Face AI, OCR, Clutter, and health items."""
    root_dir = tmp_path / "archive"
    root_dir.mkdir(exist_ok=True)
    store = LibraryStore(db_path=str(tmp_path / "library.db"))
    root = store.add_root(str(root_dir))
    root_id = int(root["id"])

    items = [
        {
            "root_id": root_id,
            "canonical_path": str(root_dir / "portrait_50.jpg"),
            "filename": "portrait_50.jpg",
            "ext": ".jpg",
            "media_type": "image",
            "size": 4_200_000,
            "mtime": 1740000100.0,
            "mtime_ns": 1740000100_000_000_000,
            "year": 2025,
            "month": 6,
            "camera": "Nikon Z6 II",
            "lens": "NIKKOR Z 50mm f/1.8 S",
            "focal_35mm": 50.0,
            "aperture": 1.8,
            "iso": 200,
            "sharpness": 320.0,
            "quality_score": 92.0,
            "aesthetic_score": 84.0,
            "any_smile": 1,
            "any_eye_contact": 1,
            "is_blink": 0,
            "clutter_type": "",
            "exposure_status": "balanced",
            "xmp_rating": 5,
            "people": ["Christian"],
        },
        {
            "root_id": root_id,
            "canonical_path": str(root_dir / "tele_blur_screen.png"),
            "filename": "tele_blur_screen.png",
            "ext": ".png",
            "media_type": "image",
            "size": 1_800_000,
            "mtime": 1740000200.0,
            "mtime_ns": 1740000200_000_000_000,
            "year": 2025,
            "month": 6,
            "camera": "Sony A7 IV",
            "lens": "FE 85mm F1.4 GM",
            "focal_35mm": 85.0,
            "aperture": 1.4,
            "iso": 1600,
            "sharpness": 12.0,
            "quality_score": 25.0,
            "aesthetic_score": 30.0,
            "any_smile": 0,
            "any_eye_contact": 0,
            "is_blink": 0,
            "clutter_type": "screenshot",
            "exposure_status": "overexposed",
            "xmp_rating": 1,
        },
        {
            "root_id": root_id,
            "canonical_path": str(root_dir / "marathon_bib.jpg"),
            "filename": "marathon_bib.jpg",
            "ext": ".jpg",
            "media_type": "image",
            "size": 3_100_000,
            "mtime": 1740000300.0,
            "mtime_ns": 1740000300_000_000_000,
            "year": 2025,
            "month": 7,
            "camera": "Canon R6",
            "lens": "RF 35mm F1.8",
            "focal_35mm": 35.0,
            "aperture": 2.8,
            "iso": 400,
            "sharpness": 240.0,
            "quality_score": 82.0,
            "aesthetic_score": 76.0,
            "any_smile": 0,
            "any_eye_contact": 1,
            "is_blink": 0,
            "clutter_type": "",
            "exposure_status": "balanced",
            "ocr_text": "Berlin Marathon 2025 Bib 4219",
        },
        {
            "root_id": root_id,
            "canonical_path": str(root_dir / "blink_shot.jpg"),
            "filename": "blink_shot.jpg",
            "ext": ".jpg",
            "media_type": "image",
            "size": 2_900_000,
            "mtime": 1740000400.0,
            "mtime_ns": 1740000400_000_000_000,
            "year": 2025,
            "month": 7,
            "camera": "Nikon Z6 II",
            "lens": "NIKKOR Z 50mm f/1.8 S",
            "focal_35mm": 50.0,
            "aperture": 2.0,
            "iso": 100,
            "sharpness": 290.0,
            "quality_score": 88.0,
            "aesthetic_score": 80.0,
            "any_smile": 1,
            "any_eye_contact": 0,
            "is_blink": 1,
            "clutter_type": "",
            "exposure_status": "balanced",
        },
        {
            "root_id": root_id,
            "canonical_path": str(root_dir / "sharp_2024_landscape.jpg"),
            "filename": "sharp_2024_landscape.jpg",
            "ext": ".jpg",
            "media_type": "image",
            "size": 5_000_000,
            "mtime": 1710000000.0,
            "mtime_ns": 1710000000_000_000_000,
            "year": 2024,
            "month": 5,
            "camera": "Nikon Z6 II",
            "lens": "NIKKOR Z 24-70mm f/2.8 S",
            "focal_35mm": 24.0,
            "aperture": 8.0,
            "iso": 100,
            "sharpness": 350.0,
            "quality_score": 95.0,
            "aesthetic_score": 91.0,
            "any_smile": 0,
            "any_eye_contact": 0,
            "is_blink": 0,
            "clutter_type": "",
            "exposure_status": "balanced",
        },
        {
            "root_id": root_id,
            "canonical_path": str(root_dir / "clip_movie.mp4"),
            "filename": "clip_movie.mp4",
            "ext": ".mp4",
            "media_type": "video",
            "size": 12_500_000,
            "mtime": 1740000500.0,
            "mtime_ns": 1740000500_000_000_000,
            "year": 2025,
            "month": 8,
        },
        {
            "root_id": root_id,
            "canonical_path": str(root_dir / "empty_corrupt.jpg"),
            "filename": "empty_corrupt.jpg",
            "ext": ".jpg",
            "media_type": "image",
            "size": 0,
            "mtime": 1740000600.0,
            "mtime_ns": 1740000600_000_000_000,
            "year": 2025,
            "month": 8,
            "integrity_status": "zero_byte",
        },
        {
            "root_id": root_id,
            "canonical_path": str(root_dir / "bitrot_file.jpg"),
            "filename": "bitrot_file.jpg",
            "ext": ".jpg",
            "media_type": "image",
            "size": 2_000_000,
            "mtime": 1740000700.0,
            "mtime_ns": 1740000700_000_000_000,
            "year": 2025,
            "month": 8,
            "sharpness": 210.0,
            "quality_score": 78.0,
            "integrity_status": "suspected_bitrot",
        },
    ]
    store.upsert_items(items)
    # Mark bitrot_file.jpg explicitly in integrity_status in case upsert_items doesn't set it
    with store._lock, store._connect() as conn:
        conn.execute(
            "UPDATE media_items SET integrity_status = 'suspected_bitrot' WHERE filename = 'bitrot_file.jpg'"
        )
        conn.execute(
            "UPDATE media_items SET integrity_status = 'zero_byte' WHERE filename = 'empty_corrupt.jpg'"
        )
    return store, root_id, root_dir


# ---------------------------------------------------------------------------
# 1. CPU-Fast VLM Catalog
# ---------------------------------------------------------------------------


def test_cpu_fast_vlm_catalog():
    assert len(CURATED_VLM_MODELS) == 10
    top5 = CURATED_VLM_MODELS[:5]
    assert [m["id"] for m in top5] == [
        "qwen3.5:0.8b",
        "lfm3-vl:2b",
        "qwen3-vl:2b",
        "moondream:1.8b",
        "granite3.2-vision:2b",
    ]
    for m in top5:
        assert "CPU-Fast" in m["tags"]
        assert float(m["size_gb"]) <= 2.5


# ---------------------------------------------------------------------------
# 2. Library Compound Keyword Search (GET /api/library/query)
# ---------------------------------------------------------------------------


def test_library_compound_keyword_search(tmp_path: Path, monkeypatch):
    import web_api.server as srv

    store, _, _ = _seed_diverse_library(tmp_path)
    monkeypatch.setattr(srv, "PEOPLE_DB", str(tmp_path / "people.db"))
    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    client = TestClient(app)

    # EXIF + Face AI compound query
    r1 = client.get("/api/library/query", params={"q": "50mm, smile, eyecontact", "semantic": "false"})
    assert r1.status_code == 200
    d1 = r1.json()
    assert [it["filename"] for it in d1["items"]] == ["portrait_50.jpg"]
    assert "EXIF" in d1["parsed_sources"]
    assert "Face AI" in d1["parsed_sources"]

    # Focal >80mm + blurry + screenshot
    r2 = client.get("/api/library/query", params={"q": ">80mm, blurry, screenshot", "semantic": "false"})
    assert r2.status_code == 200
    d2 = r2.json()
    assert [it["filename"] for it in d2["items"]] == ["tele_blur_screen.png"]

    # OCR FTS5 search
    r3 = client.get("/api/library/query", params={"q": "text:marathon", "semantic": "false"})
    assert r3.status_code == 200
    d3 = r3.json()
    assert [it["filename"] for it in d3["items"]] == ["marathon_bib.jpg"]
    assert "OCR" in d3["parsed_sources"]

    # Sensitivity parameter reflected cleanly
    for sens in ("strict", "balanced", "broad"):
        rs = client.get(
            "/api/library/query",
            params={"q": "50mm", "semantic": "false", "sensitivity": sens},
        )
        assert rs.status_code == 200
        assert rs.json()["sensitivity"] == sens

    # Plain filename search stays 100% backward-compatible
    r_plain = client.get("/api/library/query", params={"q": "portrait_50", "semantic": "false"})
    assert r_plain.status_code == 200
    assert [it["filename"] for it in r_plain.json()["items"]] == ["portrait_50.jpg"]

    # Minus exclude terms (-term) work in SQL and semantic modes without SQL column errors
    r_excl = client.get("/api/library/query", params={"q": "portrait, -blur", "semantic": "true"})
    assert r_excl.status_code == 200
    assert "portrait_50.jpg" in [it["filename"] for it in r_excl.json()["items"]]
    assert "tele_blur_screen.png" not in [it["filename"] for it in r_excl.json()["items"]]

    # Smart Album with q + semantic=True + -exclude persists and queries cleanly
    r_col = client.post(
        "/api/library/collections",
        json={
            "name": "Portraits No Blur",
            "kind": "smart",
            "query": {"q": "portrait, -blur", "semantic": True},
            "paths": [],
        },
    )
    assert r_col.status_code == 200
    cid = r_col.json()["collection"]["id"]
    r_smart = client.get("/api/library/query", params={"collection_id": cid})
    assert r_smart.status_code == 200
    assert "portrait_50.jpg" in [it["filename"] for it in r_smart.json()["items"]]


# ---------------------------------------------------------------------------
# 3. Library Smart Highlights (POST /api/library/highlights)
# ---------------------------------------------------------------------------


def test_library_smart_highlights_with_and_without_embeddings(tmp_path: Path, monkeypatch):
    import web_api.server as srv

    store, _, _ = _seed_diverse_library(tmp_path)
    monkeypatch.setattr(srv, "PEOPLE_DB", str(tmp_path / "people.db"))
    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    client = TestClient(app)

    # 3a) Without embeddings (graceful fallback) + exclude_blinks & exclude_blurry
    r_no_vec = client.post(
        "/api/library/highlights",
        json={
            "count": 2,
            "diversity": 0.5,
            "exclude_blinks": True,
            "exclude_blurry": True,
        },
    )
    assert r_no_vec.status_code == 200
    d_nv = r_no_vec.json()
    assert d_nv["ok"] is True
    assert len(d_nv["items"]) <= 2
    assert d_nv["diagnostics"]["used_embeddings"] == 0
    picked_names = {it["filename"] for it in d_nv["items"]}
    assert "blink_shot.jpg" not in picked_names
    assert "tele_blur_screen.png" not in picked_names

    # 3b) Year filter scoping (year=2025 excludes sharp_2024_landscape.jpg)
    r_y = client.post(
        "/api/library/highlights",
        json={"count": 5, "year": 2025, "exclude_blinks": True, "exclude_blurry": True},
    )
    assert r_y.status_code == 200
    names_2025 = {it["filename"] for it in r_y.json()["items"]}
    assert "sharp_2024_landscape.jpg" not in names_2025
    assert "blink_shot.jpg" not in names_2025

    # 3c) With cached embeddings (save under the server's active semantic model_id)
    active_model_id = str(d_nv["diagnostics"].get("model_id") or "clip-vit-b32")
    all_rows = store.query_items(media_type="image", limit=50)["items"]
    ids = [int(it["id"]) for it in all_rows]
    rng = np.random.default_rng(7)
    mat = rng.normal(0.0, 1.0, size=(len(ids), 512)).astype(np.float32)
    mat /= np.linalg.norm(mat, axis=1, keepdims=True)
    store.get_vector_index(active_model_id).save(ids, mat)

    r_vec = client.post(
        "/api/library/highlights",
        json={"count": 3, "exclude_blinks": True, "exclude_blurry": True},
    )
    assert r_vec.status_code == 200
    d_v = r_vec.json()
    assert d_v["ok"] is True
    assert d_v["diagnostics"]["used_embeddings"] == len(ids)
    assert len(d_v["items"]) <= 3


# ---------------------------------------------------------------------------
# 4. Library Dashboard Overview & Capabilities
# ---------------------------------------------------------------------------


def test_library_dashboard_overview_and_capabilities(tmp_path: Path, monkeypatch):
    import web_api.server as srv

    store, root_id, root_dir = _seed_diverse_library(tmp_path)
    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    client = TestClient(app)

    r_cap = client.get("/api/capabilities")
    assert r_cap.status_code == 200
    caps = r_cap.json()
    assert caps["library_compound_search"] is True
    assert caps["library_highlights"] is True
    assert caps["library_dashboard"] is True

    r_dash = client.get("/api/library/dashboard")
    assert r_dash.status_code == 200
    d = r_dash.json()
    assert d["ok"] is True
    assert d["has_data"] is True
    assert d["source"] == "library"

    summary = d["summary"]
    assert summary["total_items"] == 8
    assert summary["total_photos"] == 7
    assert summary["total_videos"] == 1
    assert summary["total_bytes"] > 0
    assert summary["online_roots"] == 1
    assert summary["offline_roots"] == 0
    assert summary["blurry_count"] >= 1
    assert summary["clutter_count"] >= 1

    # space_by_folder & folder_meta with root_id
    assert len(d["space_by_folder"]) == 1
    folder_key = next(iter(d["folder_meta"]))
    assert d["folder_meta"][folder_key]["root_id"] == root_id

    # space_by_type
    assert ".jpg" in d["space_by_type"]
    assert ".mp4" in d["space_by_type"]

    # health_issues includes both 0-byte and suspected_bitrot
    reasons = {h["reason"] for h in d["health_issues"]}
    assert "0-Byte File" in reasons
    assert "Suspected Bit-Rot" in reasons


# ---------------------------------------------------------------------------
# 5. Frontend Contract & Hygiene Check
# ---------------------------------------------------------------------------


def test_v980_frontend_contract_and_hygiene():
    web_ui = Path(__file__).resolve().parent.parent / "web_ui"
    idx_html = (web_ui / "index.html").read_text(encoding="utf-8")
    for dom_id in (
        "tab-label-results",
        "lib-sensitivity-select",
        "btn-lib-highlights",
        "lib-highlights-modal",
    ):
        assert dom_id in idx_html, f"Missing DOM ID {dom_id} in index.html"

    inline_re = re.compile(r"""\bon(?:click|error|change)\s*=\s*["']""", re.IGNORECASE)
    modal_re = re.compile(r"\bwindow\.(?:alert|confirm|prompt)\s*\(")
    for fname in ("library.js", "dashboard.js", "vlm.js", "autotag.js"):
        txt = (web_ui / fname).read_text(encoding="utf-8")
        assert not inline_re.search(txt), f"Inline handler found in {fname}"
        assert not modal_re.search(txt), f"Blocking window dialog found in {fname}"


def test_autotag_apply_mirrors_xmp_tags_to_library_exif_and_undo(tmp_path: Path, monkeypatch):
    from PIL import Image
    import web_api.server as srv

    store, _root_id, root_dir = _seed_diverse_library(tmp_path)
    target_path = str(root_dir / "portrait_50.jpg")
    Image.new("RGB", (64, 64), (120, 140, 160)).save(target_path, format="JPEG")

    monkeypatch.setattr(srv, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(srv, "PEOPLE_DB", str(tmp_path / "people.db"))
    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    monkeypatch.setattr(srv.AppContext, "get_active_catalog_adapter", lambda self: None)
    client = TestClient(app)

    # Apply Auto-Tags + plain Custom Tags (incl. spaces & German umlauts)
    r_apply = client.post(
        "/api/autotag/apply",
        json={
            "items": {
                target_path: [
                    "dupfinder|ai|scene|sunset",
                    "dupfinder|ai|subject|portrait",
                    "Gin Glas",
                    "Urlaub München",
                ],
            }
        },
    )
    assert r_apply.status_code == 200
    body = r_apply.json()
    assert body["ok"] is True
    assert body["xmp_files"] == 1
    assert body["xmp_tags"] >= 4

    # 1) Library query immediately reflects mirrored xmp_tags including custom tags
    r_lib = client.get("/api/library/query", params={"q": "portrait_50"})
    assert r_lib.status_code == 200
    lib_items = r_lib.json()["items"]
    assert len(lib_items) == 1
    tags_in_db = set(lib_items[0].get("xmp_tags") or [])
    assert any("sunset" in t.lower() for t in tags_in_db), f"Expected sunset in {tags_in_db}"
    assert "Gin Glas" in tags_in_db, f"Expected custom tag 'Gin Glas' in {tags_in_db}"
    assert "Urlaub München" in tags_in_db, f"Expected custom tag 'Urlaub München' in {tags_in_db}"

    # 2) /api/exif immediately returns live xmp_tags from disk including custom tags
    r_exif = client.get("/api/exif", params={"path": target_path})
    assert r_exif.status_code == 200
    exif_tags = set(r_exif.json().get("xmp_tags") or [])
    assert any("sunset" in t.lower() for t in exif_tags), f"Expected sunset in /api/exif {exif_tags}"
    assert "Gin Glas" in exif_tags, f"Expected custom tag 'Gin Glas' in /api/exif {exif_tags}"
    assert "Urlaub München" in exif_tags, f"Expected custom tag 'Urlaub München' in /api/exif {exif_tags}"

    # 2b) Re-opening Auto-Tag suggest shows saved custom tags in existing_tags
    r_sug = client.post("/api/autotag/suggest", json={"paths": [target_path]})
    assert r_sug.status_code == 200
    sug_items = r_sug.json()["items"]
    assert len(sug_items) == 1
    existing_in_modal = set(sug_items[0].get("existing_tags") or [])
    assert "Gin Glas" in existing_in_modal
    assert "Urlaub München" in existing_in_modal

    # 3) Undo removes created .xmp sidecar AND clears mirrored tags in library.db
    r_undo = client.post("/api/actions/undo")
    assert r_undo.status_code == 200
    r_lib_after = client.get("/api/library/query", params={"q": "portrait_50"})
    assert r_lib_after.status_code == 200
    after_tags = set(r_lib_after.json()["items"][0].get("xmp_tags") or [])
    assert not any("sunset" in t.lower() for t in after_tags)
    assert "Gin Glas" not in after_tags


def test_autotag_js_auto_commits_pending_custom_tags():
    autotag_js = (Path(__file__).resolve().parent.parent / "web_ui" / "autotag.js").read_text(encoding="utf-8")
    assert "flushPendingCustomTagInputs()" in autotag_js
    assert "parseCustomTagInput(" in autotag_js
    assert "getPendingCustomTagsForIdx(" in autotag_js
    assert 'addEventListener("input"' in autotag_js


def test_library_inspector_live_xmp_metadata_and_ai_buttons(tmp_path: Path, monkeypatch):
    from PIL import Image
    import web_api.server as srv

    lib_ui_dir = Path(__file__).resolve().parent.parent / "web_ui"
    lib_js = (
        (lib_ui_dir / "library.js").read_text(encoding="utf-8")
        + "\n"
        + (lib_ui_dir / "library_inspector.js").read_text(encoding="utf-8")
    )
    assert 'id="btn-lib-insp-autotag"' in lib_js
    assert 'id="btn-lib-insp-caption"' in lib_js
    assert 'id="lib-insp-xmp-title-row"' in lib_js
    assert 'id="lib-insp-xmp-desc-row"' in lib_js

    store, _root_id, root_dir = _seed_diverse_library(tmp_path)
    target_path = str(root_dir / "portrait_50.jpg")
    Image.new("RGB", (64, 64), (110, 130, 150)).save(target_path, format="JPEG")

    monkeypatch.setattr(srv, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(srv, "PEOPLE_DB", str(tmp_path / "people.db"))
    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    client = TestClient(app)

    r_meta = client.post(
        "/api/xmp/metadata",
        json={
            "paths": [target_path],
            "rating": 5,
            "label": "Green",
            "title": "Rotes Haus am Berg",
            "description": "Kleines rotes Haus auf einer grünen Wiese.",
        },
    )
    assert r_meta.status_code == 200

    r_exif = client.get("/api/exif", params={"path": target_path})
    assert r_exif.status_code == 200
    ex = r_exif.json()
    assert ex["xmp_rating"] == 5
    assert ex["xmp_label"] == "Green"
    assert ex["xmp_title"] == "Rotes Haus am Berg"
    assert ex["xmp_description"] == "Kleines rotes Haus auf einer grünen Wiese."
