"""Privacy-Safe Web / Social Batch Export Engine (v9.28.0).

Guarantees:
- 100% read-only on original media files (writes strictly into a separate
  target export directory using atomic temp-file swaps).
- Converts embedded AdobeRGB / Display-P3 ICC profiles cleanly to sRGB when
  Pillow ImageCms is available (falling back to standard RGB).
- Strips sensitive EXIF/GPS/Camera & Lens Serial Numbers/MakerNotes so private
  home locations and device IDs never leak when sharing photos online.
- Supports JPEG, WebP, and AVIF (when pillow-avif / Pillow AVIF encoder is
  installed; graceful fallback error reporting otherwise).
"""

from __future__ import annotations

from dataclasses import dataclass
import io
import logging
import math
import os
from pathlib import Path
import time
from typing import Any, Optional, Sequence

from PIL import Image, ImageDraw, ImageFont, ImageOps

from utils.image_io import open_image_safe

logger = logging.getLogger(__name__)

SUPPORTED_EXPORT_FORMATS: tuple[str, ...] = ("jpeg", "webp", "avif")
MAX_BATCH_EXPORT_FILES = 1000

# EXIF tag IDs that carry private GPS or hardware serial/owner identifiers
_EXIF_SUB_IFD_TAG = 0x8769
_EXIF_GPS_IFD_TAG = 0x8825
_EXIF_MAKERNOTE_TAG = 0x927C
_EXIF_USER_COMMENT_TAG = 0x9286
_SENSITIVE_EXIF_TAGS: frozenset[int] = frozenset(
    {
        _EXIF_GPS_IFD_TAG,
        _EXIF_MAKERNOTE_TAG,
        _EXIF_USER_COMMENT_TAG,
        0xA430,  # CameraOwnerName
        0xA431,  # BodySerialNumber
        0xA435,  # LensSerialNumber
        0xC62F,  # CameraSerialNumber (DNG)
        0xC630,  # LensInfo
    }
)
_COPYRIGHT_EXIF_TAG = 0x8298
_ARTIST_EXIF_TAG = 0x013B


@dataclass
class PrivacyExportOptions:
    output_dir: str
    fmt: str = "jpeg"
    quality: int = 88
    max_edge: int = 2048
    convert_srgb: bool = True
    strip_all_exif: bool = True
    strip_gps: bool = True
    strip_serials: bool = True
    copyright_notice: str = ""
    watermark_enabled: bool = False
    watermark_text: str = ""
    watermark_position: str = "bottom_right"
    watermark_opacity: float = 0.45
    dry_run: bool = False


_WATERMARK_POSITIONS: frozenset[str] = frozenset(
    {"bottom_right", "bottom_left", "top_right", "top_left", "center"}
)

EXPORT_PRESET_PROFILES: tuple[dict[str, Any], ...] = (
    {
        "id": "web_2048_no_gps",
        "label": "Web / Social 2048px (No-GPS, sRGB JPEG)",
        "fmt": "jpeg",
        "quality": 88,
        "max_edge": 2048,
        "convert_srgb": True,
        "strip_all_exif": True,
        "strip_gps": True,
        "strip_serials": True,
        "watermark_enabled": False,
        "watermark_position": "bottom_right",
        "watermark_opacity": 0.45,
    },
    {
        "id": "web_webp_compact",
        "label": "Compact WebP 1920px (No-GPS, Fast Share)",
        "fmt": "webp",
        "quality": 84,
        "max_edge": 1920,
        "convert_srgb": True,
        "strip_all_exif": True,
        "strip_gps": True,
        "strip_serials": True,
        "watermark_enabled": False,
        "watermark_position": "bottom_right",
        "watermark_opacity": 0.45,
    },
    {
        "id": "client_preview_watermark",
        "label": "Client Proofing 1600px (Subtle Watermark)",
        "fmt": "jpeg",
        "quality": 85,
        "max_edge": 1600,
        "convert_srgb": True,
        "strip_all_exif": True,
        "strip_gps": True,
        "strip_serials": True,
        "watermark_enabled": True,
        "watermark_position": "bottom_right",
        "watermark_opacity": 0.45,
    },
    {
        "id": "print_full_srgb",
        "label": "Print Master Full-Res (300 DPI sRGB, Q95)",
        "fmt": "jpeg",
        "quality": 95,
        "max_edge": 0,
        "convert_srgb": True,
        "strip_all_exif": False,
        "strip_gps": True,
        "strip_serials": True,
        "watermark_enabled": False,
        "watermark_position": "bottom_right",
        "watermark_opacity": 0.45,
    },
)

