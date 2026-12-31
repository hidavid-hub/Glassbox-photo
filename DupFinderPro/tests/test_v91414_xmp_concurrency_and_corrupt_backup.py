"""v9.14.14: XMP per-path write lock concurrency, corrupt-XMP .bak recovery, and dual-sidecar tests."""

from __future__ import annotations

import threading
from pathlib import Path

from backend.xmp_writer import (
    find_all_existing_xmp_sidecars,
    read_xmp_metadata,
    read_xmp_tags,
    write_xmp_metadata,
    write_xmp_tags_atomic,
)


def test_concurrent_xmp_writes_on_same_photo_preserve_all_updates(tmp_path: Path) -> None:
    """Concurrent rating, label, title, and tag writes to the same XMP must not lose updates."""
    raw_file = tmp_path / "DSC0300.ARW"
    raw_file.write_bytes(b"II*\x00" + b"\x00" * 64)

    errors: list[Exception] = []

    def _run(fn) -> None:
        try:
            fn()
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [
        threading.Thread(target=_run, args=(lambda: write_xmp_metadata(str(raw_file), rating=5),)),
        threading.Thread(target=_run, args=(lambda: write_xmp_metadata(str(raw_file), label="Green"),)),
        threading.Thread(target=_run, args=(lambda: write_xmp_metadata(str(raw_file), title="Alps 2026"),)),
        threading.Thread(target=_run, args=(lambda: write_xmp_tags_atomic(str(raw_file), ["TagA"]),)),
        threading.Thread(target=_run, args=(lambda: write_xmp_tags_atomic(str(raw_file), ["TagB"]),)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15.0)
        assert not t.is_alive()

    assert errors == []
    meta = read_xmp_metadata(str(raw_file))
    assert meta["rating"] == 5
    assert meta["label"] == "Green"
    assert meta["title"] == "Alps 2026"
    tags = read_xmp_tags(str(raw_file), use_cache=False)
    assert "TagA" in tags and "TagB" in tags


def test_corrupt_existing_xmp_is_backed_up_before_clean_rebuild(tmp_path: Path) -> None:
    """Overwriting a broken/truncated .xmp must save a .xmp.bak.<ts> copy and succeed cleanly."""
    raw_file = tmp_path / "DSC0301.ARW"
    raw_file.write_bytes(b"II*\x00" + b"\x00" * 64)
    xmp_file = tmp_path / "DSC0301.ARW.xmp"
    broken_bytes = b"<x:xmpmeta><rdf:RDF><broken-unclosed-tag"
    xmp_file.write_bytes(broken_bytes)

    res = write_xmp_metadata(str(raw_file), rating=4, label="Blue", tags=["Recovered"])
    assert res["rating"] == 4
    assert res["label"] == "Blue"
    assert "backup_path" in res
    bak = Path(res["backup_path"])
    assert bak.is_file()
    assert bak.read_bytes() == broken_bytes

    re_read = read_xmp_metadata(str(raw_file))
    assert re_read["rating"] == 4
    assert re_read["label"] == "Blue"
    assert "Recovered" in read_xmp_tags(str(raw_file), use_cache=False)


def test_dual_sidecar_detection_prefers_configured_naming_and_reports_alternate(tmp_path: Path) -> None:
    """When both DSC0302.ARW.xmp and DSC0302.xmp exist, find_all_existing_xmp_sidecars reports both cleanly."""
    raw_file = tmp_path / "DSC0302.ARW"
    raw_file.write_bytes(b"II*\x00" + b"\x00" * 64)
    dt_xmp = tmp_path / "DSC0302.ARW.xmp"
    lr_xmp = tmp_path / "DSC0302.xmp"
    dt_xmp.write_text('<x:xmpmeta xmlns:x="adobe:ns:meta/"/>', encoding="utf-8")
    lr_xmp.write_text('<x:xmpmeta xmlns:x="adobe:ns:meta/"/>', encoding="utf-8")

    found_dt = find_all_existing_xmp_sidecars(str(raw_file), preferred_naming="filename")
    assert len(found_dt) == 2
    assert Path(found_dt[0]).name == "DSC0302.ARW.xmp"
    assert Path(found_dt[1]).name == "DSC0302.xmp"

    res = write_xmp_metadata(str(raw_file), rating=3, naming="filename")
    assert Path(res["sidecar_path"]).name == "DSC0302.ARW.xmp"
    assert len(res.get("alternate_sidecars", [])) == 1
    assert Path(res["alternate_sidecars"][0]).name == "DSC0302.xmp"
