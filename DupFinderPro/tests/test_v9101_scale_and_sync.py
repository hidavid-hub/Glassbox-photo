"""Acceptance tests for DupFinder Pro v9.10.1 (keyset cursor pagination, edited facet, live-sync & hygiene)."""

from __future__ import annotations

from pathlib import Path
import re

from fastapi.testclient import TestClient
from PIL import Image

from backend.hashing_utils import HashCache
from backend.library_store import LibraryStore
from backend.library_sync import LibrarySyncWorker


def _write_test_jpeg(path: Path, size_kb: int = 2) -> Path:
    img = Image.new("RGB", (64, 64), color=(90, 130, 175))
    img.save(path, format="JPEG", quality=88)
    if size_kb > 2:
        # Append benign JPEG comment padding isn't needed for size diversity unless needed
        pass
    return path


def test_main_docstring_has_no_stale_version():
    root_dir = Path(__file__).resolve().parent.parent
    first_line = (root_dir / "main.py").read_text(encoding="utf-8").splitlines()[0]
    assert "v9.5.0" not in first_line
    assert "DupFinder Pro" in first_line


def test_no_onload_onerror_property_assignments_in_core_js():
    web_ui = Path(__file__).resolve().parent.parent / "web_ui"
    for fname in ("app.js", "compare.js", "reverse_face.js"):
        src = (web_ui / fname).read_text(encoding="utf-8")
        hits = [
            f"{fname}:{idx}: {line.strip()}"
            for idx, line in enumerate(src.splitlines(), 1)
            if re.search(r"\.(onerror|onload)\s*=", line)
        ]
        assert hits == [], f"Unexpected property handler assignment(s): {hits}"


def test_keyset_cursor_pagination_all_sorts(tmp_path: Path):
    store = LibraryStore(db_path=tmp_path / "library.db")
    root = store.add_root(str(tmp_path / "photos"))
    rid = int(root["id"])

    # Create 15 items with intentional ties in exif_ts, size, filename, and NULL aesthetic_score
    batch = []
    for i in range(15):
        batch.append(
            {
                "root_id": rid,
                "canonical_path": str(tmp_path / "photos" / f"img_{i:02d}.jpg"),
                "filename": "same_name.jpg" if i in (3, 4, 5) else f"img_{14 - i:02d}.jpg",
                "ext": ".jpg",
                "media_type": "image",
                "mtime": 1700000000.0 + i,
                "exif_ts": 1700001000.0 if i in (7, 8, 9) else float(1700000000 + i * 10),
                "year": 2024,
                "month": 5,
                "size": 5000 if i in (1, 2) else 1000 + i * 100,
                "sharpness": float(i % 5) * 10.0,
                "quality_score": float(i % 4) * 20.0,
                "aesthetic_score": None if i in (0, 6, 12) else float(50.0 + (i % 6) * 5.0),
            }
        )
    store.upsert_items(batch)

    for sort_mode in ("date_desc", "date_asc", "size_desc", "name_asc", "aesthetic_desc"):
        full = store.query_items(sort=sort_mode, limit=100, offset=0)
        expected_ids = [it["id"] for it in full["items"]]
        assert len(expected_ids) == 15

        collected_ids: list[int] = []
        cursor = None
        pages = 0
        while True:
            page = store.query_items(sort=sort_mode, limit=4, offset=0, cursor=cursor)
            assert page["total"] == 15
            collected_ids.extend(it["id"] for it in page["items"])
            cursor = page["next_cursor"]
            pages += 1
            if not cursor:
                break
            assert pages <= 10

        assert collected_ids == expected_ids, f"Cursor traversal mismatch for sort={sort_mode}"
        assert len(set(collected_ids)) == 15

    # Mismatched sort or corrupt cursor falls back cleanly to offset
    fallback_bad = store.query_items(sort="date_desc", limit=5, offset=0, cursor="not_valid_base64!!!")
    assert len(fallback_bad["items"]) == 5
    page1_size = store.query_items(sort="size_desc", limit=4, offset=0)
    mismatch = store.query_items(sort="date_desc", limit=4, offset=0, cursor=page1_size["next_cursor"])
    expected_page1_date = store.query_items(sort="date_desc", limit=4, offset=0)
    assert [it["id"] for it in mismatch["items"]] == [it["id"] for it in expected_page1_date["items"]]


def test_edited_facet_sync_and_api_filter(tmp_path: Path, monkeypatch):
    import web_api.server as srv

    photos_dir = tmp_path / "sync_photos"
    photos_dir.mkdir()
    edited_img = _write_test_jpeg(photos_dir / "dev_edited.jpg")
    plain_img = _write_test_jpeg(photos_dir / "plain_shot.jpg")

    Path(f"{edited_img}.xmp").write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
           xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/">
    <rdf:Description rdf:about="" crs:HasSettings="True" crs:Exposure2012="+0.60" />
  </rdf:RDF>
</x:xmpmeta>
""",
        encoding="utf-8",
    )

    store = LibraryStore(db_path=tmp_path / "library.db")
    cache = HashCache(db_path=str(tmp_path / "hash_cache.db"))
    store.add_root(str(photos_dir), label="Sync Photos")

    worker = LibrarySyncWorker(store=store, hash_cache=cache)
    summary = worker.sync(compute_clip=False)
    assert summary["added"] == 2

    facets = store.get_facets()
    assert facets["culling"]["edited"] == 1

    monkeypatch.setattr(srv, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(srv, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(srv, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    monkeypatch.setattr(srv.AppContext, "get_active_catalog_adapter", lambda self: None)
    client = TestClient(app)

    res_edited = client.get("/api/library/query", params={"edited_only": "true", "limit": 10})
    assert res_edited.status_code == 200
    data_edited = res_edited.json()
    assert data_edited["total"] == 1
    assert [it["filename"] for it in data_edited["items"]] == ["dev_edited.jpg"]
    assert data_edited["items"][0]["has_develop_edits"] is True
    assert data_edited["next_cursor"] is None

    # Test cursor pagination via HTTP API
    res_p1 = client.get("/api/library/query", params={"sort": "name_asc", "limit": 1})
    assert res_p1.status_code == 200
    d1 = res_p1.json()
    assert d1["total"] == 2
    assert len(d1["items"]) == 1
    assert d1["next_cursor"]

    res_p2 = client.get(
        "/api/library/query",
        params={"sort": "name_asc", "limit": 1, "cursor": d1["next_cursor"]},
    )
    assert res_p2.status_code == 200
    d2 = res_p2.json()
    assert d2["total"] == 2
    assert len(d2["items"]) == 1
    assert d2["items"][0]["filename"] != d1["items"][0]["filename"]
    assert d2["next_cursor"] is None


def test_library_js_contains_edited_filter_cursor_and_dirty_sync():
    lib_js = (Path(__file__).resolve().parent.parent / "web_ui" / "library.js").read_text(encoding="utf-8")
    assert "edited_only" in lib_js
    assert "markDirty" in lib_js
    assert "cursorStack" in lib_js
    assert "next_cursor" in lib_js
