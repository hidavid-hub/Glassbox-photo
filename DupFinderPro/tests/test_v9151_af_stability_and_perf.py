"""v9.15.1 Sony AF-Point Stability, Edge-Cases & Performance Tests."""

from __future__ import annotations

import struct
import time
from pathlib import Path

import pytest

from backend.af_points import (
    clear_af_points_cache,
    extract_af_points,
    get_af_points_cache_stats,
    transform_normalized_box,
)


def _pack_ifd(entries: list[tuple[int, int, int, bytes]], endian: str = "<", base_offset: int = 0) -> bytes:
    """Packs a TIFF IFD with out-of-line data appended right after the IFD."""
    entries_sorted = sorted(entries, key=lambda e: e[0])
    ifd_size = 2 + len(entries_sorted) * 12 + 4
    data_off = base_offset + ifd_size
    out = bytearray()
    out += struct.pack(endian + "H", len(entries_sorted))
    extra = bytearray()
    for tag, ftype, count, raw in entries_sorted:
        if len(raw) <= 4:
            padded = raw + b"\x00" * (4 - len(raw))
            out += struct.pack(endian + "HHI", tag, ftype, count) + padded
        else:
            out += struct.pack(endian + "HHII", tag, ftype, count, data_off + len(extra))
            extra += raw
            if len(extra) % 2:
                extra += b"\x00"
    out += struct.pack(endian + "I", 0)
    out += extra
    return bytes(out)


def _build_sony_arw(
    *,
    orientation: int = 1,
    focus_loc: tuple[int, int, int, int] = (6000, 4000, 3000, 2000),
    focus_mode: int = 3,
    af_area_mode: int = 9,
    frame_size_v2: tuple[int, int] | None = None,
    relative_mn_offsets: bool = False,
    endian: str = "<",
) -> bytes:
    bom = b"II" if endian == "<" else b"MM"
    # Layout:
    # 0..8: TIFF header (ifd0 at 8)
    # Build MakerNote IFD first once we know its offset
    mn_entries: list[tuple[int, int, int, bytes]] = [
        (0x201B, 3, 1, struct.pack(endian + "H", focus_mode)),
        (0x201C, 3, 1, struct.pack(endian + "H", af_area_mode)),
        (0x2027, 3, 4, struct.pack(endian + "4H", *focus_loc)),
    ]
    if frame_size_v2 is not None:
        mn_entries.append((0x202A, 3, 2, struct.pack(endian + "2H", *frame_size_v2)))

    # Place IFD0 at 8, ExifIFD at 256, MakerNote at 512
    mn_offset = 512
    mn_prefix = b"SONY DSC \x00\x00\x00"
    mn_ifd_base = 12 if relative_mn_offsets else (mn_offset + 12)
    mn_bytes = mn_prefix + _pack_ifd(mn_entries, endian=endian, base_offset=mn_ifd_base)

    exif_entries = [
        (0x927C, 7, len(mn_bytes), b""),  # placeholder handled manually below
    ]
    # Build ExifIFD manually pointing MakerNote to mn_offset
    exif_ifd = (
        struct.pack(endian + "H", 1)
        + struct.pack(endian + "HHII", 0x927C, 7, len(mn_bytes), mn_offset)
        + struct.pack(endian + "I", 0)
    )

    make_raw = b"SONY\x00"
    model_raw = b"ILCE-7M4\x00"
    # IFD0 at offset 8
    ifd0_entries = [
        (0x010F, 2, len(make_raw), make_raw),
        (0x0110, 2, len(model_raw), model_raw),
        (0x0112, 3, 1, struct.pack(endian + "H", orientation)),
        (0x8769, 4, 1, struct.pack(endian + "I", 256)),
    ]
    ifd0 = _pack_ifd(ifd0_entries, endian=endian, base_offset=8)

    buf = bytearray(mn_offset + len(mn_bytes) + 64)
    buf[0:8] = bom + struct.pack(endian + "HI", 42, 8)
    buf[8 : 8 + len(ifd0)] = ifd0
    buf[256 : 256 + len(exif_ifd)] = exif_ifd
    buf[mn_offset : mn_offset + len(mn_bytes)] = mn_bytes
    return bytes(buf)


