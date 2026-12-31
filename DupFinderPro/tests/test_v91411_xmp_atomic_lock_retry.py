"""v9.14.11: Atomic XMP writes with Windows lock-retry backoff and stale temp cleanup tests."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from PIL import Image

from backend import xmp_writer
from backend.xmp_writer import (
    cleanup_stale_xmp_temps,
    read_xmp_metadata,
    read_xmp_tags,
    write_xmp_metadata,
    write_xmp_tags_atomic,
)


def _make_jpeg(path: Path) -> None:
    Image.new("RGB", (24, 24), (50, 90, 140)).save(path, format="JPEG", quality=85)


def test_atomic_xmp_write_retries_transient_lock_and_succeeds(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Transient PermissionError/WinError 32 on os.replace must retry and succeed without leaving .tmp files."""
    img = tmp_path / "DSC0001.ARW"
    img.write_bytes(b"II*\x00" + b"\x00" * 64)

    real_replace = os.replace
    calls = {"n": 0}

    def _flaky_replace(src: str, dst: str) -> None:
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError(13, "Sharing violation (simulated lock)")
        real_replace(src, dst)

    monkeypatch.setattr(xmp_writer.os, "replace", _flaky_replace)
    monkeypatch.setattr(xmp_writer.time, "sleep", lambda _sec: None)

    res = write_xmp_metadata(str(img), rating=5, label="Green", tags=["Sony", "Nature"])
    assert res["rating"] == 5
    assert res["label"] == "Green"
    assert calls["n"] == 3

    # Verify content persisted and zero .tmp files remain
    meta = read_xmp_metadata(str(img))
    assert meta["rating"] == 5
    assert meta["label"] == "Green"
    assert "Sony" in read_xmp_tags(str(img), use_cache=False)
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_xmp_write_cleans_temp_file_when_lock_persists(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """If os.replace remains locked after all retries, the .tmp file must be cleaned up and error re-raised."""
    img = tmp_path / "DSC0002.JPG"
    _make_jpeg(img)

    def _always_locked(_src: str, _dst: str) -> None:
        raise PermissionError(13, "Persistent lock")

    monkeypatch.setattr(xmp_writer.os, "replace", _always_locked)
    monkeypatch.setattr(xmp_writer.time, "sleep", lambda _sec: None)

    with pytest.raises(PermissionError, match="Persistent lock"):
        write_xmp_tags_atomic(str(img), ["Travel"])

    # No orphaned .tmp files left behind
    assert list(tmp_path.glob("*.tmp")) == []


def test_cleanup_stale_xmp_temps_only_removes_old_xmp_tmp_files(tmp_path: Path) -> None:
    """cleanup_stale_xmp_temps must remove only old *.xmp.<8hex>.tmp files and keep fresh/real files."""
    real_xmp = tmp_path / "DSC0003.ARW.xmp"
    stale_tmp = tmp_path / "DSC0003.ARW.xmp.deadbeef.tmp"
    fresh_tmp = tmp_path / "DSC0003.ARW.xmp.cafebabe.tmp"
    unrelated_tmp = tmp_path / "notes.tmp"

    for p in (real_xmp, stale_tmp, fresh_tmp, unrelated_tmp):
        p.write_text("data", encoding="utf-8")

    old_ts = time.time() - 7200.0
    os.utime(stale_tmp, (old_ts, old_ts))
    os.utime(unrelated_tmp, (old_ts, old_ts))

    removed = cleanup_stale_xmp_temps(str(tmp_path), max_age_sec=3600.0)
    assert removed == 1
    assert not stale_tmp.exists()
    assert real_xmp.exists()
    assert fresh_tmp.exists()
    assert unrelated_tmp.exists()
