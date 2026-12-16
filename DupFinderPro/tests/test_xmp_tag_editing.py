"""Offline tests for editing & removing AI-generated XMP tags in Edit XMP Metadata."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from backend.library_store import LibraryStore
from backend.xmp_writer import read_xmp_metadata, read_xmp_tags, write_xmp_tags_atomic


def _make_jpeg(path: Path) -> Path:
    img = Image.new("RGB", (64, 64), color=(120, 140, 180))
    img.save(path, format="JPEG", quality=90)
    return path


def _setup_client(tmp_path: Path, monkeypatch, photos_dir: Path, files: list[Path]) -> tuple[TestClient, LibraryStore]:
    import web_api.server as srv

    store = LibraryStore(db_path=tmp_path / "library.db")
    root = store.add_root(str(photos_dir))
    root_id = int(root["id"])
    rows = []
    for idx, f in enumerate(files, start=1):
        st = f.stat()
        rows.append(
            {
                "root_id": root_id,
                "canonical_path": str(f),
                "filename": f.name,
                "ext": f.suffix.lower(),
                "media_type": "image",
                "size": st.st_size,
                "mtime": float(1740000000 + idx),
                "mtime_ns": int((1740000000 + idx) * 1_000_000_000),
                "year": 2025,
                "month": 9,
            }
        )
    store.upsert_items(rows)

    monkeypatch.setattr(srv, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(srv, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(srv, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    return TestClient(app), store


def test_single_photo_edit_and_undo_ai_xmp_tags(tmp_path: Path, monkeypatch) -> None:
    photos = tmp_path / "photos"
    photos.mkdir()
    img1 = _make_jpeg(photos / "alps.jpg")

    # Seed darktable develop XML + AI hierarchical tags
    sidecar = Path(f"{img1}.xmp")
    sidecar.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
           xmlns:xmp="http://ns.adobe.com/xap/1.0/"
           xmlns:darktable="http://darktable.sf.net/">
    <rdf:Description rdf:about="" xmp:Rating="4">
      <darktable:history>
        <rdf:Seq><rdf:li darktable:num="0" darktable:operation="exposure" darktable:enabled="1"/></rdf:Seq>
      </darktable:history>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>
""",
        encoding="utf-8",
    )
    write_xmp_tags_atomic(str(img1), ["dupfinder|ai|scene|mountain", "dupfinder|ai|object|bottle", "vacation"])

    client, store = _setup_client(tmp_path, monkeypatch, photos, [img1])

    r_get = client.get("/api/xmp/metadata", params={"path": str(img1)})
    assert r_get.status_code == 200
    body = r_get.json()
    assert body["rating"] == 4
    assert "dupfinder|ai|scene|mountain" in body["tags"]
    assert "dupfinder|ai|object|bottle" in body["tags"]
    assert "vacation" in body["tags"]

    # Remove wrong AI tag 'bottle', rename 'mountain' -> 'alps_peak', keep 'vacation'
    r_post = client.post(
        "/api/xmp/metadata",
        json={
            "paths": [str(img1)],
            "tags": ["alps_peak", "vacation"],
        },
    )
    assert r_post.status_code == 200
    assert r_post.json()["updated"] == 1
    assert r_post.json()["can_undo"] is True

    updated_tags = read_xmp_tags(str(img1), use_cache=False)
    assert updated_tags == ["alps_peak", "vacation"]
    # Rating & darktable namespace preserved
    assert read_xmp_metadata(str(img1))["rating"] == 4
    assert "darktable:operation" in sidecar.read_text(encoding="utf-8")

    # Mirrored immediately to library.db
    lib_q = client.get("/api/library/query").json()
    assert lib_q["items"][0]["xmp_tags"] == ["alps_peak", "vacation"]

    # Ctrl+Z Undo restores original AI tags
    r_undo = client.post("/api/actions/undo")
    assert r_undo.status_code == 200
    restored_tags = read_xmp_tags(str(img1), use_cache=False)
    assert "dupfinder|ai|object|bottle" in restored_tags
    assert "dupfinder|ai|scene|mountain" in restored_tags


def test_multi_photo_batch_add_and_remove_ai_tags_preserves_titles(tmp_path: Path, monkeypatch) -> None:
    photos = tmp_path / "batch_photos"
    photos.mkdir()
    img1 = _make_jpeg(photos / "p1.jpg")
    img2 = _make_jpeg(photos / "p2.jpg")

    client, _store = _setup_client(tmp_path, monkeypatch, photos, [img1, img2])

    # Give each photo its own title + shared wrong AI tag + unique tag
    client.post("/api/xmp/metadata", json={"paths": [str(img1)], "title": "Sunrise", "tags": ["dupfinder|ai|object|hammer", "lake"]})
    client.post("/api/xmp/metadata", json={"paths": [str(img2)], "title": "Sunset", "tags": ["dupfinder|ai|object|hammer", "forest"]})

    # Batch remove AI tag 'hammer' and add 'nature' without touching titles
    r_batch = client.post(
        "/api/xmp/metadata",
        json={
            "paths": [str(img1), str(img2)],
            "remove_tags": ["dupfinder|ai|object|hammer"],
            "add_tags": ["nature"],
        },
    )
    assert r_batch.status_code == 200
    assert r_batch.json()["updated"] == 2

    assert read_xmp_tags(str(img1), use_cache=False) == ["lake", "nature"]
    assert read_xmp_tags(str(img2), use_cache=False) == ["forest", "nature"]
    assert read_xmp_metadata(str(img1))["title"] == "Sunrise"
    assert read_xmp_metadata(str(img2))["title"] == "Sunset"
