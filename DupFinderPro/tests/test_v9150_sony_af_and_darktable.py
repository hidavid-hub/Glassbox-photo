"""Tests for v9.15.0 backend features:
- Sony ARW & JPEG EXIF/MakerNote AF-point extraction + EXIF orientation transforms + LRU cache + fuzz safety
- XMP conflict detection & resolution (`detect_xmp_conflict`, `/api/xmp/conflicts`, `/api/xmp/conflicts/resolve`)
- darktable import-selection bridge (`/api/catalog/darktable/import-selection`)
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import threading
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.af_points import (
    clear_af_points_cache,
    extract_af_points,
    transform_normalized_box,
)
from backend.library_store import LibraryStore
from backend.quality_utils import extract_exif_summary
from backend.xmp_writer import (
    detect_xmp_conflict,
    read_xmp_metadata,
    read_xmp_tags,
    write_xmp_metadata,
)
from web_api.routers.catalog import build_catalog_router
from web_api.routers.xmp import build_xmp_router


# ---------------------------------------------------------------------------
# Synthetic Sony TIFF / ARW / JPEG EXIF + MakerNote builders
# ---------------------------------------------------------------------------


def _build_sony_tiff_bytes(
    *,
    endian: str = "<",
    make: str = "SONY",
    model: str = "ILCE-7M4",
    orientation: int = 1,
    focus_location: Optional[tuple[int, int, int, int]] = (6000, 4000, 1500, 1000),
    focus_frame_size: Optional[tuple[int, int]] = (300, 200),
    include_sony_header: bool = True,
) -> bytes:
    """Builds a valid little/big-endian TIFF byte stream with IFD0 -> ExifIFD -> Sony MakerNote."""
    bom = b"II" if endian == "<" else b"MM"
    buf = bytearray()
    buf += bom
    buf += struct.pack(f"{endian}HI", 42, 8)  # magic=42, IFD0 at offset 8

    make_bytes = make.encode("ascii") + b"\x00"
    model_bytes = model.encode("ascii") + b"\x00"

    # IFD0 entries: ImageWidth(0x0100), ImageLength(0x0101), Make(0x010F), Model(0x0110),
    # Orientation(0x0112), ExifIFDPointer(0x8769)
    ifd0_count = 6
    ifd0_size = 2 + ifd0_count * 12 + 4
    cursor = 8 + ifd0_size

    make_off = cursor
    cursor += len(make_bytes)
    model_off = cursor
    cursor += len(model_bytes)

    # Align ExifIFD to 2 bytes
    if cursor % 2:
        cursor += 1
    exif_ifd_off = cursor

    # ExifIFD entries: MakerNote(0x927C), PixelXDimension(0xA002), PixelYDimension(0xA003)
    exif_count = 3
    exif_size = 2 + exif_count * 12 + 4
    makernote_off = exif_ifd_off + exif_size

    # Build Sony MakerNote IFD whose external value offsets are relative to TIFF start (0)
    mn_prefix = b"SONY DSC \x00\x00\x00" if include_sony_header else b""
    mn_ifd_off = makernote_off + len(mn_prefix)
    mn_entries: list[tuple[int, int, int, bytes]] = []
    if focus_location is not None:
        mn_entries.append(
            (0x2027, 3, 4, struct.pack(f"{endian}4H", *focus_location))
        )
    if focus_frame_size is not None:
        mn_entries.append(
            (0x2028, 3, 2, struct.pack(f"{endian}2H", *focus_frame_size))
        )

    mn_ifd_size = 2 + len(mn_entries) * 12 + 4
    mn_data_cursor = mn_ifd_off + mn_ifd_size
    mn_ifd_bytes = bytearray(struct.pack(f"{endian}H", len(mn_entries)))
    mn_ext_bytes = bytearray()

    for tag_id, ftype, count, val_raw in mn_entries:
        if len(val_raw) <= 4:
            padded = val_raw.ljust(4, b"\x00")
            mn_ifd_bytes += struct.pack(f"{endian}HHI", tag_id, ftype, count) + padded
        else:
            mn_ifd_bytes += struct.pack(f"{endian}HHII", tag_id, ftype, count, mn_data_cursor)
            mn_ext_bytes += val_raw
            mn_data_cursor += len(val_raw)
    mn_ifd_bytes += struct.pack(f"{endian}I", 0)

    makernote_blob = mn_prefix + bytes(mn_ifd_bytes) + bytes(mn_ext_bytes)

    def _pack_ifd_entry(tag: int, ftype: int, count: int, val_or_off: int) -> bytes:
        if ftype == 3 and count == 1:
            inline = struct.pack(f"{endian}H", val_or_off).ljust(4, b"\x00")
            return struct.pack(f"{endian}HHI", tag, ftype, count) + inline
        return struct.pack(f"{endian}HHII", tag, ftype, count, val_or_off)

    # Assemble IFD0
    buf += struct.pack(f"{endian}H", ifd0_count)
    buf += _pack_ifd_entry(0x0100, 4, 1, 6000)
    buf += _pack_ifd_entry(0x0101, 4, 1, 4000)
    buf += _pack_ifd_entry(0x010F, 2, len(make_bytes), make_off)
    buf += _pack_ifd_entry(0x0110, 2, len(model_bytes), model_off)
    buf += _pack_ifd_entry(0x0112, 3, 1, orientation)
    buf += _pack_ifd_entry(0x8769, 4, 1, exif_ifd_off)
    buf += struct.pack(f"{endian}I", 0)

    buf += make_bytes
    buf += model_bytes
    while len(buf) < exif_ifd_off:
        buf += b"\x00"

    # Assemble ExifIFD
    buf += struct.pack(f"{endian}H", exif_count)
    buf += _pack_ifd_entry(0x927C, 7, len(makernote_blob), makernote_off)
    buf += _pack_ifd_entry(0xA002, 4, 1, 6000)
    buf += _pack_ifd_entry(0xA003, 4, 1, 4000)
    buf += struct.pack(f"{endian}I", 0)

    assert len(buf) == makernote_off
    buf += makernote_blob
    return bytes(buf)


def _build_sony_jpeg_bytes(tiff_bytes: bytes) -> bytes:
    """Wraps a TIFF EXIF block inside a minimal valid JPEG with APP1 Exif header."""
    app1_payload = b"Exif\x00\x00" + tiff_bytes
    app1_seg = b"\xff\xe1" + struct.pack(">H", len(app1_payload) + 2) + app1_payload
    # Minimal valid SOI + APP1 + EOI (or real Pillow JPEG with APP1 injected)
    return b"\xff\xd8" + app1_seg + b"\xff\xd9"


# ---------------------------------------------------------------------------
# 1. Sony AF Points & Orientation Tests
# ---------------------------------------------------------------------------


def test_sony_arw_tiff_focus_location_and_frame_size(tmp_path: Path) -> None:
    clear_af_points_cache()
    arw_path = tmp_path / "DSC00001.ARW"
    arw_path.write_bytes(
        _build_sony_tiff_bytes(
            orientation=1,
            focus_location=(6000, 4000, 1500, 1000),  # center (0.25, 0.25)
            focus_frame_size=(600, 400),              # size (0.10, 0.10)
            include_sony_header=True,
        )
    )

    res = extract_af_points(str(arw_path))
    assert res["brand"] == "sony"
    assert res["model"] == "ILCE-7M4"
    assert res["orientation"] == 1
    assert res["source"] == "makernote"
    assert len(res["points"]) == 1
    pt = res["points"][0]
    assert pt["selected"] is True
    assert pt["label"] == "AF"
    assert pt["x"] == pytest.approx(0.20, abs=1e-4)
    assert pt["y"] == pytest.approx(0.20, abs=1e-4)
    assert pt["w"] == pytest.approx(0.10, abs=1e-4)
    assert pt["h"] == pytest.approx(0.10, abs=1e-4)


def test_sony_raw_ifd_makernote_without_header_and_default_box(tmp_path: Path) -> None:
    clear_af_points_cache()
    arw_path = tmp_path / "DSC00002.ARW"
    arw_path.write_bytes(
        _build_sony_tiff_bytes(
            orientation=1,
            focus_location=(6000, 4000, 3000, 2000),  # dead center (0.5, 0.5)
            focus_frame_size=None,                    # fallback ~0.045
            include_sony_header=False,
        )
    )

    res = extract_af_points(str(arw_path))
    assert res["brand"] == "sony"
    assert len(res["points"]) == 1
    pt = res["points"][0]
    assert pt["w"] == pytest.approx(0.045, abs=1e-4)
    assert pt["h"] == pytest.approx(0.045, abs=1e-4)
    assert pt["x"] == pytest.approx(0.5 - 0.0225, abs=1e-4)
    assert pt["y"] == pytest.approx(0.5 - 0.0225, abs=1e-4)


@pytest.mark.parametrize(
    ("orientation", "expected_box"),
    [
        # Raw box: x=0.10, y=0.20, w=0.10, h=0.20 -> corners (0.10, 0.20) to (0.20, 0.40)
        (1, (0.10, 0.20, 0.10, 0.20)),
        # 180 deg: (1-u, 1-v) -> (0.80, 0.60) to (0.90, 0.80)
        (3, (0.80, 0.60, 0.10, 0.20)),
        # 90 deg CW: (1-v, u) -> x in [0.60, 0.80], y in [0.10, 0.20]
        (6, (0.60, 0.10, 0.20, 0.10)),
        # 270 deg CW (90 CCW): (v, 1-u) -> x in [0.20, 0.40], y in [0.80, 0.90]
        (8, (0.20, 0.80, 0.20, 0.10)),
    ],
)
def test_sony_jpeg_orientation_transforms(
    tmp_path: Path,
    orientation: int,
    expected_box: tuple[float, float, float, float],
) -> None:
    clear_af_points_cache()
    # Direct helper check
    tx, ty, tw, th = transform_normalized_box(0.10, 0.20, 0.10, 0.20, orientation)
    assert (tx, ty, tw, th) == pytest.approx(expected_box, abs=1e-4)

    # End-to-end JPEG APP1 check:
    # Focus center (0.15, 0.30) with frame (0.10, 0.20) -> raw box (0.10, 0.20, 0.10, 0.20)
    tiff_bytes = _build_sony_tiff_bytes(
        orientation=orientation,
        focus_location=(1000, 1000, 150, 300),
        focus_frame_size=(100, 200),
        include_sony_header=True,
    )
    jpg_path = tmp_path / f"sony_orient_{orientation}.jpg"
    jpg_path.write_bytes(_build_sony_jpeg_bytes(tiff_bytes))

    res = extract_af_points(str(jpg_path))
    assert res["brand"] == "sony"
    assert res["orientation"] == orientation
    assert len(res["points"]) == 1
    pt = res["points"][0]
    assert (pt["x"], pt["y"], pt["w"], pt["h"]) == pytest.approx(expected_box, abs=1e-4)


def test_af_points_lru_cache_and_quality_utils_integration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clear_af_points_cache()
    jpg_path = tmp_path / "cached_sony.jpg"
    tiff_bytes = _build_sony_tiff_bytes(
        orientation=1,
        focus_location=(4000, 3000, 2000, 1500),
        focus_frame_size=(200, 150),
    )
    jpg_path.write_bytes(_build_sony_jpeg_bytes(tiff_bytes))

    calls = 0
    import backend.af_points as af_mod

    orig_uncached = af_mod._extract_af_points_uncached

    def _counting_uncached(path: str, file_size: int) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return orig_uncached(path, file_size)

    monkeypatch.setattr(af_mod, "_extract_af_points_uncached", _counting_uncached)

    first = extract_af_points(str(jpg_path))
    second = extract_af_points(str(jpg_path))
    assert calls == 1
    assert first == second
    assert len(first["points"]) == 1

    # extract_exif_summary should attach af_points and af_camera_brand
    summary = extract_exif_summary(str(jpg_path))
    assert summary["af_camera_brand"] == "sony"
    assert len(summary["af_points"]) == 1


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"not an image at all",
        b"\xff\xd8\xff\xe1\x00\x04",  # truncated APP1
        b"II*\x00\xff\xff\xff\xff",   # out-of-bounds IFD0 offset
        b"II*\x00\x08\x00\x00\x00\xff\xff",  # bogus IFD entry count
        b"MM\x00*\x00\x00\x00\x08\x00\x01\x01\x0f\x00\x02\x00\x00\x00\x10\x00\x00\x99\x99",
    ],
)
def test_af_points_fuzz_safe_on_corrupt_files(tmp_path: Path, payload: bytes) -> None:
    clear_af_points_cache()
    bad_file = tmp_path / "corrupt.arw"
    bad_file.write_bytes(payload)
    res = extract_af_points(str(bad_file))
    assert isinstance(res, dict)
    assert res["points"] == []
    assert res["source"] is None


# ---------------------------------------------------------------------------
# 2. XMP Conflict Detection & Resolution Tests
# ---------------------------------------------------------------------------


def _make_sample_image(path: Path) -> str:
    img = Image.new("RGB", (64, 64), color=(120, 140, 160))
    img.save(path, format="JPEG")
    return str(path)


class _DummyCtx:
    """Minimal context stub for testing XMP & Catalog FastAPI routers."""

    def __init__(self, allowed_root: Path, lib_store: LibraryStore, protected_root: Optional[Path] = None) -> None:
        self.lock = threading.Lock()
        self.settings: dict[str, Any] = {"xmp_sidecar_naming": "filename"}
        self._allowed_root = os.path.normcase(os.path.normpath(str(allowed_root)))
        self._protected_root = (
            os.path.normcase(os.path.normpath(str(protected_root)))
            if protected_root is not None
            else None
        )
        self._lib_store = lib_store
        self.folders: list[str] = [str(allowed_root)]

    def get_library_store(self) -> LibraryStore:
        return self._lib_store

    def is_path_protected(self, path: str) -> bool:
        if not self._protected_root:
            return False
        norm = os.path.normcase(os.path.normpath(os.path.abspath(path)))
        return norm == self._protected_root or norm.startswith(self._protected_root + os.sep)

    def require_allowed_path(
        self,
        path: str,
        *,
        allow_vault: bool = False,
        allow_reference: bool = False,
    ) -> str:
        norm = os.path.normcase(os.path.normpath(os.path.abspath(path)))
        if norm == self._allowed_root or norm.startswith(self._allowed_root + os.sep):
            return path
        if allow_reference and self._protected_root and (
            norm == self._protected_root or norm.startswith(self._protected_root + os.sep)
        ):
            return path
        raise HTTPException(status_code=403, detail="Path outside allowed scope")


def test_detect_xmp_conflict_unit(tmp_path: Path) -> None:
    img_path = _make_sample_image(tmp_path / "photo1.jpg")

    # No sidecar -> no conflict
    no_sc = detect_xmp_conflict(img_path, db_rating=3, db_label="green", db_tags=["Nature"])
    assert no_sc["has_conflict"] is False
    assert no_sc["sidecar_path"] is None
    assert no_sc["diffs"] == []

    # Write matching sidecar
    write_xmp_metadata(img_path, rating=3, label="Green", tags=["nature", "Mountain"])
    same = detect_xmp_conflict(img_path, db_rating=3, db_label="green", db_tags=["MOUNTAIN", "Nature"])
    assert same["has_conflict"] is False
    assert same["diffs"] == []

    # Diverge rating, label, and tags
    diff = detect_xmp_conflict(img_path, db_rating=-1, db_label="red", db_tags=["portrait"])
    assert diff["has_conflict"] is True
    fields = {d["field"]: d for d in diff["diffs"]}
    assert set(fields.keys()) == {"rating", "label", "tags"}
    assert fields["rating"]["db_value"] == -1
    assert fields["rating"]["xmp_value"] == 3
    assert fields["label"]["db_value"] == "red"
    assert fields["label"]["xmp_value"] == "green"
    assert fields["tags"]["db_value"] == ["portrait"]
    assert fields["tags"]["xmp_value"] == ["mountain", "nature"]


def test_xmp_conflicts_api_check_and_resolve_both_directions(tmp_path: Path) -> None:
    allowed = tmp_path / "library"
    allowed.mkdir()
    protected = tmp_path / "reference"
    protected.mkdir()

    img_a = _make_sample_image(allowed / "a.jpg")
    img_b = _make_sample_image(allowed / "b.jpg")
    img_prot = _make_sample_image(protected / "ref.jpg")

    store = LibraryStore(tmp_path / "library.db")
    root_info = store.add_root(str(allowed))
    root_id = int(root_info["id"])
    store.upsert_items(
        [
            {
                "canonical_path": img_a,
                "root_id": root_id,
                "xmp_rating": 5,
                "xmp_label": "Green",
                "xmp_tags": ["Keep", "Best"],
            },
            {
                "canonical_path": img_b,
                "root_id": root_id,
                "xmp_rating": 2,
                "xmp_label": "Yellow",
                "xmp_tags": ["Draft"],
            },
        ]
    )

    # Create conflicting XMP sidecars (simulating external darktable edit with darktable:history)
    dt_xmp_a = (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about="" '
        'xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
        'xmlns:darktable="http://darktable.sf.net/" '
        'xmp:Rating="1" xmp:Label="Red">\n'
        '   <darktable:history><rdf:Seq><rdf:li darktable:operation="exposure"/></rdf:Seq></darktable:history>\n'
        '  </rdf:Description>\n'
        ' </rdf:RDF>\n'
        '</x:xmpmeta>\n'
        '<?xpacket end="w"?>\n'
    )
    Path(f"{img_a}.xmp").write_text(dt_xmp_a, encoding="utf-8")
    write_xmp_metadata(img_b, rating=4, label="Blue", tags=["DarktableTag"])

    ctx = _DummyCtx(allowed, store, protected_root=protected)
    app = FastAPI()
    app.include_router(build_xmp_router(ctx, {"require_allowed_path": ctx.require_allowed_path}))
    client = TestClient(app)

    # 1. Check conflicts
    resp = client.post("/api/xmp/conflicts", json={"paths": [img_a, img_b]})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["checked"] == 2
    assert data["conflict_count"] == 2

    # Out-of-scope path must be rejected with 403
    bad_resp = client.post("/api/xmp/conflicts", json={"paths": [str(tmp_path / "outside.jpg")]})
    assert bad_resp.status_code == 403

    # Protected path cannot be overwritten with keep_glassbox
    prot_resp = client.post(
        "/api/xmp/conflicts/resolve",
        json={"paths": [img_prot], "direction": "keep_glassbox"},
    )
    assert prot_resp.status_code == 403

    # 2. Resolve img_a with keep_glassbox -> DB values written to XMP, darktable:history preserved
    res_keep = client.post(
        "/api/xmp/conflicts/resolve",
        json={"paths": [img_a], "direction": "keep_glassbox"},
    )
    assert res_keep.status_code == 200
    assert res_keep.json()["resolved"] == 1
    assert res_keep.json()["errors"] == []

    meta_a = read_xmp_metadata(img_a, use_cache=False)
    tags_a = read_xmp_tags(img_a, use_cache=False)
    assert meta_a["rating"] == 5
    assert meta_a["label"].lower() == "green"
    assert sorted(t.lower() for t in tags_a) == ["best", "keep"]
    assert "darktable:history" in Path(f"{img_a}.xmp").read_text(encoding="utf-8")

    # 3. Resolve img_b with reload_xmp -> XMP values synced into library.db
    res_reload = client.post(
        "/api/xmp/conflicts/resolve",
        json={"paths": [img_b], "direction": "reload_xmp"},
    )
    assert res_reload.status_code == 200
    assert res_reload.json()["resolved"] == 1
    assert res_reload.json()["errors"] == []

    items_after = store.get_items_by_paths([img_b])
    item_b = items_after[os.path.normcase(os.path.normpath(os.path.abspath(img_b)))]
    assert item_b["xmp_rating"] == 4
    assert item_b["xmp_label"].lower() == "blue"
    assert [t.lower() for t in item_b["xmp_tags"]] == ["darktabletag"]

    # 4. Re-checking conflicts now reports 0 conflicts
    recheck = client.post("/api/xmp/conflicts", json={"paths": [img_a, img_b]})
    assert recheck.status_code == 200
    assert recheck.json()["conflict_count"] == 0


# ---------------------------------------------------------------------------
# 3. darktable Import Selection Bridge Tests
# ---------------------------------------------------------------------------


def test_darktable_import_selection_endpoint(tmp_path: Path) -> None:
    allowed = tmp_path / "photos"
    allowed.mkdir()
    img1 = _make_sample_image(allowed / "dt_1.jpg")
    img2 = _make_sample_image(allowed / "dt_2.jpg")
    outside = _make_sample_image(tmp_path / "outside.jpg")

    # Seed existing darktable:history on img1.jpg.xmp to verify non-destructive preservation
    dt_xmp = (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about="" '
        'xmlns:darktable="http://darktable.sf.net/">\n'
        '   <darktable:history><rdf:Seq><rdf:li darktable:operation="filmicrgb"/></rdf:Seq></darktable:history>\n'
        '  </rdf:Description>\n'
        ' </rdf:RDF>\n'
        '</x:xmpmeta>\n'
        '<?xpacket end="w"?>\n'
    )
    Path(f"{img1}.xmp").write_text(dt_xmp, encoding="utf-8")

    store = LibraryStore(tmp_path / "library.db")
    root_id = int(store.add_root(str(allowed))["id"])
    store.upsert_items(
        [
            {
                "canonical_path": img1,
                "root_id": root_id,
                "xmp_rating": 4,
                "xmp_label": "Green",
                "xmp_tags": ["SonyAF", "Select"],
            },
            {
                "canonical_path": img2,
                "root_id": root_id,
                "xmp_rating": 3,
                "xmp_label": "Blue",
                "xmp_tags": ["Select"],
            },
        ]
    )

    actions_file = tmp_path / "catalog_actions.json"
    ctx = _DummyCtx(allowed, store)
    app = FastAPI()
    app.include_router(
        build_catalog_router(
            ctx,
            {
                "require_allowed_path": ctx.require_allowed_path,
                "get_catalog_actions_file": lambda: str(actions_file),
            },
        )
    )
    client = TestClient(app)

    # Out-of-scope path -> 403
    bad = client.post(
        "/api/catalog/darktable/import-selection",
        json={"paths": [outside], "collection_name": "Blocked"},
    )
    assert bad.status_code == 403

    # Valid import-selection
    resp = client.post(
        "/api/catalog/darktable/import-selection",
        json={
            "paths": [img1, img2],
            "collection_name": "Wedding Selects",
            "write_xmp": True,
            "launch_darktable": False,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["count"] == 2
    assert body["xmp_written"] == 2
    assert body["actions_file"] == str(actions_file)
    assert body["launched"] is False
    assert isinstance(body["darktable_found"], bool)

    # Verify darktable:history was preserved and library metadata written
    xmp1_text = Path(f"{img1}.xmp").read_text(encoding="utf-8")
    assert "filmicrgb" in xmp1_text
    assert read_xmp_metadata(img1, use_cache=False)["rating"] == 4
    assert read_xmp_metadata(img2, use_cache=False)["rating"] == 3

    # Verify catalog_actions.json contents
    assert actions_file.is_file()
    payload = json.loads(actions_file.read_text(encoding="utf-8"))
    assert payload["provider"] == "darktable"
    assert len(payload["collections"]) == 1
    assert payload["collections"][0]["name"] == "Wedding Selects"
    assert len(payload["collections"][0]["paths"]) == 2


def test_darktable_import_selection_mock_launch_and_big_endian_arw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import web_api.routers.catalog as cat_mod

    clear_af_points_cache()
    arw_mm = tmp_path / "DSC_BE.ARW"
    arw_mm.write_bytes(
        _build_sony_tiff_bytes(
            endian=">",
            orientation=6,
            focus_location=(1000, 1000, 150, 300),
            focus_frame_size=(100, 200),
            include_sony_header=True,
        )
    )
    res_mm = extract_af_points(str(arw_mm))
    assert res_mm["brand"] == "sony"
    assert res_mm["af_camera_brand"] == "sony"
    assert len(res_mm["af_points"]) == 1
    pt = res_mm["af_points"][0]
    assert (pt["x"], pt["y"], pt["w"], pt["h"]) == pytest.approx((0.60, 0.10, 0.20, 0.10), abs=1e-4)

    allowed = tmp_path / "shoot"
    allowed.mkdir()
    img1 = _make_sample_image(allowed / "launch_1.jpg")
    store = LibraryStore(tmp_path / "library_launch.db")
    store.add_root(str(allowed))
    actions_file = tmp_path / "catalog_actions_launch.json"

    spawned: list[tuple[list[str], dict[str, Any]]] = []

    def _fake_popen(cmd: list[str], **kwargs: Any) -> Any:
        spawned.append((list(cmd), dict(kwargs)))
        return object()

    monkeypatch.setattr(cat_mod, "_find_darktable_executable", lambda: "/usr/bin/darktable")
    monkeypatch.setattr(cat_mod.subprocess, "Popen", _fake_popen)

    ctx = _DummyCtx(allowed, store)
    app = FastAPI()
    app.include_router(
        build_catalog_router(
            ctx,
            {
                "require_allowed_path": ctx.require_allowed_path,
                "get_catalog_actions_file": lambda: str(actions_file),
            },
        )
    )
    client = TestClient(app)

    resp = client.post(
        "/api/catalog/darktable/import-selection",
        json={
            "paths": [img1],
            "collection_name": "Launch Test",
            "write_xmp": False,
            "launch_darktable": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["launched"] is True
    assert body["darktable_found"] is True
    assert len(spawned) == 1
    assert spawned[0][0] == ["/usr/bin/darktable", img1]
    assert spawned[0][1].get("shell", False) is False
