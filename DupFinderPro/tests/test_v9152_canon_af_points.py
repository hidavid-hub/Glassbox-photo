"""v9.15.2 Canon AF-Point Parser (.CR3 ISOBMFF/CMT3, .CR2 TIFF & .JPG) Tests."""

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


def _pack_box(box_type: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + box_type + payload


def _build_canon_af_info_block(
    *,
    af_area_mode: int = 2,
    af_w: int = 6000,
    af_h: int = 4000,
    points: list[tuple[int, int, int, int]] | None = None,
    in_focus_mask: int = 0b01,
    selected_mask: int = 0b11,
    endian: str = "<",
) -> bytes:
    pts = points or [(300, 200, 1500, 1000), (300, 200, -1500, -1000)]
    n = len(pts)
    widths = [p[0] for p in pts]
    heights = [p[1] for p in pts]
    xs = [p[2] for p in pts]
    ys = [p[3] for p in pts]
    total_shorts = 8 + 4 * n + 2
    header = struct.pack(
        f"{endian}8H",
        total_shorts * 2,
        af_area_mode,
        n,
        n,
        af_w,
        af_h,
        af_w,
        af_h,
    )
    body = (
        struct.pack(f"{endian}{n}h", *widths)
        + struct.pack(f"{endian}{n}h", *heights)
        + struct.pack(f"{endian}{n}h", *xs)
        + struct.pack(f"{endian}{n}h", *ys)
        + struct.pack(f"{endian}2H", in_focus_mask, selected_mask)
    )
    return header + body


def _build_canon_cr2_tiff(
    *,
    orientation: int = 1,
    tag_id: int = 0x0026,
    af_block: bytes | None = None,
    endian: str = "<",
) -> bytes:
    bom = b"II" if endian == "<" else b"MM"
    raw_af = af_block if af_block is not None else _build_canon_af_info_block(endian=endian)
    mn_offset = 512
    mn_entries = [
        (tag_id, 8, len(raw_af) // 2, raw_af),
    ]
    mn_bytes = _pack_ifd(mn_entries, endian=endian, base_offset=mn_offset)
    exif_ifd = (
        struct.pack(endian + "H", 1)
        + struct.pack(endian + "HHII", 0x927C, 7, len(mn_bytes), mn_offset)
        + struct.pack(endian + "I", 0)
    )
    make_raw = b"Canon\x00"
    model_raw = b"Canon EOS 5D Mark IV\x00"
    ifd0 = _pack_ifd(
        [
            (0x010F, 2, len(make_raw), make_raw),
            (0x0110, 2, len(model_raw), model_raw),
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


def _build_canon_cr3(
    *,
    orientation: int = 1,
    af_block: bytes | None = None,
) -> bytes:
    raw_af = af_block if af_block is not None else _build_canon_af_info_block(af_area_mode=13)
    make_raw = b"Canon\x00"
    model_raw = b"Canon EOS R6m2\x00"
    cmt1_ifd = _pack_ifd(
        [
            (0x010F, 2, len(make_raw), make_raw),
            (0x0110, 2, len(model_raw), model_raw),
            (0x0112, 3, 1, struct.pack("<H", orientation)),
        ],
        endian="<",
        base_offset=8,
    )
    cmt1 = b"II" + struct.pack("<HI", 42, 8) + cmt1_ifd

    cmt3_ifd = _pack_ifd(
        [(0x003C, 8, len(raw_af) // 2, raw_af)],
        endian="<",
        base_offset=8,
    )
    cmt3 = b"II" + struct.pack("<HI", 42, 8) + cmt3_ifd

    canon_uuid = bytes.fromhex("85c0b687820f11e08111f4ce462b6a48")
    uuid_box = _pack_box(b"uuid", canon_uuid + _pack_box(b"CMT1", cmt1) + _pack_box(b"CMT3", cmt3))
    moov_box = _pack_box(b"moov", uuid_box)
    ftyp_box = _pack_box(b"ftyp", b"crx \x00\x00\x00\x01crx isom")
    return ftyp_box + moov_box


def test_canon_cr2_afinfo2_signed_coords_and_orientation(tmp_path: Path):
    clear_af_points_cache()
    # Point 0: (+1500, +1000) in 6000x4000 -> sensor cx=0.75, cy=0.25 (since +Y is UP)
    cr2 = tmp_path / "eos_5d4.cr2"
    cr2.write_bytes(_build_canon_cr2_tiff(orientation=1, tag_id=0x0026))
    res = extract_af_points(str(cr2))
    assert res["af_camera_brand"] == "canon"
    assert res["af_mode"] == "Single-Point AF"
    assert len(res["af_points"]) == 2
    p0 = res["af_points"][0]
    assert p0["selected"] is True
    assert abs((p0["x"] + p0["w"] / 2.0) - 0.75) < 0.01
    assert abs((p0["y"] + p0["h"] / 2.0) - 0.25) < 0.01

    # Portrait orientation 6 (90° CW): (0.75, 0.25) -> (1 - 0.25, 0.75) = (0.75, 0.75)
    cr2_p = tmp_path / "eos_5d4_portrait.cr2"
    cr2_p.write_bytes(_build_canon_cr2_tiff(orientation=6, tag_id=0x0026))
    res_p = extract_af_points(str(cr2_p))
    assert len(res_p["af_points"]) == 2
    pp0 = res_p["af_points"][0]
    assert abs((pp0["x"] + pp0["w"] / 2.0) - 0.75) < 0.01
    assert abs((pp0["y"] + pp0["h"] / 2.0) - 0.75) < 0.01


def test_canon_cr3_isobmff_cmt3_afinfo3(tmp_path: Path):
    clear_af_points_cache()
    cr3 = tmp_path / "eos_r6m2.cr3"
    cr3.write_bytes(_build_canon_cr3(orientation=1))
    res = extract_af_points(str(cr3))
    assert res["af_camera_brand"] == "canon"
    assert res["model"] == "Canon EOS R6m2"
    assert res["af_mode"] == "Face + Tracking"
    assert len(res["af_points"]) == 2
    assert res["af_points"][0]["selected"] is True
    assert res["af_points"][1]["selected"] is False


def test_canon_jpeg_app1_exif_makernote(tmp_path: Path):
    clear_af_points_cache()
    tiff_payload = _build_canon_cr2_tiff(orientation=1, tag_id=0x003C)
    app1 = b"\xff\xe1" + struct.pack(">H", 2 + 6 + len(tiff_payload)) + b"Exif\x00\x00" + tiff_payload
    jpg = tmp_path / "canon_shot.jpg"
    jpg.write_bytes(b"\xff\xd8" + app1 + b"\xff\xd9")
    res = extract_af_points(str(jpg))
    assert res["af_camera_brand"] == "canon"
    assert len(res["af_points"]) == 2


def test_canon_corrupt_cr3_never_crashes(tmp_path: Path):
    clear_af_points_cache()
    bad = tmp_path / "broken.cr3"
    bad.write_bytes(b"\x00\x00\x00\x14ftypcrx \x00\x00\x00\x01\x00\x00\x00\x04moov\xff\xff")
    res = extract_af_points(str(bad))
    assert res["af_points"] == []
