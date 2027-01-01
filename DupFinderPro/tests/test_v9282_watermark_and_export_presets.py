"""Tests for v9.28.2 — Toggleable Subtle Watermark & Reusable Batch Export Presets."""

from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image, ImageChops

from backend.export_pipeline import (
    PrivacyExportOptions,
    export_privacy_safe_batch,
    list_export_presets,
    resolve_export_preset,
)


def test_watermark_toggle_off_vs_on_and_original_untouched(tmp_path: Path) -> None:
    src = tmp_path / "sunset.jpg"
    Image.new("RGB", (800, 600), (25, 35, 55)).save(src, format="JPEG", quality=95)
    orig_sha = hashlib.sha256(src.read_bytes()).hexdigest()

    # 1. Watermark OFF (default)
    out_off = tmp_path / "out_off"
    r_off = export_privacy_safe_batch(
        [str(src)],
        PrivacyExportOptions(
            output_dir=str(out_off),
            fmt="jpeg",
            quality=95,
            max_edge=800,
            watermark_enabled=False,
            watermark_text="© David Photo",
        ),
    )
    assert r_off["exported_count"] == 1
    assert r_off["exported"][0]["watermark_applied"] is False

    # 2. Watermark ON
    out_on = tmp_path / "out_on"
    r_on = export_privacy_safe_batch(
        [str(src)],
        PrivacyExportOptions(
            output_dir=str(out_on),
            fmt="jpeg",
            quality=95,
            max_edge=800,
            watermark_enabled=True,
            watermark_text="© David Photo",
            watermark_position="bottom_right",
            watermark_opacity=0.65,
        ),
    )
    assert r_on["exported_count"] == 1
    assert r_on["exported"][0]["watermark_applied"] is True

    # Pixel diff proves watermark was visibly composited only when enabled
    with Image.open(r_off["exported"][0]["output"]) as im_off, Image.open(r_on["exported"][0]["output"]) as im_on:
        diff = ImageChops.difference(im_off.convert("RGB"), im_on.convert("RGB"))
        assert diff.getbbox() is not None

    # Original file stays 100% byte-identical
    assert hashlib.sha256(src.read_bytes()).hexdigest() == orig_sha


def test_export_preset_profiles_catalog() -> None:
    presets = list_export_presets()
    ids = [p["id"] for p in presets]
    assert "web_2048_no_gps" in ids
    assert "web_webp_compact" in ids
    assert "client_preview_watermark" in ids
    assert "print_full_srgb" in ids

    web = resolve_export_preset("web_2048_no_gps")
    assert web is not None and web["watermark_enabled"] is False and web["max_edge"] == 2048
    client_p = resolve_export_preset("client_preview_watermark")
    assert client_p is not None and client_p["watermark_enabled"] is True
    assert resolve_export_preset("unknown_preset") is None
