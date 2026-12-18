"""Centralized safe image & RAW fast-path opener with optional HEIC/HEIF (pillow-heif) and RAW (rawpy) support."""

from __future__ import annotations

from contextlib import contextmanager
import importlib.util
from io import BytesIO
import logging
import os
import struct
import threading
from typing import Any, Generator, Optional

from PIL import Image, ImageOps

try:
    from config import SUPPORTED_HEIC_EXTENSIONS, SUPPORTED_RAW_EXTENSIONS
except ImportError:
    SUPPORTED_HEIC_EXTENSIONS = (".heic", ".heif")
    SUPPORTED_RAW_EXTENSIONS = (
        ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2",
        ".dng", ".orf", ".rw2", ".raf", ".pef",
    )

logger = logging.getLogger(__name__)

# Fast startup probe (~0.1ms via find_spec instead of ~700ms eager imports).
# Actual libraries are imported lazily on first HEIC / RAW open.
HEIC_SUPPORTED = importlib.util.find_spec("pillow_heif") is not None
RAW_SUPPORTED = importlib.util.find_spec("rawpy") is not None

_heif_lock = threading.Lock()
_heif_registered = False
_rawpy_lock = threading.Lock()
_rawpy: Any = None
_rawpy_loaded = False

_TAG_IMAGE_WIDTH = 256
_TAG_IMAGE_LENGTH = 257
_TAG_ORIENTATION = 274
_TAG_EXIF_IFD = 0x8769
_TAG_GPS_IFD = 34853
_TAG_EXIF_WIDTH = 40962
_TAG_EXIF_HEIGHT = 40963

# Canon CR3 ISO-BMFF Exif UUID (85c0b687-820f-11e0-8111-f4ce462b6a48)
_CANON_CR3_META_UUID = bytes.fromhex("85c0b687820f11e08111f4ce462b6a48")

# LibRaw `sizes.flip` -> EXIF Orientation tag 274 mapping
_LIBRAW_FLIP_TO_EXIF_ORIENTATION: dict[int, int] = {
    0: 1,
    3: 3,  # 180 deg
    5: 8,  # 90 deg CCW (270 CW)
    6: 6,  # 90 deg CW
}


def _ensure_heif_registered() -> bool:
    global _heif_registered, HEIC_SUPPORTED
    if _heif_registered:
        return True
    if not HEIC_SUPPORTED:
        return False
    with _heif_lock:
        if _heif_registered:
            return True
        try:
            import pillow_heif  # type: ignore

            pillow_heif.register_heif_opener()
            _heif_registered = True
            return True
        except Exception:
            HEIC_SUPPORTED = False
            return False


def _get_rawpy() -> Any:
    global _rawpy, _rawpy_loaded, RAW_SUPPORTED
    if _rawpy_loaded:
        return _rawpy
    if not RAW_SUPPORTED:
        return None
    with _rawpy_lock:
        if _rawpy_loaded:
            return _rawpy
        try:
            import rawpy as _rawpy_mod  # type: ignore

            _rawpy = _rawpy_mod
            _rawpy_loaded = True
            return _rawpy
        except Exception:
            RAW_SUPPORTED = False
            _rawpy_loaded = True
            return None


_RAW_EXT_SET = frozenset(ext.lower() for ext in SUPPORTED_RAW_EXTENSIONS)
_HEIC_EXT_SET = frozenset(ext.lower() for ext in SUPPORTED_HEIC_EXTENSIONS)


def is_raw_path(path: str) -> bool:
    if not path or not isinstance(path, str):
        return False
    return os.path.splitext(path)[1].lower() in _RAW_EXT_SET


def is_heic_path(path: str) -> bool:
    if not path or not isinstance(path, str):
        return False
    return os.path.splitext(path)[1].lower() in _HEIC_EXT_SET


@contextmanager
def _imread_rawpy_safe(rawpy_mod: Any, path: str) -> Generator[Any, None, None]:
    """Opens a RAW file via a Python binary stream so Windows `\\\\?\\` long & Unicode paths work reliably."""
    with open(path, "rb") as fh:
        with rawpy_mod.imread(fh) as raw:
            yield raw


