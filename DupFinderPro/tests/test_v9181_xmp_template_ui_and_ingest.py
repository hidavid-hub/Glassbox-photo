"""Tests for v9.18.1 — XMP Template Manager UI & SD-Card Ingest Hook."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.library_store import LibraryStore
from backend.xmp_writer import read_xmp_metadata
from web_api import server as srv


def test_sd_card_ingest_applies_selected_xmp_template(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = tmp_path / "app_cfg"
    app_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(srv, "APP_DIR", str(app_dir))
    monkeypatch.setattr(srv, "SETTINGS_FILE", str(app_dir / "settings.json"))
    monkeypatch.setattr(srv, "SESSIONS_DIR", str(app_dir / "sessions"))
    monkeypatch.setattr(srv, "LAST_SESSION_FILE", str(app_dir / "sessions" / "last_session.json"))
    monkeypatch.setattr(srv, "PROFILES_DIR", str(app_dir / "profiles"))
    monkeypatch.setattr(srv, "EXPORTS_DIR", str(app_dir / "exports"))
    monkeypatch.setattr(srv, "VAULT_DIR", str(app_dir / "vault"))
    monkeypatch.setattr(srv, "VAULT_METADATA", str(app_dir / "vault" / "metadata.json"))
    monkeypatch.setattr(srv, "LOG_FILE", str(app_dir / "app.log"))

    sd_dir = tmp_path / "sd_card" / "DCIM"
    sd_dir.mkdir(parents=True)
    dest_root = tmp_path / "archive"
    dest_root.mkdir()

    src_photo = sd_dir / "DSC0001.jpg"
    img = Image.new("RGB", (32, 32), (80, 140, 200))
    exif = img.getexif()
    exif[306] = "2027:01:01 10:00:00"
    img.save(src_photo, format="JPEG", exif=exif.tobytes())

    lib_store = LibraryStore(db_path=app_dir / "library.db")
    app = srv.create_app()
    with TestClient(app) as client:
        app.state.ctx._library_store = lib_store

        # Create a reusable copyright template
        r_tpl = client.post(
            "/api/xmp/templates",
            json={
                "name": "2027 Default",
                "creator": "David",
                "rights": "© 2027 David. All rights reserved.",
                "usage_terms": "Portfolio",
                "tags": ["SDImport", "2027"],
            },
        )
        assert r_tpl.status_code == 200, r_tpl.text
        tpl_id = r_tpl.json()["template"]["id"]

        # Run synchronous SD-card ingest with xmp_template_id
        r_ing = client.post(
            "/api/ingest/run",
            json={
                "source_dir": str(sd_dir),
                "dest_root": str(dest_root),
                "event_name": "NewYear",
                "date_pattern": "{Event}",
                "include_videos": False,
                "skip_duplicates": True,
                "auto_index": True,
                "sync": True,
                "xmp_template_id": tpl_id,
            },
        )
        assert r_ing.status_code == 200, r_ing.text
        res = r_ing.json()["result"]
        assert res["imported_count"] == 1
        assert res["xmp_template_applied"] == 1
        assert res["xmp_template_name"] == "2027 Default"

        imported_path = res["imported_paths"][0]
        meta = read_xmp_metadata(imported_path)
        assert meta["creator"] == "David"
        assert meta["rights"] == "© 2027 David. All rights reserved."
        assert meta["usage_terms"] == "Portfolio"
        # Source SD card must remain 100% read-only (no .xmp written on SD card!)
        assert not Path(f"{src_photo}.xmp").exists()


def test_xmp_template_ui_controls_present_in_html_and_js() -> None:
    web_ui = Path(__file__).resolve().parent.parent / "web_ui"
    html = (web_ui / "index.html").read_text(encoding="utf-8")
    xmp_js = (web_ui / "xmp_editor.js").read_text(encoding="utf-8")
    ingest_js = (web_ui / "ingest_modal.js").read_text(encoding="utf-8")

    assert 'id="xmp-template-select"' in html
    assert 'id="select-ingest-xmp-template"' in html
    assert "/api/xmp/templates/apply" in xmp_js
    assert "xmp_template_id" in ingest_js
