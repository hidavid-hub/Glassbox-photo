"""Tests for v9.21.1 — Post-Ingest Background WebP Thumbnail Prewarmer."""

from __future__ import annotations

from pathlib import Path
import time

from fastapi.testclient import TestClient
from PIL import Image

from backend.thumb_prewarmer import ThumbPrewarmer
from utils.offline_thumb_cache import OfflineThumbCache
from web_api import server as srv


def _make_jpeg(path: Path, color: tuple[int, int, int] = (80, 140, 210)) -> None:
    img = Image.new("RGB", (640, 480), color)
    img.save(str(path), format="JPEG", quality=85)


def test_prewarmer_warms_offline_cache_and_skips_already_fresh(tmp_path: Path) -> None:
    cache = OfflineThumbCache(str(tmp_path / "thumbs"), max_bytes=20 * 1024 * 1024)
    img1 = tmp_path / "shot1.jpg"
    img2 = tmp_path / "shot2.jpg"
    txt = tmp_path / "notes.txt"
    _make_jpeg(img1, (200, 90, 40))
    _make_jpeg(img2, (40, 180, 120))
    txt.write_text("not an image", encoding="utf-8")

    prewarmer = ThumbPrewarmer(cache, idle_sleep_s=0.02, step_sleep_s=0.0)
    try:
        added = prewarmer.enqueue([str(img1), str(img2), str(img1), str(txt)])
        assert added == 2  # Deduplicated & ignores non-image

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            st = prewarmer.get_status()
            if st["warmed"] >= 2 and st["queued"] == 0:
                break
            time.sleep(0.02)

        st = prewarmer.get_status()
        assert st["warmed"] == 2
        assert st["failed"] == 0
        assert cache.get_bytes(str(img1)) is not None
        assert cache.get_bytes(str(img2)) is not None

        # Re-enqueuing unchanged files skips them cleanly (no redundant decode)
        prewarmer.enqueue([str(img1), str(img2)])
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            st2 = prewarmer.get_status()
            if st2["skipped"] >= 2 and st2["queued"] == 0:
                break
            time.sleep(0.02)
        assert prewarmer.get_status()["skipped"] >= 2
    finally:
        prewarmer.stop()


def test_prewarmer_yields_when_busy_and_resumes_when_idle(tmp_path: Path) -> None:
    cache = OfflineThumbCache(str(tmp_path / "thumbs"), max_bytes=20 * 1024 * 1024)
    img1 = tmp_path / "busy_test.jpg"
    _make_jpeg(img1)

    busy_flag = {"active": True}
    prewarmer = ThumbPrewarmer(
        cache,
        is_busy_fn=lambda: busy_flag["active"],
        idle_sleep_s=0.02,
        step_sleep_s=0.0,
    )
    try:
        assert prewarmer.enqueue([str(img1)]) == 1
        time.sleep(0.1)
        assert prewarmer.get_status()["warmed"] == 0
        assert prewarmer.get_status()["queued"] == 1

        # Release busy flag -> prewarmer warms immediately
        busy_flag["active"] = False
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if prewarmer.get_status()["warmed"] == 1:
                break
            time.sleep(0.02)
        assert prewarmer.get_status()["warmed"] == 1
    finally:
        prewarmer.stop()


def test_prewarm_status_endpoint_and_disabled_cache(tmp_path: Path) -> None:
    cache = OfflineThumbCache(str(tmp_path / "thumbs_off"), max_bytes=0)
    prewarmer = ThumbPrewarmer(cache)
    img = tmp_path / "disabled.jpg"
    _make_jpeg(img)
    assert prewarmer.enqueue([str(img)]) == 0
    assert prewarmer.get_status()["cache_enabled"] is False
    prewarmer.stop()

    app = srv.create_app()
    client = TestClient(app)
    resp = client.get("/api/library/prewarm/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert "queued" in body
    assert "warmed" in body
    app.state.ctx.shutdown()
