"""Tests for v9.27.2 — Optical Lab 2.0 Aggregation Cache & Multi-Camera Verification."""

from __future__ import annotations

from pathlib import Path

from backend.library_store import LibraryStore
from backend.optical_lab_v2 import analyze_library_optical_lab_v2, clear_optical_lab_v2_cache


def test_optical_lab_v2_cache_hit_invalidation_and_multi_camera(tmp_path: Path) -> None:
    clear_optical_lab_v2_cache()
    store = LibraryStore(str(tmp_path / "library.db"))
    root_dir = tmp_path / "MultiCam"
    root_dir.mkdir()
    root_id = int(store.add_root(str(root_dir))["id"])

    cameras = [
        ("SONY ILCE-6600", "Sony E 50mm f/1.8", 75.0, 2.8, 195.0, 5),
        ("Canon EOS R6", "RF 24-70mm f/2.8L", 35.0, 4.0, 210.0, 4),
        ("NIKON Z 6", "NIKKOR Z 85mm f/1.8 S", 85.0, 2.0, 230.0, 5),
        ("FUJIFILM X-T5", "XF 23mm f/2 R WR", 35.0, 5.6, 180.0, 3),
    ]
    rows = []
    idx = 0
    for cam, lens, fl, ap, sharp, rating in cameras:
        for j in range(3):
            idx += 1
            rows.append(
                {
                    "canonical_path": str(root_dir / f"cam_{idx}.arw"),
                    "root_id": root_id,
                    "filename": f"cam_{idx}.arw",
                    "ext": ".arw",
                    "media_type": "image",
                    "camera": cam,
                    "lens": lens,
                    "focal_35mm": fl,
                    "aperture": ap,
                    "sharpness": sharp + j * 5.0,
                    "xmp_rating": rating,
                }
            )
    store.upsert_items(rows)

    # First call: cold compute
    r1 = analyze_library_optical_lab_v2(store)
    assert r1["cache_hit"] is False
    assert r1["total_photos_analyzed"] == 12
    assert len(r1["camera_summary"]) == 4
    assert len(r1["lens_curves"]) == 4

    # Second call: instant cache hit
    r2 = analyze_library_optical_lab_v2(store)
    assert r2["cache_hit"] is True
    assert r2["elapsed_ms"] < 50.0
    assert r2["total_photos_analyzed"] == 12

    # Force bypass recomputes fresh
    r3 = analyze_library_optical_lab_v2(store, force=True)
    assert r3["cache_hit"] is False

    # Mutating survey_marks automatically invalidates cache
    store.set_survey_mark(str(root_dir / "cam_10.arw"), "winner")
    r4 = analyze_library_optical_lab_v2(store)
    assert r4["cache_hit"] is False
    fuji = next(c for c in r4["camera_summary"] if c["camera"] == "FUJIFILM X-T5")
    assert fuji["keeper_rate_pct"] == 33.3