def _compute_min_embedded_edge(raw_w: int, raw_h: int, max_dim: Optional[int]) -> int:
    """Computes the minimum acceptable long-edge pixel size for an embedded RAW preview.

    - Rejects tiny legacy IFD0 postage-stamp thumbnails (e.g. 160x120 in older DNG/NEF files).
    - Accepts standard Sony `.ARW` medium previews (e.g. 1616x1080 or 1440x1080) during normal
      Grid/Survey/Compare/Review (`max_dim <= 1600` -> `0.75 * max_dim`), while automatically
      upgrading to crisp `raw.postprocess(half_size=True)` when zooming 1:1 (`max_dim >= 2400`).
    """
    sensor_long = max(int(raw_w or 0), int(raw_h or 0))
    sensor_cap = (sensor_long // 2) if sensor_long > 0 else 1024
    if max_dim is not None and max_dim > 0:
        scaled_req = int(round(int(max_dim) * 0.75))
        desired = min(scaled_req, sensor_cap)
    else:
        desired = min(640, sensor_cap)
    if sensor_long > 0 and sensor_long < 480:
        return max(1, sensor_long // 2)
    return max(240, desired)


def _apply_exif_orientation_in_memory(img: Image.Image, orientation: int) -> Image.Image:
    """Applies EXIF orientation (1..8) and strips tag 274 so downstream callers never double-rotate."""
    if orientation == 2:
        out = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    elif orientation == 3:
        out = img.transpose(Image.Transpose.ROTATE_180)
    elif orientation == 4:
        out = img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    elif orientation == 5:
        out = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT).transpose(Image.Transpose.ROTATE_90)
    elif orientation == 6:
        out = img.transpose(Image.Transpose.ROTATE_270)
    elif orientation == 7:
        out = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT).transpose(Image.Transpose.ROTATE_270)
    elif orientation == 8:
        out = img.transpose(Image.Transpose.ROTATE_90)
    else:
        return img

    if out is not img:
        try:
            img.close()
        except Exception:
            pass
    out.info.pop("exif", None)
    try:
        exif = out.getexif()
        if exif and _TAG_ORIENTATION in exif:
            exif[_TAG_ORIENTATION] = 1
    except Exception:
        pass
    return out


