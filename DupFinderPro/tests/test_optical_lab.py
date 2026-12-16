"""Automated tests for Optical Lab (v9.7.0 Step 1):
- Aperture Sweet-Spot curve per lens
- Personal Hand-Held Shutter Limit (with tripod exclusion)
- Pure-NumPy 2D-FFT Motion Blur vs. Defocus classifier
- Shutter EXIF extraction (`exposure_time_sec`), LibraryStore persistence & API endpoint
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from backend.gear_analytics import (
    TRIPOD_SHUTTER_LABEL,
    aggregate_gear_analytics,
    bucket_shutter_speed,
    compute_optical_lab,
)
from backend.library_store import LibraryStore
from backend.quality_utils import (
    classify_blur_type,
    classify_blur_type_array,
    extract_gear_exif_fast,
)


def _make_isotropic_textured_image(size: int = 320, seed: int = 42) -> Image.Image:
    """Builds a rich isotropic high-frequency test scene (circles/dots at all orientations)."""
    rng = np.random.default_rng(seed)
    base = rng.normal(128.0, 28.0, size=(size, size)).clip(0, 255).astype(np.uint8)
    img = Image.fromarray(base, mode="L")
    draw = ImageDraw.Draw(img)
    for _ in range(120):
        cx = int(rng.integers(12, size - 12))
        cy = int(rng.integers(12, size - 12))
        r = int(rng.integers(3, 14))
        col = int(rng.integers(0, 255))
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col, outline=255 - col)
    return img


def _apply_linear_motion_blur(gray: np.ndarray, length: int = 15, angle_deg: float = 0.0) -> np.ndarray:
    """Convolves a 2D image with a 1D linear motion-blur PSF at `angle_deg` via FFT."""
    h, w = gray.shape
    psf = np.zeros((h, w), dtype=np.float32)
    cy, cx = h // 2, w // 2
    rad = np.deg2rad(angle_deg)
    half = length // 2
    for t in range(-half, half + 1):
        y = int(round(cy + t * np.sin(rad)))
        x = int(round(cx + t * np.cos(rad)))
        if 0 <= y < h and 0 <= x < w:
            psf[y, x] += 1.0
    psf /= max(float(psf.sum()), 1.0)
    blurred = np.fft.ifft2(np.fft.fft2(gray.astype(np.float32)) * np.fft.fft2(np.fft.ifftshift(psf))).real
    return np.clip(blurred, 0.0, 255.0).astype(np.float32)


def test_fft_separates_motion_blur_from_isotropic_defocus(tmp_path: Path):
    base_img = _make_isotropic_textured_image(320, seed=7)
    base_arr = np.asarray(base_img, dtype=np.float32)

    # 1) Horizontal camera shake (0 deg)
    motion_h = _apply_linear_motion_blur(base_arr, length=15, angle_deg=0.0)
    res_h = classify_blur_type_array(motion_h)
    assert res_h["blur_type"] == "motion_blur", f"Expected motion_blur, got {res_h}"
    assert res_h["confidence"] >= 0.55
    assert res_h["angle_deg"] is not None
    # Horizontal motion notch is near 0° or 180°
    angle_err_h = min(res_h["angle_deg"], 180.0 - res_h["angle_deg"])
    assert angle_err_h <= 25.0, f"Horizontal angle off: {res_h}"

    # 2) Diagonal camera shake (45 deg)
    motion_d = _apply_linear_motion_blur(base_arr, length=15, angle_deg=45.0)
    res_d = classify_blur_type_array(motion_d)
    assert res_d["blur_type"] == "motion_blur", f"Expected diagonal motion_blur, got {res_d}"
    assert res_d["angle_deg"] is not None
    assert abs(res_d["angle_deg"] - 45.0) <= 25.0, f"Diagonal angle off: {res_d}"

    # 3) Isotropic Gaussian defocus across mild, medium, and heavy blur radii
    for radius in (2.0, 3.5, 5.0):
        defocus_img = base_img.filter(ImageFilter.GaussianBlur(radius=radius))
        res_def = classify_blur_type_array(np.asarray(defocus_img, dtype=np.float32))
        assert res_def["blur_type"] == "defocus", f"Expected defocus for r={radius}, got {res_def}"
        assert res_def["anisotropy"] < res_h["anisotropy"]

    # 4) Flat featureless image
    flat = np.full((256, 256), 120.0, dtype=np.float32)
    assert classify_blur_type_array(flat)["blur_type"] == "flat"

    # 5) Disk roundtrip via classify_blur_type()
    p_motion = tmp_path / "shake.jpg"
    Image.fromarray(motion_h.astype(np.uint8), mode="L").convert("RGB").save(p_motion, quality=92)
    disk_res = classify_blur_type(str(p_motion))
    assert disk_res["blur_type"] == "motion_blur"


def test_shutter_buckets_and_exif_extraction(tmp_path: Path):
    assert bucket_shutter_speed(1.0 / 2000.0) == "≥1/1000s"
    assert bucket_shutter_speed(1.0 / 500.0) == "1/500s"
    assert bucket_shutter_speed(1.0 / 125.0) == "1/125s"
    assert bucket_shutter_speed(1.0 / 60.0) == "1/60s"
    assert bucket_shutter_speed(1.0 / 10.0) == "≤1/8s"
    assert bucket_shutter_speed(2.5) == TRIPOD_SHUTTER_LABEL
    assert bucket_shutter_speed(None) is None

    # Save JPEG with EXIF ExposureTime (33434) and FNumber (33437)
    p = tmp_path / "exif_shutter.jpg"
    img = Image.new("RGB", (128, 128), color=(80, 120, 160))
    exif = img.getexif()
    exif[271] = "Nikon"
    exif[272] = "Z6 II"
    exif[33434] = 0.008  # 1/125s
    exif[33437] = 2.8
    img.save(p, exif=exif.tobytes())

    gear = extract_gear_exif_fast(str(p))
    assert gear["exposure_time_sec"] is not None
    assert abs(float(gear["exposure_time_sec"]) - 0.008) < 1e-4
    assert gear["fnumber"] == 2.8


def test_optical_lab_sweet_spot_and_handheld_cliff():
    items: list[dict[str, Any]] = []
    # Lens 50mm f/1.8G: soft wide open (<=f/1.8), sharpest at f/3.2-4, slightly softer at >=f/13
    for i in range(6):
        items.append(
            {
                "path": f"/img/wide_{i}.jpg",
                "size": 1000,
                "lens_model": "Nikon 50mm f/1.8G",
                "focal_length_35mm": 50.0,
                "fnumber": 1.8,
                "exposure_time_sec": 1.0 / 500.0,
                "sharpness": 180.0 + i * 4.0,
                "is_blurry": False,
            }
        )
    for i in range(6):
        items.append(
            {
                "path": f"/img/sweet_{i}.jpg",
                "size": 1000,
                "lens_model": "Nikon 50mm f/1.8G",
                "focal_length_35mm": 50.0,
                "fnumber": 4.0,
                "exposure_time_sec": 1.0 / 500.0,
                "sharpness": 420.0 + i * 5.0,
                "is_blurry": False,
            }
        )
    for i in range(6):
        items.append(
            {
                "path": f"/img/diff_{i}.jpg",
                "size": 1000,
                "lens_model": "Nikon 50mm f/1.8G",
                "focal_length_35mm": 50.0,
                "fnumber": 16.0,
                "exposure_time_sec": 1.0 / 250.0,
                "sharpness": 290.0 + i * 3.0,
                "is_blurry": False,
            }
        )

    # 85mm handheld shutter cliff: 1/250s & 1/125s mostly sharp; 1/60s drops sharply; plus tripod shots excluded
    for i in range(5):
        items.append(
            {
                "path": f"/img/85_fast_{i}.jpg",
                "size": 1000,
                "lens_model": "Sony 85mm f/1.8",
                "focal_length_35mm": 85.0,
                "fnumber": 2.0,
                "exposure_time_sec": 1.0 / 125.0,
                "sharpness": 310.0,
                "is_blurry": i == 0,  # 80% sharp
            }
        )
    for i in range(5):
        items.append(
            {
                "path": f"/img/85_slow_{i}.jpg",
                "size": 1000,
                "lens_model": "Sony 85mm f/1.8",
                "focal_length_35mm": 85.0,
                "fnumber": 2.0,
                "exposure_time_sec": 1.0 / 60.0,
                "sharpness": 35.0 if i < 4 else 280.0,
                "is_blurry": i < 4,  # 20% sharp -> 60pp drop!
                "blur_type": "motion_blur" if i < 3 else "defocus",
                "blur_angle_deg": 12.0 if i < 3 else None,
                "blur_confidence": 0.85,
                "blur_anisotropy": 0.14,
            }
        )
    for i in range(4):
        items.append(
            {
                "path": f"/img/85_tripod_{i}.jpg",
                "size": 1000,
                "lens_model": "Sony 85mm f/1.8",
                "focal_length_35mm": 85.0,
                "fnumber": 8.0,
                "exposure_time_sec": 2.0,
                "sharpness": 400.0,
                "is_blurry": False,
            }
        )

    lab = compute_optical_lab(items, min_bucket_samples=3)
    assert lab["summary"]["tripod_excluded_count"] == 4

    # Check 50mm sweet spot
    spot_50 = next(r for r in lab["lens_sweet_spots"] if r["lens"] == "Nikon 50mm f/1.8G")
    assert spot_50["best_bucket"] == "f/3.2–4"
    assert spot_50["wide_open_bucket"] == "≤f/1.8"
    assert spot_50["sweet_spot_gain_pct"] is not None and spot_50["sweet_spot_gain_pct"] > 100.0
    assert "f/3.2–4" in spot_50["insight"]

    # Check 85mm handheld shutter cliff
    hh_85 = next(r for r in lab["handheld_limits"] if r["focal_bucket"] == "51–85mm")
    assert hh_85["safe_bucket"] == "1/125s"
    assert hh_85["cliff_bucket"] == "1/60s"
    assert hh_85["drop_pp"] is not None and hh_85["drop_pp"] >= 50.0

    # Check blur diagnosis breakdown
    bd = lab["blur_diagnosis"]
    assert bd["motion_blur_count"] == 3
    assert bd["defocus_count"] == 1
    assert bd["classified_count"] == 4
    assert bd["motion_blur_pct"] == 75.0
    assert bd["by_lens"][0]["dominant_cause"] == "motion_blur"

    # Full aggregate_gear_analytics embeds optical_lab & shutter histogram
    full = aggregate_gear_analytics(items)
    assert "optical_lab" in full
    assert "shutter" in full["histograms"]
    assert any(b["label"] == TRIPOD_SHUTTER_LABEL and b["count"] == 4 for b in full["histograms"]["shutter"])


def test_library_store_exposure_time_and_gear_items(tmp_path: Path):
    db_path = tmp_path / "library.db"
    store = LibraryStore(str(db_path))
    root = store.add_root(str(tmp_path))
    p = str(tmp_path / "shot.jpg")
    store.upsert_items(
        [
            {
                "canonical_path": p,
                "root_id": root["id"],
                "filename": "shot.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "mtime": 1700000000.0,
                "size": 5000,
                "camera": "Sony A7 IV",
                "lens": "FE 35mm F1.4 GM",
                "focal_35mm": 35.0,
                "aperture": 2.0,
                "exposure_time_sec": 0.004,
                "iso": 400,
                "sharpness": 360.0,
            }
        ]
    )
    rows = store.get_gear_analytics_items()
    assert len(rows) == 1
    assert rows[0]["lens_model"] == "FE 35mm F1.4 GM"
    assert rows[0]["exposure_time_sec"] == 0.004
    assert rows[0]["fnumber"] == 2.0


def test_api_gear_analytics_optical_lab_and_fft_diagnose(tmp_path: Path):
    from fastapi.testclient import TestClient
    from web_api.server import create_app

    app = create_app()
    client = TestClient(app)

    caps = client.get("/api/capabilities").json()
    assert caps.get("optical_lab") is True

    # Create a real motion-blurred blurry image on disk and seed active session duplicates
    base = np.asarray(_make_isotropic_textured_image(256, seed=11), dtype=np.float32)
    shaken = _apply_linear_motion_blur(base, length=15, angle_deg=0.0)
    p1 = tmp_path / "shaken.jpg"
    Image.fromarray(shaken.astype(np.uint8), mode="L").convert("RGB").save(p1, quality=92)
    st = os.stat(p1)

    ctx = app.state.ctx
    with ctx.lock:
        ctx.mode = "all_photos"
        ctx.duplicates = [
            {
                "set_id": 1,
                "metas": [
                    {
                        "path": str(p1),
                        "name": p1.name,
                        "size": int(st.st_size),
                        "mtime_ns": int(st.st_mtime_ns),
                        "sharpness": 22.0,  # below BLUR_ABSOLUTE_FLOOR
                        "lens_model": "Test 50mm f/1.8",
                        "fnumber": 1.8,
                        "exposure_time_sec": 1.0 / 30.0,
                    }
                ],
            }
        ]

    res = client.get("/api/analytics/gear?source=session&diagnose_blur=true")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["has_data"] is True
    assert body["source"] == "session"
    bd = body["optical_lab"]["blur_diagnosis"]
    assert bd["total_blurry"] == 1
    assert bd["classified_count"] == 1
    assert bd["motion_blur_count"] == 1
