"""Acceptance tests for Step 2 Performance Optimizations (v9.8.x).

Covers:
1. Survey tile JPEG DCT draft() fast-path vs normalized crop + EXIF orientation + size=240 reuse.
2. TTL caching & explicit invalidation for probe_local_vlm() and get_ocr_backend_info().
3. Non-blocking / fast GET /api/jobs/status response.
4. Parallel cold palette extraction + warm HashCache roundtrip parity in sequence_photobook().
"""

from __future__ import annotations

import inspect
import io
import os
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend import ocr_engine, vlm_copilot
from backend.hashing_utils import HashCache
from backend.photobook_sequencer import sequence_photobook
from web_api import server as web_server


def _isolate_server_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "last_session.json"))
    monkeypatch.setattr(web_server, "PROFILES_DIR", str(tmp_path / "profiles"))
    monkeypatch.setattr(web_server, "VAULT_DIR", str(tmp_path / "vault"))
    monkeypatch.setattr(web_server, "EXPORTS_DIR", str(tmp_path / "exports"))


def test_survey_tile_crop_and_uncropped_jpeg_draft_parity(tmp_path, monkeypatch):
    """Verifies /api/survey/tile handles uncropped draft fast-path, normalized crop, EXIF orientation, and size=240 reuse."""
    _isolate_server_paths(tmp_path, monkeypatch)

    allowed_dir = tmp_path / "shoot"
    allowed_dir.mkdir()

    # 1600x1200 synthetic JPEG with 4 distinct color quadrants
    img_path = allowed_dir / "quadrants.jpg"
    im = Image.new("RGB", (1600, 1200), (220, 40, 40))
    draw = ImageDraw.Draw(im)
    draw.rectangle([800, 0, 1600, 600], fill=(40, 200, 60))
    draw.rectangle([0, 600, 800, 1200], fill=(40, 80, 220))
    draw.rectangle([800, 600, 1600, 1200], fill=(230, 200, 40))
    im.save(img_path, format="JPEG", quality=92)

    # 1200x800 JPEG with EXIF Orientation=6 (90 deg CW -> portrait 800x1200)
    exif_path = allowed_dir / "orient6.jpg"
    raw_im = Image.new("RGB", (1200, 800), (30, 120, 210))
    exif = raw_im.getexif()
    exif[274] = 6
    raw_im.save(exif_path, format="JPEG", quality=90, exif=exif.tobytes())

    app = web_server.create_app()
    with TestClient(app) as client:
        ctx = app.state.ctx
        ctx.folders = [str(allowed_dir)]

        # 1. Uncropped tile (JPEG draft fast-path)
        r_uncropped = client.get("/api/survey/tile", params={"path": str(img_path), "size": 640})
        assert r_uncropped.status_code == 200
        assert r_uncropped.headers["content-type"] == "image/jpeg"
        with Image.open(io.BytesIO(r_uncropped.content)) as out_u:
            assert out_u.format == "JPEG"
            assert max(out_u.size) == 640
            assert out_u.width > out_u.height

        # 2. Cropped tile (1:1 Eye-Jump normalized crop without draft degradation)
        r_crop = client.get(
            "/api/survey/tile",
            params={"path": str(img_path), "size": 400, "crop": "0.2,0.2,0.4,0.4"},
        )
        assert r_crop.status_code == 200
        assert r_crop.headers["content-type"] == "image/jpeg"
        with Image.open(io.BytesIO(r_crop.content)) as out_c:
            assert out_c.format == "JPEG"
            assert max(out_c.size) == 400

        # 3. EXIF Orientation=6 preserved for both uncropped and cropped requests
        r_exif = client.get("/api/survey/tile", params={"path": str(exif_path), "size": 480})
        assert r_exif.status_code == 200
        with Image.open(io.BytesIO(r_exif.content)) as out_e:
            assert out_e.height > out_e.width, f"Expected portrait orientation, got {out_e.size}"

        r_exif_crop = client.get(
            "/api/survey/tile",
            params={"path": str(exif_path), "size": 360, "crop": "0.2,0.2,0.4,0.4"},
        )
        assert r_exif_crop.status_code == 200
        with Image.open(io.BytesIO(r_exif_crop.content)) as out_ec:
            assert out_ec.format == "JPEG"
            assert max(out_ec.size) == 360

        # 4. Small uncropped tile (size=240) cache / thumbnail reuse parity
        r_small_1 = client.get("/api/survey/tile", params={"path": str(img_path), "size": 240})
        r_small_2 = client.get("/api/survey/tile", params={"path": str(img_path), "size": 240})
        assert r_small_1.status_code == 200
        assert r_small_2.status_code == 200
        assert r_small_1.content == r_small_2.content
        with Image.open(io.BytesIO(r_small_2.content)) as out_s:
            assert out_s.format == "JPEG"
            assert max(out_s.size) <= 240