@contextmanager
def _open_raw_fast_context(
    path: str,
    max_dim: Optional[int] = None,
) -> Generator[Image.Image, None, None]:
    """Fast-path RAW context manager.

    1. Extracts the embedded JPEG preview from the RAW header (~2-5 ms, zero demosaic).
    2. Keeps the `BytesIO` stream alive WITHOUT eagerly calling `img.load()`, preserving
       `img.format == "JPEG"` so `libjpeg` DCT `draft()` scaling decodes at 1/8..1/2 resolution!
    3. Rejects tiny legacy 160x120 postage-stamp thumbnails via `_compute_min_embedded_edge`
       and falls back cleanly to `raw.postprocess(half_size=True, use_camera_wb=True)`.
    4. Honors both inner JPEG EXIF Orientation and outer LibRaw `raw.sizes.flip` portrait flags.
    """
    rawpy_mod = _get_rawpy()
    if not RAW_SUPPORTED or rawpy_mod is None:
        raise OSError("RAW support unavailable (rawpy not installed)")

    buf: Optional[BytesIO] = None
    img: Optional[Image.Image] = None
    try:
        with _imread_rawpy_safe(rawpy_mod, path) as raw:
            sizes = getattr(raw, "sizes", None)
            raw_w = int(getattr(sizes, "width", 0) or 0)
            raw_h = int(getattr(sizes, "height", 0) or 0)
            raw_flip = int(getattr(sizes, "flip", 0) or 0)
            min_edge = _compute_min_embedded_edge(raw_w, raw_h, max_dim)

            try:
                thumb = raw.extract_thumb()
                if thumb.format == rawpy_mod.ThumbFormat.JPEG and thumb.data:
                    cand_buf = BytesIO(thumb.data)
                    cand_img = Image.open(cand_buf)
                    tw, th = cand_img.size
                    if max(tw, th) >= min_edge:
                        buf = cand_buf
                        inner_orient = 1
                        try:
                            ex = cand_img.getexif()
                            if ex:
                                inner_orient = int(ex.get(_TAG_ORIENTATION, 1) or 1)
                        except Exception:
                            inner_orient = 1

                        eff_orient = (
                            inner_orient
                            if inner_orient != 1
                            else _LIBRAW_FLIP_TO_EXIF_ORIENTATION.get(raw_flip, 1)
                        )

                        if max_dim is not None and max_dim > 0 and cand_img.format == "JPEG":
                            try:
                                cand_img.draft("RGB", (int(max_dim), int(max_dim)))
                            except Exception:
                                pass

                        if eff_orient != 1:
                            if max_dim is not None and max_dim > 0 and max(cand_img.size) > int(max_dim) * 4:
                                cand_img.thumbnail(
                                    (int(max_dim) * 2, int(max_dim) * 2),
                                    Image.Resampling.BILINEAR,
                                    reducing_gap=2.0,
                                )
                            cand_img = _apply_exif_orientation_in_memory(cand_img, eff_orient)

                        img = cand_img
                    else:
                        logger.debug(
                            "RAW embedded JPEG %dx%d below min_edge=%d for %s; falling back to postprocess.",
                            tw,
                            th,
                            min_edge,
                            path,
                        )
                        cand_img.close()
                        cand_buf.close()
                elif (
                    thumb.format == rawpy_mod.ThumbFormat.BITMAP
                    and not isinstance(thumb.data, bytes)
                    and getattr(thumb.data, "ndim", 0) >= 2
                ):
                    bh, bw = int(thumb.data.shape[0]), int(thumb.data.shape[1])
                    if max(bw, bh) >= min_edge:
                        bmp_img = Image.fromarray(thumb.data)
                        eff_orient = _LIBRAW_FLIP_TO_EXIF_ORIENTATION.get(raw_flip, 1)
                        if eff_orient != 1:
                            bmp_img = _apply_exif_orientation_in_memory(bmp_img, eff_orient)
                        img = bmp_img
            except Exception as e:
                logger.debug("RAW embedded thumb unavailable for %s (%s); using half-size postprocess.", path, e)

            if img is None:
                rgb = raw.postprocess(half_size=True, use_camera_wb=True)
                img = Image.fromarray(rgb)

            if img is not None and raw_w > 0 and raw_h > 0:
                nat_w, nat_h = raw_w, raw_h
                nat_orient = _LIBRAW_FLIP_TO_EXIF_ORIENTATION.get(raw_flip, 1)
                if nat_orient in (5, 6, 7, 8) and (raw_flip in (5, 6) or nat_w > nat_h):
                    nat_w, nat_h = nat_h, nat_w
                img.info["native_size"] = (int(nat_w), int(nat_h))

        yield img
    finally:
        if img is not None:
            try:
                img.close()
            except Exception:
                pass
        if buf is not None:
            try:
                buf.close()
            except Exception:
                pass


def get_native_image_size(img: Any) -> tuple[int, int]:
    """Returns the true native full-resolution `(width, height)` before DCT `draft()` or RAW preview downscaling."""
    info = getattr(img, "info", None)
    if isinstance(info, dict):
        ns = info.get("native_size")
        if isinstance(ns, tuple) and len(ns) == 2 and int(ns[0]) > 0 and int(ns[1]) > 0:
            return (int(ns[0]), int(ns[1]))
    return (int(getattr(img, "width", 0)), int(getattr(img, "height", 0)))


