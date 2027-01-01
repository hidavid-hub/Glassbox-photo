"""Tests for GlassBox Photo v9.13.4 — Phone & Tablet Companion 2.0 + Live-SSE."""

from __future__ import annotations

import io
import os
import threading
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend import mobile_companion
from backend.library_store import LibraryStore
from backend.xmp_writer import read_xmp_metadata
from config import APP_VERSION, WEB_UI_DIR


def _make_jpeg_bytes(width: int = 400, height: int = 300, color: tuple[int, int, int] = (60, 140, 220)) -> bytes:
    img = Image.new("RGB", (width, height), color)
    exif = img.getexif()
    # 0x9003 = DateTimeOriginal, 0x0110 = Model
    exif[0x9003] = "2025:08:14 17:42:10"
    exif[0x0110] = "ILCE-7M4"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90, exif=exif.tobytes())
    return buf.getvalue()


class _MobileV2Ctx:
    """AppContext test double supporting RAM preview caches, O(1) path guard, and SSE broadcasts."""

    def __init__(self, store: LibraryStore, allowed_roots: list[Path]) -> None:
        self._store = store
        self._roots = [os.path.normcase(os.path.realpath(str(r))) for r in allowed_roots]
        self.lock = threading.RLock()
        self.darktable_adapter = None
        self.lightroom_index = None
        self.folders: list[str] = []
        self.duplicates: list[Any] = []
        self.state = type("S", (), {"processed_paths": set()})()
        self.thumb_cache: dict[tuple, bytes] = {}
        self.preview_cache: dict[tuple, bytes] = {}
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.settings = {
            "xmp_sidecar_naming": "filename",
            "show_catalog_edited_previews": False,
        }

    def get_library_store(self) -> LibraryStore:
        return self._store

    def get_settings(self) -> dict[str, Any]:
        return dict(self.settings)

    def is_path_allowed(
        self,
        raw_path: str,
        *,
        allow_vault: bool = False,
        allow_reference: bool = False,
    ) -> bool:
        norm = os.path.normcase(os.path.realpath(os.path.abspath(raw_path)))
        return any(norm == r or norm.startswith(r + os.sep) for r in self._roots)

    def get_thumb_bytes(self, key: tuple) -> bytes | None:
        return self.thumb_cache.get(key)

    def put_thumb_bytes(self, key: tuple, data: bytes) -> None:
        self.thumb_cache[key] = data

    def get_preview_bytes(self, key: tuple) -> bytes | None:
        return self.preview_cache.get(key)

    def put_preview_bytes(self, key: tuple, data: bytes) -> None:
        self.preview_cache[key] = data

    def broadcast(self, event_type: str, data: dict[str, Any]) -> None:
        self.events.append((event_type, dict(data)))


def _paired_client(ctx: _MobileV2Ctx, import_dir: Path | None = None) -> tuple[TestClient, mobile_companion.MobileCompanionManager]:
    mgr = mobile_companion.MobileCompanionManager(ctx)
    if import_dir is not None:
        mgr.set_import_dir(str(import_dir))
    token, _ = mgr._issue_token_locked()
    subapp = mobile_companion.create_mobile_subapp(mgr, ctx)
    client = TestClient(subapp)
    pair_res = client.get(f"/mobile?token={token}", follow_redirects=False)
    assert pair_res.status_code == 302
    return client, mgr


