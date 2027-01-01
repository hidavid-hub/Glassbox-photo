"""Tests for v9.17.1 — HDR / Focus-Stack / Pano Stack Protection & UI Badges."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from backend.library_stacks import cluster_library_stacks


def _unit_vec(seed: int, dim: int = 16) -> np.ndarray:
    rng = np.random.default_rng(seed)
    v = rng.standard_normal(dim).astype(np.float32)
    return v / np.linalg.norm(v)


def test_cluster_library_stacks_protects_hdr_and_leaves_normal_burst_unprotected() -> None:
    t0 = 1751356800.0
    v_hdr = _unit_vec(10)
    v_normal = _unit_vec(99)

    # 3-shot HDR bracket (-2 / 0 / +2 EV) + 3-shot normal burst (identical exposure)
    items = [
        {
            "id": 1,
            "path": "C:/shoots/hdr_1.ARW",
            "canonical_path": "C:/shoots/hdr_1.ARW",
            "exif_ts": t0 + 0.0,
            "camera": "ILCE-6600",
            "focal_35mm": 24.0,
            "aperture": 8.0,
            "exposure_time_sec": 1.0 / 500.0,
            "iso": 100,
            "quality_score": 70,
        },
        {
            "id": 2,
            "path": "C:/shoots/hdr_2.ARW",
            "canonical_path": "C:/shoots/hdr_2.ARW",
            "exif_ts": t0 + 0.5,
            "camera": "ILCE-6600",
            "focal_35mm": 24.0,
            "aperture": 8.0,
            "exposure_time_sec": 1.0 / 125.0,
            "iso": 100,
            "quality_score": 85,
        },
        {
            "id": 3,
            "path": "C:/shoots/hdr_3.ARW",
            "canonical_path": "C:/shoots/hdr_3.ARW",
            "exif_ts": t0 + 1.0,
            "camera": "ILCE-6600",
            "focal_35mm": 24.0,
            "aperture": 8.0,
            "exposure_time_sec": 1.0 / 30.0,
            "iso": 100,
            "quality_score": 72,
        },
        {
            "id": 4,
            "path": "C:/shoots/burst_1.ARW",
            "canonical_path": "C:/shoots/burst_1.ARW",
            "exif_ts": t0 + 600.0,
            "camera": "ILCE-6600",
            "focal_35mm": 85.0,
            "aperture": 2.0,
            "exposure_time_sec": 1.0 / 1000.0,
            "iso": 400,
            "quality_score": 88,
        },
        {
            "id": 5,
            "path": "C:/shoots/burst_2.ARW",
            "canonical_path": "C:/shoots/burst_2.ARW",
            "exif_ts": t0 + 600.2,
            "camera": "ILCE-6600",
            "focal_35mm": 85.0,
            "aperture": 2.0,
            "exposure_time_sec": 1.0 / 1000.0,
            "iso": 400,
            "quality_score": 80,
        },
        {
            "id": 6,
            "path": "C:/shoots/burst_3.ARW",
            "canonical_path": "C:/shoots/burst_3.ARW",
            "exif_ts": t0 + 600.4,
            "camera": "ILCE-6600",
            "focal_35mm": 85.0,
            "aperture": 2.0,
            "exposure_time_sec": 1.0 / 1000.0,
            "iso": 400,
            "quality_score": 75,
        },
    ]
    emb = np.vstack([v_hdr, v_hdr, v_hdr, v_normal, v_normal, v_normal])

    res = cluster_library_stacks(items, emb, mode="burst", sensitivity="balanced", time_window_sec=30)
    assert res["stack_count"] == 2
    assert res["bracket_protected_stacks"] == 1
    assert res["bracket_counts"]["hdr"] == 1

    stacks = [e for e in res["entries"] if e["kind"] == "stack"]
    hdr_stack = next(s for s in stacks if any("hdr_1" in it["path"] for it in s["items"]))
    burst_stack = next(s for s in stacks if any("burst_1" in it["path"] for it in s["items"]))

    assert hdr_stack["bracket_protected"] is True
    assert hdr_stack["bracket_kind"] == "hdr"
    assert hdr_stack["bracket_label"] == "HDR"
    assert "EV" in str(hdr_stack["bracket_reason"])
    assert hdr_stack["items"][0]["bracket_info"]["kind"] == "hdr"

    assert burst_stack["bracket_protected"] is False
    assert burst_stack["bracket_kind"] is None


def test_cluster_library_stacks_protects_focus_stack() -> None:
    t0 = 1751357000.0
    v_mac = _unit_vec(42)
    items = [
        {
            "id": i + 1,
            "path": f"C:/shoots/mac_{i}.ARW",
            "canonical_path": f"C:/shoots/mac_{i}.ARW",
            "exif_ts": t0 + i * 0.25,
            "camera": "ILCE-6600",
            "focal_35mm": 90.0,
            "aperture": 5.6,
            "exposure_time_sec": 1.0 / 200.0,
            "iso": 200,
            "subject_distance": 0.20 + i * 0.04,
            "quality_score": 80 + i,
        }
        for i in range(4)
    ]
    emb = np.vstack([v_mac] * 4)

    res = cluster_library_stacks(items, emb, mode="visual", sensitivity="balanced")
    assert res["stack_count"] == 1
    assert res["bracket_protected_stacks"] == 1
    stk = res["entries"][0]
    assert stk["bracket_protected"] is True
    assert stk["bracket_kind"] == "focus_stack"
    assert stk["bracket_label"] == "Focus Stack"


def test_ui_auto_cull_protection_and_bracket_badge_styles() -> None:
    web_ui = Path(__file__).resolve().parent.parent / "web_ui"
    stacks_js = (web_ui / "library_stacks_ui.js").read_text(encoding="utf-8")
    lib_js = (web_ui / "library.js").read_text(encoding="utf-8")
    css = (web_ui / "styles_library.css").read_text(encoding="utf-8")

    assert "if (entry.bracket_protected)" in stacks_js
    assert "Protected Set" in stacks_js
    assert "skippedProtected" in stacks_js
    assert "lib-pill-bracket" in lib_js
    assert ".lib-pill-bracket.is-hdr" in css
    assert ".lib-pill-bracket.is-focus_stack" in css
    assert ".lib-pill-bracket.is-pano" in css