@pytest.mark.parametrize("orientation", [1, 2, 3, 4, 5, 6, 7, 8])
def test_all_eight_exif_orientations_stay_bounded_and_valid(orientation: int):
    x, y, w, h = transform_normalized_box(0.2, 0.3, 0.1, 0.05, orientation)
    assert 0.0 <= x <= 1.0
    assert 0.0 <= y <= 1.0
    assert 0.0 < w <= 1.0
    assert 0.0 < h <= 1.0
    assert x + w <= 1.0001
    assert y + h <= 1.0001
    if orientation in (5, 6, 7, 8):
        # 90-degree rotations swap width & height
        assert abs(w - 0.05) < 0.001
        assert abs(h - 0.10) < 0.001
    else:
        assert abs(w - 0.10) < 0.001
        assert abs(h - 0.05) < 0.001


def test_sony_mf_zero_zero_sentinel_does_not_emit_bogus_box(tmp_path: Path):
    clear_af_points_cache()
    arw = tmp_path / "mf_shot.arw"
    arw.write_bytes(_build_sony_arw(focus_loc=(6000, 4000, 0, 0), focus_mode=0))
    res = extract_af_points(str(arw))
    assert res["af_camera_brand"] == "sony"
    assert res["af_points"] == []
    assert "Manual" in (res["af_mode"] or "")


def test_sony_apsc_crop_and_v2_focus_frame_size(tmp_path: Path):
    clear_af_points_cache()
    arw = tmp_path / "apsc_crop.arw"
    arw.write_bytes(
        _build_sony_arw(
            orientation=6,
            focus_loc=(4608, 3072, 2304, 1536),
            focus_mode=3,
            af_area_mode=9,
            frame_size_v2=(460, 308),
        )
    )
    res = extract_af_points(str(arw))
    assert res["af_camera_brand"] == "sony"
    assert "AF-C" in (res["af_mode"] or "")
    assert "Eye AF" in (res["af_mode"] or "")
    assert len(res["af_points"]) == 1
    pt = res["af_points"][0]
    # Centered on (0.5, 0.5) even after 90° CW portrait rotation
    assert abs((pt["x"] + pt["w"] / 2.0) - 0.5) < 0.01
    assert abs((pt["y"] + pt["h"] / 2.0) - 0.5) < 0.01
    # Swapped dimensions (10% x 10%)
    assert 0.09 <= pt["w"] <= 0.11
    assert 0.09 <= pt["h"] <= 0.11


def test_sony_makernote_relative_offset_fallback(tmp_path: Path):
    clear_af_points_cache()
    arw = tmp_path / "relative_mn.arw"
    arw.write_bytes(
        _build_sony_arw(
            focus_loc=(6000, 4000, 1500, 1000),
            relative_mn_offsets=True,
        )
    )
    res = extract_af_points(str(arw))
    assert res["af_camera_brand"] == "sony"
    assert len(res["af_points"]) == 1
    pt = res["af_points"][0]
    assert abs((pt["x"] + pt["w"] / 2.0) - 0.25) < 0.01
    assert abs((pt["y"] + pt["h"] / 2.0) - 0.25) < 0.01


def test_fast_skip_non_image_extensions_and_lru_perf(tmp_path: Path):
    clear_af_points_cache()
    vid = tmp_path / "clip.mp4"
    vid.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    xmp = tmp_path / "photo.xmp"
    xmp.write_text("<x:xmpmeta/>", encoding="utf-8")

    assert extract_af_points(str(vid))["af_points"] == []
    assert extract_af_points(str(xmp))["af_points"] == []
    stats_skip = get_af_points_cache_stats()
    assert stats_skip["entries"] == 0
    assert stats_skip["misses"] == 0

    arw = tmp_path / "cached.arw"
    arw.write_bytes(_build_sony_arw(focus_loc=(6000, 4000, 4500, 2000)))
    first = extract_af_points(str(arw))
    assert len(first["af_points"]) == 1

    t0 = time.perf_counter()
    for _ in range(100):
        cached = extract_af_points(str(arw))
        assert len(cached["af_points"]) == 1
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 250.0, f"100 cached AF lookups took {elapsed_ms:.1f} ms"

    stats = get_af_points_cache_stats()
    assert stats["entries"] == 1
    assert stats["misses"] == 1
    assert stats["hits"] == 100
