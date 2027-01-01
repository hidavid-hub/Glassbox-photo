"""Tests for v9.24.2 — Exportable Archive Health & 3-2-1 Compliance HTML/PDF Report."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.backup_auditor import render_archive_health_report_html
from backend.library_store import LibraryStore
from web_api import server as srv


def test_render_archive_health_report_html_escapes_and_includes_print_css() -> None:
    html = render_archive_health_report_html(
        integrity_summary={"total": 1200, "scrubbed": 1180, "suspected_bitrot": 1, "unreadable": 0},
        backup_audit={
            "summary": {"total_files": 1200, "redundant_count": 1190, "spof_count": 10, "drive_count": 2},
            "spof_items": [
                {
                    "drive_key": "D:",
                    "size": 25 * 1024 * 1024,
                    "xmp_rating": 5,
                    "canonical_path": "D:/Photos/<script>alert(1)</script>.ARW",
                }
            ],
        },
        sidecar_diff={
            "ok": True,
            "total_sidecars_checked": 50,
            "in_sync_count": 48,
            "missing_in_backup_count": 2,
            "primary_newer_count": 0,
            "backup_newer_count": 0,
            "content_mismatch_count": 0,
        },
        app_version="9.24.2",
    )
    assert "<!DOCTYPE html>" in html
    assert "@media print" in html
    assert "CRITICAL" in html
    assert "Primary vs. Backup Sidecar Drift" in html
    # Strict XSS escaping
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_api_backup_health_report_writes_offline_html(monkeypatch, tmp_path: Path) -> None:
    exports_dir = tmp_path / "exports"
    monkeypatch.setattr("web_api.server.EXPORTS_DIR", str(exports_dir))

    app = srv.create_app()
    app.state.ctx._library_store = LibraryStore(str(tmp_path / "lib.db"))
    client = TestClient(app)

    resp = client.post("/api/backup/health-report", json={"scope": "all"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    out_file = Path(body["path"])
    assert out_file.is_file()
    content = out_file.read_text(encoding="utf-8")
    assert "Archive Health" in content
    assert "@media print" in content
    app.state.ctx.shutdown()