@contextmanager
def open_image_safe(
    path: str,
    *,
    max_dim: Optional[int] = None,
) -> Generator[Image.Image, None, None]:
    """Context manager that opens standard images, HEIC/HEIF (via pillow-heif), and camera RAWs.

    Pass optional ``max_dim`` (e.g. ``max_dim=256`` for thumbnails or ``max_dim=1600`` for previews)
    to enable C-level ``libjpeg`` DCT ``draft()`` downscaling and minimum-resolution preview guards
    on embedded RAW JPEGs before any pixel buffer is allocated.
    """
    if is_raw_path(path):
        with _open_raw_fast_context(path, max_dim=max_dim) as img:
            yield img
    else:
        if is_heic_path(path):
            _ensure_heif_registered()
        with Image.open(path) as img:
            if "native_size" not in img.info and img.width > 0 and img.height > 0:
                img.info["native_size"] = (int(img.width), int(img.height))
            yield img


# ---------------------------------------------------------------------------
# Zero-Pixel Header-Only EXIF & Dimension Fast-Path for RAW & Standard Media
# ---------------------------------------------------------------------------


class _CompositeExif:
    """Lightweight dict-like EXIF container compatible with `PIL.Image.Exif` (`getexif()` / `get_ifd()`)."""

    def __init__(
        self,
        base: Optional[dict[int, Any]] = None,
        exif_ifd: Optional[dict[int, Any]] = None,
        gps_ifd: Optional[dict[int, Any]] = None,
    ) -> None:
        self._base: dict[int, Any] = dict(base or {})
        self._exif_ifd: dict[int, Any] = dict(exif_ifd or {})
        self._gps_ifd: dict[int, Any] = dict(gps_ifd or {})
        if self._gps_ifd and _TAG_GPS_IFD not in self._base:
            self._base[_TAG_GPS_IFD] = self._gps_ifd

    def __bool__(self) -> bool:
        return bool(self._base or self._exif_ifd or self._gps_ifd)

    def __iter__(self):
        return iter(self._base)

    def __len__(self) -> int:
        return len(self._base)

    def __getitem__(self, key: int) -> Any:
        return self._base[key]

    def items(self):
        return self._base.items()

    def keys(self):
        return self._base.keys()

    def values(self):
        return self._base.values()

    def get(self, key: int, default: Any = None) -> Any:
        return self._base.get(key, default)

    def get_ifd(self, tag: int) -> dict[int, Any]:
        if tag == _TAG_EXIF_IFD:
            return self._exif_ifd
        if tag == _TAG_GPS_IFD:
            return self._gps_ifd
        val = self._base.get(tag)
        return dict(val) if isinstance(val, dict) else {}


class _RawHeaderProxy:
    """Zero-pixel header proxy exposing `.width`, `.height`, `.size`, and `.getexif()`."""

    format = "RAW"

    def __init__(self, width: int, height: int, exif: _CompositeExif) -> None:
        self.width = int(width)
        self.height = int(height)
        self.size = (self.width, self.height)
        self._exif = exif

    def getexif(self) -> _CompositeExif:
        return self._exif


def _load_tiff_exif_blob(blob: bytes) -> tuple[dict[int, Any], dict[int, Any], dict[int, Any]]:
    """Parses a raw TIFF header (`II*\\x00`, `MM\\x00*`, Olympus `IIRO`/`MMOR`, Panasonic `IIU\\x00`) via Pillow."""
    if len(blob) < 8:
        return {}, {}, {}
    magic = blob[:4]
    if magic in (b"IIRO", b"IIRS", b"IIU\x00"):
        blob = b"II*\x00" + blob[4:]
    elif magic == b"MMOR":
        blob = b"MM\x00*" + blob[4:]
    elif magic not in (b"II*\x00", b"MM\x00*"):
        return {}, {}, {}

    ex = Image.Exif()
    try:
        ex.load(blob)
    except Exception:
        return {}, {}, {}
    base = dict(ex)
    sub: dict[int, Any] = {}
    gps: dict[int, Any] = {}
    try:
        ifd_e = ex.get_ifd(_TAG_EXIF_IFD)
        if ifd_e:
            sub = dict(ifd_e)
    except Exception:
        pass
    try:
        ifd_g = ex.get_ifd(_TAG_GPS_IFD)
        if ifd_g:
            gps = dict(ifd_g)
    except Exception:
        pass
    return base, sub, gps


