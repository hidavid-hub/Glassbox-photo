"""v9.14.7: RAW+JPEG extension casing, paired XMP sidecar rename/undo, and RAW/EXIF/XMP fuzz tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.commands import _resolve_date_subdir
from backend.library_store import LibraryStore
from backend.raw_jpeg_pairing import find_paired_jpeg_on_disk, find_paired_raw_on_disk
from backend.xmp_writer import read_xmp_metadata, read_xmp_tags, write_xmp_metadata
from utils.image_io import open_image_header_safe, open_image_safe
from web_api.server import AppContext, create_app


def _make_jpeg(path: Path) -> None:
    img = Image.new("RGB", (32, 24), (80, 120, 160))
    img.save(path, format="JPEG", quality=85)


def test_paired_disk_discovery_preserves_exact_extension_casing(tmp_path: Path) -> None:
    """find_paired_jpeg_on_disk and find_paired_raw_on_disk must preserve uppercase .JPG/.ARW on disk."""
    raw_file = tmp_path / "DSC0001.ARW"
    jpg_file = tmp_path / "DSC0001.JPG"
    raw_file.write_bytes(b"II*\x00" + b"\x00" * 64)
    _make_jpeg(jpg_file)

    found_jpg = find_paired_jpeg_on_disk(str(raw_file))
    assert found_jpg is not None
    assert os.path.basename(found_jpg) == "DSC0001.JPG"

    found_raw = find_paired_raw_on_disk(str(jpg_file))
    assert found_raw is not None
    assert os.path.basename(found_raw) == "DSC0001.ARW"


def test_paired_raw_jpeg_batch_rename_preserves_casing_sidecars_and_undo(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Batch renaming a paired RAW keeps .JPG/.ARW casing, moves all .xmp sidecars, and undoes cleanly."""
    photo_dir = tmp_path / "shoot"
    photo_dir.mkdir()

    raw_file = photo_dir / "DSC0001.ARW"
    jpg_file = photo_dir / "DSC0001.JPG"
    raw_file.write_bytes(b"II*\x00" + b"\x00" * 128)
    _make_jpeg(jpg_file)

    # Create darktable RAW sidecar, darktable duplicate sidecar, darktable JPG sidecar, and Adobe stem sidecar
    sc_raw = photo_dir / "DSC0001.ARW.xmp"
    sc_raw_dup = photo_dir / "DSC0001_01.ARW.xmp"
    sc_jpg = photo_dir / "DSC0001.JPG.xmp"
    sc_stem = photo_dir / "DSC0001.xmp"
    for sc in (sc_raw, sc_raw_dup, sc_jpg, sc_stem):
        sc.write_text("<x:xmpmeta xmlns:x='adobe:ns:meta/'/>", encoding="utf-8")

    # Symmetric pair where we trigger rename from the JPEG side
    raw2 = photo_dir / "DSC0002.ARW"
    jpg2 = photo_dir / "DSC0002.JPG"
    raw2.write_bytes(b"II*\x00" + b"\x00" * 128)
    _make_jpeg(jpg2)

    store = LibraryStore(tmp_path / "library.db")
    store.add_root(str(photo_dir))
    monkeypatch.setattr(AppContext, "get_library_store", lambda self: store)

    app = create_app(initial_folders=[str(photo_dir)])
    client = TestClient(app)

    # Enable RAW+JPEG pairing
    s_res = client.patch("/api/settings", json={"pair_raw_jpeg": True})
    assert s_res.status_code == 200

    # Preview renaming DSC0001.ARW + DSC0002.JPG
    prev = client.post(
        "/api/actions/batch-rename/preview",
        json={
            "paths": [str(raw_file), str(jpg2)],
            "template": "Trip_{Seq:03}_{Orig}",
            "start_seq": 1,
        },
    )
    assert prev.status_code == 200
    prev_data = prev.json()
    new_names = {it["new_name"] for it in prev_data["items"]}
    assert "Trip_001_DSC0001.ARW" in new_names
    assert "Trip_001_DSC0001.JPG" in new_names
    assert "Trip_002_DSC0002.JPG" in new_names
    assert "Trip_002_DSC0002.ARW" in new_names

    # Apply rename
    apply_res = client.post(
        "/api/actions/batch-rename/apply",
        json={
            "paths": [str(raw_file), str(jpg2)],
            "template": "Trip_{Seq:03}_{Orig}",
            "start_seq": 1,
        },
    )
    assert apply_res.status_code == 200
    assert apply_res.json()["renamed"] == 4

    # Verify exact on-disk filenames (case-sensitive check via os.listdir)
    actual_after = set(os.listdir(photo_dir))
    assert {
        "Trip_001_DSC0001.ARW",
        "Trip_001_DSC0001.JPG",
        "Trip_001_DSC0001.ARW.xmp",
        "Trip_001_DSC0001_01.ARW.xmp",
        "Trip_001_DSC0001.JPG.xmp",
        "Trip_001_DSC0001.xmp",
        "Trip_002_DSC0002.JPG",
        "Trip_002_DSC0002.ARW",
    }.issubset(actual_after)

    # Undo rename and confirm every photo + sidecar is restored with exact casing
    undo_res = client.post("/api/actions/undo")
    assert undo_res.status_code == 200
    actual_undone = set(os.listdir(photo_dir))
    assert {
        "DSC0001.ARW",
        "DSC0001.JPG",
        "DSC0001.ARW.xmp",
        "DSC0001_01.ARW.xmp",
        "DSC0001.JPG.xmp",
        "DSC0001.xmp",
        "DSC0002.ARW",
        "DSC0002.JPG",
    } == actual_undone


