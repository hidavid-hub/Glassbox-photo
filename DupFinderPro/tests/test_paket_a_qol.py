"""Offline acceptance tests for DupFinder Pro Paket A QoL improvements."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from backend.library_store import LibraryStore
from backend.xmp_writer import detect_xmp_develop_edits, read_xmp_metadata


def _write_test_jpeg(path: Path) -> Path:
    img = Image.new("RGB", (64, 64), color=(110, 145, 190))
    img.save(path, format="JPEG", quality=92)
    return path


def test_xmp_develop_edit_detection_lightroom_and_darktable(tmp_path: Path):
    img_path = _write_test_jpeg(tmp_path / "sample_shot.jpg")
    sidecar_path = Path(f"{img_path}.xmp")

    # (a) Tag/rating-only XMP -> not a develop edit
    sidecar_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
           xmlns:xmp="http://ns.adobe.com/xap/1.0/"
           xmlns:dc="http://purl.org/dc/elements/1.1/">
    <rdf:Description rdf:about="" xmp:Rating="4" xmp:Label="Green">
      <dc:subject><rdf:Bag><rdf:li>portrait</rdf:li></rdf:Bag></dc:subject>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>
""",
        encoding="utf-8",
    )
    res_tag_only = detect_xmp_develop_edits(str(img_path))
    assert res_tag_only == {"xmp_edited": False, "edit_source": ""}
    meta_tag_only = read_xmp_metadata(str(img_path))
    assert meta_tag_only["xmp_edited"] is False
    assert meta_tag_only["edit_source"] == ""

    # (b) Lightroom Camera Raw develop settings -> Lightroom XMP
    sidecar_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
           xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/">
    <rdf:Description rdf:about="" crs:HasSettings="True" crs:Exposure2012="+0.85" />
  </rdf:RDF>
