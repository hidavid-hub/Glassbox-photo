"""Tests for v9.17.0 — EXIF Bracketing & Sequence Detector (HDR / Focus Stack / Pano)."""

from __future__ import annotations

import os
from pathlib import Path
import time

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.bracket_detector import (
    compute_ev,
    detect_bracket_sets,
    extract_bracket_exif,
)
from backend.library_store import LibraryStore
from web_api import server as srv


def _make_item(
    name: str,
    ts: float,
    *,
    folder: str = "C:/shoots/alps",
    camera: str = "ILCE-6600",
    focal_mm: float = 24.0,
    aperture: float = 8.0,
    shutter_s: float = 1.0 / 125.0,
    iso: float = 100.0,
    exposure_bias: float | None = None,
    exposure_mode: int | None = None,
    subject_distance: float | None = None,
    wb_mode: int | None = None,
    visual_sim_prev: float | None = None,
    width: int = 6000,
    height: int = 4000,
) -> dict:
    item = {
        "canonical_path": f"{folder}/{name}",
        "exif_ts": ts,
        "camera_model": camera,
        "focal_mm": focal_mm,
        "aperture": aperture,
        "shutter_s": shutter_s,
        "iso": iso,
        "width": width,
        "height": height,
    }
    if exposure_bias is not None:
        item["exposure_bias"] = exposure_bias
    if exposure_mode is not None:
        item["exposure_mode"] = exposure_mode
    if subject_distance is not None:
        item["subject_distance"] = subject_distance
    if wb_mode is not None:
        item["wb_mode"] = wb_mode
    if visual_sim_prev is not None:
        item["visual_sim_prev"] = visual_sim_prev
    return item


def test_compute_ev_standard_sunny16() -> None:
    # Sunny 16: f/16, 1/125s, ISO 100 => log2(256 * 125) = log2(32000) ≈ 14.966 EV
    ev_base = compute_ev(16.0, 1.0 / 125.0, 100.0)
    assert ev_base is not None
    assert ev_base == pytest.approx(14.966, abs=0.02)

    # 2 stops brighter (1/30s vs 1/125s) => ~2.0 EV lower
    ev_bright = compute_ev(16.0, 1.0 / 30.0, 100.0)
    assert ev_bright is not None
    assert (ev_base - ev_bright) == pytest.approx(2.06, abs=0.05)

    # Invalid inputs return None
    assert compute_ev(0.0, 0.01, 100.0) is None
    assert compute_ev(2.8, None, 100.0) is None


def test_detect_hdr_3shot_and_5shot_brackets() -> None:
    t0 = 1751356800.0
    # 3-shot HDR (-2, 0, +2 EV via shutter speed)
    hdr3 = [
        _make_item("DSC0001.ARW", t0 + 0.0, shutter_s=1.0 / 500.0, exposure_mode=2),
        _make_item("DSC0002.ARW", t0 + 0.6, shutter_s=1.0 / 125.0, exposure_mode=2),
        _make_item("DSC0003.ARW", t0 + 1.2, shutter_s=1.0 / 30.0, exposure_mode=2),
    ]
    # 5-shot HDR 2 minutes later (-2, -1, 0, +1, +2 EV)
    hdr5 = [
        _make_item("DSC0010.ARW", t0 + 120.0, shutter_s=1.0 / 500.0),
        _make_item("DSC0011.ARW", t0 + 120.5, shutter_s=1.0 / 250.0),
        _make_item("DSC0012.ARW", t0 + 121.0, shutter_s=1.0 / 125.0),
        _make_item("DSC0013.ARW", t0 + 121.6, shutter_s=1.0 / 60.0),
        _make_item("DSC0014.ARW", t0 + 122.2, shutter_s=1.0 / 30.0),
    ]

    res = detect_bracket_sets(hdr3 + hdr5)
    assert res["counts"]["hdr"] == 2
    assert res["counts"]["total_sets"] == 2
    assert res["counts"]["total_frames"] == 8
    assert res["by_path"]["C:/shoots/alps/DSC0002.ARW"]["kind"] == "hdr"
    assert res["by_path"]["C:/shoots/alps/DSC0002.ARW"]["frame_count"] == 3
    assert res["sets"][0]["ev_span"] >= 3.8
    assert res["sets"][1]["frame_count"] == 5


