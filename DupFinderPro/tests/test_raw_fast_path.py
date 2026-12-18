"""Tests for Embedded RAW JPEG Fast-Path, Minimum-Resolution Guards, LibRaw Flip Rotation,
Zero-Pixel RAW Header/EXIF Probing (TIFF/ORF/RW2/RAF/CR3), and Pinned MODEL_CATALOG SHA-256s.
"""

from __future__ import annotations

from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
import re
import struct
from types import SimpleNamespace
from typing import Any

import numpy as np
from PIL import Image
import pytest

from backend.library_sync import _extract_basic_image_meta
from backend.quality_utils import extract_exif_summary, extract_gear_exif_fast
from backend.text_search import MODEL_CATALOG
import utils.image_io as image_io
from utils.image_io import open_image_header_safe, open_image_safe
from utils.thumbnail_cache import ThumbnailLoader


def _make_jpeg_bytes(width: int, height: int, color: tuple[int, int, int] = (210, 40, 60), orientation: int = 1) -> bytes:
    im = Image.new("RGB", (width, height), color)
    ex = Image.Exif()
    ex[271] = "Sony"
    ex[272] = "ILCE-7RM5"
    ex[274] = orientation
    buf = BytesIO()
    im.save(buf, format="JPEG", quality=90, exif=ex.tobytes())
    return buf.getvalue()


class _FakeThumbFormat:
    JPEG = "JPEG"
    BITMAP = "BITMAP"