</x:xmpmeta>
""",
        encoding="utf-8",
    )
    res_lr = detect_xmp_develop_edits(str(img_path))
    assert res_lr == {"xmp_edited": True, "edit_source": "Lightroom XMP"}

    # (c) darktable develop history -> darktable XMP
    sidecar_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
           xmlns:darktable="http://darktable.sf.net/">
    <rdf:Description rdf:about="">
      <darktable:history>
        <rdf:Seq>
          <rdf:li darktable:num="0" darktable:operation="exposure" darktable:enabled="1"/>
        </rdf:Seq>
      </darktable:history>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>
""",
        encoding="utf-8",
    )
    res_dt = detect_xmp_develop_edits(str(img_path))
    assert res_dt == {"xmp_edited": True, "edit_source": "darktable XMP"}

    # (d) Malformed / XXE XMP -> safely ignored without raising
    sidecar_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xmpmeta [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
<x:xmpmeta xmlns:x="adobe:ns:meta/">&xxe;</x:xmpmeta>
""",
        encoding="utf-8",
    )
    res_xxe = detect_xmp_develop_edits(str(img_path))
    assert res_xxe == {"xmp_edited": False, "edit_source": ""}


def test_library_facets_ttl_cache_and_invalidation(tmp_path: Path, monkeypatch):
    root_dir = tmp_path / "archive"
    root_dir.mkdir()
    img1 = _write_test_jpeg(root_dir / "shot_01.jpg")
    img2 = _write_test_jpeg(root_dir / "shot_02.jpg")

    store = LibraryStore(db_path=tmp_path / "library.db")
    root = store.add_root(str(root_dir))
    root_id = int(root["id"])

    store.upsert_items(
        [
            {
                "root_id": root_id,
                "canonical_path": str(img1),
                "filename": img1.name,
                "ext": ".jpg",
                "media_type": "image",
                "size": img1.stat().st_size,
                "mtime": 1740000100.0,
                "mtime_ns": 1740000100_000_000_000,
                "year": 2025,
                "month": 6,
                "camera": "Nikon Z6 II",
            },
            {
                "root_id": root_id,
                "canonical_path": str(img2),
                "filename": img2.name,
                "ext": ".jpg",
                "media_type": "image",
                "size": img2.stat().st_size,
                "mtime": 1740000200.0,
                "mtime_ns": 1740000200_000_000_000,
                "year": 2025,
                "month": 6,
                "camera": "Nikon Z6 II",
            },
        ]
    )

    connect_calls = 0
    orig_connect = store._connect

    def _counting_connect():
        nonlocal connect_calls
        connect_calls += 1
        return orig_connect()

    monkeypatch.setattr(store, "_connect", _counting_connect)

    # First call hits SQLite and populates TTL cache; second call is a pure cache hit
    connect_calls = 0
    facets_1 = store.get_facets()
    assert connect_calls == 1
    assert facets_1["culling"]["winners_count"] == 0
    assert facets_1["tags"] == []

    connect_calls = 0
    facets_2 = store.get_facets()
    assert connect_calls == 0
    assert facets_2 == facets_1

    # Adding a survey winner immediately invalidates cache
    store.replace_survey_marks([str(img1)], [])
    assert store._facets_cache == {}
    connect_calls = 0
    facets_3 = store.get_facets()
    assert connect_calls == 1
    assert facets_3["culling"]["winners_count"] == 1

    # Cache hit again before mutation
    connect_calls = 0
    facets_3b = store.get_facets()
    assert connect_calls == 0
    assert facets_3b == facets_3

    # Mutating XMP tags via upsert_xmp_metadata_by_path immediately invalidates cache
    updated = store.upsert_xmp_metadata_by_path(str(img2), rating=5, xmp_tags=["sunset"])
    assert updated is True
    assert store._facets_cache == {}
    connect_calls = 0
    facets_4 = store.get_facets()
    assert connect_calls == 1
    assert {"value": "sunset", "count": 1} in facets_4["tags"]


def test_library_query_and_exif_enrich_edited_flags(tmp_path: Path, monkeypatch):
    import web_api.server as srv

    root_dir = tmp_path / "library_photos"
    root_dir.mkdir()
    edited_jpg = _write_test_jpeg(root_dir / "edited_lr.jpg")
    unedited_jpg = _write_test_jpeg(root_dir / "unedited_raw.jpg")

    Path(f"{edited_jpg}.xmp").write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
           xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/">
    <rdf:Description rdf:about="" crs:HasSettings="True" crs:Exposure2012="+0.50" />
  </rdf:RDF>
</x:xmpmeta>
""",
        encoding="utf-8",
    )

    store = LibraryStore(db_path=tmp_path / "library.db")
    root = store.add_root(str(root_dir))
    root_id = int(root["id"])
    store.upsert_items(
        [
            {
                "root_id": root_id,
                "canonical_path": str(edited_jpg),
                "filename": edited_jpg.name,
                "ext": ".jpg",
                "media_type": "image",
                "size": edited_jpg.stat().st_size,
                "mtime": 1740000100.0,
                "mtime_ns": 1740000100_000_000_000,
                "year": 2025,
                "month": 7,
            },
            {
                "root_id": root_id,
                "canonical_path": str(unedited_jpg),
                "filename": unedited_jpg.name,
                "ext": ".jpg",
                "media_type": "image",
                "size": unedited_jpg.stat().st_size,
                "mtime": 1740000200.0,
                "mtime_ns": 1740000200_000_000_000,
                "year": 2025,
                "month": 7,
            },
        ]
    )

    monkeypatch.setattr(srv, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(srv, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(srv, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    monkeypatch.setattr(srv.AppContext, "get_active_catalog_adapter", lambda self: None)
    client = TestClient(app)

    r_query = client.get("/api/library/query")
    assert r_query.status_code == 200
    items_by_name = {it["filename"]: it for it in r_query.json()["items"]}
    assert items_by_name["edited_lr.jpg"]["xmp_edited"] is True
    assert items_by_name["edited_lr.jpg"]["edit_source"] == "Lightroom XMP"
    assert items_by_name["unedited_raw.jpg"]["xmp_edited"] is False
    assert items_by_name["unedited_raw.jpg"]["edit_source"] == ""

    r_exif_edited = client.get("/api/exif", params={"path": str(edited_jpg)})
    assert r_exif_edited.status_code == 200
    exif_edited = r_exif_edited.json()
    assert exif_edited["xmp_edited"] is True
    assert exif_edited["edit_source"] == "Lightroom XMP"

    r_exif_unedited = client.get("/api/exif", params={"path": str(unedited_jpg)})
    assert r_exif_unedited.status_code == 200
    exif_unedited = r_exif_unedited.json()
    assert exif_unedited["xmp_edited"] is False
    assert exif_unedited["edit_source"] == ""
