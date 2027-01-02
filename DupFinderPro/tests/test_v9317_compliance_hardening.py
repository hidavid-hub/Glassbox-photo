"""v9.31.7 Full Compliance, Privacy, OWASP & OSS Binary-License Regression Suite."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend import export_pipeline, mobile_companion, proofing_portal, vlm_copilot
from web_api import server as srv


APP_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = APP_ROOT.parent


def test_oss_license_files_and_notices_present() -> None:
    """Verify root LICENSE, THIRD_PARTY_LICENSES.txt, and canonical licenses/ texts exist."""
    assert (REPO_ROOT / "LICENSE").is_file()
    notices = (APP_ROOT / "THIRD_PARTY_LICENSES.txt").read_text(encoding="utf-8")
    assert "GPLv3" in notices
    assert "libx264" in notices
    assert "libx265" in notices
    assert "libde265" in notices
    assert "creativecommons.org/licenses/by/4.0" in notices
    for fname in ("Apache-2.0.txt", "GPL-2.0.txt", "GPL-3.0.txt", "LGPL-2.1.txt", "LGPL-3.0.txt"):
        p = APP_ROOT / "licenses" / fname
        assert p.is_file() and p.stat().st_size > 200, f"Missing or empty license text: {fname}"


def test_privacy_export_partial_strip_removes_subifd_serials_makernote_and_ifd1(tmp_path: Path) -> None:
    """print_full_srgb (strip_all_exif=False, strip_serials=True) must strip Exif Sub-IFD serials & MakerNote."""
    src = tmp_path / "camera_raw_export.jpg"
    img = Image.new("RGB", (120, 80), (40, 80, 120))
    exif = Image.Exif()
    exif[0x010F] = "Sony"  # Make (kept)
    exif[0x0110] = "ILCE-7M4"  # Model (kept)
    exif[0x013B] = "Private Photographer"  # Artist (stripped when strip_serials=True)
    exif_ifd = exif.get_ifd(0x8769)
    exif_ifd[0x927C] = b"SECRET_MAKERNOTE_PAYLOAD"
    exif_ifd[0xA431] = "SN-BODY-99887766"
    exif_ifd[0xA435] = "SN-LENS-11223344"
    exif_ifd[0x9286] = b"ASCII\x00\x00\x00Secret UserComment"
    gps_ifd = exif.get_ifd(0x8825)
    gps_ifd[1] = "N"
    gps_ifd[2] = (47.0, 8.0, 0.0)
    img.save(src, format="JPEG", exif=exif.tobytes())

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    opts = export_pipeline.PrivacyExportOptions(
        output_dir=str(out_dir),
        strip_all_exif=False,
        strip_gps=True,
        strip_serials=True,
    )
    res = export_pipeline.export_privacy_safe_batch([str(src)], opts)
    assert res["exported_count"] == 1
    out_files = list(out_dir.glob("*.jpg"))
    assert len(out_files) == 1
    out_path = out_files[0]

    with Image.open(out_path) as exported:
        ex = exported.getexif()
        assert ex.get(0x010F) == "Sony"
        assert 0x013B not in ex
        sub = ex.get_ifd(0x8769)
        assert 0x927C not in sub
        assert 0xA431 not in sub
        assert 0xA435 not in sub
        assert 0x9286 not in sub
        assert 0x8825 not in ex
        assert len(ex.get_ifd(1)) == 0
    raw_bytes = out_path.read_bytes()
    assert b"SECRET_MAKERNOTE_PAYLOAD" not in raw_bytes
    assert b"SN-BODY-99887766" not in raw_bytes
    assert b"SN-LENS-11223344" not in raw_bytes


def test_diagnostics_redaction_masks_paths_unc_and_tokens() -> None:
    """Diagnostics redactor must mask non-home drive paths, UNC paths, POSIX mounts, and live tokens."""
    sample = (
        r"Error reading D:\Clients\JaneDoe\IMG_001.ARW and \\NAS01\Private\Family\photo.jpg "
        "from /Volumes/BackupSSD/Secret/x.cr3 on GET /proofing/AbCdEf1234567890/gallery?token=tok123&pin=9876 "
        "Authorization: Bearer supersecret999"
    )
    redacted = srv._redact_home_path(sample)
    assert "JaneDoe" not in redacted
    assert "NAS01" not in redacted
    assert "BackupSSD" not in redacted
    assert "AbCdEf1234567890" not in redacted
    assert "tok123" not in redacted
    assert "9876" not in redacted
    assert "supersecret999" not in redacted
    assert "<redacted-token>" in redacted


def test_is_path_protected_windows_casing_and_ingest_consolidate_guards(tmp_path: Path) -> None:
    """is_path_protected must normalize casing and block consolidate & ingest into protected folders."""
    prot = tmp_path / "ProtectedMaster"
    prot.mkdir()
    src = tmp_path / "SourceCard"
    src.mkdir()
    sample = src / "IMG_0001.JPG"
    Image.new("RGB", (32, 32), (10, 20, 30)).save(sample, format="JPEG")

    app = srv.create_app()
    try:
        app.state.ctx.folders = [str(tmp_path)]
        app.state.ctx.protected_folders = {str(prot)}
        app.state.ctx.invalidate_allowed_roots_cache()

        # Case-insensitive check on Windows
        alt_case = str(prot).upper() if os.name == "nt" else str(prot)
        assert app.state.ctx.is_path_protected(os.path.join(alt_case, "sub", "a.jpg")) is True

        client = TestClient(app)
        r_cons = client.post(
            "/api/actions/consolidate",
            json={"target_dir": str(prot), "set_indices": [0]},
        )
        assert r_cons.status_code == 403

        r_ing = client.post(
            "/api/ingest/run",
            json={"source_dir": str(src), "dest_root": str(prot)},
        )
        assert r_ing.status_code == 403
    finally:
        app.state.ctx.shutdown()


def test_vlm_models_have_license_metadata_and_no_redirect_handler() -> None:
    """Every curated VLM entry exposes a license string and _LOOPBACK_OPENER blocks redirects."""
    for entry in vlm_copilot.CURATED_VLM_MODELS:
        assert entry.get("license"), f"Missing license metadata on {entry.get('id')}"
    gemma = [e for e in vlm_copilot.CURATED_VLM_MODELS if "gemma" in e["id"]]
    assert gemma and "non-OSI" in gemma[0]["license"]
    handlers = [type(h).__name__ for h in getattr(vlm_copilot._LOOPBACK_OPENER, "handlers", ())]
    assert "_NoRedirectHandler" in handlers


def test_proofing_offline_html_escapes_script_breakers_and_hashes_snapshot(tmp_path: Path) -> None:
    """Offline proofing HTML escapes <, >, & in JSON and snapshot persists hashed token keys."""
    snap_file = tmp_path / "snap.json"
    mgr = proofing_portal.ProofingPortalManager(state_file=snap_file)
    safe_img = tmp_path / "sample.jpg"
    Image.new("RGB", (32, 32), (200, 100, 50)).save(safe_img, format="JPEG")
    sess = mgr.create_session(
        "Shoot </script><!--&-->",
        [str(safe_img)],
    )
    token = sess["token"]
    out_html = tmp_path / "proofing_offline.html"
    res = mgr.export_offline_proofing_html(token, out_html)
    assert res is not None and out_html.is_file()
    html_out = out_html.read_text(encoding="utf-8")
    assert "</script><!--&-->" not in html_out
    assert "\\u003c" in html_out

    assert snap_file.is_file()
    raw_snap = snap_file.read_text(encoding="utf-8")
    assert token not in raw_snap
    expected_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert expected_hash in raw_snap

    mgr.shutdown_all_sessions()
    s_obj = mgr.get_session(token)
    assert s_obj is None or s_obj.active is False


def test_frontend_xss_osm_attribution_wcag_and_css_tokens() -> None:
    """Verify review.js escaping, OSM attribution, WCAG aria-labels, mobile focus, and CSS tokens."""
    review_js = (APP_ROOT / "web_ui" / "review.js").read_text(encoding="utf-8")
    assert review_js.count("escapeHtml(xmpTargetName)") >= 2
    assert '(${xmpTargetName})"' not in review_js

    for map_file in ("map.js", "geo_assign_modal.js"):
        src = (APP_ROOT / "web_ui" / map_file).read_text(encoding="utf-8")
        assert "openstreetmap.org/copyright" in src
        assert "OpenStreetMap contributors" in src

    index_html = (APP_ROOT / "web_ui" / "index.html").read_text(encoding="utf-8")
    for btn_id in (
        "btn-clear-search",
        "btn-clear-vault-search",
        "btn-zoom-out",
        "btn-zoom-in",
        "btn-lib-stack-exit",
        "btn-clear-people-search",
    ):
        m = re.search(rf'id="{btn_id}"[^>]*>', index_html)
        assert m is not None and "aria-label=" in m.group(0), f"Missing aria-label on #{btn_id}"
    assert 'id="confirm-modal"' in index_html and 'aria-labelledby="confirm-modal-title"' in index_html

    mobile_css = (APP_ROOT / "web_ui" / "mobile.css").read_text(encoding="utf-8")
    assert ":focus-visible" in mobile_css

    tokens_css = (APP_ROOT / "web_ui" / "styles_tokens.css").read_text(encoding="utf-8")
    for tok in ("--border-strong:", "--danger:", "--font-mono:"):
        assert tokens_css.count(tok) >= 3, f"Token {tok} should be defined for Dark, Gray, and Light themes"

    # About full licenses viewer & GitHub bug report UI presence
    assert 'id="btn-about-open-licenses"' in index_html
    assert 'id="btn-about-report-bug"' in index_html
    assert 'id="licenses-modal"' in index_html


def test_about_license_viewer_and_privacy_safe_bug_report_endpoints(monkeypatch) -> None:
    """GET /api/about/license-text serves allowlisted offline texts; bug report URL has zero PII/email."""
    opened_urls: list[str] = []
    monkeypatch.setattr("webbrowser.open", lambda url, new=0: opened_urls.append(url) or True)

    app = srv.create_app()
    try:
        client = TestClient(app)
        for doc_key in ("notices", "mit", "gpl3", "gpl2", "lgpl3", "lgpl21", "apache2"):
            r = client.get("/api/about/license-text", params={"doc": doc_key})
            assert r.status_code == 200, f"Failed to load license doc {doc_key}: {r.text}"
            body = r.json()
            assert body["ok"] is True
            assert len(body["content"]) > 200
            assert "@" not in body["content"] or "gnu.org" in body["content"] or "apache.org" in body["content"] or "fsf.org" in body["content"]

        # Reject path traversal / arbitrary doc keys
        r_bad = client.get("/api/about/license-text", params={"doc": "../config.py"})
        assert r_bad.status_code == 400

        # Bug report endpoint opens strictly hardcoded public GitHub issue template (no PII/email)
        r_bug = client.post("/api/system/open-bug-report")
        assert r_bug.status_code == 200
        bug_url = r_bug.json()["url"]
        assert bug_url == "https://github.com/hidavid-hub/Glassbox-photo/issues/new?template=bug_report.yml"
        assert opened_urls == [bug_url]
    finally:
        app.state.ctx.shutdown()
