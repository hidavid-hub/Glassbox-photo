"""v9.15.3 Nikon AF-Point Parser (.NEF & .JPG — Type-3 Nikon\\x00 MakerNote + AFInfo2 0x00B7) Tests."""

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


def _build_nikon_afinfo2(
    *,
    version: bytes = b"0300",
    contrast_af: int = 1,
    af_area_mode: int = 15,
    phase_af: int = 9,
    af_w: int = 8256,
    af_h: int = 5504,
    cx_px: int = 2064,
    cy_px: int = 1376,
    area_w: int = 412,
    area_h: int = 276,
    endian: str = "<",
) -> bytes:
    buf = bytearray(36)
    buf[0:4] = version
    buf[4] = contrast_af
    buf[5] = af_area_mode
    buf[6] = phase_af
    struct.pack_into(f"{endian}6H", buf, 16, af_w, af_h, cx_px, cy_px, area_w, area_h)
    return bytes(buf)


def _build_nikon_nef(
    *,
    orientation: int = 1,
    model: bytes = b"NIKON Z 8\x00",
    afinfo2: bytes | None = None,
    endian: str = "<",
) -> bytes:
    bom = b"II" if endian == "<" else b"MM"
    raw_af = afinfo2 if afinfo2 is not None else _build_nikon_afinfo2(endian=endian)

    # Embedded Type-3 Nikon MakerNote: "Nikon\x00\x02\x10\x00\x00" + embedded TIFF
    sub_ifd = _pack_ifd([(0x00B7, 7, len(raw_af), raw_af)], endian=endian, base_offset=8)
    sub_tiff = bom + struct.pack(endian + "HI", 42, 8) + sub_ifd
    mn_bytes = b"Nikon\x00\x02\x10\x00\x00" + sub_tiff

    mn_offset = 512
    exif_ifd = (
        struct.pack(endian + "H", 1)
        + struct.pack(endian + "HHII", 0x927C, 7, len(mn_bytes), mn_offset)
        + struct.pack(endian + "I", 0)
    )
    make_raw = b"NIKON CORPORATION\x00"
    ifd0 = _pack_ifd(
        [
            (0x010F, 2, len(make_raw), make_raw),
            (0x0110, 2, len(model), model),
            (0x0112, 3, 1, struct.pack(endian + "H", orientation)),
            (0x8769, 4, 1, struct.pack(endian + "I", 256)),
        ],
        endian=endian,
        base_offset=8,
    )
    buf = bytearray(mn_offset + len(mn_bytes) + 64)
    buf[0:8] = bom + struct.pack(endian + "HI", 42, 8)
    buf[8 : 8 + len(ifd0)] = ifd0
    buf[256 : 256 + len(exif_ifd)] = exif_ifd
    buf[mn_offset : mn_offset + len(mn_bytes)] = mn_bytes
    return bytes(buf)


def test_nikon_z8_nef_afinfo2_and_portrait_orientation(tmp_path: Path):
    clear_af_points_cache()
    # (2064, 1376) in 8256x5504 -> sensor (0.25, 0.25)
    nef = tmp_path / "z8_landscape.nef"
    nef.write_bytes(_build_nikon_nef(orientation=1, endian="<"))
    res = extract_af_points(str(nef))
    assert res["af_camera_brand"] == "nikon"
    assert res["model"] == "NIKON Z 8"
    assert res["af_mode"] == "3D-Tracking"
    assert len(res["af_points"]) == 1
    p = res["af_points"][0]
    assert p["selected"] is True
    assert abs((p["x"] + p["w"] / 2.0) - 0.25) < 0.01
    assert abs((p["y"] + p["h"] / 2.0) - 0.25) < 0.01

    # Orientation 8 (90° CCW): (u, v) -> (v, 1 - u) = (0.25, 0.75)
    nef_p = tmp_path / "z8_portrait.nef"
    nef_p.write_bytes(_build_nikon_nef(orientation=8, endian="<"))
    res_p = extract_af_points(str(nef_p))
    assert len(res_p["af_points"]) == 1
    pp = res_p["af_points"][0]
    assert abs((pp["x"] + pp["w"] / 2.0) - 0.25) < 0.01
    assert abs((pp["y"] + pp["h"] / 2.0) - 0.75) < 0.01


def test_nikon_big_endian_jpeg_app1_afinfo2_v0100(tmp_path: Path):
    clear_af_points_cache()
    af_raw = _build_nikon_afinfo2(
        version=b"0100",
        af_area_mode=0,
        af_w=6016,
        af_h=4016,
        cx_px=3008,
        cy_px=2008,
        area_w=300,
        area_h=200,
        endian=">",
    )
    tiff_payload = _build_nikon_nef(orientation=1, model=b"NIKON D750\x00", afinfo2=af_raw, endian=">")
    app1 = b"\xff\xe1" + struct.pack(">H", 2 + 6 + len(tiff_payload)) + b"Exif\x00\x00" + tiff_payload
    jpg = tmp_path / "d750.jpg"
    jpg.write_bytes(b"\xff\xd8" + app1 + b"\xff\xd9")

    res = extract_af_points(str(jpg))
    assert res["af_camera_brand"] == "nikon"
    assert res["af_mode"] == "Single-Point"
    assert len(res["af_points"]) == 1
    p = res["af_points"][0]
    assert abs((p["x"] + p["w"] / 2.0) - 0.5) < 0.01
    assert abs((p["y"] + p["h"] / 2.0) - 0.5) < 0.01


def test_nikon_zero_sentinel_and_truncated_afinfo2_safe(tmp_path: Path):
    clear_af_points_cache()
    zero_af = _build_nikon_afinfo2(cx_px=0, cy_px=0)
    nef_z = tmp_path / "z8_mf.nef"
    nef_z.write_bytes(_build_nikon_nef(afinfo2=zero_af))
    res_z = extract_af_points(str(nef_z))
    assert res_z["af_camera_brand"] == "nikon"
    assert res_z["af_points"] == []

    nef_short = tmp_path / "z8_trunc.nef"
    nef_short.write_bytes(_build_nikon_nef(afinfo2=b"0300\x01\x0f"))
    res_s = extract_af_points(str(nef_short))
    assert res_s["af_points"] == []