def _parse_jpeg_app1_exif(jpeg_bytes: bytes) -> tuple[dict[int, Any], dict[int, Any], dict[int, Any], int, int]:
    """Extracts APP1 EXIF + SOF dimensions from a JPEG header slice without decoding pixels."""
    try:
        with Image.open(BytesIO(jpeg_bytes)) as im:
            w, h = int(im.width), int(im.height)
            ex = im.getexif()
            base = dict(ex) if ex else {}
            sub: dict[int, Any] = {}
            gps: dict[int, Any] = {}
            if ex:
                try:
                    sub = dict(ex.get_ifd(_TAG_EXIF_IFD) or {})
                except Exception:
                    pass
                try:
                    gps = dict(ex.get_ifd(_TAG_GPS_IFD) or {})
                except Exception:
                    pass
            return base, sub, gps, w, h
    except Exception:
        idx = jpeg_bytes.find(b"Exif\x00\x00")
        if idx >= 0:
            b_d, s_d, g_d = _load_tiff_exif_blob(jpeg_bytes[idx + 6 :])
            return b_d, s_d, g_d, 0, 0
        return {}, {}, {}, 0, 0


def _iter_bmff_boxes(buf: bytes, start: int = 0, end: Optional[int] = None):
    """Yields `(box_type, payload_start, payload_end)` for ISO-BMFF boxes inside `buf[start:end]`."""
    limit = len(buf) if end is None else min(len(buf), end)
    pos = start
    while pos + 8 <= limit:
        sz, btype = struct.unpack(">I4s", buf[pos : pos + 8])
        hdr = 8
        if sz == 1:
            if pos + 16 > limit:
                break
            sz = struct.unpack(">Q", buf[pos + 8 : pos + 16])[0]
            hdr = 16
        elif sz == 0:
            sz = limit - pos
        if sz < hdr or pos + sz > limit:
            break
        yield btype, pos + hdr, pos + sz
        pos += sz


def _parse_cr3_bmff_exif(head: bytes) -> tuple[dict[int, Any], dict[int, Any], dict[int, Any]]:
    """Extracts Canon CR3 `moov -> uuid(85c0b687...) -> CMT1/CMT2/CMT4` TIFF EXIF & GPS boxes."""
    base: dict[int, Any] = {}
    sub: dict[int, Any] = {}
    gps: dict[int, Any] = {}
    for btype, p0, p1 in _iter_bmff_boxes(head):
        if btype != b"moov":
            continue
        for sub_type, u0, u1 in _iter_bmff_boxes(head, p0, p1):
            if sub_type == b"uuid" and (u1 - u0) > 24 and head[u0 : u0 + 16] == _CANON_CR3_META_UUID:
                for ctype, c0, c1 in _iter_bmff_boxes(head, u0 + 16, u1):
                    tiff_slice = head[c0:c1]
                    if ctype == b"CMT1":
                        b_d, s_d, g_d = _load_tiff_exif_blob(tiff_slice)
                        base.update(b_d)
                        sub.update(s_d)
                        gps.update(g_d)
                    elif ctype == b"CMT2":
                        b_d, s_d, _ = _load_tiff_exif_blob(tiff_slice)
                        sub.update(b_d)
                        sub.update(s_d)
                    elif ctype == b"CMT4":
                        b_d, _, g_d = _load_tiff_exif_blob(tiff_slice)
                        gps.update(b_d)
                        gps.update(g_d)
    return base, sub, gps


