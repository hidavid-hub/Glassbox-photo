"""v9.15.4 Fujifilm AF-Point Parser (.RAF embedded JPEG EXIF & .JPG — FocusPixel 0x1023) Tests."""

from __future__ import annotations

import struct
from pathlib import Path

from backend.af_points import clear_af_points_cache, extract_af_points


def _pack_ifd(entries: list[tuple[int, int, int, bytes]], endian: str = "<", base_offset: int = 0) -> bytes:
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


def _build_fujifilm_jpeg(
    *,
    orientation: int = 1,
    img_w: int = 7728,
    img_h: int = 5152,
    focus_xy: tuple[int, int] = (3864, 1288),
    af_mode: int = 1,
    model: bytes = b"X-T5\x00",
) -> bytes:
    # Fujifilm MakerNote: "FUJIFILM" + <I(12) + little-endian IFD (offsets relative to mn_raw[0])
    fuji_ifd = _pack_ifd(
        [
            (0x1021, 3, 1, struct.pack("<H", 0)),
            (0x1022, 3, 1, struct.pack("<H", af_mode)),
            (0x1023, 3, 2, struct.pack("<2H", *focus_xy)),
        ],
        endian="<",
        base_offset=12,
    )
    mn_bytes = b"FUJIFILM" + struct.pack("<I", 12) + fuji_ifd

    mn_offset = 512
    exif_ifd = _pack_ifd(
        [
            (0x927C, 7, len(mn_bytes), b"X" * 4),  # patched below
            (0xA002, 4, 1, struct.pack("<I", img_w)),
            (0xA003, 4, 1, struct.pack("<I", img_h)),
        ],
        endian="<",
        base_offset=256,
    )
    # Build clean ExifIFD manually so MakerNote points cleanly to mn_offset
    exif_entries_raw = (
        struct.pack("<H", 3)
        + struct.pack("<HHII", 0x927C, 7, len(mn_bytes), mn_offset)
        + struct.pack("<HHII", 0xA002, 4, 1, img_w)
        + struct.pack("<HHII", 0xA003, 4, 1, img_h)
        + struct.pack("<I", 0)
    )
    del exif_ifd

    make_raw = b"FUJIFILM\x00"
    ifd0 = _pack_ifd(
        [
            (0x010F, 2, len(make_raw), make_raw),
            (0x0110, 2, len(model), model),
            (0x0112, 3, 1, struct.pack("<H", orientation)),
            (0x8769, 4, 1, struct.pack("<I", 256)),
        ],
        endian="<",
        base_offset=8,
    )

    tiff = bytearray(mn_offset + len(mn_bytes) + 32)
    tiff[0:8] = b"II" + struct.pack("<HI", 42, 8)
    tiff[8 : 8 + len(ifd0)] = ifd0
    tiff[256 : 256 + len(exif_entries_raw)] = exif_entries_raw
    tiff[mn_offset : mn_offset + len(mn_bytes)] = mn_bytes

    app1 = b"\xff\xe1" + struct.pack(">H", 2 + 6 + len(tiff)) + b"Exif\x00\x00" + bytes(tiff)
    return b"\xff\xd8" + app1 + b"\xff\xd9"


def _build_fujifilm_raf(embedded_jpeg: bytes) -> bytes:
    header = bytearray(148)
    header[0:16] = b"FUJIFILMCCD-RAW "
    struct.pack_into(">II", header, 84, 148, len(embedded_jpeg))
    return bytes(header) + embedded_jpeg


def test_fujifilm_raf_embedded_jpeg_and_portrait_orientation(tmp_path: Path):
    clear_af_points_cache()
    # (3864, 1288) in 7728x5152 -> sensor (0.5, 0.25)
    raf = tmp_path / "xt5_landscape.raf"
    raf.write_bytes(_build_fujifilm_raf(_build_fujifilm_jpeg(orientation=1, af_mode=1)))
    res = extract_af_points(str(raf))
    assert res["af_camera_brand"] == "fujifilm"
    assert res["model"] == "X-T5"
    assert res["af_mode"] == "Single Point"
    assert len(res["af_points"]) == 1
    p = res["af_points"][0]
    assert abs((p["x"] + p["w"] / 2.0) - 0.5) < 0.01
    assert abs((p["y"] + p["h"] / 2.0) - 0.25) < 0.01

    # Portrait orientation 6 (90° CW): (0.5, 0.25) -> (1 - 0.25, 0.5) = (0.75, 0.5)
    raf_p = tmp_path / "xt5_portrait.raf"
    raf_p.write_bytes(_build_fujifilm_raf(_build_fujifilm_jpeg(orientation=6, af_mode=512)))
    res_p = extract_af_points(str(raf_p))
    assert res_p["af_mode"] == "Wide / Tracking"
    assert len(res_p["af_points"]) == 1
    pp = res_p["af_points"][0]
    assert abs((pp["x"] + pp["w"] / 2.0) - 0.75) < 0.01
    assert abs((pp["y"] + pp["h"] / 2.0) - 0.5) < 0.01


def test_fujifilm_jpeg_and_zero_sentinel_and_corrupt_raf(tmp_path: Path):
    clear_af_points_cache()
    jpg = tmp_path / "x100vi.jpg"
    jpg.write_bytes(_build_fujifilm_jpeg(orientation=1, focus_xy=(1932, 2576), af_mode=256, model=b"X100VI\x00"))
    res = extract_af_points(str(jpg))
    assert res["af_camera_brand"] == "fujifilm"
    assert res["af_mode"] == "Zone"
    assert len(res["af_points"]) == 1
    p = res["af_points"][0]
    assert abs((p["x"] + p["w"] / 2.0) - 0.25) < 0.01
    assert abs((p["y"] + p["h"] / 2.0) - 0.5) < 0.01

    # MF (0, 0) sentinel -> no bogus AF box
    mf_jpg = tmp_path / "x100vi_mf.jpg"
    mf_jpg.write_bytes(_build_fujifilm_jpeg(focus_xy=(0, 0), af_mode=0))
    res_mf = extract_af_points(str(mf_jpg))
    assert res_mf["af_camera_brand"] == "fujifilm"
    assert res_mf["af_points"] == []

    # Truncated / corrupt RAF -> never crashes
    bad_raf = tmp_path / "broken.raf"
    bad_raf.write_bytes(b"FUJIFILMCCD-RAW " + b"\x00" * 40)
    res_bad = extract_af_points(str(bad_raf))
    assert res_bad["af_points"] == []