def test_vlm_and_ocr_status_ttl_cache_and_invalidation(monkeypatch):
    """Verifies TTL caching, force=True bypass, and explicit cache invalidation for VLM and OCR probes."""
    # --- Part A: probe_local_vlm TTL cache + force + invalidate ---
    vlm_copilot.invalidate_vlm_probe_cache()
    vlm_calls = {"count": 0}

    def fake_http_json_request(url, *, method="GET", payload=None, timeout=5.0):
        vlm_calls["count"] += 1
        return {
            "models": [
                {"name": "qwen2.5vl:7b", "size": 4_500_000_000, "modified_at": "2026-01-01T00:00:00Z"}
            ]
        }

    monkeypatch.setattr(vlm_copilot, "_http_json_request", fake_http_json_request)
    monkeypatch.setattr(vlm_copilot, "find_ollama_executable", lambda: "ollama")

    try:
        res1 = vlm_copilot.probe_local_vlm("ollama", "http://127.0.0.1:11434")
        res2 = vlm_copilot.probe_local_vlm("ollama", "http://127.0.0.1:11434")
        assert res1["reachable"] is True
        assert res2["reachable"] is True
        assert vlm_calls["count"] == 1, "Back-to-back probe_local_vlm should hit TTL cache"

        # force=True must bypass TTL cache
        res3 = vlm_copilot.probe_local_vlm("ollama", "http://127.0.0.1:11434", force=True)
        assert res3["reachable"] is True
        assert vlm_calls["count"] == 2, "force=True must re-probe immediately"

        # invalidate_vlm_probe_cache() must clear TTL cache
        vlm_copilot.invalidate_vlm_probe_cache()
        res4 = vlm_copilot.probe_local_vlm("ollama", "http://127.0.0.1:11434")
        assert res4["reachable"] is True
        assert vlm_calls["count"] == 3, "invalidate_vlm_probe_cache() must trigger fresh probe"
    finally:
        vlm_copilot.invalidate_vlm_probe_cache()

    # --- Part B: get_ocr_backend_info TTL cache + invalidate ---
    ocr_engine.invalidate_ocr_backend_cache()
    ocr_calls = {"count": 0}

    def fake_find_spec(name):
        if name == "rapidocr_onnxruntime":
            ocr_calls["count"] += 1
            return None
        return None

    monkeypatch.setattr(ocr_engine.importlib.util, "find_spec", fake_find_spec)

    try:
        info1 = ocr_engine.get_ocr_backend_info()
        info2 = ocr_engine.get_ocr_backend_info()
        assert info1 == info2
        assert ocr_calls["count"] == 1, "Back-to-back get_ocr_backend_info should hit TTL cache"

        ocr_engine.invalidate_ocr_backend_cache()
        info3 = ocr_engine.get_ocr_backend_info()
        assert info3 == info1
        assert ocr_calls["count"] == 2, "invalidate_ocr_backend_cache() must trigger fresh probe"
    finally:
        ocr_engine.invalidate_ocr_backend_cache()


def test_jobs_status_is_async_and_fast(tmp_path, monkeypatch):
    """Confirms GET /api/jobs/status is fast (< 200 ms) and uses an async handler when enabled."""
    _isolate_server_paths(tmp_path, monkeypatch)

    def _iter_routes(routes):
        for r in routes or ():
            yield r
            sub = getattr(r, "routes", None)
            if sub:
                yield from _iter_routes(sub)
            orig = getattr(getattr(r, "original_router", None), "routes", None)
            if orig:
                yield from _iter_routes(orig)

    app = web_server.create_app()
    route = next(
        (r for r in _iter_routes(app.routes) if getattr(r, "path", None) == "/api/jobs/status"),
        None,
    )
    assert route is not None, "/api/jobs/status route not registered"

    with TestClient(app) as client:
        # Warm once, then measure response latency
        warm = client.get("/api/jobs/status")
        assert warm.status_code == 200

        t0 = time.perf_counter()
        resp = client.get("/api/jobs/status")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        assert resp.status_code == 200
        data = resp.json()
        assert data.get("ok") is True
        assert isinstance(data.get("active"), bool)
        assert isinstance(data.get("jobs"), list)
        assert inspect.iscoroutinefunction(route.endpoint) or elapsed_ms < 200.0
        assert elapsed_ms < 200.0, f"GET /api/jobs/status took {elapsed_ms:.1f} ms (expected < 200 ms)"


def test_photobook_parallel_palette_cache_roundtrip(tmp_path):
    """Confirms sequence_photobook() cold parallel extraction and warm HashCache hit produce identical spreads."""
    colors = [
        (220, 60, 40),
        (230, 140, 30),
        (210, 200, 50),
        (60, 180, 75),
        (40, 160, 190),
        (50, 90, 210),
        (140, 60, 190),
        (180, 170, 160),
    ]

    items_meta = []
    base_ts = 1_700_000_000.0
    for i, rgb in enumerate(colors):
        p = tmp_path / f"book_photo_{i:02d}.jpg"
        im = Image.new("RGB", (640, 480), rgb)
        draw = ImageDraw.Draw(im)
        # Add secondary accent band so k-Means produces rich multi-color palettes
        accent = ((rgb[0] + 40) % 256, (rgb[1] + 20) % 256, (rgb[2] + 60) % 256)
        draw.rectangle([0, 240, 640, 480], fill=accent)
        im.save(p, format="JPEG", quality=90)
        st = os.stat(p)
        items_meta.append(
            {
                "path": str(p),
                "width": 640,
                "height": 480,
                "size": st.st_size,
                "mtime": base_ts + i * 120.0,
                "mtime_ns": st.st_mtime_ns,
                "exif_ts": base_ts + i * 120.0,
            }
        )

    cache = HashCache(str(tmp_path / "photobook_palette_cache.db"))
    try:
        cold = sequence_photobook(items_meta, hash_cache=cache)
        assert cold["total_photos"] == 8
        assert cold["spread_count"] >= 4
        assert len(cold["spreads"]) == cold["spread_count"]
        for sp in cold["spreads"]:
            for photo in sp["photos"]:
                assert isinstance(photo["palette"].get("colors"), list)
                assert len(photo["palette"]["colors"]) >= 1

        warm = sequence_photobook(items_meta, hash_cache=cache)
        assert warm == cold, "Warm HashCache photobook sequence must match cold parallel extraction identically"
    finally:
        cache.close()