def _probe_raw_header_fast(path: str) -> _RawHeaderProxy:
    """Reads RAW dimensions & EXIF/GPS tags in <1 ms with zero pixel decoding."""
    base: dict[int, Any] = {}
    sub: dict[int, Any] = {}
    gps: dict[int, Any] = {}
    width = 0
    height = 0

    with open(path, "rb") as fh:
        head = fh.read(524288)
        if not head:
            raise OSError(f"Empty RAW file: {path}")

        if head[:4] in (b"II*\x00", b"MM\x00*", b"IIRO", b"IIRS", b"MMOR", b"IIU\x00"):
            base, sub, gps = _load_tiff_exif_blob(head)
        elif head.startswith(b"FUJIFILMCCD-RAW ") and len(head) >= 92:
            jpg_off = struct.unpack(">I", head[84:88])[0]
            if jpg_off > 0:
                fh.seek(jpg_off)
                jhead = fh.read(262144)
                base, sub, gps, width, height = _parse_jpeg_app1_exif(jhead)
        elif len(head) >= 12 and head[4:8] == b"ftyp":
            base, sub, gps = _parse_cr3_bmff_exif(head)

    # Probe true RAW sensor dimensions & camera flip from LibRaw header (no unpack/postprocess)
    raw_flip = 0
    rawpy_mod = _get_rawpy()
    if RAW_SUPPORTED and rawpy_mod is not None:
        try:
            with _imread_rawpy_safe(rawpy_mod, path) as raw:
                sizes = getattr(raw, "sizes", None)
                rw = int(getattr(sizes, "width", 0) or 0)
                rh = int(getattr(sizes, "height", 0) or 0)
                raw_flip = int(getattr(sizes, "flip", 0) or 0)
                if rw > 0 and rh > 0:
                    width, height = rw, rh
                # If outer header lacked EXIF (e.g. legacy CRW), check embedded JPEG header without decoding pixels
                if not base and not sub and not gps:
                    try:
                        thumb = raw.extract_thumb()
                        if thumb.format == rawpy_mod.ThumbFormat.JPEG and thumb.data:
                            b2, s2, g2, tw, th = _parse_jpeg_app1_exif(thumb.data[:131072])
                            base.update(b2)
                            sub.update(s2)
                            gps.update(g2)
                            if width <= 0 or height <= 0:
                                width, height = tw, th
                    except Exception:
                        pass
        except Exception as e:
            logger.debug("LibRaw header probe skipped for %s: %s", path, e)

    if width <= 0 or height <= 0:
        w_tag = sub.get(_TAG_EXIF_WIDTH) or base.get(_TAG_IMAGE_WIDTH) or 0
        h_tag = sub.get(_TAG_EXIF_HEIGHT) or base.get(_TAG_IMAGE_LENGTH) or 0
        try:
            width = int(w_tag)
            height = int(h_tag)
        except (TypeError, ValueError):
            width, height = 0, 0

    if width <= 0 and height <= 0 and not base and not sub and not gps:
        raise OSError(f"Unrecognized or corrupt RAW header: {path}")

    orient = 1
    try:
        orient = int(base.get(_TAG_ORIENTATION, 1) or 1)
    except (TypeError, ValueError):
        orient = 1
    if orient == 1 and raw_flip in _LIBRAW_FLIP_TO_EXIF_ORIENTATION:
        orient = _LIBRAW_FLIP_TO_EXIF_ORIENTATION[raw_flip]
    if orient in (5, 6, 7, 8) and width > 0 and height > 0:
        # Swap only if width/height came in unrotated landscape sensor layout
        if raw_flip in (5, 6) or (width > height and base.get(_TAG_ORIENTATION) in (5, 6, 7, 8)):
            width, height = height, width

    return _RawHeaderProxy(width, height, _CompositeExif(base=base, exif_ifd=sub, gps_ifd=gps))


@contextmanager
def open_image_header_safe(path: str) -> Generator[Any, None, None]:
    """Zero-pixel header & EXIF opener (`<1 ms` on 60 MP RAWs, JPEGs, PNGs, and HEICs).

    Yields an object providing ``.width``, ``.height``, ``.size``, and ``.getexif()``
    (including ``get_ifd(0x8769)`` ExifIFD and ``get_ifd(34853)`` GPSIFD) without
    unpacking or demosaicing RAW sensor data.
    """
    if is_raw_path(path):
        yield _probe_raw_header_fast(path)
    else:
        if is_heic_path(path):
            _ensure_heif_registered()
        with Image.open(path) as img:
            yield img
