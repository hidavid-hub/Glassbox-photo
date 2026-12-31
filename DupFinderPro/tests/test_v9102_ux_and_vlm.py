"""Acceptance tests for DupFinder Pro v9.10.2 (VLM probe fix, Survey badges, UX polish & CSS split)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

import build_exe
from backend.library_store import LibraryStore


def _write_jpeg(path: Path) -> Path:
    img = Image.new("RGB", (96, 64), color=(140, 120, 90))
    img.save(path, format="JPEG", quality=90)
    return path


def test_vlm_modal_forces_live_probe_and_has_retry_button():
    root = Path(__file__).resolve().parent.parent
    vlm_js = (root / "web_ui" / "vlm.js").read_text(encoding="utf-8")
    vlm_py = (root / "web_api" / "routers" / "vlm.py").read_text(encoding="utf-8")

    assert "/api/vlm/status?force=true" in vlm_js
    assert 'id="btn-vlm-retry-status"' in vlm_js
    assert "timeout=2.5" in vlm_py


def test_survey_session_enriches_library_analysis_metrics_and_badges(tmp_path: Path, monkeypatch):
    import web_api.server as srv

    photos_dir = tmp_path / "survey_photos"
    photos_dir.mkdir()
    photo = _write_jpeg(photos_dir / "portrait_edit.jpg")
    Path(f"{photo}.xmp").write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
           xmlns:darktable="http://darktable.sf.net/">
    <rdf:Description rdf:about="">
      <darktable:history>
        <rdf:Seq>
          <rdf:li darktable:num="0" darktable:operation="exposure" darktable:enabled="1"/>
        </rdf:Seq>
      </darktable:history>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>
""",
        encoding="utf-8",
    )

    store = LibraryStore(db_path=tmp_path / "library.db")
    root = store.add_root(str(photos_dir), label="Survey Root")
    store.upsert_items(
        [
            {
                "root_id": int(root["id"]),
                "canonical_path": str(photo),
                "filename": photo.name,
                "ext": ".jpg",
                "media_type": "image",
                "size": photo.stat().st_size,
                "mtime": 1740000100.0,
                "width": 96,
                "height": 64,
                "sharpness": 425.0,
                "quality_score": 88.0,
                "aesthetic_score": 76.0,
                "exposure_status": "backlit",
                "is_blink": False,
                "any_smile": True,
                "any_eye_contact": True,
                "xmp_rating": 5,
                "xmp_label": "Green",
                "has_develop_edits": 1,
                "people_names": ["Anna"],
            }
        ]
    )

    monkeypatch.setattr(srv, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(srv, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(srv, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    client = TestClient(app)

    r_post = client.post("/api/survey/session", json={"paths": [str(photo)], "title": "Portrait Check"})
    assert r_post.status_code == 200

    r_get = client.get("/api/survey/session")
    assert r_get.status_code == 200
    payload = r_get.json()
    assert len(payload["items"]) == 1
    it = payload["items"][0]
    assert it["sharpness"] == 425.0
    assert it["quality_score"] == 88.0
    assert it["aesthetic_score"] == 76.0
    assert it["xmp_rating"] == 5
    assert it["xmp_label"] == "Green"
    assert it["xmp_edited"] is True
    assert it["exposure_status"] == "backlit"
    assert it["any_smile"] is True
    assert it["any_eye_contact"] is True
    assert it["people_names"] == ["Anna"]

    survey_js = (Path(__file__).resolve().parent.parent / "web_ui" / "survey.js").read_text(encoding="utf-8")
    assert "survey-pill-rating" in survey_js
    assert "survey-pill-label" in survey_js
    assert "is-taste-pill" in survey_js
    assert "survey-pill-exp" in survey_js


def test_ux_polish_components_present():
    web_ui = Path(__file__).resolve().parent.parent / "web_ui"
    lib_js = (
        (web_ui / "library.js").read_text(encoding="utf-8")
        + "\n"
        + (web_ui / "library_inspector.js").read_text(encoding="utf-8")
    )
    cmp_js = (web_ui / "compare.js").read_text(encoding="utf-8")
    dash_js = (web_ui / "dashboard.js").read_text(encoding="utf-8")
    idx_html = (web_ui / "index.html").read_text(encoding="utf-8")

    assert "data-lib-insp-tab" in lib_js
    assert "data-lib-insp-pane" in lib_js
    assert "compare-ab-action-bar" in cmp_js
    assert "insp-ab-keep-a" in cmp_js
    assert "backup-health-bar" in dash_js
    assert "sidebar-presets-accordion" in idx_html


def test_modular_css_files_exist_linked_and_bundled():
    web_ui = Path(__file__).resolve().parent.parent / "web_ui"
    idx_html = (web_ui / "index.html").read_text(encoding="utf-8")
    survey_html = (web_ui / "survey.html").read_text(encoding="utf-8")

    css_files = (
        "styles_tokens.css",
        "styles.css",
        "styles_library.css",
        "styles_dashboard.css",
        "styles_modals.css",
    )
    for fname in css_files:
        fp = web_ui / fname
        assert fp.is_file() and fp.stat().st_size > 100
        assert f"/static/{fname}" in idx_html
        assert fname in build_exe.EXPECTED_WEB_UI_FILES

    for fname in ("styles_tokens.css", "styles.css", "styles_library.css"):
        assert f"/static/{fname}" in survey_html
