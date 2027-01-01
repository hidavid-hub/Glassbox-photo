"""v9.31.3 Deep Bug Audit, Entry/Exit & Security Hardening Regression Suite."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

from config import WEB_UI_DIR
from utils.linux_platform import install_linux_desktop_entry
from web_api.server import create_app


def _make_jpg(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (64, 48), color=(90, 140, 200))
    img.save(path, format="JPEG", quality=85)
    return path


def test_host_header_dns_rebinding_blocked(tmp_path: Path) -> None:
    app = create_app()
    client = TestClient(app)
    ok_res = client.get("/api/version", headers={"Host": "127.0.0.1:8000"})
    assert ok_res.status_code == 200
    bad_res = client.get("/api/version", headers={"Host": "evil.attacker.example:8000"})
    assert bad_res.status_code == 403


def test_integrity_repair_and_sidecar_diff_enforce_path_guards(tmp_path: Path) -> None:
    outside = _make_jpg(tmp_path / "outside.jpg")
    backup = _make_jpg(tmp_path / "backup.jpg")
    app = create_app()
    client = TestClient(app)

    # Unscoped corrupt_path / backup_path must be rejected with 403
    rep = client.post(
        "/api/integrity/repair",
        json={"corrupt_path": str(outside), "healthy_backup_path": str(backup), "dry_run": True},
    )
    assert rep.status_code == 403

    diff = client.post(
        "/api/backup/sidecar-diff",
        json={"primary_dir": str(tmp_path), "backup_dir": str(tmp_path)},
    )
    assert diff.status_code == 403


def test_privacy_export_and_print_check_reject_empty_and_nan(tmp_path: Path) -> None:
    app = create_app()
    client = TestClient(app)

    # Whitespace-only paths rejected with 400
    res_empty = client.post("/api/export/privacy-batch", json={"paths": ["   "]})
    assert res_empty.status_code == 400

    # NaN bbox on face-crop must not 500
    p = _make_jpg(tmp_path / "face.jpg")
    app.state.ctx.folders = [str(tmp_path)]
    app.state.ctx.invalidate_allowed_roots_cache()
    res_face = client.get(f"/api/people/face-crop?path={p}&bbox=nan,0,1,1")
    assert res_face.status_code == 200


def test_proofing_revoked_qr_returns_410_and_pin_headers(tmp_path: Path) -> None:
    p = _make_jpg(tmp_path / "proof.jpg")
    app = create_app()
    app.state.ctx.folders = [str(tmp_path)]
    app.state.ctx.invalidate_allowed_roots_cache()
    client = TestClient(app)

    created = client.post(
        "/api/proofing/sessions",
        json={"title": "Test Proofing", "paths": [str(p)], "pin": "1234"},
    )
    assert created.status_code == 200
    token = created.json()["session"]["token"]

    # Active QR succeeds
    assert client.get(f"/api/proofing/sessions/{token}/qr.svg").status_code == 200

    # Revoking session immediately blocks QR endpoint too (410 Gone)
    assert client.delete(f"/api/proofing/sessions/{token}").status_code == 200
    assert client.get(f"/api/proofing/sessions/{token}/qr.svg").status_code == 410


def test_popout_inspector_focus_does_not_bump_server_seq(tmp_path: Path) -> None:
    app = create_app()
    client = TestClient(app)

    r_main = client.post("/api/inspector/focus", json={"item": {"path": "C:/a.jpg"}, "source": "main"})
    assert r_main.status_code == 200
    seq_main = r_main.json()["seq"]

    # Pop-out navigation must not overwrite main focus seq (prevents pollServerFocus snap-back)
    r_pop = client.post("/api/inspector/focus", json={"item": {"path": "C:/b.jpg"}, "source": "popout"})
    assert r_pop.status_code == 200
    assert r_pop.json()["seq"] == seq_main


def test_linux_desktop_integration_passes_folder_flag(tmp_path: Path) -> None:
    status = install_linux_desktop_entry(home_dir=tmp_path, exec_command="/usr/bin/glassbox")
    assert status["installed"] is True
    dolphin_txt = (tmp_path / ".local" / "share" / "kio" / "servicemenus" / "glassbox-photo.desktop").read_text(encoding="utf-8")
    nautilus_txt = (tmp_path / ".local" / "share" / "nautilus" / "scripts" / "Scan with GlassBox Photo").read_text(encoding="utf-8")
    assert "--folder %f" in dolphin_txt
    assert "--folder" in nautilus_txt


def test_frontend_hardening_contracts() -> None:
    ui = Path(WEB_UI_DIR)
    inspector_html = (ui / "inspector.html").read_text(encoding="utf-8")
    assert 'id="toast-container"' in inspector_html
    assert 'id="pop-insp-toast-container"' not in inspector_html

    dash_css = (ui / "styles_dashboard.css").read_text(encoding="utf-8")
    assert "var(--bg-panel)" not in dash_css
    assert ".gear-dashboard-container" in dash_css

    lib_css = (ui / "styles_library.css").read_text(encoding="utf-8")
    assert "var(--bg-canvas" not in lib_css
