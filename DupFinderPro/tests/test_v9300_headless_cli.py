"""Tests for v9.30.0 — Headless Automation CLI (glassbox_cli.py)."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

import glassbox_cli
from config import APP_VERSION


def test_cli_status_sync_and_trips_json(tmp_path: Path, capsys) -> None:
    db_path = tmp_path / "cli_lib.sqlite"
    photos_dir = tmp_path / "photos"
    photos_dir.mkdir()
    Image.new("RGB", (640, 480), (60, 120, 180)).save(photos_dir / "a.jpg", format="JPEG", quality=85)
    Image.new("RGB", (640, 480), (180, 90, 40)).save(photos_dir / "b.jpg", format="JPEG", quality=85)

    rc_sync = glassbox_cli.main(["--db", str(db_path), "--json", "sync", "--root", str(photos_dir)])
    out_sync = json.loads(capsys.readouterr().out)
    assert rc_sync == 0
    assert out_sync["ok"] is True
    assert out_sync["summary"]["added"] >= 2

    rc_status = glassbox_cli.main(["--db", str(db_path), "--json", "status"])
    out_status = json.loads(capsys.readouterr().out)
    assert rc_status == 0
    assert out_status["ok"] is True
    assert out_status["version"] == APP_VERSION
    assert out_status["roots_count"] == 1
    assert out_status["total_photos"] >= 2

    rc_trips = glassbox_cli.main(["--db", str(db_path), "--json", "trips", "--min-photos", "1"])
    out_trips = json.loads(capsys.readouterr().out)
    assert rc_trips == 0
    assert out_trips["ok"] is True
    assert isinstance(out_trips["trips"], list)


def test_cli_privacy_export_headless(tmp_path: Path, capsys) -> None:
    src = tmp_path / "sample.jpg"
    out_dir = tmp_path / "exports"
    Image.new("RGB", (1024, 768), (90, 140, 60)).save(src, format="JPEG", quality=90)

    rc = glassbox_cli.main(
        [
            "--json",
            "export",
            "--output",
            str(out_dir),
            "--preset",
            "web_2048_no_gps",
            str(src),
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["ok"] is True
    assert payload["exported_count"] == 1
    assert (out_dir / "sample.jpg").is_file()


def test_cli_hooks_list(capsys) -> None:
    rc = glassbox_cli.main(["--json", "hooks", "list"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["ok"] is True
    assert isinstance(payload["hooks"], list)


def test_cli_scrub_backup_audit_xmp_conflicts_and_gpx_tag(tmp_path: Path, capsys) -> None:
    db_path = tmp_path / "cli_audit.sqlite"
    photos_dir = tmp_path / "photos"
    photos_dir.mkdir()
    photo = photos_dir / "shot_01.jpg"
    Image.new("RGB", (320, 240), (40, 110, 190)).save(photo, format="JPEG", quality=85)

    # Sync first
    assert glassbox_cli.main(["--db", str(db_path), "--json", "sync", "--root", str(photos_dir)]) == 0
    capsys.readouterr()

    # 1. scrub (xxHash64 via IntegrityScrubWorker)
    rc_scrub = glassbox_cli.main(["--db", str(db_path), "--json", "scrub", "--limit", "50"])
    out_scrub = json.loads(capsys.readouterr().out)
    assert rc_scrub == 0
    assert out_scrub["ok"] is True
    assert out_scrub["report"]["processed"] >= 1

    # 2. backup-audit (via audit_backup_redundancy)
    rc_bak = glassbox_cli.main(["--db", str(db_path), "--json", "backup-audit", "--scope", "all"])
    out_bak = json.loads(capsys.readouterr().out)
    assert rc_bak in (0, 2)
    assert "report" in out_bak and "summary" in out_bak["report"]

    # 3. xmp-conflicts (via backend.xmp_writer.detect_xmp_conflict)
    rc_xmp = glassbox_cli.main(["--db", str(db_path), "--json", "xmp-conflicts", "--limit", "50"])
    out_xmp = json.loads(capsys.readouterr().out)
    assert rc_xmp == 0
    assert out_xmp["ok"] is True
    assert out_xmp["conflict_count"] == 0

    # 4. gpx-tag (via parse_gpx_xml + match_photos_to_gpx + backend.xmp_writer.write_xmp_gps)
    gpx_file = tmp_path / "track.gpx"
    gpx_file.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<gpx version="1.1" creator="test"><trk><name>TestWalk</name><trkseg>'
        '<trkpt lat="48.2082" lon="16.3738"><ele>171</ele><time>2025-05-01T10:00:00Z</time></trkpt>'
        '<trkpt lat="48.2090" lon="16.3750"><ele>175</ele><time>2025-05-01T12:00:00Z</time></trkpt>'
        '</trkseg></trk></gpx>\n',
        encoding="utf-8",
    )
    rc_gpx = glassbox_cli.main(
        ["--json", "gpx-tag", "--gpx", str(gpx_file), "--folder", str(photos_dir)]
    )
    out_gpx = json.loads(capsys.readouterr().out)
    assert rc_gpx == 0
    assert out_gpx["ok"] is True
    assert out_gpx["track_points"] == 2
    assert out_gpx["scanned_photos"] == 1
