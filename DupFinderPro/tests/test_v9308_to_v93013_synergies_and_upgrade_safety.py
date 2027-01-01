"""Tests for v9.30.8 – v9.30.13: Upgrade Safety Snapshots & Legacy Feature Synergies."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from backend.batch_rename import plan_batch_rename
from backend.culling_rules import (
    STARTER_CULLING_PRESETS,
    evaluate_culling_rule,
    validate_culling_rule,
)
from backend.trip_chapters import cluster_trips_and_days
from backend.upgrade_safety import (
    ensure_pre_upgrade_snapshot_if_needed,
    list_upgrade_snapshots,
)
from web_api.server import create_app

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_v9308_pre_upgrade_snapshot_creation_and_rotation(tmp_path: Path) -> None:
    (tmp_path / "library.db").write_bytes(b"SQLITE_DUMMY_LIBRARY")
    (tmp_path / "people.db").write_bytes(b"SQLITE_DUMMY_PEOPLE")
    (tmp_path / "settings.json").write_text(
        json.dumps({"last_launched_version": "9.28.2"}),
        encoding="utf-8",
    )

    res = ensure_pre_upgrade_snapshot_if_needed(tmp_path, "9.30.13")
    assert res["created"] is True
    snap_path = Path(res["path"])
    assert snap_path.is_file()
    with zipfile.ZipFile(snap_path, "r") as zf:
        names = set(zf.namelist())
        assert "library.db" in names
        assert "people.db" in names
        assert "settings.json" in names
        assert "manifest.json" in names

    # No duplicate snapshot when already on current version
    (tmp_path / "settings.json").write_text(
        json.dumps({"last_launched_version": "9.30.13"}),
        encoding="utf-8",
    )
    res2 = ensure_pre_upgrade_snapshot_if_needed(tmp_path, "9.30.13")
    assert res2["created"] is False
    assert len(list_upgrade_snapshots(tmp_path)) == 1


def test_v9309_and_v93013_trip_taste_ranking_and_video_counts() -> None:
    base_ts = 1783680000.0
    recs = [
        {
            "canonical_path": "C:/trip/low_taste.jpg",
            "filename": "low_taste.jpg",
            "media_type": "image",
            "exif_ts": base_ts,
            "lat": 47.37,
            "lon": 8.54,
            "aesthetic_score": 70.0,
            "quality_score": 70.0,
            "taste_score": 20.0,
        },
        {
            "canonical_path": "C:/trip/high_taste.jpg",
            "filename": "high_taste.jpg",
            "media_type": "image",
            "exif_ts": base_ts + 60,
            "lat": 47.37,
            "lon": 8.54,
            "aesthetic_score": 70.0,
            "quality_score": 70.0,
            "taste_score": 96.0,
        },
        {
            "canonical_path": "C:/trip/clip.mp4",
            "filename": "clip.mp4",
            "media_type": "video",
            "exif_ts": base_ts + 120,
            "lat": 47.37,
            "lon": 8.54,
            "aesthetic_score": 50.0,
            "quality_score": 50.0,
        },
    ]
    trips = cluster_trips_and_days(recs, min_photos_per_trip=2, max_highlights_per_day=3)
    assert len(trips) == 1
    assert trips[0]["video_count"] == 1
    # High taste_score photo ranks #1 ahead of identical-aesthetic low-taste photo
    assert trips[0]["chapters"][0]["highlights"][0]["filename"] == "high_taste.jpg"
    assert trips[0]["chapters"][0]["highlights"][0]["taste_score"] == 96.0


def test_v93010_ocr_culling_rule_and_batch_rename_token(tmp_path: Path) -> None:
    preset = next((p for p in STARTER_CULLING_PRESETS if p["id"] == "preset-tag-ocr-documents"), None)
    assert preset is not None
    norm = validate_culling_rule(preset)
    items = [
        {"path": "C:/docs/receipt.jpg", "ocr_text": "Migros Receipt 2027"},
        {"path": "C:/docs/landscape.jpg", "ocr_text": ""},
    ]
    res = evaluate_culling_rule(norm, items)
    assert res["matched_paths"] == ["C:/docs/receipt.jpg"]

    p1 = tmp_path / "img1.jpg"
    Image.new("RGB", (64, 64), (10, 20, 30)).save(p1, format="JPEG")
    plan = plan_batch_rename(
        [str(p1)],
        template="{YYYY}_{ocr}_{Seq:02}",
        metadata_by_path={str(p1): {"ocr_text": "Invoice #42: Swiss Post!"}},
    )
    assert len(plan) == 1
    assert "Invoice_#42__Swiss_Post" in plan[0]["new_name"] or "Invoice" in plan[0]["new_name"]


def test_v93011_and_v93012_ingest_rule_ui_and_proofing_qr_svg(tmp_path: Path) -> None:
    index_html = (REPO_ROOT / "web_ui" / "index.html").read_text(encoding="utf-8")
    ingest_js = (REPO_ROOT / "web_ui" / "ingest_modal.js").read_text(encoding="utf-8")
    assert 'id="select-ingest-culling-rule"' in index_html
    assert "/api/library/culling-rules/apply" in ingest_js

    # Test Proofing QR SVG endpoint + Upgrade Backups endpoint
    app = create_app()
    client = TestClient(app)

    up = client.get("/api/system/upgrade-backups")
    assert up.status_code == 200
    assert up.json()["ok"] is True

    sample = tmp_path / "proof.jpg"
    Image.new("RGB", (128, 96), (40, 80, 120)).save(sample, format="JPEG")
    # Create proofing session directly via manager to test QR SVG cleanly
    sess = app.state.ctx.get_proofing_portal().create_session(title="QR Test", paths=[str(sample)])
    qr_res = client.get(f"/api/proofing/sessions/{sess['token']}/qr.svg")
    assert qr_res.status_code == 200
    assert "image/svg+xml" in qr_res.headers.get("content-type", "")
    assert "<svg" in qr_res.text
