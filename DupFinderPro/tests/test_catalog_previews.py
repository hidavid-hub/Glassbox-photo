"""Offline tests for read-only edited catalog previews (darktable mipmaps & Lightroom Previews.lrdata)."""

from __future__ import annotations

import hashlib
import io
import sqlite3
import struct
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from backend.catalog_bridge import DarktableCatalogAdapter
from backend.catalog_previews import (
    extract_lrprev_jpeg,
    get_catalog_preview_cache_status,
    invalidate_catalog_preview_caches,
    resolve_darktable_edited_preview,
)
from backend.library_store import LibraryStore
from tests.test_web_api import _build_synthetic_darktable_db, _build_synthetic_lrcat

_LR_HEADER_STRUCT = struct.Struct(">4sHBBQI")


def _make_jpeg_bytes(rgb: tuple[int, int, int], size: tuple[int, int] = (200, 200)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=rgb)
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _dominant_color_name(jpeg_bytes: bytes) -> str:
    with Image.open(io.BytesIO(jpeg_bytes)) as img:
        rgb_img = img.convert("RGB")
        w, h = rgb_img.size
        r, g, b = rgb_img.getpixel((w // 2, h // 2))
    if r > 150 and g < 90 and b < 90:
        return "red"
    if g > 150 and r < 90 and b < 90:
        return "green"
    if b > 150 and r < 90 and g < 90:
        return "blue"
    return f"other({r},{g},{b})"


def _build_synthetic_lrprev(chunks: list[tuple[str, bytes]]) -> bytes:
    out = bytearray()
    for name, payload in chunks:
        name_raw = name.encode("ascii") + b"\x00"
        pad_name = (-len(name_raw)) % 4
        name_field = name_raw + (b"\x00" * pad_name)
        header_len = _LR_HEADER_STRUCT.size + len(name_field)
        payload_pad = (-len(payload)) % 4
        out.extend(
            _LR_HEADER_STRUCT.pack(
                b"AgHg",
                header_len,
                1,
                1,
                len(payload),
                payload_pad,
            )
        )
        out.extend(name_field)
        out.extend(payload)
        out.extend(b"\x00" * payload_pad)
    return bytes(out)


def _build_synthetic_previews_db(db_path: Path, rows: list[tuple[int, str, str]]) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "CREATE TABLE ImageCacheEntry (imageId INTEGER PRIMARY KEY, uuid TEXT NOT NULL, digest TEXT NOT NULL)"
        )
        conn.executemany(
            "INSERT INTO ImageCacheEntry (imageId, uuid, digest) VALUES (?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()


def test_extract_lrprev_jpeg_levels_and_corruption() -> None:
    red_small = _make_jpeg_bytes((230, 30, 30), (180, 180))
    green_large = _make_jpeg_bytes((30, 220, 40), (320, 320))
    blob = _build_synthetic_lrprev([("level_2", red_small), ("level_5", green_large)])

    small_pick = extract_lrprev_jpeg(blob, target_size=120)
    assert small_pick is not None
    assert _dominant_color_name(small_pick) == "red"

    large_pick = extract_lrprev_jpeg(blob, target_size=1200)
    assert large_pick is not None
    assert _dominant_color_name(large_pick) == "green"

    full_pick = extract_lrprev_jpeg(blob, target_size=None)
    assert full_pick is not None
    assert _dominant_color_name(full_pick) == "green"

    assert extract_lrprev_jpeg(b"") is None
    assert extract_lrprev_jpeg(b"NOT_AGHG_DATA_1234567890") is None


def test_resolve_darktable_edited_preview_levels_and_missing(tmp_path: Path) -> None:
    invalidate_catalog_preview_caches()
    cat_dir = tmp_path / "dt_cfg"
    cat_dir.mkdir()
    db_path = cat_dir / "library.db"
    photos_dir = tmp_path / "photos"
    photos_dir.mkdir()

    photo = photos_dir / "shot.jpg"
    photo.write_bytes(_make_jpeg_bytes((20, 40, 220)))
    _build_synthetic_darktable_db(
        db_path,
        str(photos_dir),
        [{"id": 42, "filename": "shot.jpg", "history": [("exposure", 1)]}],
    )

    adapter = DarktableCatalogAdapter()
    adapter.load_catalog_readonly(str(db_path))

    # No mipmaps-*.d yet -> graceful None & status available=False
    assert resolve_darktable_edited_preview(str(db_path), 42, target_size=256) is None
    status_missing = get_catalog_preview_cache_status(adapter)
    assert status_missing["available"] is False
    assert status_missing["provider"] == "darktable"
    assert status_missing["reason"] == "no_mipmaps_dir"

    # Add mipmaps levels 0 (red) and 3 (green), plus non-JPEG noise on level 1
    invalidate_catalog_preview_caches()
    mdir = cat_dir / "mipmaps-abc123.d"
    (mdir / "0").mkdir(parents=True)
    (mdir / "1").mkdir(parents=True)
    (mdir / "3").mkdir(parents=True)
    (mdir / "0" / "42.jpg").write_bytes(_make_jpeg_bytes((230, 30, 30), (160, 160)))
    (mdir / "1" / "42.jpg").write_bytes(b"RAW_FLOAT_BUFFER_NOT_JPEG")
    (mdir / "3" / "42.jpg").write_bytes(_make_jpeg_bytes((30, 220, 40), (320, 320)))

    small = resolve_darktable_edited_preview(str(db_path), 42, target_size=150)
    assert small is not None and _dominant_color_name(small) == "red"

    large = resolve_darktable_edited_preview(str(db_path), 42, target_size=1200)
    assert large is not None and _dominant_color_name(large) == "green"

    full = resolve_darktable_edited_preview(str(db_path), 42, target_size=None)
    assert full is not None and _dominant_color_name(full) == "green"

    status_ok = get_catalog_preview_cache_status(adapter)
    assert status_ok["available"] is True
    assert status_ok["provider"] == "darktable"


def _setup_isolated_server(tmp_path: Path, monkeypatch, media_dir: Path, files: list[Path]) -> TestClient:
    import web_api.server as srv

    store = LibraryStore(db_path=tmp_path / "library.db")
    root = store.add_root(str(media_dir))
    root_id = int(root["id"])
    rows = []
    for i, fpath in enumerate(files, start=1):
        st = fpath.stat()
        rows.append(
            {
                "root_id": root_id,
                "canonical_path": str(fpath),
                "filename": fpath.name,
                "ext": fpath.suffix.lower(),
                "media_type": "image",
                "size": st.st_size,
                "mtime": float(1740000000 + i),
                "mtime_ns": int((1740000000 + i) * 1_000_000_000),
                "year": 2025,
                "month": 8,
            }
        )
    store.upsert_items(rows)

    monkeypatch.setattr(srv, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(srv, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(srv, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    return TestClient(app)


def test_darktable_edited_preview_api_and_toggle_and_crop_bypass(tmp_path: Path, monkeypatch) -> None:
    invalidate_catalog_preview_caches()
    photos = tmp_path / "dt_photos"
    photos.mkdir()
    edited_p = photos / "edited_dt.jpg"
    unedited_p = photos / "unedited_dt.jpg"
    blue_orig = _make_jpeg_bytes((20, 40, 220), (240, 240))
    edited_p.write_bytes(blue_orig)
    unedited_p.write_bytes(blue_orig)

    cat_dir = tmp_path / "dt_config"
    cat_dir.mkdir()
    dt_db = cat_dir / "library.db"
    _build_synthetic_darktable_db(
        dt_db,
        str(photos),
        [
            {"id": 42, "filename": "edited_dt.jpg", "history": [("exposure", 1)]},
            {"id": 43, "filename": "unedited_dt.jpg", "history": []},
        ],
    )
    mdir = cat_dir / "mipmaps-001122.d" / "3"
    mdir.mkdir(parents=True)
    (mdir / "42.jpg").write_bytes(_make_jpeg_bytes((230, 30, 30), (240, 240)))

    client = _setup_isolated_server(tmp_path, monkeypatch, photos, [edited_p, unedited_p])

    r_conn = client.post("/api/catalog/connect", json={"provider": "darktable", "catalog_path": str(dt_db)})
    assert r_conn.status_code == 200
    assert r_conn.json()["preview_cache"]["available"] is True
    assert r_conn.json()["preview_cache"]["provider"] == "darktable"

    r_stat = client.get("/api/catalog/status", params={"provider": "darktable"})
    assert r_stat.status_code == 200
    assert r_stat.json()["preview_cache"]["available"] is True

    # Edited photo serves red mipmap on thumb, image, and uncropped survey tile
    assert _dominant_color_name(client.get("/api/thumbnail", params={"path": str(edited_p), "size": 256}).content) == "red"
    assert _dominant_color_name(client.get("/api/image", params={"path": str(edited_p), "max_dim": 800}).content) == "red"
    assert _dominant_color_name(client.get("/api/survey/tile", params={"path": str(edited_p), "size": 480}).content) == "red"

    # Unedited photo stays blue (original)
    assert _dominant_color_name(client.get("/api/thumbnail", params={"path": str(unedited_p), "size": 256}).content) == "blue"
    assert _dominant_color_name(client.get("/api/image", params={"path": str(unedited_p), "max_dim": 800}).content) == "blue"

    # Eye 1:1 crop bypasses edited preview to preserve original landmark geometry
    crop_tile = client.get(
        "/api/survey/tile",
        params={"path": str(edited_p), "size": 480, "crop": "0.1,0.1,0.5,0.5"},
    )
    assert crop_tile.status_code == 200
    assert _dominant_color_name(crop_tile.content) == "blue"

    # Disabling setting clears caches and restores original blue immediately (including with _pv cache-buster)
    r_patch = client.patch("/api/settings", json={"show_catalog_edited_previews": False})
    assert r_patch.status_code == 200
    assert r_patch.json()["show_catalog_edited_previews"] is False
    assert _dominant_color_name(client.get("/api/thumbnail", params={"path": str(edited_p), "size": 256, "_pv": 2}).content) == "blue"
    assert _dominant_color_name(client.get("/api/image", params={"path": str(edited_p), "max_dim": 800, "_pv": 2}).content) == "blue"
    assert _dominant_color_name(client.get("/api/survey/tile", params={"path": str(edited_p), "size": 480, "_pv": 2}).content) == "blue"


def test_library_edited_toggle_and_resizer_markup() -> None:
    root = Path(__file__).resolve().parent.parent
    html = (root / "web_ui" / "index.html").read_text(encoding="utf-8")
    assert 'id="btn-lib-edited-preview"' in html
    assert 'id="lib-inspector-resizer"' in html
    lib_js = (root / "web_ui" / "library.js").read_text(encoding="utf-8")
    assert "setEditedPreviewEnabled" in lib_js
    assert "_initInspectorResizer" in lib_js
    assert "onOpenSinglePreview" in lib_js


def test_lightroom_edited_preview_api_readonly(tmp_path: Path, monkeypatch) -> None:
    invalidate_catalog_preview_caches()
    root_folder = tmp_path / "lr_archive"
    photos = root_folder / "2025"
    photos.mkdir(parents=True)
    edited_p = photos / "edited_lr.jpg"
    unedited_p = photos / "unedited_lr.jpg"
    blue_orig = _make_jpeg_bytes((20, 40, 220), (240, 240))
    edited_p.write_bytes(blue_orig)
    unedited_p.write_bytes(blue_orig)

    cat_dir = tmp_path / "lr_cat"
    cat_dir.mkdir()
    lrcat_path = cat_dir / "MyCatalog.lrcat"
    _build_synthetic_lrcat(
        lrcat_path,
        str(root_folder),
        "2025/",
        [
            {"baseName": "edited_lr", "extension": "jpg", "edited": True},
            {"baseName": "unedited_lr", "extension": "jpg", "edited": False},
        ],
    )
    # _build_synthetic_lrcat assigns id_local = 200 + idx -> 201 for first item
    pdir = cat_dir / "MyCatalog Previews.lrdata"
    uuid_str = "ABCD1234-5678-90EF-ABCD-1234567890AB"
    digest_str = "cafebabe"
    lrprev_dir = pdir / uuid_str[0] / uuid_str[:4]
    lrprev_dir.mkdir(parents=True)
    _build_synthetic_previews_db(pdir / "previews.db", [(201, uuid_str, digest_str)])
    lrprev_path = lrprev_dir / f"{uuid_str}-{digest_str}.lrprev"
    green_preview = _make_jpeg_bytes((30, 220, 40), (240, 240))
    lrprev_path.write_bytes(_build_synthetic_lrprev([("level_5", green_preview)]))

    lrcat_sha_before = hashlib.sha256(lrcat_path.read_bytes()).hexdigest()
    prevdb_sha_before = hashlib.sha256((pdir / "previews.db").read_bytes()).hexdigest()
    orig_sha_before = hashlib.sha256(edited_p.read_bytes()).hexdigest()

    client = _setup_isolated_server(tmp_path, monkeypatch, photos, [edited_p, unedited_p])

    r_conn = client.post("/api/catalog/connect", json={"provider": "lightroom", "catalog_path": str(lrcat_path)})
    assert r_conn.status_code == 200
    assert r_conn.json()["preview_cache"]["available"] is True
    assert r_conn.json()["preview_cache"]["provider"] == "lightroom"

    r_lr_stat = client.get("/api/lightroom/status")
    assert r_lr_stat.status_code == 200
    assert r_lr_stat.json()["preview_cache"]["available"] is True

    assert _dominant_color_name(client.get("/api/thumbnail", params={"path": str(edited_p), "size": 256}).content) == "green"
    assert _dominant_color_name(client.get("/api/image", params={"path": str(edited_p), "max_dim": 800}).content) == "green"
    assert _dominant_color_name(client.get("/api/survey/tile", params={"path": str(edited_p), "size": 480}).content) == "green"

    assert _dominant_color_name(client.get("/api/thumbnail", params={"path": str(unedited_p), "size": 256}).content) == "blue"
    assert _dominant_color_name(client.get("/api/image", params={"path": str(unedited_p), "max_dim": 800}).content) == "blue"

    # Strictly read-only: catalog, previews.db, and originals are byte-identical
    assert hashlib.sha256(lrcat_path.read_bytes()).hexdigest() == lrcat_sha_before
    assert hashlib.sha256((pdir / "previews.db").read_bytes()).hexdigest() == prevdb_sha_before
    assert hashlib.sha256(edited_p.read_bytes()).hexdigest() == orig_sha_before
