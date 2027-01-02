"""Unit, Migration, Packaging, API, and Security Hygiene tests for DupFinder Pro v9.4.0 Phase 5b:
- Model-Isolated LibraryVectorIndex (512-D CLIP vs. 768-D SigLIP 2)
- Per-Model `video_frames` isolation & legacy pre-v9.4.0 DB migration
- SigLIP 2 Multilingual Text Encoder, Sigmoid Calibration & SimpleJsonTokenizer
- FastAPI `/api/models/semantic-encoder` & capabilities
- `build_exe.py` bundle manifest & `verify_bundle()` verification
- UI markers & Static CSP Hygiene.
"""

from __future__ import annotations

import json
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

import build_exe
from backend.library_store import LibraryStore
from backend.text_search import (
    TEXT_ENCODER_REGISTRY,
    Siglip2TextEncoder,
    SimpleJsonTokenizer,
    calibrate_siglip2_score,
    get_semantic_encoder_info,
    is_siglip2_ready,
)
from web_api import server as web_server

_INLINE_SCRIPT_RE = re.compile(r"<script\b(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE)
_NATIVE_DIALOG_RE = re.compile(r"\bwindow\.(?:alert|confirm|prompt)\s*\(")


class TestModelIsolatedVectorStorage:
    def test_clip_512d_and_siglip2_768d_isolated_indices_and_legacy_json(self, tmp_path):
        store = LibraryStore(tmp_path / "library.db")

        clip_idx = store.get_vector_index("clip-vit-b32")
        sig_idx = store.get_vector_index("siglip2-base-multilingual")

        assert clip_idx.matrix_path.name == "library_clip.npy"
        assert sig_idx.matrix_path.name == "library_vec_siglip2-base-multilingual.npy"

        # Save 512-D CLIP vectors & 768-D SigLIP 2 vectors independently
        mat_512 = np.zeros((2, 512), dtype=np.float32)
        mat_512[0, 0] = 1.0
        mat_512[1, 1] = 1.0
        assert clip_idx.save([10, 20], mat_512) == 2

        mat_768 = np.zeros((2, 768), dtype=np.float32)
        mat_768[0, 5] = 1.0
        mat_768[1, 6] = 1.0
        assert sig_idx.save([10, 20], mat_768) == 2

        # Sidecar JSON stores structured metadata {"model_id", "dim", "media_ids"}
        sig_meta = json.loads(sig_idx.ids_path.read_text(encoding="utf-8"))
        assert isinstance(sig_meta, dict)
        assert sig_meta["model_id"] == "siglip2-base-multilingual"
        assert sig_meta["dim"] == 768
        assert sig_meta["media_ids"] == [10, 20]

        # Searching 512-D matrix with 768-D query vector cleanly returns [] (zero crash / contamination)
        q_768 = np.zeros(768, dtype=np.float32)
        q_768[5] = 1.0
        assert clip_idx.search(q_768, top_k=5, min_sim=0.01) == []
        sig_hits = sig_idx.search(q_768, top_k=5, min_sim=0.5)
        assert len(sig_hits) == 1 and sig_hits[0][0] == 10

        # Legacy list-only sidecar JSON (`[10, 20]`) still loads cleanly
        clip_idx.ids_path.write_text(json.dumps([10, 20]), encoding="utf-8")
        assert clip_idx.count() == 2
        q_512 = np.zeros(512, dtype=np.float32)
        q_512[1] = 1.0
        clip_hits = clip_idx.search(q_512, top_k=5, min_sim=0.5)
        assert len(clip_hits) == 1 and clip_hits[0][0] == 20

    def test_video_frames_per_model_isolation_and_legacy_migration(self, tmp_path):
        db_path = tmp_path / "legacy_v930_library.db"
        # Create pre-v9.4.0 video_frames table WITHOUT `model_id` and `dim` columns
        with sqlite3.connect(str(db_path)) as conn:
            conn.executescript(
                """
                CREATE TABLE library_roots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT UNIQUE NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    is_protected INTEGER NOT NULL DEFAULT 0,
                    is_offline INTEGER NOT NULL DEFAULT 0,
                    item_count INTEGER NOT NULL DEFAULT 0,
                    last_synced_at REAL NOT NULL DEFAULT 0.0,
                    created_at REAL NOT NULL DEFAULT 0.0
                );
                CREATE TABLE media_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    canonical_path TEXT UNIQUE NOT NULL,
                    root_id INTEGER NOT NULL REFERENCES library_roots(id) ON DELETE CASCADE,
                    filename TEXT NOT NULL,
                    ext TEXT NOT NULL DEFAULT '',
                    media_type TEXT NOT NULL DEFAULT 'video',
                    mtime REAL NOT NULL DEFAULT 0.0,
                    size INTEGER NOT NULL DEFAULT 0,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    exif_ts REAL, year INTEGER, month INTEGER,
                    camera TEXT NOT NULL DEFAULT '', lens TEXT NOT NULL DEFAULT '',
                    focal_35mm REAL, aperture REAL, iso INTEGER,
                    lat REAL, lon REAL, place_tag TEXT NOT NULL DEFAULT '',
                    sharpness REAL, quality_score REAL,
                    exposure_status TEXT NOT NULL DEFAULT '', horizon_tilt REAL,
                    is_blink INTEGER NOT NULL DEFAULT 0, any_smile INTEGER NOT NULL DEFAULT 0,
                    any_eye_contact INTEGER NOT NULL DEFAULT 0, any_talking INTEGER NOT NULL DEFAULT 0,
                    clutter_type TEXT NOT NULL DEFAULT '',
                    xmp_tags TEXT NOT NULL DEFAULT '[]', people_names TEXT NOT NULL DEFAULT '[]',
                    ocr_text TEXT NOT NULL DEFAULT '',
                    is_offline INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL DEFAULT 0.0
                );
                CREATE TABLE video_frames (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    media_id INTEGER NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
                    timestamp_sec REAL NOT NULL,
                    embedding BLOB NOT NULL,
                    updated_at REAL NOT NULL DEFAULT 0.0,
                    UNIQUE(media_id, timestamp_sec)
                );
                """
            )

        # Opening LibraryStore auto-migrates `model_id` and `dim` onto video_frames
        store = LibraryStore(db_path)
        with sqlite3.connect(str(db_path)) as conn:
            vf_cols = {r[1] for r in conn.execute("PRAGMA table_info(video_frames)").fetchall()}
            assert "model_id" in vf_cols
            assert "dim" in vf_cols

        root_dir = tmp_path / "vids"
        root_dir.mkdir()
        rid = store.add_root(str(root_dir))["id"]
        store.upsert_items([
            {"canonical_path": str(root_dir / "clip.mp4"), "root_id": rid, "filename": "clip.mp4", "ext": ".mp4", "media_type": "video", "size": 2048},
        ])
        mid = store.query_items(limit=5)["items"][0]["id"]

        # Store 512-D CLIP frame @ 4.0s and 768-D SigLIP 2 frame @ 12.0s on the SAME media_id
        v_512 = np.zeros(512, dtype=np.float32)
        v_512[3] = 1.0
        v_768 = np.zeros(768, dtype=np.float32)
        v_768[7] = 1.0
        assert store.upsert_video_frames(mid, [(4.0, v_512)], model_id="clip-vit-b32") == 1
        assert store.upsert_video_frames(mid, [(12.0, v_768)], model_id="siglip2-base-multilingual") == 1

        # Searches are strictly isolated by model_id
        hits_clip = store.search_video_frames(v_512, model_id="clip-vit-b32", min_sim=0.5)
        assert mid in hits_clip and hits_clip[mid][1] == pytest.approx(4.0, abs=0.05)

        hits_sig = store.search_video_frames(v_768, model_id="siglip2-base-multilingual", min_sim=0.5)
        assert mid in hits_sig and hits_sig[mid][1] == pytest.approx(12.0, abs=0.05)

        # Cross-model query returns empty (zero dim mismatch crash)
        assert store.search_video_frames(v_768, model_id="clip-vit-b32", min_sim=0.5) == {}


class TestSiglip2EncoderAndTokenizer:
    def test_registry_calibration_tokenizer_and_graceful_fallback(self, tmp_path):
        assert TEXT_ENCODER_REGISTRY["siglip2-base-text-int8"] is Siglip2TextEncoder

        # calibrate_siglip2_score: strictly monotonic & bounded in (0.0, 1.0)
        sims = [-0.4, -0.1, 0.0, 0.15, 0.25, 0.45, 0.8]
        probs = [calibrate_siglip2_score(s) for s in sims]
        assert all(0.0 < p < 1.0 for p in probs)
        assert all(probs[i] < probs[i + 1] for i in range(len(probs) - 1))

        # SimpleJsonTokenizer encodes multilingual text cleanly from a temp tokenizer.json
        tok_path = tmp_path / "siglip2-tokenizer.json"
        tok_payload = {
            "model": {
                "vocab": {
                    "<pad>": 0,
                    "</s>": 1,
                    "<unk>": 2,
                    "▁sonnenuntergang": 10,
                    "▁meer": 11,
                    "▁東京": 12,
                }
            },
            "added_tokens": [
                {"id": 0, "content": "<pad>"},
                {"id": 1, "content": "</s>"},
                {"id": 2, "content": "<unk>"},
            ],
        }
        tok_path.write_text(json.dumps(tok_payload, ensure_ascii=False), encoding="utf-8")
        tokenizer = SimpleJsonTokenizer(str(tok_path))
        encoded = tokenizer.encode("Sonnenuntergang Meer 東京")
        assert isinstance(encoded, np.ndarray)
        assert encoded.shape == (1, SimpleJsonTokenizer.CONTEXT_LENGTH)
        assert 10 in encoded[0].tolist()
        assert 11 in encoded[0].tolist()
        assert 12 in encoded[0].tolist()

        # Graceful fallback when files are absent
        empty_models = tmp_path / "empty_models"
        empty_models.mkdir()
        assert is_siglip2_ready(str(empty_models)) is False
        info = get_semantic_encoder_info("auto", str(empty_models))
        assert isinstance(info, dict)
        assert info["siglip2_ready"] is False
        assert info["active"] in ("clip", "none")


class TestPhase5bApiPackagingAndUiHygiene:
    def test_semantic_encoder_endpoints_and_capabilities(self, tmp_path, monkeypatch):
        empty_models = tmp_path / "models"
        empty_models.mkdir()
        monkeypatch.setattr(web_server, "MODELS_DIR", str(empty_models))
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
        monkeypatch.setattr(web_server, "is_siglip2_ready", lambda *_a, **_kw: False)

        app = web_server.create_app()
        with TestClient(app) as client:
            # Capabilities
            r_cap = client.get("/api/capabilities")
            assert r_cap.status_code == 200
            caps = r_cap.json()
            assert caps["siglip2_support"] is True
            assert caps["vector_model_isolation"] is True

            # Model catalog includes siglip2-base-multilingual + semantic status object
            r_cat = client.get("/api/models/catalog")
            assert r_cat.status_code == 200
            cat_data = r_cat.json()
            assert "semantic" in cat_data and isinstance(cat_data["semantic"], dict)
            assert any(m.get("id") == "siglip2-base-multilingual" for m in cat_data["models"])

            # POST /api/models/semantic-encoder validation
            assert client.post("/api/models/semantic-encoder", json={"encoder": "invalid"}).status_code == 400
            assert client.post("/api/models/semantic-encoder", json={"encoder": "siglip2"}).status_code == 400
            assert client.post("/api/models/semantic-encoder", json={"encoder": "clip"}).status_code == 200
            assert client.post("/api/models/semantic-encoder", json={"encoder": "auto"}).status_code == 200

    def test_build_exe_packaging_manifest_and_verify_bundle(self, tmp_path):
        assert len(build_exe.EXPECTED_WEB_UI_FILES) == 45
        for required_ui in (
            "boot_guard.js",
            "glassbox_icon.png",
            "ingest_modal.js",
            "results_view.js",
            "survey.html",
            "survey.js",
            "survey_page.js",
            "library.js",
            "map.js",
            "xmp_editor.js",
            "albums_modal.js",
            "reverse_face.js",
            "command_palette.js",
            "model_manager.js",
            "catalog_bridge_ui.js",
            "dashboard_controller.js",
            "batch_rename.js",
            "gallery_export_ui.js",
            "styles_tokens.css",
            "styles.css",
            "styles_library.css",
            "styles_dashboard.css",
            "styles_modals.css",
        ):
            assert required_ui in build_exe.EXPECTED_WEB_UI_FILES

        for required_mod in (
            "backend.library_store",
            "backend.library_sync",
            "backend.ocr_engine",
            "backend.video_search",
            "backend.backup_auditor",
            "backend.batch_rename",
            "backend.folder_watcher",
            "backend.gallery_export",
            "web_api.routers",
            "web_api.routers.vlm",
            "web_api.routers.integrity_backup",
            "web_api.routers.creative_media",
            "web_api.routers.workflow_tools",
        ):
            assert required_mod in build_exe.BACKEND_HIDDEN_IMPORTS

        # Create a mock dist bundle missing web_ui/map.js -> verify_bundle flags it cleanly
        dist_dir = tmp_path / "GlassBoxPhoto"
        internal = dist_dir / "_internal"
        web_ui = internal / "web_ui"
        web_ui.mkdir(parents=True)
        (dist_dir / "GlassBoxPhoto.exe").write_bytes(b"MZ")
        for ui_f in build_exe.EXPECTED_WEB_UI_FILES:
            if ui_f != "map.js":
                (web_ui / ui_f).write_text("// ok", encoding="utf-8")

        missing = build_exe.verify_bundle(str(dist_dir), models_mode="lite")
        assert "web_ui/map.js" in missing
        assert "web_ui/survey.html" not in missing
        assert "web_ui/library.js" not in missing

    def test_v940_ui_markers_shortcuts_and_static_csp_hygiene(self, tmp_path, monkeypatch):
        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        from config import APP_VERSION

        app = web_server.create_app()
        with TestClient(app) as client:
            r_html = client.get("/")
            assert r_html.status_code == 200
            html = r_html.text
            assert f"v{APP_VERSION}" in html
            assert "9.3.0" not in html
            assert 'id="models-semantic-card"' in html
            assert 'id="models-semantic-selector"' in html
            assert 'id="shortcuts-modal"' in html
            assert "Knockout Survey" in html

        web_ui_dir = Path(PROJECT_ROOT) / "web_ui"
        map_text = (web_ui_dir / "map.js").read_text(encoding="utf-8").lower().replace("https://www.openstreetmap.org/copyright", "")
        assert "http://" not in map_text and "https://" not in map_text

        for hf in sorted(web_ui_dir.glob("*.html")):
            txt = hf.read_text(encoding="utf-8")
            assert not _INLINE_SCRIPT_RE.search(txt), f"Inline <script> found in {hf.name}"
            assert "onerror=" not in txt.lower(), f"Inline onerror= found in {hf.name}"
        for jf in sorted(web_ui_dir.glob("*.js")):
            txt = jf.read_text(encoding="utf-8")
            assert "onerror=" not in txt.lower(), f"Inline onerror= found in {jf.name}"
            assert not _NATIVE_DIALOG_RE.search(txt), f"Forbidden native dialog found in {jf.name}"
