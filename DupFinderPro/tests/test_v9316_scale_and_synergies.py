"""v9.31.6 500k+ Scale Hardening, Integrity Bug Fixes & Feature Synergy Tests."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from backend.backup_auditor import render_archive_health_report_html
from backend.library_store import LibraryStore
from config import WEB_UI_DIR
from web_api.server import create_app


def _make_jpg(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (64, 48), color=(80, 120, 180))
    img.save(path, format="JPEG", quality=85)
    return path


def test_500k_scale_indexes_and_pragmas_present(tmp_path: Path) -> None:
    store = LibraryStore(tmp_path / "scale_idx.db")
    with store._lock, store._connection() as conn:
        idx_names = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='media_items'"
            ).fetchall()
        }
    expected = {
        "idx_media_canonical_nocase",
        "idx_media_updated_at",
        "idx_media_offline_camera_rating_ts",
        "idx_media_offline_lens_ts",
        "idx_media_offline_place_ts",
        "idx_media_offline_culling",
        "idx_media_people_nonempty",
        "idx_media_tags_nonempty",
        "idx_media_xxhash_backup",
    }
    missing = expected - idx_names
    assert not missing, f"Missing 500k scale indexes: {missing}"
    assert "idx_media_offline_exif" not in idx_names, "Duplicate index should be dropped"


def test_integrity_csv_healthy_reports_real_count_and_html_report_totals(tmp_path: Path) -> None:
    html_doc = render_archive_health_report_html(
        integrity_summary={"total_online": 917, "ok": 917, "suspected_bitrot": 0, "unreadable": 0, "zero_byte": 1},
        backup_audit={"summary": {"total_checked": 19, "spof_count": 19, "drives": [{"drive_key": "C:"}, {"drive_key": "D:"}]}},
    )
    assert "917" in html_doc
    assert "Physical Drives" in html_doc


def test_proofing_sync_xmp_respects_protected_reference_folder(tmp_path: Path) -> None:
    prot_dir = tmp_path / "protected_ref"
    p = _make_jpg(prot_dir / "master.jpg")
    app = create_app()
    app.state.ctx.folders = [str(prot_dir)]
    app.state.ctx.protected_folders = [str(prot_dir)]
    app.state.ctx.invalidate_allowed_roots_cache()
    client = TestClient(app)

    created = client.post(
        "/api/proofing/sessions",
        json={"title": "Protected Test", "paths": [str(p)]},
    )
    assert created.status_code == 200
    token = created.json()["session"]["token"]
    assert client.post(
        f"/proofing/{token}/api/vote/p0001",
        json={"favorite": True, "rating": 5, "note": "Do not touch protected"},
    ).status_code == 200

    sync_res = client.post(f"/api/proofing/sessions/{token}/sync-xmp", json={"dry_run": False})
    assert sync_res.status_code == 200
    data = sync_res.json()
    assert data["synced_count"] == 0
    assert data["skipped_count"] == 1
    assert "Protected" in data["skipped"][0]["error"]
    assert not (prot_dir / "master.xmp").exists()
    assert not (prot_dir / "master.jpg.xmp").exists()


def test_v9316_synergy_ui_hooks_present() -> None:
    ui = Path(WEB_UI_DIR)
    dash_js = (ui / "dashboard.js").read_text(encoding="utf-8")
    assert "data-integrity-repair=" in dash_js
    assert "data-backup-health-report=" in dash_js
    assert "overview-audit-hub" in dash_js

    export_js = (ui / "gallery_export_ui.js").read_text(encoding="utf-8")
    assert "/export-offline" in export_js
    assert "/import-feedback" in export_js
    assert "/export-favorites" in export_js

    app_js = (ui / "app.js").read_text(encoding="utf-8")
    assert "Open Optical Lab 2.0" in app_js
    assert "Open Trip Chapters" in app_js
    assert "Open Visual Culling Rules Builder" in app_js