_EXPORT_PRESET_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in EXPORT_PRESET_PROFILES}


def list_export_presets() -> list[dict[str, Any]]:
    return [dict(p) for p in EXPORT_PRESET_PROFILES]


def resolve_export_preset(preset_id: str) -> Optional[dict[str, Any]]:
    p = _EXPORT_PRESET_BY_ID.get(str(preset_id or "").strip().lower())
    return dict(p) if p is not None else None


def _apply_subtle_watermark(
    img: Image.Image,
    text: str,
    *,
    position: str = "bottom_right",
    opacity: float = 0.45,
) -> Image.Image:
    """Alpha-composite a clean, subtle text watermark (off by default, toggleable per export)."""
    clean_text = str(text or "").strip()[:120]
    if not clean_text:
        return img
    pos = position if position in _WATERMARK_POSITIONS else "bottom_right"
    raw_op = float(opacity if opacity is not None else 0.45)
    if not math.isfinite(raw_op):
        raw_op = 0.45
    alpha_val = max(25, min(245, int(round(max(0.1, min(0.95, raw_op)) * 255))))

    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font_size = max(14, min(72, int(round(min(base.width, base.height) * 0.032))))
    font: Any = None
    for font_name in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            font = ImageFont.truetype(font_name, font_size)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()

    bbox = draw.textbbox((0, 0), clean_text, font=font)
    tw = max(1, bbox[2] - bbox[0])
    th = max(1, bbox[3] - bbox[1])
    pad = max(12, int(round(min(base.width, base.height) * 0.025)))

    if pos == "top_left":
        x, y = pad, pad
    elif pos == "top_right":
        x, y = max(pad, base.width - tw - pad), pad
    elif pos == "bottom_left":
        x, y = pad, max(pad, base.height - th - pad)
    elif pos == "center":
        x, y = max(0, (base.width - tw) // 2), max(0, (base.height - th) // 2)
    else:  # bottom_right
        x, y = max(pad, base.width - tw - pad), max(pad, base.height - th - pad)

    shadow_alpha = max(20, int(alpha_val * 0.65))
    draw.text((x + 1, y + 1), clean_text, font=font, fill=(0, 0, 0, shadow_alpha))
    draw.text((x, y), clean_text, font=font, fill=(255, 255, 255, alpha_val))

    composited = Image.alpha_composite(base, overlay)
    return composited.convert("RGB")


def normalize_export_format(raw: str) -> str:
    low = str(raw or "jpeg").strip().lower().lstrip(".")
    if low == "jpg":
        low = "jpeg"
    if low not in SUPPORTED_EXPORT_FORMATS:
        raise ValueError(f"Unsupported export format '{raw}'. Supported: {', '.join(SUPPORTED_EXPORT_FORMATS)}.")
    return low


def _convert_to_srgb(img: Image.Image) -> tuple[Image.Image, bool]:
    """Convert an image with an embedded ICC profile to sRGB if ImageCms is available."""
    icc = img.info.get("icc_profile")
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    if not icc:
        return img.convert("RGB"), False
    try:
        from PIL import ImageCms

        src_profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        dst_profile = ImageCms.createProfile("sRGB")
        converted = ImageCms.profileToProfile(
            img.convert("RGB"),
            src_profile,
            dst_profile,
            outputMode="RGB",
        )
        return (converted if converted is not None else img.convert("RGB")), True
    except Exception as exc:
        logger.debug("sRGB ICC conversion fallback: %s", exc)
        return img.convert("RGB"), False


def _build_sanitized_exif_bytes(
    src_img: Image.Image,
    *,
    strip_all_exif: bool,
    strip_gps: bool,
    strip_serials: bool,
    copyright_notice: str,
) -> Optional[bytes]:
    """Build sanitized EXIF bytes (or None when all EXIF is stripped and no copyright is added)."""
    notice = str(copyright_notice or "").strip().replace("\u00a9", "(c)").encode("ascii", "ignore").decode("ascii").strip()[:200]
    if strip_all_exif:
        if not notice:
            return None
        exif = Image.Exif()
        exif[_COPYRIGHT_EXIF_TAG] = notice
        return exif.tobytes()

    try:
        exif = src_img.getexif()
    except Exception:
        exif = Image.Exif()

    # Always strip IFD1 embedded thumbnail so un-watermarked/un-cropped thumbnails never leak
    try:
        ifd1 = exif.get_ifd(1)
        if isinstance(ifd1, dict):
            ifd1.clear()
    except Exception:
        pass

    exif_ifd: Any = None
    if _EXIF_SUB_IFD_TAG in exif:
        try:
            exif_ifd = exif.get_ifd(_EXIF_SUB_IFD_TAG)
        except Exception:
            exif_ifd = None

    if strip_gps:
        try:
            gps_ifd = exif.get_ifd(_EXIF_GPS_IFD_TAG)
            if isinstance(gps_ifd, dict):
                gps_ifd.clear()
        except Exception:
            pass
        exif.pop(_EXIF_GPS_IFD_TAG, None)
        if isinstance(exif_ifd, dict):
            exif_ifd.pop(_EXIF_GPS_IFD_TAG, None)

    tags_to_strip = set(_SENSITIVE_EXIF_TAGS) | {_EXIF_USER_COMMENT_TAG}
    if strip_serials:
        tags_to_strip.add(_ARTIST_EXIF_TAG)
    for tag_id in tags_to_strip:
        if tag_id == _EXIF_GPS_IFD_TAG and not strip_gps:
            continue
        if not strip_serials and tag_id != _EXIF_USER_COMMENT_TAG:
            continue
        exif.pop(tag_id, None)
        if isinstance(exif_ifd, dict):
            exif_ifd.pop(tag_id, None)

    if _EXIF_SUB_IFD_TAG in exif and isinstance(exif_ifd, dict) and not exif_ifd:
        exif.pop(_EXIF_SUB_IFD_TAG, None)

    if notice:
        exif[_COPYRIGHT_EXIF_TAG] = notice

    if not len(exif):
        return None
    try:
        return exif.tobytes()
    except Exception:
        return None


def _unique_export_path(out_dir: Path, stem: str, ext: str) -> Path:
    safe_stem = "".join(c if (c.isalnum() or c in "._- ") else "_" for c in stem).strip() or "photo"
    candidate = out_dir / f"{safe_stem}{ext}"
    if not candidate.exists():
        return candidate
    for idx in range(2, 10000):
        alt = out_dir / f"{safe_stem}_{idx}{ext}"
        if not alt.exists():
            return alt
    return out_dir / f"{safe_stem}_{int(time.time())}{ext}"


def export_privacy_safe_batch(
    paths: Sequence[str],
    options: PrivacyExportOptions,
) -> dict[str, Any]:
    """Export a batch of photos with sRGB verification & privacy EXIF/GPS/serial stripping."""
    t0 = time.perf_counter()
    fmt = normalize_export_format(options.fmt)
    quality = max(40, min(100, int(options.quality or 88)))
    max_edge = max(0, min(16000, int(options.max_edge or 0)))

    out_dir = Path(str(options.output_dir or "").strip()).resolve()
    if not str(options.output_dir or "").strip():
        raise ValueError("output_dir is required.")

    ext_map = {"jpeg": ".jpg", "webp": ".webp", "avif": ".avif"}
    pil_fmt_map = {"jpeg": "JPEG", "webp": "WEBP", "avif": "AVIF"}
    target_ext = ext_map[fmt]
    pil_fmt = pil_fmt_map[fmt]

    if not options.dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)

    exported: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    seen_sources: set[str] = set()

    for raw in (paths or [])[:MAX_BATCH_EXPORT_FILES]:
        src_str = str(raw or "").strip()
        if not src_str:
            continue
        try:
            src_resolved = str(Path(src_str).resolve())
        except OSError:
            errors.append({"source": src_str, "error": "Invalid source path"})
            continue
        if src_resolved in seen_sources:
            continue
        seen_sources.add(src_resolved)

        if not os.path.isfile(src_resolved):
            errors.append({"source": src_resolved, "error": "Source file not found"})
            continue

        stem = Path(src_resolved).stem
        dst_path = _unique_export_path(out_dir, stem, target_ext)

        if options.dry_run:
            exported.append(
                {
                    "source": src_resolved,
                    "output": str(dst_path),
                    "format": fmt,
                    "dry_run": True,
                }
            )
            continue

        try:
            read_dim = max_edge if max_edge > 0 else None
            with open_image_safe(src_resolved, max_dim=read_dim) as raw_img:
                exif_bytes = _build_sanitized_exif_bytes(
                    raw_img,
                    strip_all_exif=bool(options.strip_all_exif),
                    strip_gps=bool(options.strip_gps),
                    strip_serials=bool(options.strip_serials),
                    copyright_notice=options.copyright_notice,
                )
                img = ImageOps.exif_transpose(raw_img)
                if max_edge > 0 and max(img.width, img.height) > max_edge:
                    img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
                srgb_converted = False
                if options.convert_srgb:
                    img, srgb_converted = _convert_to_srgb(img)
                elif img.mode != "RGB":
                    img = img.convert("RGB")

                watermark_applied = False
                wm_text = str(options.watermark_text or options.copyright_notice or "").strip()
                if options.watermark_enabled and wm_text:
                    img = _apply_subtle_watermark(
                        img,
                        wm_text,
                        position=options.watermark_position,
                        opacity=options.watermark_opacity,
                    )
                    watermark_applied = True

                save_kwargs: dict[str, Any] = {"quality": quality}
                if fmt == "jpeg":
                    save_kwargs["optimize"] = True
                    save_kwargs["subsampling"] = 0 if quality >= 92 else 2
                elif fmt == "webp":
                    save_kwargs["method"] = 4
                if exif_bytes:
                    save_kwargs["exif"] = exif_bytes

                tmp_path = dst_path.with_suffix(dst_path.suffix + ".tmp")
                try:
                    img.save(tmp_path, format=pil_fmt, **save_kwargs)
                    os.replace(tmp_path, dst_path)
                except Exception:
                    try:
                        if tmp_path.exists():
                            tmp_path.unlink()
                    except OSError:
                        pass
                    raise

                exported.append(
                    {
                        "source": src_resolved,
                        "output": str(dst_path),
                        "filename": dst_path.name,
                        "format": fmt,
                        "width": img.width,
                        "height": img.height,
                        "size_bytes": dst_path.stat().st_size,
                        "srgb_converted": srgb_converted,
                        "exif_stripped": bool(options.strip_all_exif or options.strip_gps),
                        "watermark_applied": watermark_applied,
                    }
                )
        except Exception as exc:
            errors.append({"source": src_resolved, "error": str(exc)})

    return {
        "format": fmt,
        "output_dir": str(out_dir),
        "dry_run": bool(options.dry_run),
        "exported_count": len(exported),
        "error_count": len(errors),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "exported": exported,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Print DPI & Aspect-Ratio Crop Checker (v9.28.1)
# ---------------------------------------------------------------------------

PRINT_SIZE_PRESETS: tuple[dict[str, Any], ...] = (
    {"id": "10x15", "label": "10×15 cm (4×6 in)", "width_cm": 15.0, "height_cm": 10.0, "category": "standard"},
    {"id": "13x18", "label": "13×18 cm (5×7 in)", "width_cm": 18.0, "height_cm": 13.0, "category": "standard"},
    {"id": "20x30", "label": "20×30 cm (8×12 in)", "width_cm": 30.0, "height_cm": 20.0, "category": "wall"},
    {"id": "30x45", "label": "30×45 cm (12×18 in)", "width_cm": 45.0, "height_cm": 30.0, "category": "wall"},
    {"id": "a4", "label": "A4 (21×29.7 cm)", "width_cm": 29.7, "height_cm": 21.0, "category": "iso"},
    {"id": "a3", "label": "A3 (29.7×42 cm)", "width_cm": 42.0, "height_cm": 29.7, "category": "iso"},
    {"id": "a2", "label": "A2 (42×59.4 cm)", "width_cm": 59.4, "height_cm": 42.0, "category": "iso"},
    {"id": "square_20", "label": "Square 20×20 cm", "width_cm": 20.0, "height_cm": 20.0, "category": "photobook"},
    {"id": "photobook_spread", "label": "Photobook Spread (40×20 cm)", "width_cm": 40.0, "height_cm": 20.0, "category": "photobook"},
)

_PRESET_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in PRINT_SIZE_PRESETS}
_CM_PER_INCH = 2.54


