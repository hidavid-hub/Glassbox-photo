"""Tests for v9.28.0 — Privacy-Safe Web / Social Batch Export Engine."""

from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image

from backend.export_pipeline import PrivacyExportOptions, export_privacy_safe_batch


def _make_jpg_with_sensitive_exif(path: Path, size: tuple[int, int] = (3000, 2000)) -> Path:
    img = Image.new("RGB", size, (80, 140, 210))
    exif = Image.Exif()
    exif[0x010F] = "SONY"  # Make
    exif[0x8825] = {1: "N", 2: (46.0, 57.0, 0.0)}  # GPSInfo
    exif[0xA430] = "Private Owner Name"  # CameraOwnerName
    exif[0xA431] = "SN-9988776655"  # BodySerialNumber
    exif[0xA435] = "LENS-11223344"  # LensSerialNumber
    img.save(path, format="JPEG", quality=90, exif=exif.tobytes())
    return path


def test_privacy_export_strips_gps_and_serials_preserves_original_and_resizes(tmp_path: Path) -> None:
    src = _make_jpg_with_sensitive_exif(tmp_path / "home_photo.jpg", size=(3000, 2000))
    orig_sha = hashlib.sha256(src.read_bytes()).hexdigest()
    out_dir = tmp_path / "web_out"

    # Dry-run creates nothing
    dry = export_privacy_safe_batch(
        [str(src)],
        PrivacyExportOptions(output_dir=str(out_dir), fmt="jpeg", max_edge=1200, dry_run=True),
    )
    assert dry["exported_count"] == 1
    assert not out_dir.exists()

    # Live JPEG export with strip_all_exif=True + copyright notice
    res = export_privacy_safe_batch(
        [str(src)],
        PrivacyExportOptions(
            output_dir=str(out_dir),
            fmt="jpeg",
            quality=86,
            max_edge=1200,
            strip_all_exif=True,
            copyright_notice="© 2027 David",
        ),
    )
    assert res["exported_count"] == 1
    assert res["error_count"] == 0
    out_file = Path(res["exported"][0]["output"])
    assert out_file.is_file()

    # Original file is 100% byte-identical (read-only guarantee)
    assert hashlib.sha256(src.read_bytes()).hexdigest() == orig_sha

    with Image.open(out_file) as exported_img:
        assert max(exported_img.size) == 1200
        out_exif = exported_img.getexif()
        assert 0x8825 not in out_exif  # GPS stripped
        assert 0xA430 not in out_exif  # Owner stripped
        assert 0xA431 not in out_exif  # BodySerialNumber stripped
        assert 0xA435 not in out_exif  # LensSerialNumber stripped
        assert out_exif.get(0x8298) == "(c) 2027 David"


def test_privacy_export_webp_and_selective_strip_keeps_camera_make(tmp_path: Path) -> None:
    src = _make_jpg_with_sensitive_exif(tmp_path / "street.jpg", size=(1600, 1200))
    out_dir = tmp_path / "webp_out"

    res = export_privacy_safe_batch(
        [str(src)],
        PrivacyExportOptions(
            output_dir=str(out_dir),
            fmt="webp",
            quality=82,
            max_edge=1000,
            strip_all_exif=False,
            strip_gps=True,
            strip_serials=True,
        ),
    )
    assert res["exported_count"] == 1
    out_file = Path(res["exported"][0]["output"])
    assert out_file.suffix == ".webp"
    with Image.open(out_file) as exported_img:
        assert max(exported_img.size) == 1000
        out_exif = exported_img.getexif()
        assert out_exif.get(0x010F) == "SONY"  # Camera Make preserved
        assert 0x8825 not in out_exif  # GPS stripped
        assert 0xA431 not in out_exif  # BodySerialNumber stripped
        assert 0xA435 not in out_exif  # LensSerialNumber stripped
