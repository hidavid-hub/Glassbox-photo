"""Knockout Survey View, Persistent Survey Marks & Dual-Monitor Pop-Out FastAPI router."""

from __future__ import annotations

import gc
from io import BytesIO
import logging
import math
import os
import shutil
import subprocess  # nosec B404
import time
from typing import Any, Optional
import webbrowser

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from PIL import Image, ImageOps

from backend.xmp_writer import detect_xmp_develop_edits, normalize_xmp_naming
from utils.helpers import win_long_path
from utils.image_io import open_image_safe
from web_api.schemas import (
    SurveyKnockoutRequest,
    SurveyMarksRequest,
    SurveySessionRequest,
)

logger = logging.getLogger(__name__)


def build_survey_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    router = APIRouter()
    require_allowed_path = deps["require_allowed_path"]
    get_preview_cache_context = deps["get_preview_cache_context"]
    try_catalog_preview_jpeg = deps["try_catalog_preview_jpeg"]

    def _parse_survey_crop(crop: Optional[str]) -> Optional[tuple[float, float, float, float]]:
        if crop is None or not str(crop).strip():
            return None
        parts = [p.strip() for p in str(crop).split(",")]
        if len(parts) != 4:
            raise HTTPException(
                status_code=400,
                detail="Invalid crop parameter; expected 'x,y,w,h' with 4 floats in [0.0, 1.0]",
            )
        try:
            vals = [float(p) for p in parts]
        except ValueError as e:
            raise HTTPException(
                status_code=400,
                detail="Invalid crop parameter; expected numeric 'x,y,w,h'",
            ) from e
        if not all(math.isfinite(v) for v in vals):
            raise HTTPException(status_code=400, detail="Invalid crop parameter; non-finite values")
        cx, cy, cw, ch = vals
        if cx < 0.0 or cx > 1.0 or cy < 0.0 or cy > 1.0 or cw <= 0.0 or cw > 1.0 or ch <= 0.0 or ch > 1.0:
            raise HTTPException(
                status_code=400,
                detail="Invalid crop parameter; x,y must be in [0,1] and w,h in (0,1]",
            )
        cx = max(0.0, min(1.0, cx))
        cy = max(0.0, min(1.0, cy))
        cw = max(1e-4, min(1.0 - cx, cw))
        ch = max(1e-4, min(1.0 - cy, ch))
        return (round(cx, 5), round(cy, 5), round(cw, 5), round(ch, 5))

    def _store_survey_session(req: SurveySessionRequest) -> tuple[list[str], list[str]]:
        valid_paths: list[str] = []
        norm_to_canon: dict[str, str] = {}
        for raw_p in req.paths:
            if not isinstance(raw_p, str) or not raw_p.strip():
                continue
            p = raw_p.strip()
            require_allowed_path(p, allow_vault=False, allow_reference=True)
            nk = os.path.normcase(os.path.normpath(p))
            if nk not in norm_to_canon:
                norm_to_canon[nk] = p
                valid_paths.append(p)
                if len(valid_paths) >= 2000:
                    break
        if not valid_paths:
            raise HTTPException(status_code=400, detail="At least one valid path is required")

        valid_selected: list[str] = []
        seen_sel: set[str] = set()
        for raw_sel in req.selected_paths or []:
            if not isinstance(raw_sel, str) or not raw_sel.strip():
                continue
            nk = os.path.normcase(os.path.normpath(raw_sel.strip()))
            if nk in norm_to_canon and nk not in seen_sel:
                seen_sel.add(nk)
                valid_selected.append(norm_to_canon[nk])

        title = (req.title or "Survey View").strip() or "Survey View"
        with ctx._survey_lock:
            ctx.survey_session = {
                "title": title[:160],
                "paths": list(valid_paths),
                "knocked_out": list(valid_selected),
                "updated_at": time.time(),
            }
        return valid_paths, valid_selected

    @router.get("/api/survey/tile")
    def get_survey_tile(
        path: str,
        size: int = 640,
        crop: Optional[str] = None,
    ) -> Response:
        raw_p = path.strip() if isinstance(path, str) else ""
        if not raw_p:
            raise HTTPException(status_code=400, detail="path is required")
        require_allowed_path(raw_p, allow_vault=False, allow_reference=True)
        long_p = win_long_path(raw_p)
        if not os.path.isfile(long_p):
            if crop is None and ctx.offline_thumb_cache.max_bytes > 0:
                offline_webp = ctx.offline_thumb_cache.get_bytes(raw_p)
                if offline_webp is not None:
                    return Response(
                        content=offline_webp,
                        media_type="image/webp",
                        headers={
                            "Cache-Control": "private, max-age=300",
                            "X-GlassBox-Thumb-Source": "offline-disk-cache",
                        },
                    )
            raise HTTPException(status_code=404, detail="Image file not found")

        eff_size = max(240, min(1200, int(size or 640)))
        crop_tuple = _parse_survey_crop(crop)

        try:
            tile_st = os.stat(long_p)
            mtime_ns = int(tile_st.st_mtime_ns)
            tile_fsize = int(tile_st.st_size)
        except OSError:
            raise HTTPException(status_code=404, detail="Image file not found")

        resolved_key = os.path.normcase(os.path.realpath(raw_p))
        cache_key = (resolved_key, mtime_ns, eff_size, crop_tuple)
        cached = ctx.get_survey_tile_cached(cache_key)
        if cached is not None:
            return Response(
                content=cached,
                media_type="image/jpeg",
                headers={"Cache-Control": "private, max-age=300"},
            )

        if crop_tuple is None and eff_size <= 320:
            show_ed, cat_s = get_preview_cache_context()
            thumb_cached = ctx.get_thumb_bytes(
                (os.path.normcase(raw_p), eff_size, mtime_ns, tile_fsize, show_ed, cat_s)
            )
            if thumb_cached is None:
                thumb_cached = ctx.get_thumb_bytes((raw_p, eff_size))
            if thumb_cached is None and resolved_key != raw_p:
                thumb_cached = ctx.get_thumb_bytes((resolved_key, eff_size))
            if thumb_cached is not None:
                return Response(
                    content=thumb_cached,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=300"},
                )

        try:
            if crop_tuple is None:
                edited_tile = try_catalog_preview_jpeg(raw_p, eff_size, 84)
                if edited_tile is not None:
                    ctx.put_survey_tile_cached(cache_key, edited_tile)
                    if ctx.offline_thumb_cache.max_bytes > 0:
                        ctx.offline_thumb_cache.put_from_jpeg_bytes(raw_p, edited_tile, src_mtime_ns=mtime_ns)
                    return Response(
                        content=edited_tile,
                        media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=300"},
                    )

            def _decode_tile(low_mem: bool = False) -> bytes:
                draft_mult = 1 if low_mem else 2
                resample = Image.Resampling.BILINEAR if low_mem else Image.Resampling.LANCZOS
                tile_max_dim = (eff_size * draft_mult) if crop_tuple is None else None
                with open_image_safe(long_p, max_dim=tile_max_dim) as raw_img:
                    exif = raw_img.getexif()
                    orientation = int(exif.get(274, 1)) if exif else 1
                    if crop_tuple is None and raw_img.format == "JPEG":
                        try:
                            raw_img.draft("RGB", (eff_size * draft_mult, eff_size * draft_mult))
                        except Exception:
                            pass
                    img = raw_img
                    created_imgs: list[Any] = []
                    try:
                        if crop_tuple is None:
                            img.thumbnail((eff_size, eff_size), resample, reducing_gap=2.0)
                            if orientation != 1:
                                img = ImageOps.exif_transpose(img)
                                if img is not raw_img:
                                    created_imgs.append(img)
                        else:
                            if orientation != 1:
                                img = ImageOps.exif_transpose(img)
                                if img is not raw_img:
                                    created_imgs.append(img)
                            iw, ih = img.size
                            if iw > 0 and ih > 0:
                                cx, cy, cw, ch = crop_tuple
                                x0 = int(round(cx * iw))
                                y0 = int(round(cy * ih))
                                x1 = int(round((cx + cw) * iw))
                                y1 = int(round((cy + ch) * ih))
                                min_w = min(16, iw)
                                min_h = min(16, ih)
                                if x1 - x0 < min_w:
                                    mid_x = (x0 + x1) // 2
                                    x0 = max(0, min(iw - min_w, mid_x - min_w // 2))
                                    x1 = x0 + min_w
                                if y1 - y0 < min_h:
                                    mid_y = (y0 + y1) // 2
                                    y0 = max(0, min(ih - min_h, mid_y - min_h // 2))
                                    y1 = y0 + min_h
                                x0 = max(0, min(iw - 1, x0))
                                y0 = max(0, min(ih - 1, y0))
                                x1 = max(x0 + 1, min(iw, x1))
                                y1 = max(y0 + 1, min(ih, y1))
                                cropped = img.crop((x0, y0, x1, y1))
                                created_imgs.append(cropped)
                                img = cropped
                            img.thumbnail((eff_size, eff_size), resample, reducing_gap=2.0)

                        if img.mode != "RGB":
                            rgb = img.convert("RGB")
                            created_imgs.append(rgb)
                            img = rgb
                        buf = BytesIO()
                        img.save(buf, format="JPEG", quality=84)
                        return buf.getvalue()
                    finally:
                        for tmp_im in created_imgs:
                            try:
                                tmp_im.close()
                            except Exception:
                                pass

            def _decode_tile_cv2_fallback() -> Optional[bytes]:
                try:
                    import importlib

                    cv2: Any = importlib.import_module("cv2")
                    import numpy as np
                except Exception:
                    return None
                try:
                    raw_bytes = np.fromfile(long_p, dtype=np.uint8)
                    if raw_bytes.size == 0:
                        return None
                    flag = cv2.IMREAD_REDUCED_COLOR_4 if eff_size > 480 else cv2.IMREAD_REDUCED_COLOR_8
                    bgr = cv2.imdecode(raw_bytes, flag)
                    if bgr is None or bgr.size == 0:
                        return None
                    h, w = bgr.shape[:2]
                    scale = min(1.0, float(eff_size) / float(max(w, h, 1)))
                    if scale < 1.0:
                        bgr = cv2.resize(
                            bgr,
                            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                            interpolation=cv2.INTER_AREA,
                        )
                    ok_enc, enc_buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
                    if ok_enc:
                        return enc_buf.tobytes()
                except Exception:
                    return None
                return None

            with ctx._tile_decode_sem:
                try:
                    jpeg_bytes = _decode_tile(low_mem=False)
                except MemoryError:
                    gc.collect()
                    fb = _decode_tile_cv2_fallback() if crop_tuple is None else None
                    if fb is not None:
                        jpeg_bytes = fb
                    else:
                        jpeg_bytes = _decode_tile(low_mem=True)
            ctx.put_survey_tile_cached(cache_key, jpeg_bytes)
            if crop_tuple is None and ctx.offline_thumb_cache.max_bytes > 0:
                ctx.offline_thumb_cache.put_from_jpeg_bytes(raw_p, jpeg_bytes, src_mtime_ns=mtime_ns)
            return Response(
                content=jpeg_bytes,
                media_type="image/jpeg",
                headers={"Cache-Control": "private, max-age=300"},
            )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("Survey tile generation failed for %s: %s", raw_p, e)
            raise HTTPException(status_code=500, detail="Survey tile failed") from e

    @router.post("/api/survey/session")
    def post_survey_session(req: SurveySessionRequest) -> dict[str, Any]:
        valid_paths, _ = _store_survey_session(req)
        return {"ok": True, "url": "/survey.html", "count": len(valid_paths)}

    @router.get("/api/survey/marks")
    def get_survey_marks() -> dict[str, Any]:
        marks = ctx.get_library_store().get_survey_marks()
        return {"ok": True, **marks}

    @router.put("/api/survey/marks")
    def put_survey_marks(req: SurveyMarksRequest) -> dict[str, Any]:
        counts = ctx.get_library_store().replace_survey_marks(req.winners, req.losers)
        return {"ok": True, **counts}

    @router.delete("/api/survey/marks")
    def delete_survey_marks() -> dict[str, Any]:
        removed = ctx.get_library_store().clear_survey_marks()
        return {"ok": True, "removed": removed}

    @router.get("/api/survey/session")
    def get_survey_session() -> dict[str, Any]:
        with ctx._survey_lock:
            title = str(ctx.survey_session.get("title") or "Survey View")
            paths = list(ctx.survey_session.get("paths") or [])
            knocked_out = list(ctx.survey_session.get("knocked_out") or [])
            updated_at = float(ctx.survey_session.get("updated_at") or 0.0)

        meta_by_norm: dict[str, dict[str, Any]] = {}
        if paths:
            active_sets, _, _, _ = ctx.build_active_sets()
            for ds in active_sets:
                for m in ds.get("metas", []):
                    mp = m.get("path")
                    if isinstance(mp, str) and mp:
                        nk = os.path.normcase(os.path.normpath(mp))
                        if nk not in meta_by_norm:
                            meta_by_norm[nk] = m

        lib_by_norm: dict[str, dict[str, Any]] = {}
        if paths:
            try:
                lib_by_norm = ctx.get_library_store().get_items_by_paths(paths)
            except Exception:
                lib_by_norm = {}
        with ctx.lock:
            survey_naming = normalize_xmp_naming(ctx.settings.get("xmp_sidecar_naming", "filename"))

        items: list[dict[str, Any]] = []
        for p in paths:
            nk = os.path.normcase(os.path.normpath(p))
            m = meta_by_norm.get(nk)
            lib_it = lib_by_norm.get(nk)
            if m is not None:
                res = m.get("resolution")
                w = int(res[0]) if isinstance(res, (list, tuple)) and len(res) == 2 else (lib_it.get("width") if lib_it else None)
                h = int(res[1]) if isinstance(res, (list, tuple)) and len(res) == 2 else (lib_it.get("height") if lib_it else None)
                faces = list(m.get("faces") or [])
                primary_eye_center: Optional[list[float]] = None
                if faces and isinstance(faces[0], dict):
                    le = faces[0].get("left_eye")
                    re_pt = faces[0].get("right_eye")
                    if (
                        isinstance(le, (list, tuple))
                        and len(le) == 2
                        and isinstance(re_pt, (list, tuple))
                        and len(re_pt) == 2
                    ):
                        primary_eye_center = [
                            round((float(le[0]) + float(re_pt[0])) * 0.5, 5),
                            round((float(le[1]) + float(re_pt[1])) * 0.5, 5),
                        ]
                people = list(m.get("people") or [])
                people_names = [
                    str(pe["name"])
                    for pe in people
                    if isinstance(pe, dict) and pe.get("name")
                ] or (list(lib_it.get("people_names") or []) if lib_it else [])
                dev_info = (
                    detect_xmp_develop_edits(p, preferred_naming=survey_naming)
                    if not m.get("xmp_edited") and os.path.isfile(win_long_path(p))
                    else {"xmp_edited": bool(m.get("xmp_edited")), "edit_source": str(m.get("edit_source") or "")}
                )
                xmp_edited = bool(m.get("xmp_edited") or dev_info.get("xmp_edited") or (lib_it and lib_it.get("has_develop_edits")))
                edit_source = str(m.get("edit_source") or dev_info.get("edit_source") or "")
                items.append(
                    {
                        "path": p,
                        "filename": os.path.basename(p),
                        "name": m.get("name") or os.path.basename(p),
                        "size": int(m.get("size") or (lib_it.get("size") if lib_it else 0) or 0),
                        "width": w,
                        "height": h,
                        "resolution": res,
                        "sharpness": m.get("sharpness") if m.get("sharpness") is not None else (lib_it.get("sharpness") if lib_it else None),
                        "quality_score": m.get("quality_score") if m.get("quality_score") is not None else (lib_it.get("quality_score") if lib_it else None),
                        "aesthetic_score": m.get("aesthetic_score") if m.get("aesthetic_score") is not None else (lib_it.get("aesthetic_score") if lib_it else None),
                        "taste_score": m.get("taste_score") if m.get("taste_score") is not None else (lib_it.get("taste_score") if lib_it else None),
                        "xmp_rating": m.get("xmp_rating") if m.get("xmp_rating") is not None else (lib_it.get("xmp_rating") if lib_it else None),
                        "xmp_label": str(m.get("xmp_label") or (lib_it.get("xmp_label") if lib_it else "") or ""),
                        "lr_edited": bool(m.get("lr_edited", False)),
                        "lr_rating": m.get("lr_rating"),
                        "lr_pick": m.get("lr_pick"),
                        "xmp_edited": xmp_edited,
                        "has_develop_edits": xmp_edited,
                        "edit_source": edit_source,
                        "is_best": bool(m.get("is_best", False)),
                        "is_blink": bool(m.get("is_blink", False)),
                        "any_smile": bool(m.get("any_smiling", False)),
                        "any_smiling": bool(m.get("any_smiling", False)),
                        "any_eye_contact": bool(m.get("any_looking_at_camera", False)),
                        "any_looking_at_camera": bool(m.get("any_looking_at_camera", False)),
                        "any_looking_away": bool(m.get("any_looking_away", False)),
                        "any_mouth_open": bool(m.get("any_mouth_open", False)),
                        "any_wink": bool(m.get("any_wink", False)),
                        "is_blurry": bool(m.get("is_blurry", False)),
                        "exposure_status": str(m.get("exposure_status") or (lib_it.get("exposure_status") if lib_it else "") or "balanced"),
                        "is_tilted_horizon": bool(m.get("is_tilted_horizon", False)),
                        "horizon_tilt_deg": float(m.get("horizon_tilt_deg") or 0.0),
                        "clutter_type": str(m.get("clutter_type") or ""),
                        "faces": faces,
                        "primary_eye_center": primary_eye_center,
                        "people": people,
                        "people_names": people_names,
                        "xmp_tags": list(m.get("xmp_tags") or (lib_it.get("xmp_tags") if lib_it else []) or []),
                        "camera_model": str(m.get("camera_model") or (lib_it.get("camera") if lib_it else "") or ""),
                        "lens_model": str(m.get("lens_model") or (lib_it.get("lens") if lib_it else "") or ""),
                    }
                )
            elif lib_it is not None:
                w = lib_it.get("width")
                h = lib_it.get("height")
                dev_info = (
                    detect_xmp_develop_edits(p, preferred_naming=survey_naming)
                    if os.path.isfile(win_long_path(p))
                    else {"xmp_edited": False, "edit_source": ""}
                )
                xmp_edited = bool(lib_it.get("has_develop_edits") or dev_info.get("xmp_edited"))
                sh_val = lib_it.get("sharpness")
                items.append(
                    {
                        "path": p,
                        "filename": str(lib_it.get("filename") or os.path.basename(p)),
                        "name": str(lib_it.get("filename") or os.path.basename(p)),
                        "size": int(lib_it.get("size") or 0),
                        "width": w,
                        "height": h,
                        "resolution": [int(w), int(h)] if w and h else None,
                        "sharpness": sh_val,
                        "quality_score": lib_it.get("quality_score"),
                        "aesthetic_score": lib_it.get("aesthetic_score"),
                        "taste_score": lib_it.get("taste_score"),
                        "xmp_rating": lib_it.get("xmp_rating"),
                        "xmp_label": str(lib_it.get("xmp_label") or ""),
                        "xmp_edited": xmp_edited,
                        "has_develop_edits": xmp_edited,
                        "edit_source": str(dev_info.get("edit_source") or ("XMP Develop" if xmp_edited else "")),
                        "is_best": False,
                        "is_blink": bool(lib_it.get("is_blink", False)),
                        "any_smile": bool(lib_it.get("any_smile", False)),
                        "any_eye_contact": bool(lib_it.get("any_eye_contact", False)),
                        "is_blurry": bool(sh_val is not None and 0 < float(sh_val) < 12.0),
                        "exposure_status": str(lib_it.get("exposure_status") or "balanced"),
                        "clutter_type": str(lib_it.get("clutter_type") or ""),
                        "faces": [],
                        "primary_eye_center": None,
                        "people": [],
                        "people_names": list(lib_it.get("people_names") or []),
                        "xmp_tags": list(lib_it.get("xmp_tags") or []),
                        "camera_model": str(lib_it.get("camera") or ""),
                        "lens_model": str(lib_it.get("lens") or ""),
                    }
                )
            else:
                try:
                    fsize = int(os.stat(win_long_path(p)).st_size)
                except OSError:
                    fsize = 0
                dev_info = (
                    detect_xmp_develop_edits(p, preferred_naming=survey_naming)
                    if os.path.isfile(win_long_path(p))
                    else {"xmp_edited": False, "edit_source": ""}
                )
                items.append(
                    {
                        "path": p,
                        "filename": os.path.basename(p),
                        "name": os.path.basename(p),
                        "size": fsize,
                        "width": None,
                        "height": None,
                        "sharpness": None,
                        "quality_score": None,
                        "xmp_edited": bool(dev_info.get("xmp_edited")),
                        "has_develop_edits": bool(dev_info.get("xmp_edited")),
                        "edit_source": str(dev_info.get("edit_source") or ""),
                        "is_best": False,
                        "is_blink": False,
                        "any_smile": False,
                        "any_eye_contact": False,
                        "is_blurry": False,
                        "faces": [],
                        "primary_eye_center": None,
                        "people": [],
                        "people_names": [],
                        "xmp_tags": [],
                    }
                )

        return {
            "ok": True,
            "title": title,
            "items": items,
            "knocked_out": knocked_out,
            "updated_at": updated_at,
        }

    @router.post("/api/survey/knockout")
    def post_survey_knockout(req: SurveyKnockoutRequest) -> dict[str, Any]:
        raw_p = req.path.strip()
        require_allowed_path(raw_p, allow_vault=False, allow_reference=True)
        target_nk = os.path.normcase(os.path.normpath(raw_p))
        with ctx._survey_lock:
            current: list[str] = list(ctx.survey_session.get("knocked_out") or [])
            filtered = [p for p in current if os.path.normcase(os.path.normpath(p)) != target_nk]
            if req.knocked_out:
                filtered.append(raw_p)
            ctx.survey_session["knocked_out"] = filtered
            ctx.survey_session["updated_at"] = time.time()
            out_ko = list(filtered)
        return {"ok": True, "knocked_out": out_ko}

    def _open_popout_app_window(url: str, *, width: int = 960, height: int = 900) -> bool:
        """Opens a localhost pop-out URL in a standalone borderless Edge/Chrome --app window, falling back to webbrowser.open."""
        if not url.startswith("http://127.0.0.1:"):
            return False
        if os.name == "nt":
            candidates: list[str] = []
            for env_key in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
                base = os.environ.get(env_key, "")
                if not base:
                    continue
                candidates.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
                candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
            for name in ("msedge", "chrome"):
                found = shutil.which(name)
                if found:
                    candidates.append(found)
            for exe in candidates:
                if exe and os.path.isfile(exe):
                    try:
                        subprocess.Popen(  # nosec B603
                            [exe, f"--app={url}", f"--window-size={int(width)},{int(height)}"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                        return True
                    except OSError as exc:
                        logger.debug("App-mode pop-out launch failed via %s: %s", exe, exc)
        try:
            return bool(webbrowser.open(url))
        except Exception as exc:
            logger.warning("Failed to open pop-out window: %s", exc)
            return False

    @router.post("/api/window/survey")
    def post_window_survey(req: SurveySessionRequest, request: Request) -> dict[str, Any]:
        valid_paths, _ = _store_survey_session(req)
        survey_url = f"{str(request.base_url).rstrip('/')}/survey.html"
        opened = False
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            opened = _open_popout_app_window(survey_url, width=1280, height=880)
        return {"ok": True, "url": survey_url, "opened": opened, "count": len(valid_paths)}

    @router.post("/api/inspector/focus")
    def post_inspector_focus(payload: dict[str, Any]) -> dict[str, Any]:
        item = payload.get("item") if isinstance(payload, dict) else None
        source = str(payload.get("source") or "main").strip().lower() if isinstance(payload, dict) else "main"
        xmp_patch = payload.get("xmp_patch") if isinstance(payload, dict) else None
        want_focus = bool(payload.get("focus", True)) if isinstance(payload, dict) else True
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]:
            with ctx.lock:
                seq = int(getattr(ctx, "_inspector_focus_seq", 0))
                if source != "popout":
                    seq += 1
                    ctx._inspector_focus_seq = seq
                    ctx._inspector_focus_item = dict(item)
            if source == "popout":
                if want_focus:
                    ctx.broadcast("inspector_focus", {"seq": seq, "source": "popout", "path": item["path"]})
                if isinstance(xmp_patch, dict) and xmp_patch:
                    ctx.broadcast("inspector_xmp", {"path": item["path"], "patch": xmp_patch})
            return {"ok": True, "seq": seq}
        return {"ok": True, "seq": int(getattr(ctx, "_inspector_focus_seq", 0))}

    @router.get("/api/inspector/focus")
    def get_inspector_focus() -> dict[str, Any]:
        with ctx.lock:
            seq = int(getattr(ctx, "_inspector_focus_seq", 0))
            item = getattr(ctx, "_inspector_focus_item", None)
        return {"ok": True, "seq": seq, "item": dict(item) if isinstance(item, dict) else None}

    @router.post("/api/window/inspector")
    def post_window_inspector(payload: dict[str, Any], request: Request) -> dict[str, Any]:
        item = payload.get("item") if isinstance(payload, dict) else None
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]:
            with ctx.lock:
                ctx._inspector_focus_seq = int(getattr(ctx, "_inspector_focus_seq", 0)) + 1
                ctx._inspector_focus_item = dict(item)
        insp_url = f"{str(request.base_url).rstrip('/')}/inspector.html"
        opened = False
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            opened = _open_popout_app_window(insp_url, width=900, height=920)
        return {"ok": True, "url": insp_url, "opened": opened}

    return router
