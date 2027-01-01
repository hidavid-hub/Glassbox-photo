"""Tests for v9.16.2 — Undoable GPX Batch Command (WriteXmpGpsBatchCommand) & Manual Docs."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.commands import WriteXmpGpsBatchCommand
from backend.library_store import LibraryStore
from backend.xmp_writer import read_xmp_metadata, write_xmp_gps
from web_api import server as srv


SAMPLE_GPX = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="GlassBoxTest" xmlns="http://www.topografix.com/GPX/1/1">
  <trk>
    <name>Matterhorn Ridge</name>
    <trkseg>
      <trkpt lat="46.0207" lon="7.7491"><ele>1620.0</ele><time>2026-07-01T08:00:00Z</time></trkpt>
      <trkpt lat="46.0257" lon="7.7541"><ele>1820.0</ele><time>2026-07-01T08:10:00Z</time></trkpt>
    </trkseg>
  </trk>
</gpx>
"""


def _make_jpeg(path: Path, dt_original: str) -> str:
    img = Image.new("RGB", (32, 32), (90, 130, 170))
    exif = img.getexif()
    exif[306] = dt_original
    exif[36867] = dt_original
    img.save(path, format="JPEG", exif=exif.tobytes())
    return str(path)


def test_write_xmp_gps_batch_command_execute_undo_redo(tmp_path: Path) -> None:
    p_new = _make_jpeg(tmp_path / "fresh.jpg", "2026:07:01 08:05:00")
    p_existing = _make_jpeg(tmp_path / "prior.jpg", "2026:07:01 08:05:00")

    # Pre-seed p_existing with an earlier XMP GPS coordinate & altitude
    prior_res = write_xmp_gps(p_existing, 47.3769, 8.5417, gps_alt=408.0)
    prior_bytes = Path(prior_res["sidecar_path"]).read_bytes()

    events: list[tuple[str, int]] = []
    cmd = WriteXmpGpsBatchCommand(
        items=[
            {"path": p_new, "gps_lat": 46.0232, "gps_lon": 7.7516, "gps_alt": 1720.0},
            {"path": p_existing, "gps_lat": 46.0232, "gps_lon": 7.7516, "gps_alt": 1720.0},
        ],
        naming="filename",
        source_label="Matterhorn Ridge",
        on_complete=lambda action, paths: events.append((action, len(paths))),
    )

    assert cmd.execute() is True
    assert cmd.files_written == 2
    assert "Matterhorn Ridge" in cmd.undo_label
    assert read_xmp_metadata(p_new)["gps_lat"] == pytest.approx(46.0232, abs=1e-4)
    assert read_xmp_metadata(p_new)["gps_alt"] == pytest.approx(1720.0, abs=0.2)
    assert read_xmp_metadata(p_existing)["gps_lat"] == pytest.approx(46.0232, abs=1e-4)

    # Undo: newly created sidecar removed, existing sidecar restored byte-for-byte
    assert cmd.undo() is True
    assert not Path(f"{p_new}.xmp").exists()
    assert Path(prior_res["sidecar_path"]).read_bytes() == prior_bytes
    assert read_xmp_metadata(p_existing)["gps_lat"] == pytest.approx(47.3769, abs=1e-4)
    assert read_xmp_metadata(p_existing)["gps_alt"] == pytest.approx(408.0, abs=0.2)

    # Redo: GPX coordinates & altitude re-applied cleanly
    assert cmd.redo() is True
    assert read_xmp_metadata(p_new)["gps_lat"] == pytest.approx(46.0232, abs=1e-4)
    assert read_xmp_metadata(p_existing)["gps_alt"] == pytest.approx(1720.0, abs=0.2)
    assert events == [("execute", 2), ("undo", 2), ("redo", 2)]


def test_api_gpx_apply_undo_redo_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shoot_dir = tmp_path / "shoot"
    shoot_dir.mkdir(parents=True, exist_ok=True)
    p_cam = _make_jpeg(shoot_dir / "sony_a6600.jpg", "2026:07:01 08:05:00")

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

    app = srv.create_app()
    lib_store = LibraryStore(db_path=app_dir / "library.db")
    with TestClient(app) as client:
        ctx = app.state.ctx
        ctx._library_store = lib_store
        with ctx.lock:
            ctx.folders = [os.path.normpath(str(shoot_dir))]
            ctx.protected_folders = []

        apply_res = client.post(
            "/api/geo/gpx/apply",
            json={
                "paths": [p_cam],
                "gpx_xml": SAMPLE_GPX,
                "timezone_offset_min": 0,
                "clock_drift_sec": 0,
                "max_gap_sec": 1800,
            },
        )
        assert apply_res.status_code == 200, apply_res.text
        body = apply_res.json()
        assert body["ok"] is True
        assert body["updated"] == 1
        assert body["can_undo"] is True
        assert read_xmp_metadata(p_cam)["gps_alt"] == pytest.approx(1720.0, abs=0.2)

        undo_res = client.post("/api/actions/undo")
        assert undo_res.status_code == 200, undo_res.text
        assert not Path(f"{p_cam}.xmp").exists()

        redo_res = client.post("/api/actions/redo")
        assert redo_res.status_code == 200, redo_res.text
        assert read_xmp_metadata(p_cam)["gps_alt"] == pytest.approx(1720.0, abs=0.2)


def test_user_manuals_document_gpx_and_undo() -> None:
    root = Path(__file__).resolve().parent.parent
    md = (root / "USER_MANUAL.md").read_text(encoding="utf-8")
    html = (root / "USER_MANUAL.html").read_text(encoding="utf-8")

    assert "GPX Track-Log Auto-Geotagging" in md
    assert "WriteXmpGpsBatchCommand" in md
    assert "exif:GPSAltitude" in md
    assert "GPX Track Log" in html
    assert "exif:GPSAltitude" in html
