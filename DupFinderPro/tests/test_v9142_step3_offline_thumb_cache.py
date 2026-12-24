"""Tests for GlassBox Photo v9.14.2 (Schritt 3) — Bounded Persistent Offline USB Thumbnail Cache."""

from __future__ import annotations

import io
import os
import time
from pathlib import Path
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.library_store import LibraryStore
from config import APP_VERSION, WEB_UI_DIR
from utils.offline_thumb_cache import OfflineThumbCache
import web_api.server as web_server


def _make_jpeg(path: Path, color: tuple[int, int, int] = (40, 140, 210), size: tuple[int, int] = (480, 320)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    raw = buf.getvalue()
    path.write_bytes(raw)
    return raw


def test_offline_thumb_cache_webp_lru_eviction_and_clear(tmp_path: Path):
    """OfflineThumbCache writes sharded WebPs, enforces byte cap via oldest-mtime eviction, and clears cleanly."""
    cache_dir = tmp_path / "offline_thumbs"
    # Tiny cap (25 KB) so writing 6 noisy ~8-10 KB WebPs triggers oldest-mtime eviction while keeping newest entries
    cache = OfflineThumbCache(str(cache_dir), max_bytes=25_000)

    rng_paths: list[str] = []
    for i in range(6):
        p = str(tmp_path / f"usb_photo_{i}.jpg")
        rng_paths.append(p)
        noise = Image.effect_noise((200, 200), 60 + i * 5).convert("RGB")
        ok = cache.put_from_pil(p, noise, src_mtime_ns=1000 + i)
        assert ok is True
        time.sleep(0.02)

    stats = cache.get_stats()
    assert stats["enabled"] is True
    assert stats["total_bytes"] <= 25_000
    assert stats["file_count"] >= 1
    assert stats["file_count"] < 6  # Oldest entries were evicted

    # Most recent photo must still be cached and valid WebP
    latest = cache.get_bytes(rng_paths[-1])
    assert latest is not None
    assert latest[:4] == b"RIFF" and latest[8:12] == b"WEBP"

    cleared = cache.clear()
    assert cleared["removed_files"] >= 1
    assert cache.get_stats()["file_count"] == 0
    assert cache.get_stats()["total_bytes"] == 0


def test_offline_thumb_cache_end_to_end_usb_unplug_and_settings_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Online Library tile/thumb populates disk cache; after unplugging (deleting file), /api/thumbnail & /api/image serve WebP."""
    usb_dir = tmp_path / "usb_drive"
    usb_dir.mkdir()
    photo = usb_dir / "IMG_USB_01.jpg"
    _make_jpeg(photo, (30, 180, 90))

    store = LibraryStore(db_path=tmp_path / "library.db")
    rid = store.add_root(str(usb_dir))["id"]
    store.upsert_items(
        [
            {
                "root_id": rid,
                "canonical_path": str(photo),
                "filename": photo.name,
                "ext": ".jpg",
                "media_type": "image",
                "size": photo.stat().st_size,
                "mtime": photo.stat().st_mtime,
            }
        ]
    )

    offline_cache_dir = tmp_path / "offline_thumbs_dir"
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    monkeypatch.setattr(web_server, "OFFLINE_THUMBS_DIR", str(offline_cache_dir))
    monkeypatch.setattr(web_server.AppContext, "get_library_store", lambda self: store)

    app = web_server.create_app(initial_folders=[str(usb_dir)])
    with TestClient(app) as client:
        # 1. Online Library card load via /api/survey/tile populates offline disk cache
        r_online = client.get("/api/survey/tile", params={"path": str(photo), "size": 360})
        assert r_online.status_code == 200

        st1 = client.get("/api/cache/offline-thumbs/stats").json()
        assert st1["ok"] is True
        assert st1["enabled"] is True
        assert st1["file_count"] == 1
        assert st1["total_bytes"] > 0

        # 2. Simulate unplugging the USB drive (remove file from disk)
        os.remove(photo)
        assert not photo.exists()

        # 3. /api/thumbnail, /api/image, and /api/survey/tile all serve the cached WebP!
        for endpoint, params in (
            ("/api/thumbnail", {"path": str(photo), "size": 360}),
            ("/api/image", {"path": str(photo), "max_dim": 1400}),
            ("/api/survey/tile", {"path": str(photo), "size": 360}),
        ):
            r_off = client.get(endpoint, params=params)
            assert r_off.status_code == 200, f"{endpoint} failed on unplugged USB file"
            assert r_off.headers.get("content-type", "").startswith("image/webp")
            assert r_off.headers.get("X-GlassBox-Thumb-Source") == "offline-disk-cache"

        # 4. Settings PATCH updates cap, and Clear Cache reclaims space
        p_res = client.patch("/api/settings", json={"offline_thumb_cache_mb": 250})
        assert p_res.status_code == 200
        assert p_res.json()["offline_thumb_cache_mb"] == 250

        c_res = client.post("/api/cache/offline-thumbs/clear").json()
        assert c_res["ok"] is True
        assert c_res["removed_files"] == 1
        assert c_res["file_count"] == 0

        # After clearing, unplugged file returns 404
        assert client.get("/api/thumbnail", params={"path": str(photo), "size": 360}).status_code == 404


def test_v9142_offline_thumb_cache_ui_and_build_contracts():
    """Verifies Settings UI controls and build_exe hidden import for OfflineThumbCache."""
    ui_dir = Path(WEB_UI_DIR)
    assert tuple(int(p) for p in APP_VERSION.split(".")[:3]) >= (9, 14, 2)

    index_html = (ui_dir / "index.html").read_text(encoding="utf-8")
    for req_id in (
        "select-offline-thumb-cache-mb",
        "offline-thumb-cache-stats",
        "btn-clear-offline-thumb-cache",
    ):
        assert f'id="{req_id}"' in index_html

    app_js = (ui_dir / "app.js").read_text(encoding="utf-8")
    assert "refreshOfflineThumbCacheStats" in app_js
    assert "/api/cache/offline-thumbs/clear" in app_js

    build_py = (Path(WEB_UI_DIR).parent / "build_exe.py").read_text(encoding="utf-8")
    assert '"utils.offline_thumb_cache"' in build_py