def list_print_size_presets() -> list[dict[str, Any]]:
    return [dict(p) for p in PRINT_SIZE_PRESETS]


def evaluate_print_dpi_and_crop(
    width_px: int,
    height_px: int,
    *,
    preset_id: str = "20x30",
    width_cm: Optional[float] = None,
    height_cm: Optional[float] = None,
    bleed_mm: float = 3.0,
    sharpness: Optional[float] = None,
    auto_orient: bool = True,
) -> dict[str, Any]:
    """Compute exact effective print DPI, center aspect-ratio crop box, and safe-bleed warnings."""
    w_px = int(width_px or 0)
    h_px = int(height_px or 0)
    if w_px <= 0 or h_px <= 0:
        raise ValueError("Image width_px and height_px must be positive integers.")

    if width_cm is not None and height_cm is not None:
        t_w_cm = float(width_cm)
        t_h_cm = float(height_cm)
        label = f"{t_w_cm:g}×{t_h_cm:g} cm"
        resolved_preset = "custom"
    else:
        preset = _PRESET_BY_ID.get(str(preset_id or "20x30").strip().lower())
        if preset is None:
            raise ValueError(f"Unknown print preset '{preset_id}'.")
        t_w_cm = float(preset["width_cm"])
        t_h_cm = float(preset["height_cm"])
        label = str(preset["label"])
        resolved_preset = str(preset["id"])

    if not (math.isfinite(t_w_cm) and math.isfinite(t_h_cm)) or t_w_cm <= 0.0 or t_h_cm <= 0.0:
        raise ValueError("Print dimensions must be positive finite numbers.")

    # Auto-orient print paper to match photo orientation (landscape vs portrait)
    if auto_orient and ((h_px > w_px and t_w_cm > t_h_cm) or (w_px > h_px and t_h_cm > t_w_cm)):
        t_w_cm, t_h_cm = t_h_cm, t_w_cm

    img_ratio = w_px / h_px
    target_ratio = t_w_cm / t_h_cm

    if img_ratio > target_ratio:
        # Crop left/right
        cropped_h = h_px
        cropped_w = int(round(h_px * target_ratio))
    else:
        # Crop top/bottom
        cropped_w = w_px
        cropped_h = int(round(w_px / target_ratio))

    cropped_w = max(1, min(w_px, cropped_w))
    cropped_h = max(1, min(h_px, cropped_h))
    crop_x = (w_px - cropped_w) / (2.0 * w_px)
    crop_y = (h_px - cropped_h) / (2.0 * h_px)
    crop_w_norm = cropped_w / float(w_px)
    crop_h_norm = cropped_h / float(h_px)
    crop_loss_pct = round((1.0 - (cropped_w * cropped_h) / float(w_px * h_px)) * 100.0, 1)

    # Effective DPI includes bleed margin (3mm per side = 0.6 cm total)
    raw_bleed = float(bleed_mm or 0.0)
    if not math.isfinite(raw_bleed):
        raise ValueError("bleed_mm must be a finite number.")
    bleed_cm = max(0.0, min(2.0, raw_bleed / 10.0))
    eff_w_in = (t_w_cm + 2.0 * bleed_cm) / _CM_PER_INCH
    eff_h_in = (t_h_cm + 2.0 * bleed_cm) / _CM_PER_INCH
    dpi_x = cropped_w / eff_w_in
    dpi_y = cropped_h / eff_h_in
    effective_dpi = round(min(dpi_x, dpi_y), 1)

    if effective_dpi >= 300.0:
        verdict = "excellent"
        verdict_label = "Gallery Sharp (300+ DPI)"
    elif effective_dpi >= 200.0:
        verdict = "good"
        verdict_label = "Great Print Quality (200–299 DPI)"
    elif effective_dpi >= 150.0:
        verdict = "acceptable_wall"
        verdict_label = "OK for Wall Viewing Distance (150–199 DPI)"
    else:
        verdict = "low_res_warning"
        verdict_label = "Low Resolution Warning (< 150 DPI)"

    warnings: list[str] = []
    if effective_dpi < 150.0:
        warnings.append(f"Effective DPI ({effective_dpi}) is below 150 DPI for {label}.")
    if crop_loss_pct >= 15.0:
        warnings.append(f"Aspect ratio crops {crop_loss_pct}% of the original frame.")
    if sharpness is not None and float(sharpness) < 45.0:
        warnings.append(f"Photo sharpness (S:{round(float(sharpness))}) is low for large prints.")

    bleed_norm_x = (bleed_cm / (t_w_cm + 2.0 * bleed_cm)) * crop_w_norm if bleed_cm > 0 else 0.0
    bleed_norm_y = (bleed_cm / (t_h_cm + 2.0 * bleed_cm)) * crop_h_norm if bleed_cm > 0 else 0.0

    return {
        "preset_id": resolved_preset,
        "label": label,
        "width_cm": round(t_w_cm, 2),
        "height_cm": round(t_h_cm, 2),
        "bleed_mm": round(bleed_cm * 10.0, 1),
        "source_width_px": w_px,
        "source_height_px": h_px,
        "cropped_width_px": cropped_w,
        "cropped_height_px": cropped_h,
        "crop_loss_pct": crop_loss_pct,
        "effective_dpi": effective_dpi,
        "verdict": verdict,
        "verdict_label": verdict_label,
        "warnings": warnings,
        "crop_box": {
            "x": round(crop_x, 4),
            "y": round(crop_y, 4),
            "w": round(crop_w_norm, 4),
            "h": round(crop_h_norm, 4),
        },
        "safe_box": {
            "x": round(crop_x + bleed_norm_x, 4),
            "y": round(crop_y + bleed_norm_y, 4),
            "w": round(max(0.0, crop_w_norm - 2.0 * bleed_norm_x), 4),
            "h": round(max(0.0, crop_h_norm - 2.0 * bleed_norm_y), 4),
        },
    }


