"""People Identity Clustering, Face Management & Zero-Shot Clutter FastAPI router."""

from __future__ import annotations

import io as _io
import logging
import os
from typing import Any, Optional

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import Response
from PIL import Image as PILImage, ImageOps as PILImageOps

from backend.face_identity import DEFAULT_FACE_CLUSTER_THRESHOLD
from config import SUPPORTED_IMAGE_EXTENSIONS
from utils.helpers import strip_win_long_path, win_long_path
from utils.image_io import open_image_safe
from web_api.schemas import (
    ClutterAnalyzeRequest,
    PeopleAssignRequest,
    PeopleClusterRequest,
    PeopleMergeRequest,
    PeopleRematchUnnamedRequest,
    PeopleUnassignRequest,
    PersonIdentifyPhotoRequest,
    PersonPatchRequest,
)

logger = logging.getLogger(__name__)


def build_people_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    router = APIRouter()
    require_allowed_path = deps["require_allowed_path"]
    get_people_db = deps["get_people_db"]
    get_people_store = deps["get_people_store"]
    get_face_identity_status = deps["get_face_identity_status"]
    extract_face_embeddings_batch = deps["extract_face_embeddings_batch"]
    cluster_face_embeddings = deps["cluster_face_embeddings"]
    identify_faces_in_photo = deps["identify_faces_in_photo"]
    is_text_search_ready = deps["is_text_search_ready"]
    resolve_model_path = deps["resolve_model_path"]
    get_clip_text_encoder_cls = deps["get_clip_text_encoder_cls"]
    detect_clutter_batch = deps["detect_clutter_batch"]

    def _format_person_row(p: dict[str, Any]) -> dict[str, Any]:
        return {
            "person_id": p["person_id"],
            "name": p["name"],
            "is_named": bool(p["is_named"]),
            "is_priority": bool(p["is_priority"]),
            "face_count": int(p["face_count"]),
            "file_count": int(p["file_count"]),
            "prototype_count": int(p.get("prototype_count", 1)),
            "avatar_url": f"/api/people/{p['person_id']}/avatar" if p.get("cover_path") else None,
        }

    def _sync_library_people_names(people_store: Any, paths: Optional[list[str]] = None) -> None:
        """Synchronizes updated PeopleStore assignments into library.db.people_names and clears gear cache."""
        with ctx._gear_cache_lock:
            ctx._gear_cache_key = None
            ctx._gear_cache_payload = None
        try:
            lib_store = ctx.get_library_store()
            if paths:
                target_paths = [str(p).strip() for p in paths if isinstance(p, str) and p.strip()]
            else:
                with lib_store._lock, lib_store._connection() as conn:
                    target_paths = [
                        str(r[0])
                        for r in conn.execute("SELECT canonical_path FROM media_items").fetchall()
                        if r and r[0]
                    ]
            if not target_paths:
                return
            people_map = people_store.get_people_for_files(target_paths)
            updates: dict[str, list[str]] = {}
            for p in target_paths:
                nk = os.path.normcase(os.path.normpath(os.path.abspath(p)))
                entries = people_map.get(nk) or people_map.get(p) or []
                updates[p] = [
                    str(pe.get("name") or "").strip()
                    for pe in entries
                    if isinstance(pe, dict) and str(pe.get("name") or "").strip()
                ]
            lib_store.update_people_names(updates)
        except Exception as exc:
            logger.debug("Library people_names sync skipped: %s", exc)

    @router.get("/api/people")
    def list_people() -> dict[str, Any]:
        with ctx.lock:
            enabled = bool(ctx.settings.get("face_identity_enabled", False))
            threshold = float(ctx.settings.get("face_cluster_threshold", DEFAULT_FACE_CLUSTER_THRESHOLD))
        status = get_face_identity_status()
        store = get_people_store(get_people_db())
        people = [_format_person_row(p) for p in store.list_people()]
        return {
            "ok": True,
            "enabled": enabled,
            "threshold": threshold,
            "ready": bool(status.get("ready")),
            "status": status,
            "people": people,
        }

    @router.get("/api/people/{person_id}/avatar")
    def get_person_avatar(person_id: str, size: int = 96) -> Response:
        eff_size = max(48, min(320, int(size or 96)))
        store = get_people_store(get_people_db())
        person = store.get_person(person_id)
        if person is None or not person.get("cover_path"):
            raise HTTPException(status_code=404, detail="Person avatar not found")
        cover_path = str(person["cover_path"])
        require_allowed_path(cover_path, allow_vault=False, allow_reference=True)
        long_cover = win_long_path(cover_path)
        if not os.path.isfile(long_cover):
            raise HTTPException(status_code=404, detail="Cover image file not found")

        try:
            cover_mtime_ns = int(os.stat(long_cover).st_mtime_ns)
        except OSError:
            raise HTTPException(status_code=404, detail="Cover image file not found")

        cache_key = (person_id, eff_size, cover_path, cover_mtime_ns)
        cached_jpeg = ctx.get_avatar_cached(cache_key)
        if cached_jpeg is not None:
            return Response(
                content=cached_jpeg,
                media_type="image/jpeg",
                headers={"Cache-Control": "private, max-age=300"},
            )

        bbox = person.get("cover_bbox")
        try:
            with open_image_safe(long_cover, max_dim=1600) as raw_img:
                if getattr(raw_img, "format", None) == "JPEG":
                    try:
                        raw_img.draft("RGB", (1600, 1600))
                    except Exception:
                        pass
                exif = raw_img.getexif()
                if exif and exif.get(274, 1) != 1:
                    img = PILImageOps.exif_transpose(raw_img)
                else:
                    img = raw_img
                img_rgb = img if img.mode == "RGB" else img.convert("RGB")
                iw, ih = img_rgb.size
                if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                    bx, by, bw, bh = [float(v) for v in bbox]
                    cx = (bx + bw * 0.5) * iw
                    cy = (by + bh * 0.5) * ih
                    side = max(bw * iw, bh * ih) * 1.45
                    x0 = max(0, int(round(cx - side * 0.5)))
                    y0 = max(0, int(round(cy - side * 0.5)))
                    x1 = min(iw, int(round(cx + side * 0.5)))
                    y1 = min(ih, int(round(cy + side * 0.5)))
                    crop = img_rgb.crop((x0, y0, x1, y1)) if (x1 > x0 and y1 > y0) else img_rgb
                else:
                    crop = img_rgb
                crop = crop.resize((eff_size, eff_size), PILImage.Resampling.LANCZOS)
                buf = _io.BytesIO()
                crop.save(buf, format="JPEG", quality=88 if eff_size > 128 else 84)
                jpeg_bytes = buf.getvalue()
                ctx.put_avatar_cached(cache_key, jpeg_bytes)
                return Response(
                    content=jpeg_bytes,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=300"},
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("Avatar crop failed for person %s: %s", person_id, e)
            raise HTTPException(status_code=500, detail="Avatar crop failed") from e

    @router.post("/api/people/cluster")
    def cluster_people(payload: PeopleClusterRequest) -> dict[str, Any]:
        with ctx.lock:
            enabled = bool(ctx.settings.get("face_identity_enabled", False))
            default_thresh = float(
                ctx.settings.get("face_cluster_threshold", DEFAULT_FACE_CLUSTER_THRESHOLD)
            )
        if not enabled:
            raise HTTPException(
                status_code=400,
                detail="Face Identity Clustering is disabled. Enable it in Settings -> AI first.",
            )
        status = get_face_identity_status()
        if not status.get("ready"):
            raise HTTPException(
                status_code=400,
                detail="SFace or YuNet ONNX model is not installed. Download them in Model Manager.",
            )

        threshold = (
            float(payload.threshold)
            if payload.threshold is not None
            else default_thresh
        )
        if not (0.30 <= threshold <= 0.70):
            raise HTTPException(status_code=400, detail="threshold must be between 0.30 and 0.70")

        target_paths: list[str] = []
        seen: set[str] = set()
        if payload.paths:
            for raw in payload.paths:
                if not isinstance(raw, str) or not raw.strip():
                    continue
                p = raw.strip()
                require_allowed_path(p, allow_vault=False, allow_reference=True)
                k = os.path.normcase(os.path.normpath(p))
                if k not in seen:
                    seen.add(k)
                    target_paths.append(p)
        else:
            active_sets, _, _, _ = ctx.build_active_sets()
            for ds in active_sets:
                for m in ds.get("metas", []):
                    p = m.get("path")
                    if isinstance(p, str) and p:
                        k = os.path.normcase(os.path.normpath(p))
                        if k not in seen:
                            seen.add(k)
                            target_paths.append(p)
            if not target_paths:
                with ctx.lock:
                    scan_folders = list(ctx.folders)
                for folder in scan_folders:
                    if not folder or not os.path.isdir(win_long_path(folder)):
                        continue
                    for root_dir, _, filenames in os.walk(win_long_path(folder)):
                        for fname in filenames:
                            if not fname.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
                                continue
                            full_p = os.path.normpath(
                                strip_win_long_path(os.path.join(root_dir, fname))
                            )
                            if not ctx.is_path_allowed(full_p, allow_vault=False, allow_reference=True):
                                continue
                            k = os.path.normcase(full_p)
                            if k not in seen:
                                seen.add(k)
                                target_paths.append(full_p)

        if not target_paths:
            return {
                "ok": True,
                "scanned_files": 0,
                "people_count": 0,
                "assigned_faces": 0,
                "people": [],
            }

        records = extract_face_embeddings_batch(target_paths, use_cache=True)
        store = get_people_store(get_people_db())
        named_centroids = store.get_named_centroids()
        clusters = cluster_face_embeddings(
            records,
            existing_named_centroids=named_centroids,
            threshold=threshold,
        )
        summary = store.save_clusters(clusters)
        ctx.invalidate_avatar_cache(None)
        people = [_format_person_row(p) for p in store.list_people()]
        logger.info(
            "People clustering complete: scanned_files=%d, assigned_faces=%d, people_count=%d (threshold=%.2f)",
            len(target_paths),
            summary["assigned_faces"],
            summary["people_count"],
            threshold,
        )
        return {
            "ok": True,
            "scanned_files": len(target_paths),
            "people_count": summary["people_count"],
            "assigned_faces": summary["assigned_faces"],
            "people": people,
        }

    @router.post("/api/people/identify-photo")
    def identify_photo_faces(payload: PersonIdentifyPhotoRequest) -> dict[str, Any]:
        with ctx.lock:
            enabled = bool(ctx.settings.get("face_identity_enabled", False))
            default_thresh = float(
                ctx.settings.get("face_cluster_threshold", DEFAULT_FACE_CLUSTER_THRESHOLD)
            )
        if not enabled:
            raise HTTPException(
                status_code=400,
                detail="Face Identity Clustering is disabled. Enable it in Settings -> AI first.",
            )
        status = get_face_identity_status()
        if not status.get("ready"):
            raise HTTPException(
                status_code=400,
                detail="SFace or YuNet ONNX model is not installed. Download them in Model Manager.",
            )

        threshold = (
            float(payload.threshold)
            if payload.threshold is not None
            else default_thresh
        )
        if not (0.30 <= threshold <= 0.70):
            raise HTTPException(status_code=400, detail="threshold must be between 0.30 and 0.70")

        raw_path = payload.path.strip() if isinstance(payload.path, str) else ""
        if not raw_path:
            raise HTTPException(status_code=400, detail="path must be non-empty")
        require_allowed_path(raw_path, allow_vault=False, allow_reference=True)
        if not os.path.isfile(win_long_path(raw_path)):
            raise HTTPException(status_code=404, detail="Photo file not found")

        result = identify_faces_in_photo(raw_path, threshold=threshold, db_path=get_people_db())
        ctx.invalidate_avatar_cache(None)
        result["people"] = [_format_person_row(p) for p in result.get("people", [])]
        return {"ok": True, **result}

    @router.patch("/api/people/{person_id}")
    def patch_person(person_id: str, payload: PersonPatchRequest) -> dict[str, Any]:
        store = get_people_store(get_people_db())
        person = store.get_person(person_id)
        if person is None:
            raise HTTPException(status_code=404, detail="Person not found")
        if payload.name is not None:
            try:
                person = store.rename_person(person_id, payload.name)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e)) from e
        if payload.is_priority is not None:
            person = store.set_priority(person_id, bool(payload.is_priority))
        if person is None:
            raise HTTPException(status_code=404, detail="Person not found")
        ctx.invalidate_avatar_cache(person_id)
        if payload.name is not None:
            _sync_library_people_names(store, paths=None)
        return {"ok": True, "person": _format_person_row(person)}

    @router.post("/api/people/merge")
    def merge_people_endpoint(payload: PeopleMergeRequest) -> dict[str, Any]:
        store = get_people_store(get_people_db())
        try:
            merged = store.merge_people(payload.source_person_id, payload.target_person_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if merged is None:
            raise HTTPException(status_code=404, detail="Source or target person not found")
        ctx.invalidate_avatar_cache(payload.source_person_id)
        ctx.invalidate_avatar_cache(payload.target_person_id)
        _sync_library_people_names(store, paths=None)
        return {"ok": True, "person": _format_person_row(merged)}

    @router.post("/api/people/unassign")
    def unassign_person_face(payload: PeopleUnassignRequest) -> dict[str, Any]:
        raw_p = payload.path.strip() if isinstance(payload.path, str) else ""
        if not raw_p:
            raise HTTPException(status_code=400, detail="path must be non-empty")
        require_allowed_path(raw_p, allow_vault=False, allow_reference=True)
        store = get_people_store(get_people_db())
        eff_thresh = (
            float(payload.propagate_threshold)
            if payload.propagate_threshold is not None
            else 0.58
        )
        u_res = store.unassign_face_with_propagation(
            raw_p,
            int(payload.face_index),
            propagate_similar=bool(payload.propagate_similar),
            propagate_threshold=eff_thresh,
        )
        removed = bool(u_res.get("removed"))
        prop_cnt = int(u_res.get("propagated_count", 0))
        affected = list(u_res.get("affected_paths") or [raw_p])
        ctx.invalidate_avatar_cache(None)
        _sync_library_people_names(store, paths=affected)
        people_out = [
            {**p, "avatar_url": f"/api/people/{p['person_id']}/avatar"}
            for p in store.list_people()
        ]
        return {
            "ok": True,
            "removed": removed,
            "propagated_count": prop_cnt,
            "people": people_out,
        }

    @router.post("/api/people/assign")
    def assign_person_face(payload: PeopleAssignRequest) -> dict[str, Any]:
        clean_path = str(payload.path or "").strip()
        if not clean_path:
            raise HTTPException(status_code=400, detail="path is required")
        require_allowed_path(clean_path, allow_vault=False, allow_reference=True)
        has_target = bool(str(payload.person_id or "").strip())
        has_new = bool(str(payload.new_person_name or "").strip())
        if not has_target and not has_new:
            raise HTTPException(status_code=400, detail="person_id or new_person_name is required")

        store = get_people_store(get_people_db())
        with ctx.lock:
            cfg_face_thresh = float(
                ctx.settings.get("face_cluster_threshold", DEFAULT_FACE_CLUSTER_THRESHOLD)
            )
        eff_prop_thresh = (
            float(payload.propagate_threshold)
            if payload.propagate_threshold is not None
            else cfg_face_thresh
        )
        res = store.assign_face(
            clean_path,
            int(payload.face_index),
            target_person_id=payload.person_id,
            new_person_name=payload.new_person_name,
            propagate_similar=bool(payload.propagate_similar),
            propagate_threshold=eff_prop_thresh,
        )
        if res is None or res.get("person") is None:
            raise HTTPException(status_code=404, detail="Face assignment or target person not found")
        ctx.invalidate_avatar_cache(None)
        prop_cnt = int(res.get("propagated_count", 0))
        _sync_library_people_names(store, paths=None if prop_cnt > 0 else [clean_path])
        person_out = {**res["person"], "avatar_url": f"/api/people/{res['person']['person_id']}/avatar"}
        people_out = [
            {**p, "avatar_url": f"/api/people/{p['person_id']}/avatar"}
            for p in store.list_people()
        ]
        return {
            "ok": True,
            "person": person_out,
            "people": people_out,
            "propagated_count": int(res.get("propagated_count", 0)),
        }

    @router.post("/api/people/rematch-unnamed")
    def rematch_unnamed_people(
        payload: PeopleRematchUnnamedRequest = Body(default_factory=PeopleRematchUnnamedRequest),
    ) -> dict[str, Any]:
        store = get_people_store(get_people_db())
        with ctx.lock:
            cfg_thresh = float(
                ctx.settings.get("face_cluster_threshold", DEFAULT_FACE_CLUSTER_THRESHOLD)
            )
        eff_thresh = (
            float(payload.threshold)
            if payload is not None and payload.threshold is not None
            else cfg_thresh
        )
        res = store.rematch_unnamed_faces(threshold=eff_thresh)
        if int(res.get("matched_faces", 0)) > 0:
            ctx.invalidate_avatar_cache(None)
            _sync_library_people_names(store, paths=res.get("affected_paths") or [])
        return {
            "ok": True,
            **res,
            "people": [_format_person_row(p) for p in store.list_people()],
        }

    @router.get("/api/people/face-crop")
    def get_face_crop(path: str, bbox: str = "", size: int = 144) -> Response:
        clean_path = str(path or "").strip()
        if not clean_path:
            raise HTTPException(status_code=400, detail="path is required")
        require_allowed_path(clean_path, allow_vault=False, allow_reference=True)
        if not os.path.isfile(win_long_path(clean_path)):
            raise HTTPException(status_code=404, detail="Image file not found")
        eff_size = max(48, min(320, int(size or 144)))
        parsed_bbox: Optional[list[float]] = None
        if bbox:
            try:
                import math as _math

                parts = [float(x) for x in bbox.split(",")]
                if len(parts) == 4 and all(_math.isfinite(v) for v in parts):
                    parsed_bbox = parts
            except ValueError:
                parsed_bbox = None
        try:
            with open_image_safe(win_long_path(clean_path), max_dim=1600) as img:
                if getattr(img, "format", None) == "JPEG":
                    try:
                        img.draft("RGB", (1600, 1600))
                    except Exception:
                        pass
                try:
                    exif = img.getexif()
                    if exif and exif.get(274, 1) != 1:
                        img = PILImageOps.exif_transpose(img)
                except Exception:
                    pass
                img_rgb = img.convert("RGB")
                iw, ih = img_rgb.size
                if parsed_bbox is not None:
                    bx, by, bw, bh = parsed_bbox
                    cx = (bx + bw * 0.5) * iw
                    cy = (by + bh * 0.5) * ih
                    side = max(bw * iw, bh * ih) * 1.45
                    x0 = max(0, int(round(cx - side * 0.5)))
                    y0 = max(0, int(round(cy - side * 0.5)))
                    x1 = min(iw, int(round(cx + side * 0.5)))
                    y1 = min(ih, int(round(cy + side * 0.5)))
                    crop = img_rgb.crop((x0, y0, x1, y1)) if (x1 > x0 and y1 > y0) else img_rgb
                else:
                    crop = img_rgb
                crop = crop.resize((eff_size, eff_size), PILImage.Resampling.LANCZOS)
                buf = _io.BytesIO()
                crop.save(buf, format="JPEG", quality=86)
                return Response(
                    content=buf.getvalue(),
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=120"},
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("Face crop failed for %s: %s", clean_path, e)
            raise HTTPException(status_code=500, detail="Face crop failed") from e

    @router.post("/api/culling/analyze-clutter")
    def analyze_clutter(payload: ClutterAnalyzeRequest) -> dict[str, Any]:
        """Runs OpenCLIP zero-shot clutter detection (screenshots, documents, memes, pocket shots, motion blur)."""
        if not is_text_search_ready():
            raise HTTPException(
                status_code=400,
                detail="CLIP Text Encoder is not installed. Download CLIP ViT-B/32 in Settings -> AI -> Model Manager.",
            )
        clip_cls = get_clip_text_encoder_cls()
        vision_path = resolve_model_path(clip_cls.paired_vision_model)
        if not vision_path:
            raise HTTPException(
                status_code=400,
                detail="CLIP Vision model is not installed. Download CLIP ViT-B/32 in Settings -> AI -> Model Manager.",
            )

        target_paths: list[str] = []
        seen: set[str] = set()
        if payload.paths:
            for raw in payload.paths:
                if not isinstance(raw, str) or not raw.strip():
                    continue
                p = raw.strip()
                require_allowed_path(p, allow_vault=False, allow_reference=True)
                nk = os.path.normcase(os.path.normpath(p))
                if nk not in seen:
                    seen.add(nk)
                    target_paths.append(p)
        else:
            with ctx.lock:
                raw_dups = list(ctx.duplicates)
                processed = set(ctx.state.processed_paths)
            for ds in raw_dups:
                for m in ds.get("metas", []):
                    p = m.get("path")
                    if (
                        isinstance(p, str)
                        and p
                        and p not in processed
                        and p.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)
                    ):
                        nk = os.path.normcase(os.path.normpath(p))
                        if nk not in seen:
                            seen.add(nk)
                            target_paths.append(p)

        if not target_paths:
            return {
                "ok": True,
                "scanned": 0,
                "scanned_files": 0,
                "flagged_count": 0,
                "counts": {},
                "counts_by_type": {},
                "flagged": {},
            }

        with ctx.lock:
            compute_device = ctx.compute_device

        flagged = detect_clutter_batch(
            target_paths,
            compute_device=compute_device,
        )
        with ctx.lock:
            if not payload.paths:
                ctx.clutter_flags = dict(flagged)
            else:
                for p in target_paths:
                    nk = os.path.normcase(os.path.normpath(p))
                    if nk in flagged:
                        ctx.clutter_flags[nk] = flagged[nk]
                    else:
                        ctx.clutter_flags.pop(nk, None)

        counts_by_type: dict[str, int] = {}
        for info in flagged.values():
            ctype = str(info.get("clutter_type") or "")
            if ctype:
                counts_by_type[ctype] = counts_by_type.get(ctype, 0) + 1

        logger.info(
            "Clutter analysis complete: scanned=%d, flagged=%d (%s)",
            len(target_paths),
            len(flagged),
            counts_by_type,
        )
        return {
            "ok": True,
            "scanned": len(target_paths),
            "scanned_files": len(target_paths),
            "flagged_count": len(flagged),
            "counts": counts_by_type,
            "counts_by_type": counts_by_type,
            "flagged": flagged,
        }

    @router.delete("/api/people")
    def clear_all_people() -> dict[str, Any]:
        store = get_people_store(get_people_db())
        wiped = store.clear_all(clear_hash_cache=True)
        ctx.invalidate_avatar_cache(None)
        return {"ok": True, **wiped}

    return router
