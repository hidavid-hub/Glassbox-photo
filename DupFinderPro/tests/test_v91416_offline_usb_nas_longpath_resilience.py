"""v9.14.16: Mid-sync USB/NAS offline disconnect resilience and UNC/Win long-path tests."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image

from backend.library_store import LibraryStore
from backend.library_sync import LibrarySyncWorker
from utils.helpers import strip_win_long_path


def test_strip_win_long_path_handles_local_and_unc_nas_paths() -> None:
    """strip_win_long_path must cleanly restore both local drive paths and SMB/NAS UNC paths."""
    assert strip_win_long_path(r"\\?\C:\Photos\2026\DSC0001.ARW") == r"C:\Photos\2026\DSC0001.ARW"
    assert (
        strip_win_long_path(r"\\?\UNC\nas-box\photo_archive\2026\DSC0001.ARW")
        == r"\\nas-box\photo_archive\2026\DSC0001.ARW"
    )
    assert (
        strip_win_long_path(r"\\?\unc\nas-box\share\a.jpg")
        == r"\\nas-box\share\a.jpg"
    )
    assert strip_win_long_path("/mnt/nas/photos/a.arw") == "/mnt/nas/photos/a.arw"


def test_mid_sync_usb_disconnect_preserves_indexed_items_and_marks_offline(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """If an external USB/NAS drive disconnects mid-sync, existing indexed rows must NOT be pruned."""
    usb_root = tmp_path / "usb_archive"
    sub_a = usb_root / "2026_01"
    sub_b = usb_root / "2026_02"
    sub_a.mkdir(parents=True)
    sub_b.mkdir(parents=True)

    img_a = sub_a / "DSC0001.JPG"
    img_b = sub_b / "DSC0002.JPG"
    Image.new("RGB", (32, 32), (10, 90, 180)).save(img_a, format="JPEG")
    Image.new("RGB", (32, 32), (180, 90, 10)).save(img_b, format="JPEG")

    store = LibraryStore(tmp_path / "library.db")
    root = store.add_root(str(usb_root))
    worker = LibrarySyncWorker(store=store)

    # 1) Initial healthy sync indexes both photos
    s1 = worker.sync(root_id=int(root["id"]), compute_clip=False)
    assert s1["added"] == 2
    assert store.query_items(limit=20, include_offline=True)["total"] == 2

    # 2) Simulate sudden USB unplug midway through second sync (scandir fails on sub_b & root disappears)
    real_scandir = os.scandir
    real_isdir = os.path.isdir
    unplugged = {"flag": False}

    def _flaky_scandir(path: str):
        if os.path.basename(str(path)) == "2026_02":
            unplugged["flag"] = True
            raise OSError("Device disconnected")
        return real_scandir(path)

    def _flaky_isdir(path: str) -> bool:
        if unplugged["flag"] and os.path.normcase(os.path.normpath(str(path))) == os.path.normcase(
            os.path.normpath(str(usb_root))
        ):
            return False
        return real_isdir(path)

    monkeypatch.setattr("backend.library_sync.os.scandir", _flaky_scandir)
    monkeypatch.setattr("backend.library_sync.os.path.isdir", _flaky_isdir)

    s2 = worker.sync(root_id=int(root["id"]), compute_clip=False)
    assert s2["offline_roots"] == 1
    assert s2["removed"] == 0

    # Both photos MUST still be preserved in library.db as offline (not deleted!)
    res = store.query_items(limit=20, include_offline=True)
    assert res["total"] == 2
    assert all(it["is_offline"] is True for it in res["items"])
