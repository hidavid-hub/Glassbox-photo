"""Unit, API, and Security tests for v9.0.0 Phase 1: Knockout Survey View (+ Dual-Monitor Pop-Out)."""

from __future__ import annotations

import io
import os
from pathlib import Path
import re
import sys

from fastapi.testclient import TestClient
from PIL import Image
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from web_api import server as web_server

_INLINE_SCRIPT_RE = re.compile(r"<script\b(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE)
_NATIVE_DIALOG_RE = re.compile(r"\bwindow\.(?:alert|confirm|prompt)\s*\(")


@pytest.fixture()
def survey_client(tmp_path, monkeypatch):
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    monkeypatch.setattr(web_server, "PROFILES_DIR", str(tmp_path / "profiles"))
    monkeypatch.setattr(web_server, "VAULT_DIR", str(tmp_path / "vault"))
    monkeypatch.setattr(web_server, "EXPORTS_DIR", str(tmp_path / "exports"))
    app = web_server.create_app()
    with TestClient(app) as client:
        yield client, tmp_path


class TestSurveyViewV900:
    def test_version_capabilities_and_html_markers(self, survey_client):
        from config import APP_VERSION

        client, _ = survey_client

        # 1. GET /api/version & /api/capabilities
        r_ver = client.get("/api/version")
        assert r_ver.status_code == 200
        ver_data = r_ver.json()
        assert ver_data["version"] == APP_VERSION
        assert ver_data["capabilities"]["survey_view"] is True

        r_cap = client.get("/api/capabilities")
        assert r_cap.status_code == 200
        cap_data = r_cap.json()
        assert cap_data["survey_view"] is True

        # 2. GET /survey.html
        r_survey = client.get("/survey.html")
        assert r_survey.status_code == 200
        csp = r_survey.headers.get("content-security-policy", "")
        assert "script-src 'self'" in csp
        survey_html = r_survey.text
        assert "/static/survey_page.js" in survey_html
        assert not _INLINE_SCRIPT_RE.search(survey_html), "Inline <script> found in survey.html"
        assert "onerror=" not in survey_html.lower(), "Inline onerror= found in survey.html"

        # 3. GET / (index.html)
        r_idx = client.get("/")
        assert r_idx.status_code == 200
        idx_html = r_idx.text
        assert 'id="btn-survey-mode"' in idx_html
        assert 'id="survey-overlay"' in idx_html
        assert f"v{APP_VERSION}" in idx_html
        assert "8.11.0" not in idx_html

    def test_survey_tile_clamping_crop_exif_cache_and_security(self, survey_client):
        client, tmp_path = survey_client
        ctx = client.app.state.ctx

        allowed_dir = tmp_path / "shoot"
        outside_dir = tmp_path / "outside"
        allowed_dir.mkdir()
        outside_dir.mkdir()

        # Large square image to verify size clamping (240..1200) and normalized crop
        img_large = allowed_dir / "large.jpg"
        Image.new("RGB", (1600, 1600), (80, 140, 210)).save(img_large, format="JPEG")

        # Landscape 200x100 with EXIF Orientation=6 (90 deg CW -> portrait 100x200)
        img_exif = allowed_dir / "orient6.jpg"
        raw_im = Image.new("RGB", (200, 100), (20, 40, 220))
        exif = raw_im.getexif()
        exif[274] = 6
        raw_im.save(img_exif, format="JPEG", exif=exif.tobytes())

        img_outside = outside_dir / "secret.jpg"
        Image.new("RGB", (160, 160), (200, 30, 30)).save(img_outside, format="JPEG")

        ctx.folders = [str(allowed_dir)]

        # 1. Valid JPEG + size clamping
        r_min = client.get("/api/survey/tile", params={"path": str(img_large), "size": 100})
        assert r_min.status_code == 200
        assert r_min.headers["content-type"] == "image/jpeg"
        with Image.open(io.BytesIO(r_min.content)) as im_min:
            assert max(im_min.size) == 240

        r_max = client.get("/api/survey/tile", params={"path": str(img_large), "size": 5000})
        assert r_max.status_code == 200
        with Image.open(io.BytesIO(r_max.content)) as im_max:
            assert max(im_max.size) == 1200

        # 2. Valid normalized crop vs malformed crop -> 400
        r_crop = client.get(
            "/api/survey/tile",
            params={"path": str(img_large), "size": 400, "crop": "0.1,0.1,0.5,0.5"},
        )
        assert r_crop.status_code == 200
        with Image.open(io.BytesIO(r_crop.content)) as im_crop:
            assert im_crop.size == (400, 400)

        assert client.get("/api/survey/tile", params={"path": str(img_large), "crop": "bad"}).status_code == 400
        assert client.get("/api/survey/tile", params={"path": str(img_large), "crop": "0.1,0.2"}).status_code == 400

        # 3. EXIF Orientation=6 transposes 200x100 -> portrait (height > width)
        r_exif = client.get("/api/survey/tile", params={"path": str(img_exif), "size": 400})
        assert r_exif.status_code == 200
        with Image.open(io.BytesIO(r_exif.content)) as im_exif:
            assert im_exif.height > im_exif.width, f"Expected portrait aspect, got {im_exif.size}"

        # 4. LRU cache populated & cleared by ctx.clear_thumb_caches()
        assert len(ctx._survey_tile_cache) >= 4
        ctx.clear_thumb_caches()
        assert len(ctx._survey_tile_cache) == 0

        # 5. Out-of-scope path rejected with 403
        r_403 = client.get("/api/survey/tile", params={"path": str(img_outside)})
        assert r_403.status_code == 403

    def test_survey_session_knockout_and_popout_window(self, survey_client):
        client, tmp_path = survey_client
        ctx = client.app.state.ctx

        allowed_dir = tmp_path / "album"
        outside_dir = tmp_path / "outside"
        allowed_dir.mkdir()
        outside_dir.mkdir()

        p1 = allowed_dir / "shot_1.jpg"
        p2 = allowed_dir / "shot_2.jpg"
        p_out = outside_dir / "secret.jpg"
        Image.new("RGB", (320, 240), (100, 120, 140)).save(p1, format="JPEG")
        Image.new("RGB", (320, 240), (140, 120, 100)).save(p2, format="JPEG")
        Image.new("RGB", (160, 160), (200, 40, 40)).save(p_out, format="JPEG")

        st1 = os.stat(p1)
        st2 = os.stat(p2)
        ctx.folders = [str(allowed_dir)]
        ctx.mode = "similar"
        ctx.duplicates = [
            {
                "size": st1.st_size,
                "metas": [
                    {"path": str(p1), "size": st1.st_size, "mtime": st1.st_mtime, "mtime_ns": st1.st_mtime_ns, "sharpness": 420.0, "quality_score": 88.0},
                    {"path": str(p2), "size": st2.st_size, "mtime": st2.st_mtime, "mtime_ns": st2.st_mtime_ns, "sharpness": 210.0, "quality_score": 70.0},
                ],
                "similarity_scores": [100.0, 95.0],
            }
        ]

        # 1. Out-of-scope path rejected with 403
        r_403 = client.post("/api/survey/session", json={"paths": [str(p_out)]})
        assert r_403.status_code == 403

        # 2. POST /api/survey/session stores validated paths + initial selected_paths -> knocked_out
        r_post = client.post(
            "/api/survey/session",
            json={
                "paths": [str(p1), str(p2)],
                "selected_paths": [str(p2)],
                "title": "Burst #1",
            },
        )
        assert r_post.status_code == 200
        assert r_post.json()["ok"] is True
        assert r_post.json()["count"] == 2

        # 3. GET /api/survey/session returns enriched items & matching knocked_out
        r_get = client.get("/api/survey/session")
        assert r_get.status_code == 200
        sdata = r_get.json()
        assert sdata["ok"] is True
        assert sdata["title"] == "Burst #1"
        assert len(sdata["items"]) == 2
        assert sdata["items"][0]["filename"] == "shot_1.jpg"
        assert sdata["items"][0]["sharpness"] == pytest.approx(420.0)
        assert sdata["knocked_out"] == [str(p2)]

        # 4. POST /api/survey/knockout adds & undoes knockout
        r_ko_add = client.post("/api/survey/knockout", json={"path": str(p1), "knocked_out": True})
        assert r_ko_add.status_code == 200
        assert set(r_ko_add.json()["knocked_out"]) == {str(p1), str(p2)}

        r_ko_undo = client.post("/api/survey/knockout", json={"path": str(p1), "knocked_out": False})
        assert r_ko_undo.status_code == 200
        assert r_ko_undo.json()["knocked_out"] == [str(p2)]

        # 5. POST /api/window/survey stores session and skips webbrowser.open under PYTEST_CURRENT_TEST
        r_win = client.post(
            "/api/window/survey",
            json={"paths": [str(p1), str(p2)], "selected_paths": [str(p2)], "title": "Dual Monitor"},
        )
        assert r_win.status_code == 200
        wdata = r_win.json()
        assert wdata["ok"] is True
        assert wdata["url"].endswith("/survey.html")
        assert wdata["opened"] is False
        assert wdata["count"] == 2

    def test_static_hygiene_all_web_ui_html_and_js(self):
        web_ui_dir = Path(PROJECT_ROOT) / "web_ui"
        files = [*sorted(web_ui_dir.glob("*.html")), *sorted(web_ui_dir.glob("*.js"))]
        assert files, "No web_ui files found"

        onerror_hits: list[str] = []
        dialog_hits: list[str] = []
        for path in files:
            text = path.read_text(encoding="utf-8")
            if "onerror=" in text.lower():
                onerror_hits.append(path.name)
            if _NATIVE_DIALOG_RE.search(text):
                dialog_hits.append(path.name)

        assert onerror_hits == [], f"Inline onerror= found: {onerror_hits}"
        assert dialog_hits == [], f"Forbidden native browser dialog found: {dialog_hits}"
