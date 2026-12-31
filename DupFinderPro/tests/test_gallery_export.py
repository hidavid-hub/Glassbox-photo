"""Automated tests for DupFinder Pro Phase 2 — Offline HTML Proofing Gallery & Print Contact Sheet Export."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from backend.gallery_export import export_offline_gallery
from web_api import server as web_server


def _create_sample_image(path: Path, color: tuple[int, int, int], size: tuple[int, int] = (120, 90)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color=color)
    img.save(str(path), format="JPEG", quality=90)
    return path


def test_export_offline_gallery_interactive_and_xss_safety(tmp_path: Path) -> None:
    """Verifies layout='gallery' produces self-contained, zero-URL, XSS-safe HTML with embedded JPEGs."""
    p1 = _create_sample_image(tmp_path / "sunset_01.jpg", (220, 110, 40))
    p2 = _create_sample_image(tmp_path / "portrait_02.jpg", (40, 140, 210))
    out_file = tmp_path / "proofing_gallery.html"

    xss_title = '<script>alert("xss")</script>'
    items = [
        {
            "path": str(p1),
            "filename": "sunset_01.jpg",
            "camera": "Nikon Z8",
            "lens": "50mm f/1.8",
            "exif_date": "2026-06-15",
            "xmp_rating": 5,
            "xmp_title": 'Golden <b>Hour</b> & "Glow"',
            "sharpness": 88.4,
        },
        {
            "path": str(p2),
            "filename": "portrait_02.jpg",
            "camera": "Sony A7IV",
            "xmp_rating": 4,
        },
    ]

    result = export_offline_gallery(
        items,
        str(out_file),
        title=xss_title,
        layout="gallery",
        max_dim=640,
        quality=80,
        include_exif=True,
        columns=4,
    )

    assert Path(result["saved_path"]) == out_file.resolve()
    assert result["filename"] == "proofing_gallery.html"
    assert result["count"] == 2
    assert result["layout"] == "gallery"
    assert result["size_bytes"] > 0
    assert out_file.is_file()
    assert out_file.stat().st_size == result["size_bytes"]

    html = out_file.read_text(encoding="utf-8")
    html_lower = html.lower()

    # Valid self-contained HTML with embedded JPEG data URIs
    assert "<!doctype html>" in html_lower
    assert "</html>" in html_lower
    assert html.count("data:image/jpeg;base64,") >= 2
    assert "Copy Selected Filenames" in html

    # Strict offline guarantee: zero external HTTP/HTTPS URLs
    assert "http://" not in html_lower
    assert "https://" not in html_lower

    # Strict XSS escaping: raw script injection absent, escaped title present
    assert "<script>alert(" not in html
    assert "&lt;script&gt;" in html


def test_export_offline_gallery_contact_sheet_print_and_xss(tmp_path: Path) -> None:
    """Verifies layout='contact_sheet' includes @media print, embedded JPEGs, zero URLs, and XSS escaping."""
    p1 = _create_sample_image(tmp_path / "sheet_01.jpg", (80, 180, 90))
    p2 = _create_sample_image(tmp_path / "sheet_02.jpg", (180, 80, 160))
    out_file = tmp_path / "contact_sheet.html"

    xss_title = '<script>alert("xss")</script>'
    items = [
        {"path": str(p1), "filename": "sheet_01.jpg", "camera": "Fuji X-T5", "xmp_rating": 5},
        {"path": str(p2), "filename": "sheet_02.jpg", "camera": "Fuji X-T5", "xmp_rating": 3},
    ]

    result = export_offline_gallery(
        items,
        str(out_file),
        title=xss_title,
        layout="contact_sheet",
        max_dim=480,
        quality=78,
        include_exif=True,
        columns=3,
    )

    assert Path(result["saved_path"]) == out_file.resolve()
    assert result["filename"] == "contact_sheet.html"
    assert result["count"] == 2
    assert result["layout"] == "contact_sheet"
    assert result["size_bytes"] > 0
    assert out_file.is_file()

    html = out_file.read_text(encoding="utf-8")
    html_lower = html.lower()

    assert "<!doctype html>" in html_lower
    assert "</html>" in html_lower
    assert html.count("data:image/jpeg;base64,") >= 2
    assert "@media print" in html_lower

    # Strict offline guarantee: zero external HTTP/HTTPS URLs
    assert "http://" not in html_lower
    assert "https://" not in html_lower

    # Strict XSS escaping
    assert "<script>alert(" not in html
    assert "&lt;script&gt;" in html


def test_gallery_export_api_capabilities_security_and_exports_dir(tmp_path: Path, monkeypatch) -> None:
    """Verifies GET /api/capabilities and POST /api/export/gallery path scoping and EXPORTS_DIR output."""
    exports_dir = tmp_path / "exports"
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    monkeypatch.setattr(web_server, "EXPORTS_DIR", str(exports_dir))

    lib_dir = tmp_path / "library_photos"
    outside_dir = tmp_path / "outside_forbidden"
    photo_ok_1 = _create_sample_image(lib_dir / "vacation_01.jpg", (20, 120, 200))
    photo_ok_2 = _create_sample_image(lib_dir / "vacation_02.jpg", (230, 170, 50))
    photo_outside = _create_sample_image(outside_dir / "secret.jpg", (200, 30, 30))

    app = web_server.create_app()
    with TestClient(app) as client:
        # 1. Capabilities flag
        r_caps = client.get("/api/capabilities")
        assert r_caps.status_code == 200
        caps = r_caps.json()
        assert caps["gallery_export"] is True

        # Register Library root
        r_root = client.post("/api/library/roots", json={"path": str(lib_dir), "is_protected": False})
        assert r_root.status_code == 200

        # 2. Path outside allowed Library/Session folders -> 403
        r_forbidden = client.post(
            "/api/export/gallery",
            json={
                "paths": [str(photo_outside)],
                "title": "Blocked Export",
                "layout": "gallery",
            },
        )
        assert r_forbidden.status_code == 403

        # 3. Valid Library photos -> 200, writes .html into EXPORTS_DIR
        r_ok = client.post(
            "/api/export/gallery",
            json={
                "paths": [str(photo_ok_1), str(photo_ok_2)],
                "title": "Summer Proofing",
                "layout": "gallery",
            },
        )
        assert r_ok.status_code == 200
        data = r_ok.json()
        assert data["ok"] is True
        assert data["count"] == 2
        assert data["layout"] == "gallery"
        assert data["size_bytes"] > 0
        assert data["filename"].endswith(".html")

        saved_path = Path(data["saved_path"])
        assert saved_path.is_file()
        assert saved_path.parent.resolve() == exports_dir.resolve()
        assert saved_path.name == data["filename"]

        html = saved_path.read_text(encoding="utf-8")
        assert "data:image/jpeg;base64," in html
        assert "http://" not in html.lower()
        assert "https://" not in html.lower()

        # 4. Contact sheet export via API with explicit scope='paths' also succeeds and contains @media print
        r_sheet = client.post(
            "/api/export/gallery",
            json={
                "paths": [str(photo_ok_1)],
                "scope": "paths",
                "title": "Print Sheet",
                "layout": "contact_sheet",
            },
        )
        assert r_sheet.status_code == 200
        sheet_data = r_sheet.json()
        assert sheet_data["ok"] is True
        assert sheet_data["layout"] == "contact_sheet"
        assert sheet_data["count"] == 1
        sheet_path = Path(sheet_data["saved_path"])
        assert sheet_path.is_file()
        assert sheet_path.parent.resolve() == exports_dir.resolve()
        assert "@media print" in sheet_path.read_text(encoding="utf-8").lower()

        # 5. Open in Browser & Show in Folder for EXPORTS_DIR files succeed (200), outside stays 403
        launched: list[tuple[str, str]] = []
        monkeypatch.setattr(
            web_server, "open_path_in_os", lambda p: (launched.append(("open", str(p))), True)[1]
        )
        monkeypatch.setattr(
            web_server,
            "reveal_path_in_file_manager",
            lambda p: (launched.append(("reveal", str(p))), True)[1],
        )
        r_open_file = client.post("/api/actions/open", json={"path": str(saved_path), "target": "file"})
        assert r_open_file.status_code == 200
        r_open_folder = client.post("/api/actions/open", json={"path": str(saved_path), "target": "folder"})
        assert r_open_folder.status_code == 200
        assert len(launched) == 2
        r_open_forbidden = client.post("/api/actions/open", json={"path": str(photo_outside), "target": "file"})
        assert r_open_forbidden.status_code == 403
