"""Tests for v9.27.0 — Optical Lab 2.0: Lens Sharpness Curve, AF Hit-Rate Heatmap & Focal Advisor."""

from __future__ import annotations

from pathlib import Path

from backend.library_store import LibraryStore
from backend.optical_lab_v2 import (
    analyze_library_optical_lab_v2,
    compute_af_hit_rate_heatmap,
    compute_focal_length_advisor,
    compute_lens_sharpness_curves,
    snap_aperture_stop,
)


def test_snap_aperture_and_lens_sweet_spot_curve_outlier_trimming() -> None:
    assert snap_aperture_stop(1.78) == 1.8
    assert snap_aperture_stop(2.83) == 2.8
    assert snap_aperture_stop(5.64) == 5.6
    assert snap_aperture_stop(-1.0) is None

    records = [
        # f/1.8 wide-open: softer (~110)
        {"lens": "Sony FE 50mm f/1.8", "aperture": 1.8, "sharpness": 105.0, "xmp_rating": 3},
        {"lens": "Sony FE 50mm f/1.8", "aperture": 1.8, "sharpness": 115.0, "xmp_rating": 3},
        {"lens": "Sony FE 50mm f/1.8", "aperture": 1.8, "sharpness": 110.0, "xmp_rating": 4},
        # f/4.0 sweet spot (~220) even with one extreme camera-shake outlier (12.0)
        {"lens": "Sony FE 50mm f/1.8", "aperture": 4.0, "sharpness": 12.0, "xmp_rating": 1},
        {"lens": "Sony FE 50mm f/1.8", "aperture": 4.0, "sharpness": 218.0, "xmp_rating": 5},
        {"lens": "Sony FE 50mm f/1.8", "aperture": 4.0, "sharpness": 222.0, "xmp_rating": 5},
        {"lens": "Sony FE 50mm f/1.8", "aperture": 4.0, "sharpness": 225.0, "xmp_rating": 4},
        {"lens": "Sony FE 50mm f/1.8", "aperture": 4.0, "sharpness": 220.0, "xmp_rating": 5},
        {"lens": "Sony FE 50mm f/1.8", "aperture": 4.0, "sharpness": 219.0, "xmp_rating": 5},
        {"lens": "Sony FE 50mm f/1.8", "aperture": 4.0, "sharpness": 224.0, "xmp_rating": 5},
        # f/16 diffraction (~140)
        {"lens": "Sony FE 50mm f/1.8", "aperture": 16.0, "sharpness": 138.0, "xmp_rating": 2},
        {"lens": "Sony FE 50mm f/1.8", "aperture": 16.0, "sharpness": 142.0, "xmp_rating": 2},
    ]

    curves = compute_lens_sharpness_curves(records, min_samples_per_stop=2)
    assert len(curves) == 1
    c = curves[0]
    assert c["lens"] == "Sony FE 50mm f/1.8"
    assert c["sweet_spot_aperture"] == 4.0
    assert c["sweet_spot_label"] == "f/4"
    assert c["peak_sharpness"] > 200.0
    assert [pt["aperture"] for pt in c["curve"]] == [1.8, 4.0, 16.0]


def test_af_hit_rate_heatmap_center_vs_edge_and_focal_advisor() -> None:
    records = [
        {"canonical_path": "p1.arw", "sharpness": 180.0, "focal_35mm": 50.0, "xmp_rating": 5},
        {"canonical_path": "p2.arw", "sharpness": 165.0, "focal_35mm": 55.0, "xmp_rating": 4},
        {"canonical_path": "p3.arw", "sharpness": 35.0, "focal_35mm": 24.0, "xmp_rating": 1},
        {"canonical_path": "p4.arw", "sharpness": 95.0, "focal_35mm": 85.0, "xmp_rating": 5},
    ]
    af_map = {
        "p1.arw": {"brand": "Sony", "points": [{"x": 0.50, "y": 0.50, "active": True}]},
        "p2.arw": {"brand": "Sony", "points": [{"x": 0.48, "y": 0.52, "active": True}]},
        "p3.arw": {"brand": "Canon", "points": [{"x": 0.10, "y": 0.10, "active": True}]},
        "p4.arw": {"brand": "Nikon", "points": [{"x": 0.90, "y": 0.90, "active": True}]},
    }

    hm = compute_af_hit_rate_heatmap(records, af_points_by_path=af_map, sharp_threshold=60.0)
    assert hm["matched_photos"] == 4
    assert hm["brands"] == ["Canon", "Nikon", "Sony"]
    assert hm["center_hit_rate_pct"] == 100.0
    assert hm["edge_hit_rate_pct"] == 50.0
    assert len(hm["zones"]) == 9

    fa = compute_focal_length_advisor(records)
    assert fa["total_with_focal"] == 4
    assert fa["top_range"] == "50–85mm Portrait"
    portrait_b = next(b for b in fa["buckets"] if b["id"] == "portrait")
    assert portrait_b["count"] == 2
    assert portrait_b["keeper_rate_pct"] == 100.0


def test_analyze_library_optical_lab_v2_sqlite_integration(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    store = LibraryStore(str(db_path))
    root_dir = tmp_path / "photos"
    root_dir.mkdir()
    root = store.add_root(str(root_dir))
    root_id = int(root["id"])

    items = [
        {
            "canonical_path": str(root_dir / f"img_{i}.arw"),
            "root_id": root_id,
            "filename": f"img_{i}.arw",
            "ext": ".arw",
            "media_type": "image",
            "camera": "SONY ILCE-6600",
            "lens": "Sigma 30mm f/1.4 DC DN",
            "focal_35mm": 45.0,
            "aperture": 1.4 if i < 3 else 4.0,
            "sharpness": 120.0 if i < 3 else 230.0,
            "xmp_rating": 5 if i >= 3 else 3,
        }
        for i in range(6)
    ]
    store.upsert_items(items)

    res = analyze_library_optical_lab_v2(
        store,
        camera="SONY ILCE-6600",
        af_points_by_path={
            str(root_dir / "img_0.arw"): {"brand": "Sony", "points": [{"x": 0.5, "y": 0.5, "active": True}]}
        },
    )
    assert res["total_photos_analyzed"] == 6
    assert res["elapsed_ms"] < 500.0
    assert len(res["lens_curves"]) == 1
    assert res["lens_curves"][0]["sweet_spot_aperture"] == 4.0
    assert res["af_heatmap"]["center_hit_rate_pct"] == 100.0
    assert res["focal_advisor"]["top_range"] == "35–50mm Standard"