class _FakeRawContext:
    def __init__(
        self,
        *,
        raw_w: int = 6000,
        raw_h: int = 4000,
        flip: int = 0,
        thumb_fmt: str = "JPEG",
        thumb_data: Any = None,
        postprocess_rgb: np.ndarray | None = None,
    ) -> None:
        self.sizes = SimpleNamespace(width=raw_w, height=raw_h, flip=flip)
        self._thumb = SimpleNamespace(format=thumb_fmt, data=thumb_data)
        self._postprocess_rgb = (
            postprocess_rgb
            if postprocess_rgb is not None
            else np.full((raw_h // 2, raw_w // 2, 3), 128, dtype=np.uint8)
        )
        self.postprocess_called = 0

    def extract_thumb(self):
        return self._thumb

    def postprocess(self, **_kwargs):
        self.postprocess_called += 1
        return self._postprocess_rgb


def test_model_catalog_all_entries_have_pinned_sha256() -> None:
    assert len(MODEL_CATALOG) >= 8
    for entry in MODEL_CATALOG:
        files = entry.get("files") or ()
        assert len(files) >= 1
        for fspec in files:
            assert str(fspec["url"]).startswith("https://")
            assert re.fullmatch(r"[0-9a-f]{64}", str(fspec.get("sha256") or "")), (
                f"Missing 64-hex SHA-256 on {entry['id']}/{fspec['filename']}"
            )


def test_raw_embedded_jpeg_fast_path_preserves_lazy_jpeg_for_draft(tmp_path: Path, monkeypatch) -> None:
    raw_path = tmp_path / "DSC0001.ARW"
    raw_path.write_bytes(b"FAKE_RAW_BYTES")

    jpeg_bytes = _make_jpeg_bytes(2400, 1600, color=(30, 140, 220), orientation=1)
    fake_raw = _FakeRawContext(raw_w=6000, raw_h=4000, flip=0, thumb_fmt="JPEG", thumb_data=jpeg_bytes)

    @contextmanager
    def _fake_imread(_fh):
        yield fake_raw

    fake_rawpy = SimpleNamespace(ThumbFormat=_FakeThumbFormat, imread=_fake_imread)
    monkeypatch.setattr(image_io, "RAW_SUPPORTED", True)
    monkeypatch.setattr(image_io, "_get_rawpy", lambda: fake_rawpy)

    # 1. Without max_dim: yields lazy unloaded JPEG (format == 'JPEG', full dimensions preserved)
    with open_image_safe(str(raw_path)) as img:
        assert img.format == "JPEG"
        assert img.size == (2400, 1600)
        img.draft("RGB", (300, 200))
        assert max(img.size) <= 600
    assert fake_raw.postprocess_called == 0

    # 2. With max_dim=256 (ThumbnailLoader): decodes embedded JPEG via draft() without calling postprocess()
    thumb = ThumbnailLoader._load_thumbnail(str(raw_path), (256, 256))
    assert thumb is not None
    assert max(thumb.size) == 256
    assert fake_raw.postprocess_called == 0


def test_raw_tiny_postage_stamp_thumb_rejected_for_postprocess_fallback(tmp_path: Path, monkeypatch) -> None:
    raw_path = tmp_path / "LEGACY_01.DNG"
    raw_path.write_bytes(b"FAKE_DNG")

    # Legacy 160x120 IFD0 thumbnail inside a 4288x2848 DSLR RAW -> must be rejected in favor of postprocess
    tiny_jpeg = _make_jpeg_bytes(160, 120, color=(90, 90, 90))
    crisp_rgb = np.zeros((1000, 1500, 3), dtype=np.uint8)
    crisp_rgb[:, :, 1] = 200
    fake_raw = _FakeRawContext(
        raw_w=4288,
        raw_h=2848,
        flip=0,
        thumb_fmt="JPEG",
        thumb_data=tiny_jpeg,
        postprocess_rgb=crisp_rgb,
    )

    @contextmanager
    def _fake_imread(_fh):
        yield fake_raw

    fake_rawpy = SimpleNamespace(ThumbFormat=_FakeThumbFormat, imread=_fake_imread)
    monkeypatch.setattr(image_io, "RAW_SUPPORTED", True)
    monkeypatch.setattr(image_io, "_get_rawpy", lambda: fake_rawpy)

    with open_image_safe(str(raw_path), max_dim=1600) as img:
        assert img.size == (1500, 1000)
    assert fake_raw.postprocess_called == 1


def test_raw_portrait_libraw_flip_rotates_once_without_double_rotation(tmp_path: Path, monkeypatch) -> None:
    raw_path = tmp_path / "PORTRAIT.CR3"
    raw_path.write_bytes(b"FAKE_CR3")

    # Landscape 1200x800 embedded JPEG with inner Orientation=1, but outer LibRaw flip=6 (90 deg CW -> 800x1200)
    unrotated_jpeg = _make_jpeg_bytes(1200, 800, color=(200, 50, 50), orientation=1)
    fake_raw = _FakeRawContext(raw_w=6000, raw_h=4000, flip=6, thumb_fmt="JPEG", thumb_data=unrotated_jpeg)

    @contextmanager
    def _fake_imread(_fh):
        yield fake_raw

    fake_rawpy = SimpleNamespace(ThumbFormat=_FakeThumbFormat, imread=_fake_imread)
    monkeypatch.setattr(image_io, "RAW_SUPPORTED", True)
    monkeypatch.setattr(image_io, "_get_rawpy", lambda: fake_rawpy)

    thumb = ThumbnailLoader._load_thumbnail(str(raw_path), (240, 240))
    assert thumb is not None
    w, h = thumb.size
    assert h > w, f"Expected portrait thumbnail after LibRaw flip=6, got {thumb.size}"
    assert fake_raw.postprocess_called == 0


def test_zero_pixel_header_probe_for_tiff_olympus_fuji_and_canon_cr3(tmp_path: Path, monkeypatch) -> None:
    # Disable rawpy so header probing proves pure zero-pixel binary EXIF parsing on ORF, RAF, and CR3
    monkeypatch.setattr(image_io, "RAW_SUPPORTED", False)

    # 1. Olympus .ORF (`IIRO` little-endian / `MMOR` big-endian header)
    from PIL import TiffImagePlugin

    ifd_le = TiffImagePlugin.ImageFileDirectory_v2(b"II*\x00\x08\x00\x00\x00")
    ifd_le[256] = 5184
    ifd_le[257] = 3888
    ifd_le[271] = "OM Digital Solutions"
    ifd_le[272] = "OM-1"
    orf_bytes = b"IIRO\x08\x00\x00\x00" + ifd_le.tobytes(8)
    orf_path = tmp_path / "P1010001.ORF"
    orf_path.write_bytes(orf_bytes)

    with open_image_header_safe(str(orf_path)) as hdr:
        assert hdr.size == (5184, 3888)
        assert hdr.getexif().get(272) == "OM-1"

    summary_orf = extract_exif_summary(str(orf_path))
    assert summary_orf["camera"] == "OM Digital Solutions OM-1"
    assert summary_orf["dimensions"] == [5184, 3888]

    # 2. Canon .CR3 (`ftypcrx ` + `moov -> uuid -> CMT1 + CMT2`)
    def _box(btype: bytes, payload: bytes) -> bytes:
        return struct.pack(">I4s", 8 + len(payload), btype) + payload

    ex_cmt1 = Image.Exif()
    ex_cmt1[256] = 8192
    ex_cmt1[257] = 5464
    ex_cmt1[271] = "Canon"
    ex_cmt1[272] = "Canon EOS R5"
    ex_cmt1[306] = "2026:07:15 18:22:10"

    ex_cmt2 = Image.Exif()
    ex_cmt2[42036] = "RF24-70mm F2.8 L IS USM"  # LensModel
    ex_cmt2[34855] = 400  # ISO
    ex_cmt2[36867] = "2026:07:15 18:22:10"

    canon_uuid = bytes.fromhex("85c0b687820f11e08111f4ce462b6a48")
    uuid_payload = canon_uuid + _box(b"CMT1", ex_cmt1.tobytes()[6:]) + _box(b"CMT2", ex_cmt2.tobytes()[6:])
    cr3_bytes = _box(b"ftyp", b"crx \x00\x00\x00\x01crx isom") + _box(b"moov", _box(b"uuid", uuid_payload))
    cr3_path = tmp_path / "IMG_0042.CR3"
    cr3_path.write_bytes(cr3_bytes)

    gear = extract_gear_exif_fast(str(cr3_path))
    assert gear["camera"] == "Canon EOS R5"
    assert gear["lens_model"] == "RF24-70mm F2.8 L IS USM"
    assert gear["iso"] == 400
    assert gear["date_taken"] == "2026:07:15 18:22:10"

    lib_meta = _extract_basic_image_meta(str(cr3_path))
    assert lib_meta["width"] == 8192
    assert lib_meta["height"] == 5464
    assert "EOS R5" in lib_meta["camera"]
    assert "24-70" in lib_meta["lens"]
    assert lib_meta["iso"] == 400
    assert lib_meta["exif_ts"] is not None

    # 3. Fujifilm .RAF (`FUJIFILMCCD-RAW ` with embedded JPEG offset at bytes 84..88)
    raf_jpg = _make_jpeg_bytes(6240, 4160, color=(40, 80, 120))
    header = bytearray(128)
    header[:16] = b"FUJIFILMCCD-RAW "
    struct.pack_into(">I", header, 84, 128)
    struct.pack_into(">I", header, 88, len(raf_jpg))
    raf_path = tmp_path / "DSCF1001.RAF"
    raf_path.write_bytes(bytes(header) + raf_jpg)

    raf_summary = extract_exif_summary(str(raf_path))
    assert raf_summary["dimensions"] == [6240, 4160]
    assert "ILCE-7RM5" in (raf_summary["camera"] or "")


def test_sony_arw_1616_preview_fast_for_review_and_upgrades_on_1to1_zoom(tmp_path: Path, monkeypatch) -> None:
    """Authentic Sony 24-MP .ARW (6000x4000 sensor, 1616x1080 embedded JPEG, IFD0=1616x1080 + ExifIFD=6000x4000)."""
    from PIL import TiffImagePlugin

    # Build authentic Sony .ARW little-endian TIFF header where IFD0 has preview size 1616x1080
    # and ExifIFD (0x8769) holds true 6000x4000 sensor dimensions + Sony lens metadata.
    exif_sub = TiffImagePlugin.ImageFileDirectory_v2(b"II*\x00\x08\x00\x00\x00")
    exif_sub[40962] = 6000  # ExifImageWidth
    exif_sub[40963] = 4000  # ExifImageHeight
    exif_sub[42036] = "FE 90mm F2.8 Macro G OSS"
    exif_sub[34855] = 100
    exif_sub[36867] = "2026:09:01 14:10:00"
    sub_bytes = exif_sub.tobytes(256)

    ifd0 = TiffImagePlugin.ImageFileDirectory_v2(b"II*\x00\x08\x00\x00\x00")
    ifd0[256] = 1616  # Sony IFD0 preview width
    ifd0[257] = 1080  # Sony IFD0 preview height
    ifd0[271] = "SONY"
    ifd0[272] = "ILCE-7M3"
    ifd0[0x8769] = 256  # Pointer to ExifIFD at byte offset 256
    ifd0_bytes = ifd0.tobytes(8)
    assert len(ifd0_bytes) < 248
    arw_header = b"II*\x00\x08\x00\x00\x00" + ifd0_bytes.ljust(248, b"\x00") + sub_bytes

    arw_path = tmp_path / "DSC04200.ARW"
    arw_path.write_bytes(arw_header)

    # 1. Zero-pixel header probe resolves true 6000x4000 sensor size (NOT 1616x1080 IFD0 preview!) + Sony lens
    monkeypatch.setattr(image_io, "RAW_SUPPORTED", False)
    meta = _extract_basic_image_meta(str(arw_path))
    assert (meta["width"], meta["height"]) == (6000, 4000)
    assert "ILCE-7M3" in meta["camera"]
    assert "FE 90mm F2.8 Macro G OSS" in meta["lens"]
    assert meta["iso"] == 100

    # 2. Pixel fast-path: Sony 1616x1080 embedded JPEG is used instantly for Grid (256), Compare (1400) & Review (1600),
    #    and automatically upgrades to 3000x2000 LibRaw postprocess when zooming 1:1 (max_dim=3200)!
    sony_preview_jpg = _make_jpeg_bytes(1616, 1080, color=(40, 170, 90), orientation=1)
    half_sensor_rgb = np.full((2000, 3000, 3), 180, dtype=np.uint8)
    fake_raw = _FakeRawContext(
        raw_w=6000,
        raw_h=4000,
        flip=0,
        thumb_fmt="JPEG",
        thumb_data=sony_preview_jpg,
        postprocess_rgb=half_sensor_rgb,
    )

    @contextmanager
    def _fake_imread(_fh):
        yield fake_raw

    fake_rawpy = SimpleNamespace(ThumbFormat=_FakeThumbFormat, imread=_fake_imread)
    monkeypatch.setattr(image_io, "RAW_SUPPORTED", True)
    monkeypatch.setattr(image_io, "_get_rawpy", lambda: fake_rawpy)

    for fast_dim in (256, 1400, 1600):
        with open_image_safe(str(arw_path), max_dim=fast_dim) as im:
            assert im.size[0] <= 1616
    assert fake_raw.postprocess_called == 0

    # 1:1 zoom request (max_dim=3200) -> 0.75 * 3200 = 2400 > 1616 -> upgrades to 3000x2000 sensor demosaic!
    with open_image_safe(str(arw_path), max_dim=3200) as im_zoom:
        assert im_zoom.size == (3000, 2000)
    assert fake_raw.postprocess_called == 1


def test_lite_ai_setup_banner_dom_and_settings_roundtrip(tmp_path: Path, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    import web_api.server as server_mod

    settings_path = tmp_path / "settings.json"
    monkeypatch.setattr(server_mod, "SETTINGS_FILE", str(settings_path))
    monkeypatch.setattr(server_mod, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(server_mod, "LAST_SESSION_FILE", str(tmp_path / "last_session.json"))

    app = server_mod.create_app()
    with TestClient(app) as client:
        html = client.get("/").text
        for dom_id in (
            "ai-setup-banner",
            "ai-setup-banner-text",
            "btn-ai-setup-install",
            "btn-ai-setup-manage",
            "btn-ai-setup-dismiss",
        ):
            assert f'id="{dom_id}"' in html

        boot = client.get("/api/bootstrap").json()
        assert boot["settings"]["dismissed_ai_setup_banner"] is False

        r_patch = client.patch("/api/settings", json={"dismissed_ai_setup_banner": True})
        assert r_patch.status_code == 200
        assert r_patch.json()["dismissed_ai_setup_banner"] is True

    app_reloaded = server_mod.create_app()
    with TestClient(app_reloaded) as client2:
        assert client2.get("/api/settings").json()["dismissed_ai_setup_banner"] is True


def test_fast_cull_loupe_auto_advance_persistence_and_ui_markers(tmp_path: Path, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    import web_api.server as server_mod

    settings_path = tmp_path / "settings_loupe.json"
    monkeypatch.setattr(server_mod, "SETTINGS_FILE", str(settings_path))
    monkeypatch.setattr(server_mod, "PEOPLE_DB", str(tmp_path / "people_loupe.db"))
    monkeypatch.setattr(server_mod, "LAST_SESSION_FILE", str(tmp_path / "last_session_loupe.json"))

    app = server_mod.create_app()
    with TestClient(app) as client:
        boot = client.get("/api/bootstrap").json()
        assert boot["settings"]["loupe_auto_advance"] is True

        r_patch = client.patch("/api/settings", json={"loupe_auto_advance": False})
        assert r_patch.status_code == 200
        assert r_patch.json()["loupe_auto_advance"] is False

        rev_js = client.get("/static/review.js").text
        for marker in (
            "togglePickCurrent",
            "toggleRejectCurrent",
            "unflagCurrent",
            "_preloadUpcomingSinglePhotos",
            "rev-btn-auto-advance",
        ):
            assert marker in rev_js

        insp_html = client.get("/static/inspector.html").text
        assert 'id="btn-pop-insp-auto-adv"' in insp_html

    app_reloaded = server_mod.create_app()
    with TestClient(app_reloaded) as client2:
        assert client2.get("/api/settings").json()["loupe_auto_advance"] is False


def test_all_scan_and_ai_pipelines_use_raw_fast_path_and_preserve_native_24mp_dimensions(
    tmp_path: Path, monkeypatch
) -> None:
    """Verifies that Scanner, dHash/pHash, AI Embeddings, Quality, Auto-Tagger, Face Decode,
    VLM, Gallery Export, and Photobook Print Check all bypass LibRaw Bayer postprocess() on
    24-MP Sony .ARW files while preserving true 6000x4000 sensor resolution and outer EXIF.
    """
    import io
    from PIL import Image, TiffImagePlugin
    import backend.hashing_utils as hu
    from backend.ai_embeddings import AIEmbeddingEngine
    from backend.auto_tagger import extract_deterministic_tags
    from backend.commands import _resolve_date_subdir
    from backend.face_culling import _decode_rgb_image
    from backend.gallery_export import _encode_image_data_uri
    from backend.photobook_sequencer import check_print_readiness, extract_color_palette
    from backend.quality_utils import compute_image_quality
    from backend.scanner import _extract_capture_timestamp
    from backend.vlm_copilot import encode_image_for_vlm

    # Isolate HashCache to tmp_path so every pipeline executes fresh uncached paths
    isolated_cache = hu.HashCache(str(tmp_path / "fast_pipeline_cache.db"))
    monkeypatch.setattr(hu, "_default_cache", isolated_cache)

    # Build authentic Sony .ARW outer TIFF header WITH full EXIF (90mm telephoto, Sep 2026),
    # paired with an embedded 1616x1080 JPEG that intentionally has ZERO inner EXIF!
    exif_sub = TiffImagePlugin.ImageFileDirectory_v2(b"II*\x00\x08\x00\x00\x00")
    exif_sub[40962] = 6000
    exif_sub[40963] = 4000
    exif_sub[41989] = 90  # FocalLengthIn35mmFilm -> telephoto
    exif_sub[42036] = "FE 90mm F2.8 Macro G OSS"
    exif_sub[34855] = 100
    exif_sub[36867] = "2026:09:14 08:30:00"
    sub_bytes = exif_sub.tobytes(256)

    ifd0 = TiffImagePlugin.ImageFileDirectory_v2(b"II*\x00\x08\x00\x00\x00")
    ifd0[256] = 1616
    ifd0[257] = 1080
    ifd0[271] = "SONY"
    ifd0[272] = "ILCE-7M4"
    ifd0[0x8769] = 256
    ifd0_bytes = ifd0.tobytes(8)
    arw_header = b"II*\x00\x08\x00\x00\x00" + ifd0_bytes.ljust(248, b"\x00") + sub_bytes

    arw_path = tmp_path / "DSC09901.ARW"
    arw_path.write_bytes(arw_header)

    # Stripped-EXIF 1616x1080 gradient preview JPEG
    arr = np.zeros((1080, 1616, 3), dtype=np.uint8)
    arr[:, :, 0] = np.linspace(20, 230, 1616, dtype=np.uint8)[None, :]
    arr[:, :, 1] = np.linspace(40, 200, 1080, dtype=np.uint8)[:, None]
    arr[::16, :, :] = 250  # crisp horizontal detail for sharpness & dHash
    jbuf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(jbuf, format="JPEG", quality=90)
    stripped_preview_bytes = jbuf.getvalue()

    fake_raw = _FakeRawContext(
        raw_w=6000,
        raw_h=4000,
        flip=0,
        thumb_fmt="JPEG",
        thumb_data=stripped_preview_bytes,
        postprocess_rgb=np.full((2000, 3000, 3), 128, dtype=np.uint8),
    )

    @contextmanager
    def _fake_imread(_fh):
        yield fake_raw

    fake_rawpy = SimpleNamespace(ThumbFormat=_FakeThumbFormat, imread=_fake_imread)
    monkeypatch.setattr(image_io, "RAW_SUPPORTED", True)
    monkeypatch.setattr(image_io, "_get_rawpy", lambda: fake_rawpy)

    # 1. Perceptual hashing (dHash & pHash) preserves true 6000x4000 RAW sensor resolution
    _, h_int, h_res = hu.perceptual_hash_image_fast(str(arw_path), "dHash")
    assert h_int is not None
    assert h_res == (6000, 4000)

    # 2. AI Embedding Engine preserves true 6000x4000 RAW sensor resolution
    eng = AIEmbeddingEngine(models_dir=str(tmp_path / "no_models_fallback"))
    _, vec, emb_res = eng.compute_embedding(str(arw_path))
    assert vec is not None and vec.size > 0
    assert emb_res == (6000, 4000)

    # 3. Quality scoring reads true 24-MP resolution AND outer RAW TIFF EXIF fallback
    q = compute_image_quality(str(arw_path))
    assert q["has_exif"] is True
    assert q["quality_score"] > 0
    assert q["sharpness"] > 0

    # 4. Header-only Burst Timestamp & Consolidate Date Subdir (0 pixels decoded)
    ts = _extract_capture_timestamp({"path": str(arw_path), "mtime": 1000.0})
    assert ts > 1_700_000_000
    assert _resolve_date_subdir(str(arw_path)) == "2026/2026-09"

    # 5. Deterministic Auto-Tagger reads outer RAW EXIF (90mm -> telephoto, Sep -> autumn)
    dtags = extract_deterministic_tags(str(arw_path), include_season=True)
    assert "telephoto" in dtags
    assert "autumn" in dtags

    # 6. Face decode, VLM encoder, Gallery Export, Palette & 300-DPI Print Readiness
    face_rgb = _decode_rgb_image(str(arw_path))
    assert face_rgb is not None and face_rgb.mode == "RGB"
    vlm_b64 = encode_image_for_vlm(str(arw_path), max_edge=640)
    assert len(vlm_b64) > 100
    uri, gw, gh = _encode_image_data_uri(str(arw_path), max_dim=480, quality=80, bg_rgb=(0, 0, 0))
    assert uri.startswith("data:image/jpeg;base64,") and max(gw, gh) <= 480
    pal = extract_color_palette(str(arw_path), hash_cache=isolated_cache)
    assert len(pal["colors"]) == 5
    pr = check_print_readiness([{"path": str(arw_path)}], hash_cache=isolated_cache)
    assert (pr[0]["width"], pr[0]["height"]) == (6000, 4000)
    assert pr[0]["max_print_size"] == "A2 (42×59 cm)"

    # ZERO LibRaw Bayer postprocess() calls across ALL 10 pipelines!
    assert fake_raw.postprocess_called == 0




