"""v9.14.15: LibrarySyncWorker external XMP sidecar create, edit, and delete live-drift tests."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image

from backend.library_store import LibraryStore
from backend.library_sync import LibrarySyncWorker
from backend.xmp_writer import write_xmp_metadata


def test_library_sync_detects_external_xmp_create_edit_and_delete(tmp_path: Path) -> None:
    """LibrarySyncWorker must detect new, modified, and deleted external .xmp sidecars without force_reindex."""
    photo_dir = tmp_path / "shoot"
    photo_dir.mkdir()
    img_path = photo_dir / "DSC0400.JPG"
    Image.new("RGB", (64, 48), (40, 120, 180)).save(img_path, format="JPEG", quality=85)

    store = LibraryStore(tmp_path / "library.db")
    root = store.add_root(str(photo_dir))
    worker = LibrarySyncWorker(store=store)

    # 1) Initial sync: no XMP sidecar yet
    s1 = worker.sync(root_id=int(root["id"]), compute_clip=False)
    assert s1["added"] == 1
    assert s1["xmp_refreshed"] == 0
    item1 = store.query_items(limit=10)["items"][0]
    assert item1["xmp_rating"] is None
    assert item1["xmp_label"] == ""

    # 2) External tool (e.g. darktable) creates DSC0400.JPG.xmp with rating=4, label=Green
    write_xmp_metadata(str(img_path), rating=4, label="Green", tags=["Sony", "Alps"])
    xmp_file = photo_dir / "DSC0400.JPG.xmp"
    assert xmp_file.is_file()

    s2 = worker.sync(root_id=int(root["id"]), compute_clip=False)
    assert s2["updated"] == 1
    assert s2["xmp_refreshed"] == 1
    item2 = store.query_items(limit=10)["items"][0]
    assert item2["xmp_rating"] == 4
    assert item2["xmp_label"] == "Green"
    assert "Sony" in item2["xmp_tags"]

    # 3) Unchanged sync -> skipped (0 xmp_refreshed)
    s3 = worker.sync(root_id=int(root["id"]), compute_clip=False)
    assert s3["skipped"] == 1
    assert s3["xmp_refreshed"] == 0

    # 4) External edit bumps rating to 5 & label to Red (even a tiny sub-millisecond mtime change)
    prev_mtime = xmp_file.stat().st_mtime
    write_xmp_metadata(str(img_path), rating=5, label="Red", tags=["Best"])
    os.utime(xmp_file, (prev_mtime + 0.0005, prev_mtime + 0.0005))

    s4 = worker.sync(root_id=int(root["id"]), compute_clip=False)
    assert s4["updated"] == 1
    assert s4["xmp_refreshed"] == 1
    item4 = store.query_items(limit=10)["items"][0]
    assert item4["xmp_rating"] == 5
    assert item4["xmp_label"] == "Red"
    assert item4["xmp_tags"] == ["Best"]

    # 5) External deletion of XMP sidecar -> cleared cleanly on next sync
    xmp_file.unlink()
    s5 = worker.sync(root_id=int(root["id"]), compute_clip=False)
    assert s5["updated"] == 1
    assert s5["xmp_refreshed"] == 1
    item5 = store.query_items(limit=10)["items"][0]
    assert item5["xmp_rating"] is None
    assert item5["xmp_label"] == ""
    assert item5["xmp_tags"] == []
