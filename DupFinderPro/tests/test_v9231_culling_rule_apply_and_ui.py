"""Tests for v9.23.1 — Culling Rule Apply (1-Click Undo/Redo) & Visual Rule Builder UI."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.culling_rules import CullingRuleStore
from backend.library_store import LibraryStore
from backend.xmp_writer import read_xmp_metadata
from web_api import server as srv

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_culling_rule_apply_undo_and_redo_roundtrip(tmp_path: Path) -> None:
    shoot_dir = tmp_path / "Shoot"
    shoot_dir.mkdir()
    blink_jpg = shoot_dir / "blink.jpg"
    sharp_jpg = shoot_dir / "sharp.jpg"
    blink_jpg.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64)
    sharp_jpg.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64)

    app = srv.create_app()
    lib = LibraryStore(str(tmp_path / "lib.db"))
    root = lib.add_root(str(shoot_dir))
    with lib._connect() as conn:
        conn.executemany(
            """
            INSERT INTO media_items (
                root_id, canonical_path, filename, media_type, size, mtime,
                is_blink, sharpness, quality_score, is_offline
            ) VALUES (?, ?, ?, 'image', 500000, 1750000000.0, ?, ?, ?, 0)
            """,
            [
                (int(root["id"]), str(blink_jpg), "blink.jpg", 1, 50.0, 20.0),
                (int(root["id"]), str(sharp_jpg), "sharp.jpg", 0, 92.0, 90.0),
            ],
        )
        conn.commit()

    app.state.ctx._library_store = lib
    app.state.ctx._culling_rule_store = CullingRuleStore(str(tmp_path / "rules.json"))
    app.state.ctx.folders = [str(shoot_dir)]
    app.state.ctx.invalidate_allowed_roots_cache()

    client = TestClient(app)

    # 1. Apply preset (Reject Closed Eyes or Very Blurry)
    r_apply = client.post(
        "/api/library/culling-rules/apply",
        json={"rule_id": "preset-reject-closed-eyes-blurry", "root_id": int(root["id"])},
    )
    assert r_apply.status_code == 200
    body = r_apply.json()
    assert body["ok"] is True
    assert body["matched_count"] == 1
    assert body["xmp_written"] == 1
    assert body["survey_updated"] == 1
    assert body["undo_available"] is True

    xmp_after = read_xmp_metadata(str(blink_jpg))
    assert xmp_after["rating"] == -1
    assert xmp_after["label"] == "Red"

    # 2. Undo via /api/actions/undo rolls back XMP sidecar cleanly
    r_undo = client.post("/api/actions/undo")
    assert r_undo.status_code == 200
    assert not (shoot_dir / "blink.jpg.xmp").exists()

    # 3. Redo via /api/actions/redo restores XMP sidecar
    r_redo = client.post("/api/actions/redo")
    assert r_redo.status_code == 200
    xmp_redo = read_xmp_metadata(str(blink_jpg))
    assert xmp_redo["rating"] == -1
    assert xmp_redo["label"] == "Red"

    app.state.ctx.shutdown()


def test_culling_rules_modal_and_toolbar_button_present() -> None:
    index_html = (REPO_ROOT / "web_ui" / "index.html").read_text(encoding="utf-8")
    library_js = (REPO_ROOT / "web_ui" / "library.js").read_text(encoding="utf-8")

    assert 'id="btn-lib-culling-rules"' in index_html
    assert 'id="culling-rules-modal"' in index_html
    assert 'id="btn-culling-rules-dryrun"' in index_html
    assert 'id="btn-culling-rules-apply"' in index_html
    assert 'id="culling-rules-editor-details"' in index_html
    assert 'id="btn-culling-rules-save"' in index_html
    assert "openCullingRulesModal()" in library_js
    assert "_renderCullingRuleHumanSummary()" in library_js
    assert "culling-dryrun-thumb" in library_js
    assert "/api/library/culling-rules/dry-run" in library_js
    assert "/api/library/culling-rules/apply" in library_js
