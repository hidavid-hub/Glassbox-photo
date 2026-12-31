"""v9.15.5 OM System / Olympus (.ORF/.JPG) & Panasonic Lumix (.RW2/.JPG) AF-Point Tests."""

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


def _build_olympus_orf(
    *,
    orientation: int = 1,
    af_xy_pct: tuple[int, int] = (30, 40),
    make: bytes = b"OM Digital Solutions\x00",
    model: bytes = b"OM-1MarkII\x00",
) -> bytes:
    # Olympus MakerNote: "OLYMPUS\x00II\x03\x00" (12 bytes) + main IFD at 12 + FocusInfo IFD at 128
    # FocusInfo IFD has 0x0305 AFPointSelected (5 SRATIONALs)
    af_rats = struct.pack("<10i", af_xy_pct[0], 100, af_xy_pct[1], 100, 0, 1, 0, 1, 0, 1)
    fi_ifd = _pack_ifd([(0x0305, 10, 5, af_rats)], endian="<", base_offset=128)
    main_mn_ifd = _pack_ifd([(0x2050, 4, 1, struct.pack("<I", 128))], endian="<", base_offset=12)

    mn_buf = bytearray(128 + len(fi_ifd) + 16)
    mn_buf[0:12] = b"OLYMPUS\x00II\x03\x00"
    mn_buf[12 : 12 + len(main_mn_ifd)] = main_mn_ifd
    mn_buf[128 : 128 + len(fi_ifd)] = fi_ifd
    mn_bytes = bytes(mn_buf)

    mn_offset = 512
    exif_ifd = (
        struct.pack("<H", 1)
        + struct.pack("<HHII", 0x927C, 7, len(mn_bytes), mn_offset)
        + struct.pack("<I", 0)
    )
    ifd0 = _pack_ifd(
        [
            (0x010F, 2, len(make), make),
            (0x0110, 2, len(model), model),
            (0x0112, 3, 1, struct.pack("<H", orientation)),
            (0x8769, 4, 1, struct.pack("<I", 256)),
        ],
        endian="<",
        base_offset=8,
    )
    buf = bytearray(mn_offset + len(mn_bytes) + 32)
    # Olympus ORF TIFF magic: 0x4F52 ("RO")
    buf[0:8] = b"II" + struct.pack("<HI", 0x4F52, 8)
    buf[8 : 8 + len(ifd0)] = ifd0
    buf[256 : 256 + len(exif_ifd)] = exif_ifd
    buf[mn_offset : mn_offset + len(mn_bytes)] = mn_bytes
    return bytes(buf)


def _build_panasonic_rw2(
    *,
    orientation: int = 1,
    af_pos: tuple[tuple[int, int], tuple[int, int]] = ((75, 100), (25, 100)),
    area_mode: tuple[int, int] = (32, 1),
    model: bytes = b"DC-S5M2\x00",
) -> bytes:
    mn_offset = 512
    rats = struct.pack("<4I", af_pos[0][0], af_pos[0][1], af_pos[1][0], af_pos[1][1])
    mn_ifd = _pack_ifd(
        [
            (0x000F, 1, 2, bytes([area_mode[0], area_mode[1]])),
            (0x004D, 5, 2, rats),
        ],
        endian="<",
        base_offset=mn_offset + 12,
    )
    mn_bytes = b"Panasonic\x00\x00\x00" + mn_ifd
    exif_ifd = (
        struct.pack("<H", 1)
        + struct.pack("<HHII", 0x927C, 7, len(mn_bytes), mn_offset)
        + struct.pack("<I", 0)
    )
    make = b"Panasonic\x00"
    ifd0 = _pack_ifd(
        [
            (0x010F, 2, len(make), make),
            (0x0110, 2, len(model), model),
            (0x0112, 3, 1, struct.pack("<H", orientation)),
            (0x8769, 4, 1, struct.pack("<I", 256)),
        ],
        endian="<",
        base_offset=8,
    )
    buf = bytearray(mn_offset + len(mn_bytes) + 32)
    # Panasonic RW2 TIFF magic: 0x0055
    buf[0:8] = b"II" + struct.pack("<HI", 0x0055, 8)
    buf[8 : 8 + len(ifd0)] = ifd0
    buf[256 : 256 + len(exif_ifd)] = exif_ifd
    buf[mn_offset : mn_offset + len(mn_bytes)] = mn_bytes
    return bytes(buf)


def test_olympus_om1_orf_and_portrait_orientation(tmp_path: Path):
    clear_af_points_cache()
    orf = tmp_path / "om1_landscape.orf"
    orf.write_bytes(_build_olympus_orf(orientation=1, af_xy_pct=(30, 40)))
    res = extract_af_points(str(orf))
    assert res["af_camera_brand"] == "olympus"
    assert res["model"] == "OM-1MarkII"
    assert len(res["af_points"]) == 1
    p = res["af_points"][0]
    assert abs((p["x"] + p["w"] / 2.0) - 0.30) < 0.01
    assert abs((p["y"] + p["h"] / 2.0) - 0.40) < 0.01

    # Portrait orientation 6 (90° CW): (0.30, 0.40) -> (1 - 0.40, 0.30) = (0.60, 0.30)
    orf_p = tmp_path / "om1_portrait.orf"
    orf_p.write_bytes(_build_olympus_orf(orientation=6, af_xy_pct=(30, 40)))
    res_p = extract_af_points(str(orf_p))
    assert len(res_p["af_points"]) == 1
    pp = res_p["af_points"][0]
    assert abs((pp["x"] + pp["w"] / 2.0) - 0.60) < 0.01
    assert abs((pp["y"] + pp["h"] / 2.0) - 0.30) < 0.01


def test_panasonic_lumix_rw2_and_zero_denominator_safety(tmp_path: Path):
    clear_af_points_cache()
    rw2 = tmp_path / "s5m2.rw2"
    rw2.write_bytes(_build_panasonic_rw2(orientation=1, af_pos=((75, 100), (25, 100)), area_mode=(32, 1)))
    res = extract_af_points(str(rw2))
    assert res["af_camera_brand"] == "panasonic"
    assert res["model"] == "DC-S5M2"
    assert res["af_mode"] == "Face / Eye Detect"
    assert len(res["af_points"]) == 1
    p = res["af_points"][0]
    assert abs((p["x"] + p["w"] / 2.0) - 0.75) < 0.01
    assert abs((p["y"] + p["h"] / 2.0) - 0.25) < 0.01

    # Zero denominator rational must never raise ZeroDivisionError
    rw2_bad = tmp_path / "s5m2_bad_rat.rw2"
    rw2_bad.write_bytes(_build_panasonic_rw2(af_pos=((50, 0), (50, 0))))
    res_bad = extract_af_points(str(rw2_bad))
    assert res_bad["af_camera_brand"] == "panasonic"
    assert res_bad["af_points"] == []
