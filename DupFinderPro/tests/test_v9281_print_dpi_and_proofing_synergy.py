"""Tests for v9.28.1 — Print DPI & Aspect-Ratio Crop Checker + Proofing Favorites Synergy."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from backend.export_pipeline import (
    check_photos_print_readiness,
    evaluate_print_dpi_and_crop,
    list_print_size_presets,
)
from backend.proofing_portal import ProofingPortalManager
from web_api.routers.proofing import build_proofing_router


class _DummyCtx:
    def __init__(self, mgr: ProofingPortalManager) -> None:
        self._mgr = mgr

    def get_proofing_portal(self) -> ProofingPortalManager:
        return self._mgr


def test_print_dpi_exact_math_crop_loss_bleed_and_warnings() -> None:
    presets = list_print_size_presets()
    assert len(presets) >= 9

    # 1. 6000x4000 (24 MP, exact 3:2) on 20x30 cm (exact 3:2) with 0mm bleed:
    #    30 cm = 11.811 in -> 6000 / 11.811 = 508.0 DPI, 0.0% crop loss -> excellent
    r_300 = evaluate_print_dpi_and_crop(6000, 4000, preset_id="20x30", bleed_mm=0.0)
    assert r_300["crop_loss_pct"] == 0.0
    assert r_300["effective_dpi"] == 508.0
    assert r_300["verdict"] == "excellent"
    assert r_300["warnings"] == []

    # 2. Same 6000x4000 (3:2) on Square 20x20 cm -> crops 2000px width -> 33.3% crop loss
    r_sq = evaluate_print_dpi_and_crop(6000, 4000, preset_id="square_20", bleed_mm=3.0)
    assert r_sq["cropped_width_px"] == 4000
    assert r_sq["cropped_height_px"] == 4000
    assert r_sq["crop_loss_pct"] == 33.3
    assert any("crops 33.3%" in w for w in r_sq["warnings"])
    assert r_sq["safe_box"]["w"] < r_sq["crop_box"]["w"]

    # 3. Portrait photo (4000x6000) auto-orients 20x30 cm to 20 wide x 30 tall (0% crop!)
    r_port = evaluate_print_dpi_and_crop(4000, 6000, preset_id="20x30", bleed_mm=0.0)
    assert r_port["width_cm"] == 20.0
    assert r_port["height_cm"] == 30.0
    assert r_port["crop_loss_pct"] == 0.0

    # 4. Low-res 1200x800 photo on A2 (42x59.4 cm) + soft sharpness -> low_res_warning + sharpness warning
    r_low = evaluate_print_dpi_and_crop(1200, 800, preset_id="a2", bleed_mm=3.0, sharpness=30.0)
    assert r_low["verdict"] == "low_res_warning"
    assert r_low["effective_dpi"] < 60.0
    assert len(r_low["warnings"]) >= 2


def test_batch_print_check_and_proofing_favorites_1click_export(tmp_path: Path) -> None:
    hi = tmp_path / "hero_hi.jpg"
    lo = tmp_path / "thumb_lo.jpg"
    Image.new("RGB", (3600, 2400), (60, 120, 190)).save(hi, format="JPEG", quality=90)
    Image.new("RGB", (900, 600), (190, 90, 60)).save(lo, format="JPEG", quality=90)

    rep = check_photos_print_readiness([str(hi), str(lo)], preset_id="20x30", bleed_mm=3.0)
    assert rep["checked_count"] == 2
    assert rep["low_res_count"] == 1
    assert rep["items"][0]["verdict"] in ("excellent", "good")
    assert rep["items"][1]["verdict"] == "low_res_warning"

    # Proofing Favorites -> 1-click Privacy-Safe Web Export Synergy
    mgr = ProofingPortalManager(state_file=tmp_path / "proofing.json")
    app = FastAPI()
    app.include_router(build_proofing_router(_DummyCtx(mgr), {"get_exports_dir": lambda: str(tmp_path / "exports")}))
    client = TestClient(app)

    tok = client.post("/api/proofing/sessions", json={"title": "Family", "paths": [str(hi), str(lo)]}).json()["session"]["token"]
    client.post(f"/proofing/{tok}/api/vote/p0001", json={"favorite": True, "rating": 5})

    exp = client.post(
        f"/api/proofing/sessions/{tok}/export-favorites",
        json={"format": "webp", "max_edge": 1200, "strip_all_exif": True},
    )
    assert exp.status_code == 200
    body = exp.json()
    assert body["exported_count"] == 1
    assert Path(body["exported"][0]["output"]).suffix == ".webp"