def test_sql_unmarked_pagination_when_first_page_is_all_marked(tmp_path: Path):
    """65 newer marked items must not starve 12 older unmarked items on page 1."""
    lib_root = tmp_path / "library"
    lib_root.mkdir()
    store = LibraryStore(tmp_path / "library.db")
    rid = store.add_root(str(lib_root))["id"]
    items_payload: list[dict[str, Any]] = []
    winners: list[str] = []
    losers: list[str] = []

    # 12 older unmarked photos (mtime 1000..1011)
    for i in range(12):
        p = lib_root / f"OLD_UNMARKED_{i:02d}.jpg"
        p.write_bytes(b"jpg")
        items_payload.append(
            {
                "canonical_path": str(p),
                "root_id": rid,
                "filename": p.name,
                "ext": ".jpg",
                "media_type": "image",
                "mtime": 1000.0 + i,
                "exif_ts": 1000.0 + i,
                "size": 3,
            }
        )

    # 65 newer already-marked photos (mtime 2000..2064) — exceeds 1 page of limit=60!
    for i in range(65):
        p = lib_root / f"NEW_MARKED_{i:02d}.jpg"
        p.write_bytes(b"jpg")
        items_payload.append(
            {
                "canonical_path": str(p),
                "root_id": rid,
                "filename": p.name,
                "ext": ".jpg",
                "media_type": "image",
                "mtime": 2000.0 + i,
                "exif_ts": 2000.0 + i,
                "size": 3,
            }
        )
        if i % 2 == 0:
            winners.append(str(p))
        else:
            losers.append(str(p))

    store.upsert_items(items_payload)
    store.replace_survey_marks(winners, losers)

    ctx = _MobileV2Ctx(store, [lib_root])
    client, _ = _paired_client(ctx)
    with client:
        st = client.get("/mobile/api/status").json()
        assert st["library_total"] == 77
        assert st["unmarked_count"] == 12
        assert st["winners_count"] == len(winners)
        assert st["rejects_count"] == len(losers)

        res = client.get("/mobile/api/photos?scope=unmarked&limit=60&offset=0")
        assert res.status_code == 200
        body = res.json()
        assert body["total"] == 12
        assert len(body["items"]) == 12
        assert body["has_more"] is False
        assert all(it["filename"].startswith("OLD_UNMARKED_") for it in body["items"])
        assert all(it["survey_mark"] == "" for it in body["items"])


def test_smart_albums_search_rating_and_xmp_color_labels_with_sse(tmp_path: Path):
    """Smart + manual albums, q/rating_min/xmp_label filters, color label writes, and live SSE."""
    lib_root = tmp_path / "photos"
    lib_root.mkdir()
    p1 = lib_root / "Alps_Sunset.jpg"
    p2 = lib_root / "Alps_Portrait.jpg"
    p3 = lib_root / "City_Street.jpg"
    raw = _make_jpeg_bytes()
    for p in (p1, p2, p3):
        p.write_bytes(raw)

    store = LibraryStore(tmp_path / "library.db")
    try:
        rid = store.add_root(str(lib_root))["id"]
        store.upsert_items(
            [
                {
                    "canonical_path": str(p1),
                    "root_id": rid,
                    "filename": p1.name,
                    "ext": ".jpg",
                    "media_type": "image",
                    "size": len(raw),
                    "xmp_rating": 5,
                    "xmp_label": "Green",
                    "place_tag": "Zermatt, Switzerland",
                },
                {
                    "canonical_path": str(p2),
                    "root_id": rid,
                    "filename": p2.name,
                    "ext": ".jpg",
                    "media_type": "image",
                    "size": len(raw),
                    "xmp_rating": 4,
                    "xmp_label": "Blue",
                    "place_tag": "Innsbruck, Austria",
                },
                {
                    "canonical_path": str(p3),
                    "root_id": rid,
                    "filename": p3.name,
                    "ext": ".jpg",
                    "media_type": "image",
                    "size": len(raw),
                    "xmp_rating": 2,
                    "xmp_label": "",
                    "place_tag": "Berlin, Germany",
                },
            ]
        )

        manual_col = store.create_collection("Weekend Picks", paths=[str(p3)])
        assert manual_col["id"] >= 1
        smart_col = store.create_collection(
            "4+ Star Keepers",
            kind="smart",
            query={"min_rating": 4, "survey_mark": "unmarked"},
        )

        ctx = _MobileV2Ctx(store, [lib_root])
        client, _ = _paired_client(ctx)
        with client:
            st = client.get("/mobile/api/status").json()
            by_name = {a["name"]: a for a in st["albums"]}
            assert by_name["Weekend Picks"]["kind"] == "manual"
            assert by_name["Weekend Picks"]["count"] == 1
            assert by_name["4+ Star Keepers"]["kind"] == "smart"
            assert by_name["4+ Star Keepers"]["count"] == 2

            # Smart album query intersected with search `q=Zermatt`
            smart_res = client.get(
                f"/mobile/api/photos?scope=album&album_id={smart_col['id']}&q=Zermatt"
            ).json()
            assert smart_res["total"] == 1
            assert smart_res["items"][0]["filename"] == "Alps_Sunset.jpg"

            # Color label filter
            blue_res = client.get("/mobile/api/photos?scope=all&xmp_label=blue").json()
            assert blue_res["total"] == 1
            assert blue_res["items"][0]["filename"] == "Alps_Portrait.jpg"

            # Validation errors on /mobile/api/rate
            assert client.post("/mobile/api/rate", json={"path": str(p3)}).status_code == 400
            assert client.post("/mobile/api/rate", json={"path": str(p3), "label": "Magenta"}).status_code == 400

            # Backward-compatible rating-only call followed by color-label-only call
            r1 = client.post("/mobile/api/rate", json={"path": str(p3), "rating": 4})
            assert r1.status_code == 200
            assert r1.json()["rating"] == 4

            r2 = client.post("/mobile/api/rate", json={"path": str(p3), "label": "purple"})
            assert r2.status_code == 200
            assert r2.json()["label"] == "Purple"
            assert r2.json()["rating"] == 4

            xmp_disk = read_xmp_metadata(str(p3))
            assert xmp_disk["rating"] == 4
            assert xmp_disk["label"] == "Purple"

            # Mark photo as winner and verify SSE events broadcast to Desktop
            m1 = client.post("/mobile/api/mark", json={"path": str(p3), "mark": "winner"})
            assert m1.status_code == 200

            event_actions = [(etype, payload.get("action")) for etype, payload in ctx.events]
            assert ("mobile_activity", "rate") in event_actions
            assert ("mobile_activity", "mark") in event_actions
    finally:
        pass