def check_photos_print_readiness(
    paths: Sequence[str],
    *,
    preset_id: str = "20x30",
    width_cm: Optional[float] = None,
    height_cm: Optional[float] = None,
    bleed_mm: float = 3.0,
    sharpness_by_path: Optional[dict[str, float]] = None,
) -> dict[str, Any]:
    """Batch-check print DPI, aspect-ratio crop loss, and sharpness warnings for photos."""
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for raw in (paths or [])[:MAX_BATCH_EXPORT_FILES]:
        p_str = str(raw or "").strip()
        if not p_str or not os.path.isfile(p_str):
            errors.append({"path": p_str, "error": "File not found"})
            continue
        try:
            with open_image_safe(p_str, max_dim=None) as img:
                img = ImageOps.exif_transpose(img)
                w_px, h_px = img.size
            sharp_val = sharpness_by_path.get(p_str) if sharpness_by_path else None
            report = evaluate_print_dpi_and_crop(
                w_px,
                h_px,
                preset_id=preset_id,
                width_cm=width_cm,
                height_cm=height_cm,
                bleed_mm=bleed_mm,
                sharpness=sharp_val,
            )
            results.append({"path": p_str, "filename": os.path.basename(p_str), **report})
        except Exception as exc:
            errors.append({"path": p_str, "error": str(exc)})

    low_res_count = sum(1 for r in results if r["verdict"] == "low_res_warning")
    return {
        "checked_count": len(results),
        "low_res_count": low_res_count,
        "error_count": len(errors),
        "items": results,
        "errors": errors,
    }
