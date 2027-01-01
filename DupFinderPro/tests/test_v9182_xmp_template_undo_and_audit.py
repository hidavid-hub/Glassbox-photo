"""Tests for v9.18.2 — XMP Template Undo/Redo (WriteXmpTemplateBatchCommand) & UTF-8/XML Audit."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.commands import WriteXmpTemplateBatchCommand
from backend.xmp_writer import read_xmp_bundle, read_xmp_metadata, write_xmp_template_fields
from web_api import server as srv


def _make_photo(path: Path) -> str:
    img = Image.new("RGB", (32, 32), (70, 110, 150))
    img.save(path, format="JPEG")
    return str(path)


def test_write_xmp_template_batch_command_execute_undo_redo_byte_exact(
    tmp_path: Path,
) -> None:
    p_new = _make_photo(tmp_path / "fresh.jpg")
    p_existing = _make_photo(tmp_path / "existing.jpg")

    prior_res = write_xmp_template_fields(
        p_existing,
        creator="Original Author",
        rights="© 2025 Original",
    )
    prior_bytes = Path(prior_res["sidecar_path"]).read_bytes()

    cmd = WriteXmpTemplateBatchCommand(
        paths=[p_new, p_existing],
        template={
            "name": "2027 Studio",
            "creator": "David Studio",
            "rights": "© 2027 David Studio",
            "usage_terms": "Commercial",
            "location": "Zürich",
            "tags": ["Studio", "2027"],
        },
        overwrite_existing=True,
    )

    assert cmd.execute() is True
    assert cmd.files_written == 2
    assert read_xmp_metadata(p_new)["creator"] == "David Studio"
    assert read_xmp_metadata(p_existing)["creator"] == "David Studio"

    # Undo: fresh sidecar removed, existing sidecar restored byte-for-byte
    assert cmd.undo() is True
    assert not Path(f"{p_new}.xmp").exists()
    assert Path(prior_res["sidecar_path"]).read_bytes() == prior_bytes
    assert read_xmp_metadata(p_existing)["creator"] == "Original Author"

    # Redo: template re-applied cleanly
    assert cmd.redo() is True
    assert read_xmp_metadata(p_new)["rights"] == "© 2027 David Studio"
    assert read_xmp_metadata(p_existing)["creator"] == "David Studio"


def test_utf8_special_chars_and_xml_control_char_sanitization(tmp_path: Path) -> None:
    p = _make_photo(tmp_path / "utf8_test.jpg")
    write_xmp_template_fields(
        p,
        creator="Müller & Bösch <Studio>\x00\x07",
        rights='© 2027 "Zürich & 東京" — All Rights Reserved\x1f',
        usage_terms="CC BY-NC-SA 4.0 · Non-Commercial",
        location="Zürich / Genève",
        tags=["Zürich", "A&B<Tag>\x01", "日本|東京"],
    )

    meta = read_xmp_metadata(p)
    assert meta["creator"] == "Müller & Bösch <Studio>"
    assert meta["rights"] == '© 2027 "Zürich & 東京" — All Rights Reserved'
    assert meta["usage_terms"] == "CC BY-NC-SA 4.0 · Non-Commercial"
    assert meta["location"] == "Zürich / Genève"

    bundle = read_xmp_bundle(p, use_cache=False)
    assert "Zürich" in bundle["tags"]
    assert "A&B<Tag>" in bundle["tags"]
    assert "日本|東京" in bundle["tags"]


def test_api_xmp_template_apply_undo_redo_end_to_end(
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

    shoot_dir = tmp_path / "shoot"
    shoot_dir.mkdir()
    p1 = _make_photo(shoot_dir / "p1.jpg")

    app = srv.create_app()
    with TestClient(app) as client:
        ctx = app.state.ctx
        with ctx.lock:
            ctx.folders = [os.path.normpath(str(shoot_dir))]
            ctx.protected_folders = []

        r_create = client.post(
            "/api/xmp/templates",
            json={
                "name": "Undoable Preset",
                "creator": "David",
                "rights": "© 2027 David",
            },
        )
        assert r_create.status_code == 200
        tpl_id = r_create.json()["template"]["id"]

        r_apply = client.post(
            "/api/xmp/templates/apply",
            json={"template_id": tpl_id, "paths": [p1]},
        )
        assert r_apply.status_code == 200, r_apply.text
        assert r_apply.json()["can_undo"] is True
        assert read_xmp_metadata(p1)["creator"] == "David"

        r_undo = client.post("/api/actions/undo")
        assert r_undo.status_code == 200, r_undo.text
        assert not Path(f"{p1}.xmp").exists()

        r_redo = client.post("/api/actions/redo")
        assert r_redo.status_code == 200, r_redo.text
        assert read_xmp_metadata(p1)["creator"] == "David"