def test_malformed_raw_exif_and_xmp_fuzz_resilience(tmp_path: Path) -> None:
    """Truncated/garbage RAW files and malformed/XXE XMP sidecars must never cause unhandled crashes."""
    # 1) Malformed RAW / image payloads
    raw_samples = [
        ("empty.arw", b""),
        ("garbage.cr3", b"\x00\xff\xfeNOT_A_RAW_FILE" * 10),
        ("trunc_tiff.nef", b"II*\x00\x08\x00\x00\x00\x01\x00"),
        ("trunc_jpg.jpg", b"\xff\xd8\xff\xe1\x00\x10Exif\x00\x00II*\x00"),
    ]
    for fname, payload in raw_samples:
        fpath = tmp_path / fname
        fpath.write_bytes(payload)
        # _resolve_date_subdir must fall back to mtime without raising
        subdir = _resolve_date_subdir(str(fpath))
        assert isinstance(subdir, str) and len(subdir) > 0
        # open_image_safe / open_image_header_safe should raise clean OSError/ValueError or yield safely
        for opener in (open_image_safe, open_image_header_safe):
            try:
                with opener(str(fpath)):
                    pass
            except Exception as exc:
                assert not isinstance(exc, (ZeroDivisionError, SystemError, MemoryError))

    # 2) Malformed & XXE XMP sidecars
    img_path = tmp_path / "photo.jpg"
    _make_jpeg(img_path)
    xmp_path = tmp_path / "photo.jpg.xmp"

    malformed_xmp_payloads = [
        b"",
        b"\xff\xfe\x00\x00invalid utf8\x80\x81",
        b"<x:xmpmeta><rdf:RDF><unclosed",
        (
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:xmp="http://ns.adobe.com/xap/1.0/">'
            b'<rdf:Description xmp:Rating="NaN" xmp:Label="UnknownColor"/>'
            b"</rdf:RDF></x:xmpmeta>"
        ),
    ]
    for payload in malformed_xmp_payloads:
        xmp_path.write_bytes(payload)
        meta = read_xmp_metadata(str(img_path))
        assert isinstance(meta, dict)
        tags = read_xmp_tags(str(img_path), use_cache=False)
        assert isinstance(tags, list)

    # XXE payloads must be explicitly rejected with ValueError
    xxe_payload = (
        b'<?xml version="1.0"?>'
        b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description>&xxe;</rdf:Description></rdf:RDF></x:xmpmeta>'
    )
    xmp_path.write_bytes(xxe_payload)
    with pytest.raises(ValueError, match="DOCTYPE|ENTITY"):
        read_xmp_metadata(str(img_path))

    # Verify writing valid XMP over a clean path still succeeds after fuzzing
    xmp_path.unlink(missing_ok=True)
    res = write_xmp_metadata(str(img_path), rating=4, label="Green", tags=["Sony", "Landscape"])
    assert res["rating"] == 4
    assert res["label"] == "Green"
    re_read = read_xmp_metadata(str(img_path))
    assert re_read["rating"] == 4
    assert re_read["label"] == "Green"
    re_tags = read_xmp_tags(str(img_path), use_cache=False)
    assert "Sony" in re_tags and "Landscape" in re_tags
