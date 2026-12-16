"""EXIF / RAW / XMP / Long-Path Corrupt-Media Fuzzing Test Suite (v9.5.0).

Ensures a single corrupt, 0-byte, truncated, malformed-EXIF, NaN-GPS, XXE-poisoned,
or >260-char-path file can NEVER crash or abort a 100k+ LibrarySync or metadata pipeline.
"""

from __future__ import annotations

import os
import struct
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from backend.library_store import LibraryStore
from backend.library_sync import (
    LibrarySyncWorker,
    _extract_basic_image_meta,
    _parse_exif_timestamp,
)
from backend.quality_utils import compute_image_quality, extract_exif_summary
from utils.helpers import win_long_path
from backend.xmp_writer import (
    read_xmp_metadata,
    read_xmp_tags,
    write_xmp_metadata,
)


def _make_valid_jpg(path: Path, color: tuple[int, int, int] = (40, 120, 200)) -> Path:
    img = Image.new("RGB", (64, 48), color=color)
    img.save(path, format="JPEG", quality=85)
    return path


def test_zero_byte_and_truncated_media_never_crash_sync(tmp_path: Path) -> None:
    """0-byte files, truncated JPEGs, fake RAWs, and random garbage must not abort LibrarySync."""
    root = tmp_path / "fuzz_archive"
    root.mkdir()

    # 1. Valid control photo
    good = _make_valid_jpg(root / "01_valid.jpg")

    # 2. 0-byte files
    (root / "02_empty.jpg").write_bytes(b"")
    (root / "03_empty.png").write_bytes(b"")
    (root / "04_empty.arw").write_bytes(b"")
    (root / "02_empty.jpg.xmp").write_bytes(b"")

    # 3. Truncated JPEG (valid SOI + partial APP1/DQT cut off mid-stream)
    valid_bytes = good.read_bytes()
    (root / "05_trunc_header.jpg").write_bytes(valid_bytes[:24])
    (root / "06_trunc_body.jpg").write_bytes(valid_bytes[: max(40, len(valid_bytes) // 2)])

    # 4. Random non-image bytes with photo extensions
    (root / "07_garbage.jpg").write_bytes(b"\x00\x01\x02NOT_A_JPEG_HEADER\xff\xfe" * 16)
    (root / "08_fake_cr2.cr2").write_bytes(b"II*\x00\xff\xff\xff\xff" + b"\xab" * 64)

    # 5. JPEG with corrupt APP1 EXIF segment
    corrupt_app1 = b"\xff\xd8\xff\xe1" + struct.pack(">H", 18) + b"Exif\x00\x00II*\x00\xff\xff\xff\xff\xff\xff" + b"\xff\xd9"
    (root / "09_corrupt_exif.jpg").write_bytes(corrupt_app1)

    store = LibraryStore(db_path=tmp_path / "library.db")
    store.add_root(str(root), label="FuzzRoot")
    worker = LibrarySyncWorker(store=store)

    summary = worker.sync()
    assert summary["cancelled"] is False
    # All image files discovered (valid + corrupt) are handled gracefully without raising
    assert summary["added"] >= 1

    res = store.query_items(limit=50)
    paths = {os.path.basename(it["path"]) for it in res["items"]}
    assert "01_valid.jpg" in paths
    valid_item = next(it for it in res["items"] if os.path.basename(it["path"]) == "01_valid.jpg")
    assert valid_item["width"] == 64
    assert valid_item["height"] == 48

    # Quality & EXIF analyzers must also degrade cleanly on corrupt/0-byte JPEGs
    for bad_name in ("02_empty.jpg", "05_trunc_header.jpg", "07_garbage.jpg", "09_corrupt_exif.jpg"):
        bad_p = str(root / bad_name)
        q = compute_image_quality(bad_p)
        assert isinstance(q, dict)
        ex = extract_exif_summary(bad_p)
        assert isinstance(ex, dict)


@pytest.mark.parametrize(
    "raw_dt",
    [
        None,
        "",
        "0000:00:00 00:00:00",
        "9999:99:99 99:99:99",
        "not-a-timestamp",
        "2024:13:45 25:61:99",
        123456789,
        b"\x00\xff\xfe",
    ],
)
def test_malformed_exif_timestamps_return_none(raw_dt) -> None:
    assert _parse_exif_timestamp(raw_dt) is None


@pytest.mark.parametrize(
    "bad_lat,bad_lon",
    [
        (float("nan"), 13.4),
        (52.5, float("nan")),
        (float("inf"), 13.4),
        (52.5, float("-inf")),
        (95.0, 13.4),
        (-91.5, 13.4),
        (52.5, 181.0),
        (52.5, -180.5),
    ],
)
def test_nan_and_out_of_bounds_gps_are_sanitized(tmp_path: Path, bad_lat: float, bad_lon: float) -> None:
    jpg = _make_valid_jpg(tmp_path / "gps_bad.jpg")
    with patch("backend.library_sync._extract_gps_from_img", return_value=(bad_lat, bad_lon, None)):
        meta = _extract_basic_image_meta(str(jpg))
    assert meta["lat"] is None
    assert meta["lon"] is None
    assert meta["place_tag"] == ""


def test_corrupt_and_xxe_xmp_sidecars_handled_safely(tmp_path: Path) -> None:
    """Malformed XML, binary garbage, and XXE payloads must never crash reads or compromise security."""
    img_corrupt = _make_valid_jpg(tmp_path / "corrupt_xmp.jpg")
    (tmp_path / "corrupt_xmp.jpg.xmp").write_bytes(b"<x:xmpmeta><unclosed\x00\xffgarbage")

    assert read_xmp_tags(str(img_corrupt)) == []
    m_corrupt = read_xmp_metadata(str(img_corrupt))
    assert m_corrupt["rating"] is None
    assert m_corrupt["label"] == ""

    # XXE injection attempt in sidecar
    img_xxe = _make_valid_jpg(tmp_path / "xxe_attack.jpg")
    xxe_payload = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>&xxe;</dc:title></rdf:Description>'
        b"</rdf:RDF></x:xmpmeta>"
    )
    (tmp_path / "xxe_attack.jpg.xmp").write_bytes(xxe_payload)

    # Reads & writes must reject XXE safely (fail-closed) without parsing DOCTYPE/ENTITY
    assert read_xmp_tags(str(img_xxe)) == []
    with pytest.raises(ValueError, match="DOCTYPE|ENTITY"):
        read_xmp_metadata(str(img_xxe))
    with pytest.raises(ValueError, match="DOCTYPE|ENTITY"):
        write_xmp_metadata(str(img_xxe), rating=5)

    # LibrarySync over folder with corrupt + XXE XMPs must succeed cleanly
    store = LibraryStore(db_path=tmp_path / "library.db")
    store.add_root(str(tmp_path), label="XmpFuzz")
    summary = LibrarySyncWorker(store=store).sync()
    assert summary["added"] == 2
    assert summary["cancelled"] is False


def test_windows_long_path_over_260_chars_sync_and_xmp(tmp_path: Path) -> None:
    """Paths exceeding Windows MAX_PATH (260 chars) must sync and store canonical keys without \\\\?\\ prefix."""
    deep = tmp_path
    # Build nested folders pushing total path length comfortably over 275 characters
    for idx in range(7):
        deep = deep / f"archive_nested_folder_segment_{idx:02d}_abcdefghijklmnopqrstuvwxyz"
    os.makedirs(win_long_path(str(deep)), exist_ok=True)

    long_img_path = str(deep / "IMG_long_path_fuzz_test_0001.jpg")
    assert len(long_img_path) > 260, f"Expected >260 chars, got {len(long_img_path)}"

    img = Image.new("RGB", (48, 36), color=(180, 90, 30))
    with open(win_long_path(long_img_path), "wb") as f:
        img.save(f, format="JPEG", quality=85)

    # Write & read XMP sidecar over >260-char path
    write_xmp_metadata(long_img_path, rating=4, label="Green", title="Long Path OK")
    meta = read_xmp_metadata(long_img_path)
    assert meta["rating"] == 4
    assert meta["label"] == "Green"
    assert meta["title"] == "Long Path OK"

    # Sync into LibraryStore and verify canonical_path has NO \\?\ prefix
    store = LibraryStore(db_path=tmp_path / "long_library.db")
    store.add_root(str(tmp_path), label="LongRoot")
    summary = LibrarySyncWorker(store=store).sync()
    assert summary["added"] >= 1

    res = store.query_items(min_rating=4, limit=10)
    assert res["total"] == 1
    stored_path = res["items"][0]["path"]
    assert not stored_path.startswith("\\\\?\\")
    assert stored_path.endswith("IMG_long_path_fuzz_test_0001.jpg")
    assert res["items"][0]["xmp_label"] == "Green"
    assert res["items"][0]["xmp_title"] == "Long Path OK"

    # Periodic WAL checkpoint helper works cleanly
    ck = store.checkpoint_wal("PASSIVE")
    assert isinstance(ck, tuple) and len(ck) == 3
