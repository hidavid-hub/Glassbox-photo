"""Tests for v9.27.1 — Optical Lab 2.0 Statistical Accuracy Audit & Dashboard Charts."""

from __future__ import annotations

import math
from pathlib import Path

from backend.library_store import LibraryStore
from backend.optical_lab_v2 import (
    analyze_library_optical_lab_v2,
    compute_af_hit_rate_heatmap,
    compute_focal_length_advisor,
    compute_lens_sharpness_curves,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_optical_lab_v2_exact_math_invariants_and_bad_values() -> None:
    # Exact hand-verifiable dataset at f/2.8: [10, 100, 120, 140, 500]
    # - median = 120.0
    # - trimmed mean (drop 10 and 500) = (100 + 120 + 140) / 3 = 120.0
    # - p75 (index 3.0) = 140.0
    # - keepers (rating >= 4 or winner): 2 of 5 = 40.0%
    records = [
        {"lens": "Test 35mm", "aperture": 2.8, "sharpness": 10.0, "xmp_rating": -1, "focal_35mm": 35.0},
        {"lens": "Test 35mm", "aperture": 2.8, "sharpness": 100.0, "xmp_rating": 3, "focal_35mm": 35.0},
        {"lens": "Test 35mm", "aperture": 2.8, "sharpness": 120.0, "xmp_rating": 4, "focal_35mm": 35.0},
        {"lens": "Test 35mm", "aperture": 2.8, "sharpness": 140.0, "survey_mark": "winner", "focal_35mm": 35.0},
        {"lens": "Test 35mm", "aperture": 2.8, "sharpness": 500.0, "xmp_rating": 2, "focal_35mm": 35.0},
        # Invalid / edge records must be safely ignored without crashing or skewing
        {"lens": "Test 35mm", "aperture": 2.8, "sharpness": float("nan"), "focal_35mm": float("inf")},
        {"lens": "Test 35mm", "aperture": 0.0, "sharpness": 200.0, "focal_35mm": -10.0},
        {"lens": "Test 35mm", "aperture": 2.8, "sharpness": -5.0, "focal_35mm": 0.0},
    ]

    curves = compute_lens_sharpness_curves(records, min_samples_per_stop=2)
    assert len(curves) == 1
    pt = curves[0]["curve"][0]
    assert pt["sample_count"] == 5
    assert pt["median_sharpness"] == 120.0
    assert pt["trimmed_mean_sharpness"] == 120.0
    assert pt["p75_sharpness"] == 140.0
    assert pt["keeper_rate_pct"] == 40.0

    # Focal length share must sum cleanly to 100.0% across all valid focal entries
    fa = compute_focal_length_advisor(records)
    assert fa["total_with_focal"] == 5
    assert math.isclose(sum(b["share_pct"] for b in fa["buckets"]), 100.0, abs_tol=0.2)

    # AF heatmap zone totals & hits must strictly conserve overall counts
    af_records = [
        {"canonical_path": "a.jpg", "sharpness": 80.0},  # center hit
        {"canonical_path": "b.jpg", "sharpness": 40.0},  # mid miss
        {"canonical_path": "c.jpg", "sharpness": 90.0},  # edge hit
        {"canonical_path": "d.jpg", "sharpness": 30.0},  # edge miss
    ]
    af_map = {
        "a.jpg": {"brand": "Sony", "points": [{"x": 0.5, "y": 0.5, "active": True}]},
        "b.jpg": {"brand": "Sony", "points": [{"x": 0.5, "y": 0.1, "active": True}]},
        "c.jpg": {"brand": "Sony", "points": [{"x": 0.1, "y": 0.1, "active": True}]},
        "d.jpg": {"brand": "Sony", "points": [{"x": 0.9, "y": 0.9, "active": True}]},
    }
    hm = compute_af_hit_rate_heatmap(af_records, af_points_by_path=af_map, sharp_threshold=60.0)
    assert hm["matched_photos"] == 4
    assert hm["total_hits"] == 2
    assert hm["overall_hit_rate_pct"] == 50.0
    assert sum(z["total"] for z in hm["zones"]) == hm["matched_photos"]
    assert sum(z["hits"] for z in hm["zones"]) == hm["total_hits"]
    assert hm["center_hit_rate_pct"] == 100.0
    assert hm["mid_hit_rate_pct"] == 0.0
    assert hm["edge_hit_rate_pct"] == 50.0


def test_windows_case_insensitive_survey_winner_join_and_dashboard_ui(tmp_path: Path) -> None:
    store = LibraryStore(str(tmp_path / "library.db"))
    root_dir = tmp_path / "Photos"
    root_dir.mkdir()
    root_id = int(store.add_root(str(root_dir))["id"])
    p1 = str(root_dir / "IMG_001.JPG")
    p2 = str(root_dir / "IMG_002.JPG")
    store.upsert_items(
        [
            {"canonical_path": p1, "root_id": root_id, "filename": "IMG_001.JPG", "ext": ".jpg", "media_type": "image", "lens": "50mm", "aperture": 2.0, "sharpness": 150.0, "focal_35mm": 50.0},
            {"canonical_path": p2, "root_id": root_id, "filename": "IMG_002.JPG", "ext": ".jpg", "media_type": "image", "lens": "50mm", "aperture": 2.0, "sharpness": 160.0, "focal_35mm": 50.0},
        ]
    )
    # Mark p1 as winner using lowercase path to verify COLLATE NOCASE join
    store.set_survey_mark(p1.lower(), "winner")
    res = analyze_library_optical_lab_v2(store)
    assert res["lens_curves"][0]["curve"][0]["keeper_rate_pct"] == 50.0

    # Verify Dashboard Optical Lab 2.0 interactive UI hooks exist
    dash_js = (REPO_ROOT / "web_ui" / "dashboard.js").read_text(encoding="utf-8")
    dash_ctrl = (REPO_ROOT / "web_ui" / "dashboard_controller.js").read_text(encoding="utf-8")
    assert "renderOpticalLabV2Html" in dash_js
    assert 'id="optlab-v2-lens-select"' in dash_js
    assert 'id="btn-optlab-v2-sample-af"' in dash_js
    assert "/api/library/optical-lab-v2" in dash_ctrl
