"""Tests for DupFinder Pro v9.6.0 Step 3: Smart Photobook & Print Sequencer."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from backend.commands import CopyFilesCommand
from backend.face_culling import FACE_CACHE_ALGO
from backend.hashing_utils import HashCache
from backend.library_store import LibraryStore
from backend.photobook_sequencer import (
    PALETTE_CACHE_ALGO,
    check_print_readiness,
    extract_color_palette,
    sequence_photobook,
)


def _make_rgb_image(path: Path, size: tuple[int, int], color: tuple[int, int, int]) -> Path:
    img = Image.new("RGB", size, color)
    img.save(path, format="JPEG", quality=92)
    return path


def test_palette_extraction_and_hashcache_reuse(tmp_path: Path, monkeypatch):
    cache = HashCache(db_path=str(tmp_path / "cache.db"))
    warm_p = _make_rgb_image(tmp_path / "warm.jpg", (160, 120), (230, 110, 40))
    cool_p = _make_rgb_image(tmp_path / "cool.jpg", (160, 120), (35, 95, 225))

    pal_warm = extract_color_palette(str(warm_p), hash_cache=cache)
    pal_cool = extract_color_palette(str(cool_p), hash_cache=cache)

    hex_re = re.compile(r"^#[0-9a-f]{6}$")
    for pal in (pal_warm, pal_cool):
        assert len(pal["colors"]) == 5
        assert all(hex_re.match(c) for c in pal["colors"])
        assert 0.0 <= float(pal["brightness"]) <= 1.0

    assert pal_warm["temp"] == "warm"
    assert pal_cool["temp"] == "cool"

    # Verify palette:v1 entry is stored in HashCache and reused without re-opening image
    st = os.stat(warm_p)
    cached_raw = cache.get(os.path.normpath(os.path.abspath(str(warm_p))), st.st_size, st.st_mtime_ns, PALETTE_CACHE_ALGO)
    assert cached_raw is not None and cached_raw.startswith("{")

    import backend.photobook_sequencer as ps_mod

    def _boom(*_args, **_kwargs):
        raise AssertionError("open_image_safe should NOT be called on HashCache hit")

    monkeypatch.setattr(ps_mod, "open_image_safe", _boom)
    pal_warm_cached = extract_color_palette(str(warm_p), hash_cache=cache)
    assert pal_warm_cached == pal_warm


def test_print_readiness_300dpi_crop_and_exposure_warnings(tmp_path: Path):
    cache = HashCache(db_path=str(tmp_path / "cache.db"))

    img_edge = _make_rgb_image(tmp_path / "edge_face.jpg", (200, 150), (180, 140, 110))
    img_center = _make_rgb_image(tmp_path / "center_face.jpg", (200, 150), (120, 140, 160))

    c_edge = os.path.normpath(os.path.abspath(str(img_edge)))
    st_e = os.stat(c_edge)
    cache.set(
        c_edge,
        st_e.st_size,
        st_e.st_mtime_ns,
        FACE_CACHE_ALGO,
        json.dumps({"faces": [{"x": 0.01, "y": 0.30, "w": 0.15, "h": 0.20}]}),
    )

    c_center = os.path.normpath(os.path.abspath(str(img_center)))
    st_c = os.stat(c_center)
    cache.set(
        c_center,
        st_c.st_size,
        st_c.st_mtime_ns,
        FACE_CACHE_ALGO,
        json.dumps({"faces": [{"x": 0.40, "y": 0.35, "w": 0.20, "h": 0.25}]}),
    )

    items = [
        {
            "path": str(img_edge),
            "width": 4000,
            "height": 3000,
            "exposure_status": "overexposed",
        },
        {
            "path": str(img_center),
            "width": 800,
            "height": 600,
            "exposure_status": "balanced",
        },
    ]

    res = check_print_readiness(items, hash_cache=cache)
    assert len(res) == 2

    r0, r1 = res[0], res[1]
    assert "A3" in r0["max_print_size"]
    assert r0["print_ready"] is True
    assert r0["crop_warning"] is True
    assert r0["highlight_warning"] is True
    assert r0["shadow_warning"] is False

    assert "Small" in r1["max_print_size"] and "Web Only" in r1["max_print_size"]
    assert r1["print_ready"] is False
    assert r1["crop_warning"] is False
    assert r1["highlight_warning"] is False


def test_sequence_photobook_spreads_and_numbered_copy_undo(tmp_path: Path):
    cache = HashCache(db_path=str(tmp_path / "cache.db"))
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    out_dir = tmp_path / "export"

    p1 = _make_rgb_image(src_dir / "sunset_a.jpg", (400, 300), (235, 130, 50))
    p2 = _make_rgb_image(src_dir / "sunset_b.jpg", (300, 400), (220, 120, 45))
    p3 = _make_rgb_image(src_dir / "ocean_c.jpg", (400, 300), (30, 100, 215))

    items = [
        {"path": str(p1), "width": 4000, "height": 3000, "exif_ts": 1000.0, "focal_35mm": 28.0},
        {"path": str(p2), "width": 3000, "height": 4000, "exif_ts": 1060.0, "focal_35mm": 85.0},
        {"path": str(p3), "width": 4000, "height": 3000, "exif_ts": 1120.0, "focal_35mm": 35.0},
    ]

    seq = sequence_photobook(items, hash_cache=cache)
    assert seq["total_photos"] == 3
    assert seq["spread_count"] == len(seq["spreads"]) >= 2
    valid_layouts = {"cover", "pair", "hero"}
    seen_paths: list[str] = []
    for sp in seq["spreads"]:
        assert sp["layout"] in valid_layouts
        assert 0 <= int(sp["harmony_score"]) <= 100
        for ph in sp["photos"]:
            seen_paths.append(ph["path"])
    assert len(seen_paths) == 3

    # Test CopyFilesCommand(numbered_prefix=True) + undo()
    orig_bytes = {p: p.read_bytes() for p in (p1, p2, p3)}
    cmd = CopyFilesCommand(
        file_paths=[str(p1), str(p2), str(p3)],
        target_dir=str(out_dir),
        numbered_prefix=True,
    )
    assert cmd.execute() is True
    assert cmd.copied_count == 3

    exp1 = out_dir / "001_sunset_a.jpg"
    exp2 = out_dir / "002_sunset_b.jpg"
    exp3 = out_dir / "003_ocean_c.jpg"
    assert exp1.is_file() and exp2.is_file() and exp3.is_file()

    # Originals must remain 100% untouched
    for p, expected in orig_bytes.items():
        assert p.is_file() and p.read_bytes() == expected

    # Undo deletes copies while keeping originals intact
    assert cmd.undo() is True
    assert not exp1.exists() and not exp2.exists() and not exp3.exists()
    for p, expected in orig_bytes.items():
        assert p.is_file() and p.read_bytes() == expected


def test_photobook_api_and_403_path_scoping(tmp_path: Path, monkeypatch):
    import web_api.server as srv

    allowed_dir = tmp_path / "allowed"
    allowed_dir.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    export_dir = tmp_path / "book_export"

    p_in1 = _make_rgb_image(allowed_dir / "alpha.jpg", (320, 240), (220, 120, 50))
    p_in2 = _make_rgb_image(allowed_dir / "beta.jpg", (320, 240), (210, 115, 55))
    p_out = _make_rgb_image(outside_dir / "secret.jpg", (320, 240), (50, 90, 210))

    store = LibraryStore(db_path=str(tmp_path / "lib.db"))
    store.add_root(str(allowed_dir))

    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    client = TestClient(app)

    # 1) Capabilities
    r_cap = client.get("/api/capabilities")
    assert r_cap.status_code == 200
    assert r_cap.json()["photobook_sequencer"] is True

    # 2) /api/photobook/sequence -> 200 on allowed paths, 403 on out-of-scope
    r_seq_ok = client.post(
        "/api/photobook/sequence",
        json={"paths": [str(p_in1), str(p_in2)]},
    )
    assert r_seq_ok.status_code == 200
    seq_data = r_seq_ok.json()
    assert seq_data["ok"] is True
    assert seq_data["total_photos"] == 2
    assert seq_data["spread_count"] >= 1

    r_seq_403 = client.post(
        "/api/photobook/sequence",
        json={"paths": [str(p_out)]},
    )
    assert r_seq_403.status_code == 403

    # 3) /api/photobook/print-check -> 200 on allowed paths, 403 on out-of-scope
    r_chk_ok = client.post(
        "/api/photobook/print-check",
        json={"paths": [str(p_in1)]},
    )
    assert r_chk_ok.status_code == 200
    assert r_chk_ok.json()["ok"] is True
    assert len(r_chk_ok.json()["results"]) == 1

    r_chk_403 = client.post(
        "/api/photobook/print-check",
        json={"paths": [str(p_out)]},
    )
    assert r_chk_403.status_code == 403

    # 4) /api/actions/copy-to-folder with numbered_prefix=True
    r_copy = client.post(
        "/api/actions/copy-to-folder",
        json={
            "paths": [str(p_in1), str(p_in2)],
            "target_dir": str(export_dir),
            "numbered_prefix": True,
        },
    )
    assert r_copy.status_code == 200
    assert r_copy.json()["ok"] is True
    assert r_copy.json()["copied"] == 2
    assert (export_dir / "001_alpha.jpg").is_file()
    assert (export_dir / "002_beta.jpg").is_file()
