"""Unit, Migration, Ranking, Packaging, and Final Hygiene tests for DupFinder Pro v9.5.0 Step 3:
- Glass-Box Aesthetic Scorer (`aesthetic:v1`)
- LibraryStore `aesthetic_score` migration & `sort="aesthetic_desc"`
- Smart Highlights v2 (`select_highlights_mmr` with `aesthetic_weight`)
- Glass-Box Ranking (`choose_best_index` & `explain_best_reason` aesthetic tie-breaker)
- SigLIP 2 Model-Isolated Tag Matrix Cache (`get_tag_matrix_cache_path`)
- Packaging (`build_exe.BACKEND_HIDDEN_IMPORTS`), Capabilities & Static CSP Hygiene.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sqlite3
import sys

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import build_exe
from backend import aesthetic_scorer as aes_mod
from backend.aesthetic_scorer import (
    AESTHETIC_CACHE_ALGO,
    NEGATIVE_AESTHETIC_PROMPTS,
    POSITIVE_AESTHETIC_PROMPTS,
    compute_aesthetic_axis,
    release_aesthetic_cache,
    score_embedding_aesthetic,
    score_embeddings_batch,
    score_photos_aesthetic,
)
from backend.auto_tagger import get_tag_matrix_cache_path
from backend.hashing_utils import HashCache
from backend.highlight_picker import select_highlights_mmr
from backend.library_store import LibraryStore
from web_api import server as web_server
from web_api.ranking import choose_best_index, explain_best_reason

_INLINE_SCRIPT_RE = re.compile(r"<script\b(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE)
_NATIVE_DIALOG_RE = re.compile(r"\bwindow\.(?:alert|confirm|prompt)\s*\(")


class TestGlassBoxAestheticScorer:
    def test_axis_scoring_batch_caching_and_release(self, tmp_path, monkeypatch):
        empty_models = tmp_path / "no_models"
        empty_models.mkdir()

        # Returns None cleanly when encoder files are absent
        assert compute_aesthetic_axis(models_dir=str(empty_models)) is None

        # DI encode_fn builds an L2-normalized axis pointing from negative -> positive
        pos_set = set(POSITIVE_AESTHETIC_PROMPTS)

        def _fake_encode(prompt: str) -> np.ndarray:
            v = np.zeros(16, dtype=np.float32)
            if prompt in pos_set:
                v[0] = 1.0
            else:
                v[1] = 1.0
            return v

        axis = compute_aesthetic_axis(encode_fn=_fake_encode)
        assert axis is not None
        assert axis.shape == (16,)
        assert float(np.linalg.norm(axis)) == pytest.approx(1.0, abs=1e-4)

        v_pos = np.zeros(16, dtype=np.float32)
        v_pos[0] = 1.0
        v_neg = np.zeros(16, dtype=np.float32)
        v_neg[1] = 1.0
        v_wrong_dim = np.zeros(8, dtype=np.float32)
        v_wrong_dim[0] = 1.0

        s_pos = score_embedding_aesthetic(v_pos, axis)
        s_neg = score_embedding_aesthetic(v_neg, axis)
        assert 0.0 <= s_neg < s_pos <= 100.0
        assert s_pos - s_neg > 50.0
        assert score_embedding_aesthetic(v_wrong_dim, axis) == 50.0

        # Batch scoring matches per-vector scoring
        batch_scores = score_embeddings_batch(np.stack([v_pos, v_neg], axis=0), axis)
        assert float(batch_scores[0]) == pytest.approx(s_pos, abs=0.1)
        assert float(batch_scores[1]) == pytest.approx(s_neg, abs=0.1)

        # score_photos_aesthetic caches under aesthetic:v1 (miss -> compute -> hit)
        iso_cache = HashCache(db_path=str(tmp_path / "aes_cache.db"))
        monkeypatch.setattr(aes_mod, "get_hash_cache", lambda: iso_cache)
        img_p = tmp_path / "golden_hour.jpg"
        Image.new("RGB", (64, 64), (220, 160, 80)).save(img_p, format="JPEG")
        st = os.stat(img_p)
        meta = {"path": str(img_p), "size": int(st.st_size), "mtime_ns": int(st.st_mtime_ns)}

        calls = {"n": 0}

        def _counting_encode(prompt: str) -> np.ndarray:
            calls["n"] += 1
            return _fake_encode(prompt)

        try:
            r1 = score_photos_aesthetic(
                [meta],
                embeddings_by_path={str(img_p): v_pos},
                use_cache=True,
                encode_fn=_counting_encode,
            )
            assert r1[str(img_p)] == pytest.approx(s_pos, abs=0.1)
            assert calls["n"] > 0
            assert iso_cache.get(str(img_p), int(st.st_size), int(st.st_mtime_ns), AESTHETIC_CACHE_ALGO) is not None

            # Second call hits cache without invoking encode_fn
            prev_calls = calls["n"]
            r2 = score_photos_aesthetic(
                [meta],
                embeddings_by_path=None,
                use_cache=True,
                encode_fn=_counting_encode,
            )
            assert r2[str(img_p)] == pytest.approx(s_pos, abs=0.1)
            assert calls["n"] == prev_calls
        finally:
            iso_cache.close()
            release_aesthetic_cache()


class TestLibraryAestheticMigrationAndSort:
    def test_legacy_db_migrates_aesthetic_score_and_sorts_desc(self, tmp_path):
        db_path = tmp_path / "legacy_pre_v950_aes.db"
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
                    media_type TEXT NOT NULL DEFAULT 'image',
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
                    xmp_rating INTEGER, xmp_label TEXT NOT NULL DEFAULT '',
                    is_offline INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL DEFAULT 0.0
                );
                """
            )

        store = LibraryStore(db_path)
        with sqlite3.connect(str(db_path)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
            assert "aesthetic_score" in cols

        lib_dir = tmp_path / "photos"
        lib_dir.mkdir()
        rid = store.add_root(str(lib_dir))["id"]
        store.upsert_items([
            {"canonical_path": str(lib_dir / "low.jpg"), "root_id": rid, "filename": "low.jpg", "size": 1000, "aesthetic_score": 28.5},
            {"canonical_path": str(lib_dir / "mid.jpg"), "root_id": rid, "filename": "mid.jpg", "size": 1000, "aesthetic_score": 64.0},
            {"canonical_path": str(lib_dir / "top.jpg"), "root_id": rid, "filename": "top.jpg", "size": 1000, "aesthetic_score": 93.2},
        ])
        ordered = [it["filename"] for it in store.query_items(sort="aesthetic_desc")["items"]]
        assert ordered == ["top.jpg", "mid.jpg", "low.jpg"]


class TestSmartHighlightsV2AndGlassBoxRanking:
    def test_highlights_mmr_prefers_aesthetic_on_tie_never_promotes_blink_or_blur(self):
        embs = np.eye(3, dtype=np.float32)

        # 1. Two equally sharp open-eye photos -> higher aesthetic wins
        cands_tie = [
            {"path": "plain.jpg", "quality_score": 82.0, "sharpness": 380.0, "aesthetic_score": 45.0, "mtime": 100.0},
            {"path": "artistic.jpg", "quality_score": 82.0, "sharpness": 380.0, "aesthetic_score": 92.0, "mtime": 101.0},
        ]
        picked = select_highlights_mmr(
            cands_tie,
            embs[:2],
            count=1,
            diversity=0.5,
            exclude_blinks=True,
            exclude_blurry=True,
            aesthetic_weight=0.25,
        )
        assert len(picked) == 1
        assert picked[0]["path"] == "artistic.jpg"

        # 2. Blink and blurry shots with 99.0 aesthetic MUST NEVER beat sharp open-eye shots
        embs5 = np.eye(5, dtype=np.float32)
        cands_guard = [
            {"path": "blink_art.jpg", "quality_score": 85.0, "sharpness": 400.0, "any_eyes_closed": True, "aesthetic_score": 99.0, "mtime": 100.0},
            {"path": "blur_art.jpg", "quality_score": 85.0, "sharpness": 12.0, "is_blurry": True, "aesthetic_score": 99.0, "mtime": 101.0},
            {"path": "sharp_open_1.jpg", "quality_score": 80.0, "sharpness": 360.0, "any_eyes_closed": False, "aesthetic_score": 55.0, "mtime": 102.0},
            {"path": "sharp_open_2.jpg", "quality_score": 78.0, "sharpness": 340.0, "any_eyes_closed": False, "aesthetic_score": 50.0, "mtime": 103.0},
            {"path": "sharp_open_3.jpg", "quality_score": 76.0, "sharpness": 320.0, "any_eyes_closed": False, "aesthetic_score": 48.0, "mtime": 104.0},
        ]
        picked_guard = select_highlights_mmr(
            cands_guard,
            embs5,
            count=1,
            diversity=0.5,
            exclude_blinks=True,
            exclude_blurry=True,
            aesthetic_weight=0.25,
        )
        assert len(picked_guard) == 1
        assert picked_guard[0]["path"] == "sharp_open_1.jpg"

    def test_ranking_aesthetic_tiebreaker_and_safety_guards(self):
        # 1. Tight quality tie (within <= 3.0 pts) + >= 6.0 pts aesthetic lead -> aesthetic wins!
        metas_tie = [
            {"path": "a.jpg", "name": "a.jpg", "size": 5_000_000, "mtime": 100.0, "quality_score": 84.0, "aesthetic_score": 52.0},
            {"path": "b.jpg", "name": "b.jpg", "size": 5_000_000, "mtime": 101.0, "quality_score": 82.0, "aesthetic_score": 88.0},
        ]
        best = choose_best_index(metas_tie, "similar")
        assert best == 1
        reason = explain_best_reason(metas_tie, best, "similar")
        assert "Aesthetic:" in reason

        # 2. Clear quality lead (> 3.0 pts) -> quality wins over aesthetic
        metas_clear_q = [
            {"path": "a.jpg", "name": "a.jpg", "size": 5_000_000, "mtime": 100.0, "quality_score": 90.0, "aesthetic_score": 40.0},
            {"path": "b.jpg", "name": "b.jpg", "size": 5_000_000, "mtime": 101.0, "quality_score": 82.0, "aesthetic_score": 95.0},
        ]
        assert choose_best_index(metas_clear_q, "similar") == 0

        # 3. Open eyes strictly beat a blink even if blink has higher aesthetic_score
        metas_blink = [
            {"path": "open.jpg", "name": "open.jpg", "size": 5_000_000, "mtime": 100.0, "quality_score": 82.0, "face_count": 1, "any_eyes_closed": False, "primary_eye_sharpness": 300.0, "aesthetic_score": 45.0},
            {"path": "blink.jpg", "name": "blink.jpg", "size": 5_000_000, "mtime": 101.0, "quality_score": 83.0, "face_count": 1, "any_eyes_closed": True, "primary_eye_sharpness": 320.0, "aesthetic_score": 96.0},
        ]
        assert choose_best_index(metas_blink, "similar") == 0

        # 4. Priority person with open eyes beats non-priority even with lower aesthetic_score
        metas_prio = [
            {
                "path": "prio.jpg", "name": "prio.jpg", "size": 5_000_000, "mtime": 100.0,
                "quality_score": 82.0, "face_count": 1, "any_eyes_closed": False, "aesthetic_score": 45.0,
                "faces": [{"eyes_closed": False, "eye_sharpness": 350.0}],
                "people": [{"person_id": "p_emma", "name": "Emma", "is_named": True, "is_priority": True, "face_index": 0}],
            },
            {
                "path": "blink_prio.jpg", "name": "blink_prio.jpg", "size": 5_000_000, "mtime": 101.0,
                "quality_score": 83.0, "face_count": 1, "any_eyes_closed": True, "aesthetic_score": 96.0,
                "faces": [{"eyes_closed": True, "eye_sharpness": 380.0}],
                "people": [{"person_id": "p_emma", "name": "Emma", "is_named": True, "is_priority": True, "face_index": 0}],
            },
        ]
        assert choose_best_index(metas_prio, "similar") == 0


class TestTagMatrixIsolationPackagingAndFinalHygiene:
    def test_siglip2_model_isolated_tag_matrix_cache_paths(self, tmp_path):
        p_clip = get_tag_matrix_cache_path(cache_dir=str(tmp_path), encoder_id="clip-vit-b32-text-int8")
        p_sig = get_tag_matrix_cache_path(cache_dir=str(tmp_path), encoder_id="siglip2-base-text-int8")
        assert p_clip != p_sig
        assert os.path.basename(p_clip).startswith("tag_matrix_clip-vit-b32-text-int8_")
        assert os.path.basename(p_sig).startswith("tag_matrix_siglip2-base-text-int8_")
        assert p_clip.endswith(".npy") and p_sig.endswith(".npy")

    def test_packaging_capabilities_ui_and_csp_hygiene(self, tmp_path, monkeypatch):
        assert "backend.aesthetic_scorer" in build_exe.BACKEND_HIDDEN_IMPORTS

        monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
        monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

        app = web_server.create_app()
        with TestClient(app) as client:
            r_cap = client.get("/api/capabilities")
            assert r_cap.status_code == 200
            assert r_cap.json()["aesthetic_scorer"] is True

            from config import APP_VERSION

            r_html = client.get("/")
            assert r_html.status_code == 200
            html = r_html.text
            assert f"v{APP_VERSION}" in html
            assert "9.4.0" not in html
            assert 'value="aesthetic_desc"' in html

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
