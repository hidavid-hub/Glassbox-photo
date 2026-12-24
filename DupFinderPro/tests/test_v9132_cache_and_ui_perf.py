from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

from fastapi.testclient import TestClient
from PIL import Image
import pytest

DUPFINDER_ROOT = Path(__file__).resolve().parents[1]
if str(DUPFINDER_ROOT) not in sys.path:
    sys.path.insert(0, str(DUPFINDER_ROOT))

from backend.library_store import LibraryStore
from utils.thumbnail_cache import ThumbnailLoader
import web_api.server as server_mod


def _make_test_jpeg(path: Path, color: tuple[int, int, int] = (40, 120, 220), size: tuple[int, int] = (320, 240)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color)
    img.save(str(path), format="JPEG", quality=90)
    return path


@pytest.fixture()
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings_path = tmp_path / "settings.json"
    vault_dir = tmp_path / "vault"
    exports_dir = tmp_path / "exports"
    lib_db = tmp_path / "library.db"
    vault_dir.mkdir(parents=True, exist_ok=True)
    exports_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(server_mod, "SETTINGS_FILE", str(settings_path))
    monkeypatch.setattr(server_mod, "VAULT_DIR", str(vault_dir))
    monkeypatch.setattr(server_mod, "EXPORTS_DIR", str(exports_dir))

    app = server_mod.create_app()
    ctx = app.state.ctx
    ctx._library_store = LibraryStore(str(lib_db))
    with TestClient(app) as client:
        yield client, ctx, tmp_path


# ---------------------------------------------------------------------------
# 1. /api/image 16 MB Preview LRU Cache
# ---------------------------------------------------------------------------


