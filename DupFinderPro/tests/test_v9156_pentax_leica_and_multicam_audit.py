"""v9.15.6 Pentax/Ricoh & Leica AF-Point Parsers + 8-Brand Multi-Camera Registry Audit."""

from __future__ import annotations

import struct
from pathlib import Path

from backend.af_points import AF_PARSERS, clear_af_points_cache, extract_af_points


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


def _wrap_tiff_with_makernote(
    *,
    make: bytes,
    model: bytes,
    mn_bytes: bytes,
    orientation: int = 1,
    mn_offset: int = 512,
    endian: str = "<",
) -> bytes:
    bom = b"II" if endian == "<" else b"MM"
    exif_ifd = (
        struct.pack(endian + "H", 1)
        + struct.pack(endian + "HHII", 0x927C, 7, len(mn_bytes), mn_offset)
        + struct.pack(endian + "I", 0)
    )
    ifd0 = _pack_ifd(
        [
            (0x010F, 2, len(make), make),
            (0x0110, 2, len(model), model),
            (0x0112, 3, 1, struct.pack(endian + "H", orientation)),
            (0x8769, 4, 1, struct.pack(endian + "I", 256)),
        ],
        endian=endian,
        base_offset=8,
    )
    buf = bytearray(mn_offset + len(mn_bytes) + 32)
    buf[0:8] = bom + struct.pack(endian + "HI", 42, 8)
    buf[8 : 8 + len(ifd0)] = ifd0
    buf[256 : 256 + len(exif_ifd)] = exif_ifd
    buf[mn_offset : mn_offset + len(mn_bytes)] = mn_bytes
    return bytes(buf)


def test_all_eight_camera_brands_registered():
    expected = {"sony", "canon", "nikon", "fujifilm", "olympus", "panasonic", "pentax", "leica"}
    assert expected.issubset(set(AF_PARSERS.keys()))


def test_pentax_pef_safox_and_ricoh_dng_position(tmp_path: Path):
    clear_af_points_cache()
    # Pentax K-3 III with AOC\x00II + SAFOX center point #6 (0.50, 0.50)
    mn_offset = 512
    mn_ifd = _pack_ifd([(0x000E, 3, 1, struct.pack("<H", 6))], endian="<", base_offset=mn_offset + 6)
    mn_bytes = b"AOC\x00II" + mn_ifd
    pef = tmp_path / "k3iii.pef"
    pef.write_bytes(
        _wrap_tiff_with_makernote(
            make=b"RICOH IMAGING COMPANY, LTD.\x00",
            model=b"PENTAX K-3 Mark III\x00",
            mn_bytes=mn_bytes,
            mn_offset=mn_offset,
        )
    )
    res = extract_af_points(str(pef))
    assert res["af_camera_brand"] == "pentax"
    assert res["af_mode"] == "SAFOX Point #6"
    assert len(res["af_points"]) == 1
    p = res["af_points"][0]
    assert abs((p["x"] + p["w"] / 2.0) - 0.50) < 0.01
    assert abs((p["y"] + p["h"] / 2.0) - 0.50) < 0.01

    # Ricoh GR III with explicit normalized 0x0037 rational AFPointPosition (0.40, 0.60)
    rats = struct.pack("<4I", 40, 100, 60, 100)
    ricoh_ifd = _pack_ifd([(0x0037, 5, 2, rats)], endian="<", base_offset=8)
    ricoh_mn = b"RICOH\x00\x00\x00" + ricoh_ifd
    dng = tmp_path / "gr3.dng"
    dng.write_bytes(
        _wrap_tiff_with_makernote(
            make=b"RICOH IMAGING COMPANY, LTD.\x00",
            model=b"RICOH GR III\x00",
            mn_bytes=ricoh_mn,
        )
    )
    res_r = extract_af_points(str(dng))
    assert res_r["af_camera_brand"] == "pentax"
    assert len(res_r["af_points"]) == 1
    pr = res_r["af_points"][0]
    assert abs((pr["x"] + pr["w"] / 2.0) - 0.40) < 0.01
    assert abs((pr["y"] + pr["h"] / 2.0) - 0.60) < 0.01


def test_leica_q3_dng_af_point_and_portrait_orientation(tmp_path: Path):
    clear_af_points_cache()
    mn_offset = 512
    rats = struct.pack("<4I", 65, 100, 35, 100)
    leica_ifd = _pack_ifd(
        [
            (0x000F, 1, 2, bytes([16, 0])),
            (0x004D, 5, 2, rats),
        ],
        endian="<",
        base_offset=mn_offset + 8,
    )
    leica_mn = b"LEICA\x00\x00\x00" + leica_ifd
    dng = tmp_path / "leica_q3.dng"
    dng.write_bytes(
        _wrap_tiff_with_makernote(
            make=b"LEICA CAMERA AG\x00",
            model=b"LEICA Q3\x00",
            mn_bytes=leica_mn,
            orientation=6,
            mn_offset=mn_offset,
        )
    )
    res = extract_af_points(str(dng))
    assert res["af_camera_brand"] == "leica"
    assert res["af_mode"] == "1-Area"
    assert len(res["af_points"]) == 1
    p = res["af_points"][0]
    # Portrait orientation 6 (90° CW): (0.65, 0.35) -> (1 - 0.35, 0.65) = (0.65, 0.65)
    assert abs((p["x"] + p["w"] / 2.0) - 0.65) < 0.01
    assert abs((p["y"] + p["h"] / 2.0) - 0.65) < 0.01