def test_mobile_preview_shared_ram_cache_and_etag_304(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """480px grid thumbs and 1200px loupe previews populate shared RAM caches and support HTTP 304."""
    lib_root = tmp_path / "photos"
    lib_root.mkdir()
    photo = lib_root / "DSC_0042.jpg"
    photo.write_bytes(_make_jpeg_bytes(800, 600))

    store = LibraryStore(tmp_path / "library.db")
    try:
        store.add_root(str(lib_root))
        ctx = _MobileV2Ctx(store, [lib_root])
        client, _ = _paired_client(ctx)
        with client:
            # 1. Grid thumb (<= 512) populates ctx.thumb_cache & returns weak ETag
            r_thumb = client.get("/mobile/api/preview", params={"path": str(photo), "dim": 480})
            assert r_thumb.status_code == 200
            etag = r_thumb.headers.get("ETag")
            assert etag and etag.startswith('W/"m-')
            assert len(ctx.thumb_cache) == 1
            assert len(ctx.preview_cache) == 0

            # 2. If-None-Match short-circuits with 304 Not Modified
            r_304 = client.get(
                "/mobile/api/preview",
                params={"path": str(photo), "dim": 480},
                headers={"If-None-Match": etag},
            )
            assert r_304.status_code == 304
            assert r_304.content == b""

            # 3. Loupe preview (> 512) populates ctx.preview_cache
            r_prev = client.get("/mobile/api/preview", params={"path": str(photo), "dim": 1200})
            assert r_prev.status_code == 200
            assert len(ctx.preview_cache) == 1

            # 4. Subsequent cache hits do not re-render from disk
            def _fail_render(*_args: Any, **_kwargs: Any) -> bytes:
                raise AssertionError("Expected shared RAM preview cache hit without disk decode")

            monkeypatch.setattr(mobile_companion, "_render_preview_jpeg", _fail_render)
            r_thumb_cached = client.get("/mobile/api/preview", params={"path": str(photo), "dim": 480})
            r_prev_cached = client.get("/mobile/api/preview", params={"path": str(photo), "dim": 1200})
            assert r_thumb_cached.status_code == 200
            assert r_prev_cached.status_code == 200
            assert r_prev_cached.content == r_prev.content
    finally:
        pass


def test_mobile_upload_indexes_exif_and_xxhash_and_emits_sse(tmp_path: Path):
    """Uploaded phone photos inside a Library root immediately index EXIF + xxHash64 and broadcast SSE."""
    lib_root = tmp_path / "library_root"
    import_dir = lib_root / "Phone_Uploads"
    import_dir.mkdir(parents=True)

    store = LibraryStore(tmp_path / "library.db")
    try:
        store.add_root(str(lib_root))
        ctx = _MobileV2Ctx(store, [lib_root])
        client, _ = _paired_client(ctx, import_dir=import_dir)
        jpeg_bytes = _make_jpeg_bytes(640, 480, (180, 90, 40))

        with client:
            up1 = client.post(
                "/mobile/api/upload?filename=IMG_PHONE_01.JPG",
                content=jpeg_bytes,
                headers={"Content-Type": "image/jpeg"},
            )
            assert up1.status_code == 200
            payload = up1.json()
            assert payload["status"] == "imported"
            assert payload["library_indexed"] is True
            assert "saved_path" not in payload  # LAN clients must not receive raw host paths
            saved_path = os.path.realpath(str(import_dir / payload["filename"]))
            digest = payload["xxhash"]

            # Verify xxHash64 baseline & EXIF metadata are immediately stored in library.db
            assert store.find_path_by_xxhash(digest) is not None
            q_res = store.query_items(q="IMG_PHONE_01")
            assert q_res["total"] == 1
            indexed = q_res["items"][0]
            assert indexed["width"] == 640
            assert indexed["height"] == 480
            assert indexed["year"] == 2025
            assert indexed["month"] == 8
            assert "ILCE-7M4" in str(indexed.get("camera") or "")

            # Verify SSE broadcast to desktop
            upload_events = [d for et, d in ctx.events if et == "mobile_activity" and d.get("action") == "upload"]
            assert len(upload_events) == 1
            assert upload_events[0]["path"] == saved_path
            assert upload_events[0]["library_indexed"] is True

            # Second upload of identical bytes hits xxHash64 duplicate skip immediately
            up2 = client.post(
                "/mobile/api/upload?filename=IMG_PHONE_01_COPY.JPG",
                content=jpeg_bytes,
                headers={"Content-Type": "image/jpeg"},
            )
            assert up2.status_code == 200
            assert up2.json()["status"] == "duplicate_skipped"
    finally:
        pass


def test_mobile_v2_ui_and_desktop_sse_contracts():
    """Verifies Touch Companion 2.0 DOM/CSS/JS hooks and Desktop SSE listener wiring."""
    ui_dir = Path(WEB_UI_DIR)
    mobile_html = (ui_dir / "mobile.html").read_text(encoding="utf-8")
    mobile_css = (ui_dir / "mobile.css").read_text(encoding="utf-8")
    mobile_js = (ui_dir / "mobile.js").read_text(encoding="utf-8")
    app_js = (ui_dir / "app.js").read_text(encoding="utf-8")

    assert f"v{APP_VERSION}" in mobile_html
    for required_id in (
        "m-subfilter-bar",
        "input-m-search",
        "btn-m-search-clear",
        "select-m-rating",
        "select-m-color",
        "btn-m-undo",
        "m-loupe-zoom-pill",
        "m-color-row",
    ):
        assert f'id="{required_id}"' in mobile_html

    assert "@media (min-width: 768px)" in mobile_css
    assert "undoStack" in mobile_js
    assert "resetLoupeZoom" in mobile_js
    assert 'msg.type === "mobile_activity"' in app_js
    assert "patchCardInPlace" in app_js