def test_detect_focus_stack_monotonic_subject_distance() -> None:
    t0 = 1751357000.0
    # Macro focus stack: 5 frames, 0.3s apart, locked exposure, shifting focus distance 0.25m -> 0.45m
    frames = [
        _make_item(
            f"MAC{i}.ARW",
            t0 + i * 0.3,
            focal_mm=90.0,
            aperture=5.6,
            shutter_s=1.0 / 200.0,
            iso=200.0,
            subject_distance=0.25 + i * 0.05,
        )
        for i in range(5)
    ]

    res = detect_bracket_sets(frames)
    assert res["counts"]["focus_stack"] == 1
    assert res["counts"]["hdr"] == 0
    assert res["counts"]["pano"] == 0
    s = res["sets"][0]
    assert s["kind"] == "focus_stack"
    assert s["label"] == "Focus Stack"
    assert s["frame_count"] == 5
    assert s["distance_span_m"] == pytest.approx(0.20, abs=0.005)


def test_detect_panorama_sweep_and_reject_action_burst() -> None:
    t0 = 1751357200.0
    # Panorama sweep: 4 manual-exposure shots, 2s apart, locked exposure, moderate overlap
    pano = [
        _make_item(
            f"PANO{i}.ARW",
            t0 + i * 2.0,
            focal_mm=35.0,
            aperture=8.0,
            shutter_s=1.0 / 250.0,
            iso=100.0,
            exposure_mode=1,
            wb_mode=1,
            visual_sim_prev=None if i == 0 else 0.62,
        )
        for i in range(4)
    ]
    # Normal rapid action burst (0.1s apart, near-identical visual_sim_prev=0.96) must NOT trigger pano
    burst = [
        _make_item(
            f"SPORT{i}.ARW",
            t0 + 600.0 + i * 0.1,
            focal_mm=200.0,
            aperture=2.8,
            shutter_s=1.0 / 2000.0,
            iso=800.0,
            exposure_mode=0,
            visual_sim_prev=None if i == 0 else 0.96,
        )
        for i in range(5)
    ]

    res = detect_bracket_sets(pano + burst)
    assert res["counts"]["pano"] == 1
    assert res["counts"]["total_sets"] == 1
    assert res["sets"][0]["kind"] == "pano"
    assert res["sets"][0]["frame_count"] == 4
    assert "C:/shoots/alps/SPORT0.ARW" not in res["by_path"]


def test_extract_bracket_exif_from_real_jpeg_header(tmp_path: Path) -> None:
    img_path = tmp_path / "aeb.jpg"
    img = Image.new("RGB", (64, 48), (50, 90, 140))
    exif = img.getexif()
    exif[272] = "SONY ILCE-6600"
    exif[306] = "2026:07:01 12:00:00"
    exif[33434] = (1, 125)
    exif[33437] = (8, 1)
    exif[34855] = 100
    exif[37386] = (24, 1)
    exif[41986] = 2  # AutoBracket
    img.save(img_path, format="JPEG", exif=exif.tobytes())

    info = extract_bracket_exif(str(img_path))
    assert info["camera_model"] == "SONY ILCE-6600"
    assert info["aperture"] == pytest.approx(8.0)
    assert info["shutter_s"] == pytest.approx(1.0 / 125.0, abs=1e-5)
    assert info["iso"] == pytest.approx(100.0)
    assert info["focal_mm"] == pytest.approx(24.0)
    assert info["exposure_mode"] == 2
    assert info["ev"] is not None


def test_api_library_brackets_detect_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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

    shoot_dir = tmp_path / "shoot"
    shoot_dir.mkdir()
    lib_store = LibraryStore(db_path=app_dir / "library.db")
    root_row = lib_store.add_root(str(shoot_dir), label="Alps HDR")
    now_ts = time.time()
    t0 = 1751356800.0
    lib_store.upsert_items(
        [
            {
                "canonical_path": os.path.normpath(str(shoot_dir / f"HDR_{i}.ARW")),
                "root_id": root_row["id"],
                "filename": f"HDR_{i}.ARW",
                "ext": ".arw",
                "media_type": "image",
                "mtime": now_ts,
                "size": 24_000_000,
                "width": 6000,
                "height": 4000,
                "exif_ts": t0 + i * 0.5,
                "camera": "ILCE-6600",
                "focal_35mm": 24.0,
                "aperture": 8.0,
                "exposure_time_sec": shutter,
                "iso": 100,
            }
            for i, shutter in enumerate((1.0 / 500.0, 1.0 / 125.0, 1.0 / 30.0))
        ]
    )

    app = srv.create_app()
    with TestClient(app) as client:
        app.state.ctx._library_store = lib_store
        resp = client.post(
            "/api/library/brackets/detect",
            json={"root_id": root_row["id"], "include_offline": True},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True
        assert data["counts"]["hdr"] == 1
        assert data["counts"]["total_frames"] == 3
        assert data["scanned_items"] == 3
