"""Tests for v9.17.2 — 1-Click darktable / Lightroom Bracket Group Handoff & Stability Audit."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time

from fastapi.testclient import TestClient
import pytest

from backend.bracket_detector import detect_bracket_sets
from backend.library_store import LibraryStore
from web_api import server as srv


def test_api_brackets_export_catalog_darktable_and_lightroom(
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
    root_row = lib_store.add_root(str(shoot_dir), label="HDR Shoot")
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

        for prov in ("darktable", "lightroom"):
            resp = client.post(
                "/api/library/brackets/export-catalog",
                json={
                    "root_id": root_row["id"],
                    "include_offline": True,
                    "provider": prov,
                },
            )
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["ok"] is True
            assert data["provider"] == prov
            assert data["exported_sets"] == 1
            assert data["exported_frames"] == 3
            assert data["actions_file"]
            actions_path = Path(data["actions_file"])
            assert actions_path.is_file()
            payload = json.loads(actions_path.read_text(encoding="utf-8"))
            assert payload["provider"] == prov
            assert len(payload["groups"]) == 1
            assert "GlassBox HDR #1" in payload["groups"][0]["label"]
            assert len(payload["groups"][0]["members"]) == 2
            assert any(t["tag"] == "GlassBox|HDR" for t in payload["tags"])


def test_bracket_detector_edge_cases_and_1000_frame_performance() -> None:
    # Fuzz edge cases: missing fields, invalid numbers, mixed cameras/folders, NaN
    messy = [
        {},
        {"canonical_path": ""},
        {"canonical_path": "C:/a/1.jpg", "exif_ts": None},
        {"canonical_path": "C:/a/2.jpg", "exif_ts": "bad-date", "aperture": "NaN"},
        {"canonical_path": "C:/a/3.jpg", "exif_ts": -50, "shutter_s": "1/0"},
    ]
    res_messy = detect_bracket_sets(messy)
    assert res_messy["counts"]["total_sets"] == 0

    # Performance: 1,000 frames (100 HDR 3-shot sets + 700 single shots) must finish well under 0.5s
    t0 = 1751356800.0
    items = []
    for s in range(100):
        base = t0 + s * 60.0
        for i, sh in enumerate((1.0 / 500.0, 1.0 / 125.0, 1.0 / 30.0)):
            items.append(
                {
                    "canonical_path": f"C:/perf/HDR_{s}_{i}.ARW",
                    "exif_ts": base + i * 0.5,
                    "camera": "ILCE-7M4",
                    "focal_35mm": 24.0,
                    "aperture": 8.0,
                    "exposure_time_sec": sh,
                    "iso": 100,
                }
            )
    for k in range(700):
        items.append(
            {
                "canonical_path": f"C:/perf/SINGLE_{k}.ARW",
                "exif_ts": t0 + 10000.0 + k * 30.0,
                "camera": "ILCE-7M4",
                "focal_35mm": 50.0,
                "aperture": 2.8,
                "exposure_time_sec": 1.0 / 250.0,
                "iso": 200,
            }
        )

    t_start = time.perf_counter()
    res = detect_bracket_sets(items)
    elapsed_ms = (time.perf_counter() - t_start) * 1000.0
    assert res["counts"]["hdr"] == 100
    assert res["counts"]["total_frames"] == 300
    assert elapsed_ms < 500.0, f"Too slow: {elapsed_ms:.1f} ms"


def test_ui_send_set_to_dt_lr_wired() -> None:
    web_ui = Path(__file__).resolve().parent.parent / "web_ui"
    stacks_js = (web_ui / "library_stacks_ui.js").read_text(encoding="utf-8")
    lib_js = (web_ui / "library.js").read_text(encoding="utf-8")
    assert "data-stack-send-catalog" in stacks_js
    assert "sendBracketStackToCatalog" in stacks_js
    assert "sendBracketStackToCatalog" in lib_js