def test_api_image_preview_lru_cache_hit_and_invalidation(
    isolated_client: tuple[TestClient, Any, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, ctx, tmp_path = isolated_client
    scan_dir = tmp_path / "photos"
    img_path = _make_test_jpeg(scan_dir / "hero.jpg", color=(200, 60, 80), size=(640, 480))
    ctx.folders = [str(scan_dir)]

    assert ctx.thumbnail_loader.max_cache_items == 0
    assert ctx._preview_bytes_max == 160
    assert ctx._preview_bytes_max_bytes == 16 * 1024 * 1024
    assert ctx._preview_bytes_total == 0

    orig_open = server_mod.open_image_safe
    open_calls: list[str] = []

    def _counting_open(p: str, *args: Any, **kwargs: Any):
        open_calls.append(p)
        return orig_open(p, *args, **kwargs)

    monkeypatch.setattr(server_mod, "open_image_safe", _counting_open)

    # First /api/image call decodes and populates _preview_bytes_cache
    r1 = client.get("/api/image", params={"path": str(img_path), "max_dim": 800})
    assert r1.status_code == 200
    assert len(open_calls) == 1
    assert len(ctx._preview_bytes_cache) == 1
    assert ctx._preview_bytes_total == len(r1.content)
    etag_v1 = r1.headers.get("etag")
    assert etag_v1 and etag_v1.startswith('W/"')

    # Second /api/image call serves identical bytes directly from _preview_bytes_cache (0 decode)
    r2 = client.get("/api/image", params={"path": str(img_path), "max_dim": 800})
    assert r2.status_code == 200
    assert r2.content == r1.content
    assert len(open_calls) == 1
    assert r2.headers.get("etag") == etag_v1

    # Changing file mtime_ns busts the cache key cleanly and decodes fresh bytes
    st = os.stat(img_path)
    os.utime(img_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    r3 = client.get("/api/image", params={"path": str(img_path), "max_dim": 800})
    assert r3.status_code == 200
    assert len(open_calls) == 2
    assert r3.headers.get("etag") != etag_v1

    # Toggling show_catalog_edited_previews busts the cache key (and PATCH /api/settings clears caches)
    r_toggle = client.patch("/api/settings", json={"show_catalog_edited_previews": False})
    assert r_toggle.status_code == 200
    assert len(ctx._preview_bytes_cache) == 0
    assert ctx._preview_bytes_total == 0

    r4 = client.get("/api/image", params={"path": str(img_path), "max_dim": 800})
    assert r4.status_code == 200
    assert len(open_calls) == 3
    assert len(ctx._preview_bytes_cache) == 1

    # Direct flag flip on ctx.settings without explicit clear also misses due to key inclusion
    with ctx.lock:
        ctx.settings["show_catalog_edited_previews"] = True
    r5 = client.get("/api/image", params={"path": str(img_path), "max_dim": 800})
    assert r5.status_code == 200
    assert len(open_calls) == 4
    assert r5.headers.get("etag") != r4.headers.get("etag")

    # clear_preview_bytes() empties preview cache cleanly
    ctx.clear_preview_bytes()
    assert len(ctx._preview_bytes_cache) == 0
    assert ctx._preview_bytes_total == 0


def test_preview_bytes_lru_byte_cap_and_item_cap_eviction(
    isolated_client: tuple[TestClient, Any, Path],
) -> None:
    _client, ctx, _tmp_path = isolated_client
    ctx._preview_bytes_max_bytes = 1000
    ctx._preview_bytes_max = 3

    ctx.put_preview_bytes(("a.jpg", 1400), b"a" * 400)
    ctx.put_preview_bytes(("b.jpg", 1400), b"b" * 400)
    assert ctx._preview_bytes_total == 800
    assert len(ctx._preview_bytes_cache) == 2

    # Touch "a.jpg" so "b.jpg" becomes the LRU victim when byte cap (1000) is exceeded
    assert ctx.get_preview_bytes(("a.jpg", 1400)) == b"a" * 400
    ctx.put_preview_bytes(("c.jpg", 1400), b"c" * 400)

    assert ctx.get_preview_bytes(("b.jpg", 1400)) is None
    assert ctx.get_preview_bytes(("a.jpg", 1400)) == b"a" * 400
    assert ctx.get_preview_bytes(("c.jpg", 1400)) == b"c" * 400
    assert ctx._preview_bytes_total == 800


# ---------------------------------------------------------------------------
# 2. /api/thumbnail and /api/image ETag + If-None-Match -> 304 Not Modified
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "endpoint,extra_params",
    [
        ("/api/thumbnail", {"size": 128}),
        ("/api/image", {"max_dim": 640}),
    ],
)
def test_etag_and_if_none_match_304_roundtrip(
    isolated_client: tuple[TestClient, Any, Path],
    endpoint: str,
    extra_params: dict[str, Any],
) -> None:
    client, ctx, tmp_path = isolated_client
    scan_dir = tmp_path / "etag_photos"
    photo = _make_test_jpeg(scan_dir / "sample.jpg", color=(30, 180, 110))
    ctx.folders = [str(scan_dir)]

    params = {"path": str(photo), **extra_params}
    res_200 = client.get(endpoint, params=params)
    assert res_200.status_code == 200
    assert len(res_200.content) > 100
    etag_1 = res_200.headers.get("etag")
    assert etag_1 and etag_1.startswith('W/"')
    assert res_200.headers.get("cache-control") == "public, max-age=3600"

    # Matching If-None-Match returns 304 with 0 bytes even if in-memory byte caches are cleared
    ctx.clear_thumb_caches()
    res_304 = client.get(endpoint, params=params, headers={"If-None-Match": etag_1})
    assert res_304.status_code == 304
    assert res_304.content == b""
    assert res_304.headers.get("etag") == etag_1
    assert res_304.headers.get("cache-control") == "public, max-age=3600"

    # Comma-separated If-None-Match list also matches
    res_304_list = client.get(
        endpoint,
        params=params,
        headers={"If-None-Match": f'W/"stale-tag", {etag_1}'},
    )
    assert res_304_list.status_code == 304
    assert res_304_list.content == b""

    # Modifying file mtime produces a new ETag and returns 200 OK with fresh body
    st = os.stat(photo)
    os.utime(photo, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000_000))
    res_changed = client.get(endpoint, params=params, headers={"If-None-Match": etag_1})
    assert res_changed.status_code == 200
    assert len(res_changed.content) > 100
    etag_2 = res_changed.headers.get("etag")
    assert etag_2 and etag_2 != etag_1


# ---------------------------------------------------------------------------
# 3. ThumbnailLoader(max_cache_items=0) In-Flight Deduplication + Zero Retention
# ---------------------------------------------------------------------------


def test_thumbnail_loader_zero_cache_deduplicates_in_flight(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo = _make_test_jpeg(tmp_path / "dedup.jpg", color=(140, 90, 210), size=(400, 400))
    loader = ThumbnailLoader(max_cache_items=0, max_workers=4)
    try:
        orig_load = ThumbnailLoader._load_thumbnail
        enter_event = threading.Event()
        release_event = threading.Event()
        load_count = 0
        count_lock = threading.Lock()

        def _slow_load(p: str, s: tuple[int, int]) -> Optional[Image.Image]:
            nonlocal load_count
            with count_lock:
                load_count += 1
            enter_event.set()
            release_event.wait(timeout=5.0)
            return orig_load(p, s)

        monkeypatch.setattr(loader, "_load_thumbnail", _slow_load)

        results: list[Optional[Image.Image]] = []
        res_lock = threading.Lock()
        all_done = threading.Event()
        num_callers = 6

        def _make_cb():
            def _cb(_p: str, _s: tuple[int, int], img: Optional[Image.Image]) -> None:
                with res_lock:
                    results.append(img)
                    if len(results) == num_callers:
                        all_done.set()

            return _cb

        # First request enters _load_thumbnail and blocks while we queue 5 identical requests
        loader.request(str(photo), (96, 96), _make_cb())
        assert enter_event.wait(timeout=5.0)
        for _ in range(num_callers - 1):
            loader.request(str(photo), (96, 96), _make_cb())

        release_event.set()
        assert all_done.wait(timeout=5.0)

        assert load_count == 1
        assert len(results) == num_callers
        assert all(img is not None and img.size == (96, 96) for img in results)
        # Zero PIL.Image objects retained in cache afterwards
        assert len(loader._cache) == 0
        assert loader.get_cached(str(photo), (96, 96)) is None
    finally:
        loader.shutdown()


# ---------------------------------------------------------------------------
# 4. is_path_allowed() Performance (< 0.25s for 100 calls w/ 5,000 dups) & Security
# ---------------------------------------------------------------------------


def test_is_path_allowed_library_perf_with_5000_duplicates_and_security(
    isolated_client: tuple[TestClient, Any, Path],
) -> None:
    client, ctx, tmp_path = isolated_client
    lib_root = tmp_path / "library_root"
    outside_dir = tmp_path / "outside_secret"
    session_fake_dir = tmp_path / "old_session_scan"
    lib_root.mkdir(parents=True, exist_ok=True)
    outside_dir.mkdir(parents=True, exist_ok=True)

    lib_photo = _make_test_jpeg(lib_root / "2026" / "vacation.jpg")
    outside_secret = _make_test_jpeg(outside_dir / "secret.jpg")

    # Register library_root in LibraryStore while ctx.folders has NO overlap with library_root
    ctx.folders = []
    added_root = ctx.get_library_store().add_root(str(lib_root))
    root_id = int(added_root["id"]) if isinstance(added_root, dict) else int(ctx.get_library_store().list_roots()[0]["id"])

    # Populate 5,000 synthetic duplicate entries in ctx.duplicates from a previous session
    ctx.duplicates = [
        {
            "size": 1024,
            "metas": [
                {"path": str(session_fake_dir / f"dup_a_{i}.jpg"), "size": 1024},
                {"path": str(session_fake_dir / f"dup_b_{i}.jpg"), "size": 1024},
            ],
        }
        for i in range(2500)
    ]
    assert sum(len(d["metas"]) for d in ctx.duplicates) == 5000

    # Warm once + benchmark 100 consecutive is_path_allowed(lib_photo) calls (< 0.25s total)
    t0 = time.perf_counter()
    for _ in range(100):
        assert ctx.is_path_allowed(str(lib_photo)) is True
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.25, f"Expected 100 is_path_allowed() calls in < 0.25s, took {elapsed:.4f}s"

    # Security checks: outside file & path traversal MUST be rejected (False / 403)
    assert ctx.is_path_allowed(str(outside_secret)) is False
    traversal_path = str(lib_root / "2026" / ".." / ".." / "outside_secret" / "secret.jpg")
    assert ctx.is_path_allowed(traversal_path) is False

    res_403 = client.get("/api/thumbnail", params={"path": traversal_path})
    assert res_403.status_code == 403

    # Symlink inside allowed library_root pointing outside MUST also be rejected
    symlink_escape = lib_root / "escape_link.jpg"
    symlink_created = False
    try:
        os.symlink(str(outside_secret), str(symlink_escape))
        symlink_created = True
    except (OSError, NotImplementedError):
        symlink_created = False

    if symlink_created:
        assert ctx.is_path_allowed(str(symlink_escape)) is False
        res_sym_403 = client.get("/api/image", params={"path": str(symlink_escape)})
        assert res_sym_403.status_code == 403

    # Removing the library root immediately revokes access
    ctx.get_library_store().remove_root(root_id)
    assert ctx.is_path_allowed(str(lib_photo)) is False


# ---------------------------------------------------------------------------
# 5. Frontend 0-ms Library Grid Patching & Virtualization Contract Guard
# ---------------------------------------------------------------------------


def test_library_ui_delegated_events_inplace_patch_and_content_visibility() -> None:
    app_root = Path(__file__).resolve().parents[1]
    lib_js = (app_root / "web_ui" / "library.js").read_text(encoding="utf-8")
    lib_css = (app_root / "web_ui" / "styles_library.css").read_text(encoding="utf-8")

    # Delegated single-binding grid events
    assert "_ensureGridDelegatedEvents(" in lib_js
    assert "_gridDelegatedBound" in lib_js
    assert "_getItemForCard(" in lib_js

    # Zero-flash surgical card patching & rAF chunk streaming
    assert "patchCardInPlace(" in lib_js
    assert "patchCardsInPlace(" in lib_js
    assert "_cancelPendingGridChunks(" in lib_js

    # Native compositor viewport virtualization on .lib-card
    assert "content-visibility: auto;" in lib_css
    assert "contain-intrinsic-size:" in lib_css

