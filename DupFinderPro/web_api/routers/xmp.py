"""Non-Destructive XMP Metadata Editor & Enrich FastAPI router."""

from __future__ import annotations

import logging
import math
import os
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.commands import (
    WriteXmpEnrichCommand,
    WriteXmpGpsBatchCommand,
    WriteXmpMetadataCommand,
    WriteXmpTemplateBatchCommand,
)
from backend.geo_tagger import reverse_geocode, search_cities_offline
from backend.gpx_matcher import match_photos_to_gpx, parse_gpx_xml_list
from backend.quality_utils import _extract_gps_from_img
from backend.raw_jpeg_pairing import expand_paths_with_pairs
from backend.xmp_templates import XmpTemplateStore
from backend.xmp_writer import (
    _UNSET as _XMP_META_UNSET,
    detect_xmp_conflict,
    normalize_xmp_naming,
    read_xmp_metadata,
    read_xmp_tags,
    write_xmp_gps,
    write_xmp_metadata,
)
from utils.helpers import win_long_path
from utils.image_io import open_image_header_safe
from web_api.schemas import (
    GpxGeotagRequest,
    XmpEnrichRequest,
    XmpGpsWriteRequest,
    XmpMetadataWriteRequest,
    XmpTemplateApplyRequest,
    XmpTemplateUpsertRequest,
)


class XmpConflictsCheckRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=500)


class XmpConflictsResolveRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=500)
    direction: Literal["keep_glassbox", "reload_xmp"]


def _lookup_library_item(
    lib_store: Any,
    items_map: dict[str, dict[str, Any]],
    path: str,
) -> dict[str, Any] | None:
    if lib_store is None:
        return None
    norm_key = os.path.normcase(os.path.normpath(os.path.abspath(path)))
    found = items_map.get(norm_key)
    if found is not None:
        return found
    raw_key = os.path.normcase(os.path.normpath(path))
    found = items_map.get(raw_key)
    if found is not None:
        return found
    if hasattr(lib_store, "get_item_by_path"):
        return lib_store.get_item_by_path(path)
    return None

logger = logging.getLogger(__name__)


def _read_embedded_exif_gps(img_path: str) -> tuple[float, float] | None:
    try:
        with open_image_header_safe(win_long_path(img_path)) as img:
            elat, elon, _ = _extract_gps_from_img(img)
        if (
            elat is not None
            and elon is not None
            and math.isfinite(float(elat))
            and math.isfinite(float(elon))
            and -90.0 <= float(elat) <= 90.0
            and -180.0 <= float(elon) <= 180.0
            and not (abs(float(elat)) < 1e-6 and abs(float(elon)) < 1e-6)
        ):
            return round(float(elat), 6), round(float(elon), 6)
    except Exception as exc:
        logger.debug("Embedded EXIF GPS check skipped for %s: %s", img_path, exc)
    return None


def build_xmp_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    router = APIRouter()
    require_allowed_path = deps["require_allowed_path"]

    @router.get("/api/xmp/metadata")
    def get_xmp_metadata(path: str = Query(..., min_length=1)) -> dict[str, Any]:
        raw_p = path.strip()
        require_allowed_path(raw_p, allow_vault=False, allow_reference=True)
        with ctx.lock:
            naming = normalize_xmp_naming(ctx.settings.get("xmp_sidecar_naming", "filename"))
        try:
            meta = read_xmp_metadata(raw_p, preferred_naming=naming)
            tags = read_xmp_tags(raw_p, use_cache=False, preferred_naming=naming)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        in_catalog = False
        try:
            if ctx.lightroom_index.is_connected() and ctx.lightroom_index.lookup(raw_p) is not None:
                in_catalog = True
            elif ctx.darktable_adapter.is_connected() and ctx.darktable_adapter.lookup(raw_p) is not None:
                in_catalog = True
        except Exception:
            in_catalog = False
        return {"ok": True, "path": raw_p, **meta, "tags": tags, "in_catalog": in_catalog}

    @router.post("/api/xmp/metadata")
    def post_xmp_metadata(req: XmpMetadataWriteRequest) -> dict[str, Any]:
        validated_paths: list[str] = []
        for raw_p in req.paths:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False, allow_reference=True)
            if ctx.is_path_protected(p_str):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot edit XMP metadata inside a protected reference folder",
                )
            validated_paths.append(p_str)
        if not validated_paths:
            raise HTTPException(status_code=400, detail="No valid paths provided")

        fields_set = set(req.model_fields_set)
        rating_arg = req.rating if "rating" in fields_set else _XMP_META_UNSET
        label_arg = req.label if "label" in fields_set else _XMP_META_UNSET
        title_arg = req.title if "title" in fields_set else _XMP_META_UNSET
        desc_arg = req.description if "description" in fields_set else _XMP_META_UNSET
        loc_arg = req.location if "location" in fields_set else _XMP_META_UNSET
        tags_arg = req.tags if "tags" in fields_set else _XMP_META_UNSET
        add_tags_arg = req.add_tags if "add_tags" in fields_set else _XMP_META_UNSET
        remove_tags_arg = req.remove_tags if "remove_tags" in fields_set else _XMP_META_UNSET
        if (
            rating_arg is _XMP_META_UNSET
            and label_arg is _XMP_META_UNSET
            and title_arg is _XMP_META_UNSET
            and desc_arg is _XMP_META_UNSET
            and loc_arg is _XMP_META_UNSET
            and tags_arg is _XMP_META_UNSET
            and add_tags_arg is _XMP_META_UNSET
            and remove_tags_arg is _XMP_META_UNSET
        ):
            raise HTTPException(
                status_code=400,
                detail="Specify at least one metadata field (rating, label, title, description, location, tags).",
            )

        with ctx.lock:
            naming = normalize_xmp_naming(ctx.settings.get("xmp_sidecar_naming", "filename"))
            pair_raw_jpeg = bool(ctx.settings.get("pair_raw_jpeg", False))

        if pair_raw_jpeg:
            validated_paths = expand_paths_with_pairs(
                validated_paths,
                enabled=True,
                allowed_fn=lambda p: (
                    ctx.is_path_allowed(p, allow_vault=False, allow_reference=True)
                    and not ctx.is_path_protected(p)
                ),
            )

        def _mirror_xmp_to_library(_action: str, _sidecars: list[str]) -> None:
            try:
                lib_store = ctx.get_library_store()
                for img_p in validated_paths:
                    cur = read_xmp_metadata(img_p, preferred_naming=naming)
                    cur_tags = read_xmp_tags(img_p, use_cache=False, preferred_naming=naming)
                    lib_store.upsert_xmp_metadata_by_path(
                        img_p,
                        rating=cur["rating"],
                        label=cur["label"],
                        title=cur["title"],
                        description=cur["description"],
                        xmp_tags=cur_tags,
                    )
            except Exception as exc:
                logger.debug("Library XMP metadata mirror skipped: %s", exc)

        cmd = WriteXmpMetadataCommand(
            target_paths=validated_paths,
            rating=rating_arg,
            label=label_arg,
            title=title_arg,
            description=desc_arg,
            location=loc_arg,
            tags=tags_arg,
            add_tags=add_tags_arg,
            remove_tags=remove_tags_arg,
            naming=naming,
            on_complete=_mirror_xmp_to_library,
        )
        ok = ctx.state.execute_command(cmd)
        if not ok:
            raise HTTPException(status_code=500, detail="Failed to write XMP metadata")

        return {
            "ok": True,
            "updated": int(cmd.files_written),
            "can_undo": ctx.state.can_undo(),
            "undo_label": ctx.state.undo_label or cmd.undo_label,
        }

    @router.post("/api/xmp/enrich")
    def post_xmp_enrich(req: XmpEnrichRequest) -> dict[str, Any]:
        validated_paths: list[str] = []
        cmd_items: list[dict[str, Any]] = []
        for item in req.items:
            p_str = str(item.path or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False, allow_reference=True)
            if ctx.is_path_protected(p_str):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot edit XMP metadata inside a protected reference folder",
                )
            fields_set = set(item.model_fields_set)
            title_val = item.title if "title" in fields_set else None
            desc_val = item.description if "description" in fields_set else None
            rating_val = item.rating if "rating" in fields_set else None
            label_val = item.label if "label" in fields_set else None
            tags_val = list(item.tags or []) if ("tags" in fields_set and item.tags is not None) else []
            has_meta = any(v is not None for v in (title_val, desc_val, rating_val, label_val))
            has_tags = any(isinstance(t, str) and t.strip() for t in tags_val)
            if not has_meta and not has_tags:
                continue
            validated_paths.append(p_str)
            cmd_items.append(
                {
                    "path": p_str,
                    "title": title_val,
                    "description": desc_val,
                    "rating": rating_val,
                    "label": label_val,
                    "tags": tags_val,
                }
            )

        if not cmd_items:
            raise HTTPException(
                status_code=400,
                detail="Specify at least one valid item with metadata or tags to enrich.",
            )

        with ctx.lock:
            default_naming = ctx.settings.get("xmp_sidecar_naming", "filename")
        naming = normalize_xmp_naming(req.xmp_sidecar_naming or default_naming)

        def _mirror_xmp_enrich_to_library(_action: str, _sidecars: list[str]) -> None:
            try:
                lib_store = ctx.get_library_store()
                for img_p in validated_paths:
                    cur = read_xmp_metadata(img_p, preferred_naming=naming)
                    fresh_tags = read_xmp_tags(img_p, use_cache=False, preferred_naming=naming)
                    lib_store.upsert_xmp_metadata_by_path(
                        img_p,
                        rating=cur["rating"],
                        label=cur["label"],
                        title=cur["title"],
                        description=cur["description"],
                        xmp_tags=fresh_tags,
                    )
            except Exception as exc:
                logger.debug("Library XMP enrich mirror skipped: %s", exc)

        cmd = WriteXmpEnrichCommand(
            items=cmd_items,
            naming=naming,
            on_complete=_mirror_xmp_enrich_to_library,
        )
        ok = ctx.state.execute_command(cmd)
        if not ok:
            raise HTTPException(status_code=500, detail="Failed to write XMP enrich sidecar")
        ctx.save_session()

        return {
            "ok": True,
            "updated": int(cmd.files_written),
            "updated_count": int(cmd.files_written),
            "skipped_protected": 0,
            "errors": [],
            "can_undo": ctx.state.can_undo(),
            "can_redo": ctx.state.can_redo(),
            "undo_label": ctx.state.undo_label or cmd.undo_label,
            "redo_label": ctx.state.redo_label,
        }

    @router.post("/api/xmp/conflicts")
    def post_xmp_conflicts(req: XmpConflictsCheckRequest) -> dict[str, Any]:
        if len(req.paths) > 500:
            raise HTTPException(status_code=400, detail="Maximum 500 paths per conflict check")
        validated_paths: list[str] = []
        for raw_p in req.paths:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False, allow_reference=True)
            validated_paths.append(p_str)

        with ctx.lock:
            naming = normalize_xmp_naming(ctx.settings.get("xmp_sidecar_naming", "filename"))

        lib_store = ctx.get_library_store() if hasattr(ctx, "get_library_store") else None
        items_map: dict[str, dict[str, Any]] = {}
        if lib_store is not None and validated_paths and hasattr(lib_store, "get_items_by_paths"):
            try:
                items_map = lib_store.get_items_by_paths(validated_paths)
            except Exception as exc:
                logger.debug("Batch library lookup for XMP conflict check skipped: %s", exc)

        conflicts: list[dict[str, Any]] = []
        for p_str in validated_paths:
            item = _lookup_library_item(lib_store, items_map, p_str)
            db_rating = 0
            db_label = ""
            db_tags: list[str] = []
            if isinstance(item, dict):
                raw_r = item.get("xmp_rating")
                db_rating = 0 if raw_r is None else int(raw_r)
                db_label = str(item.get("xmp_label") or "")
                db_tags = list(item.get("xmp_tags") or [])

            try:
                res = detect_xmp_conflict(
                    p_str,
                    db_rating=db_rating,
                    db_label=db_label,
                    db_tags=db_tags,
                    preferred_naming=naming,
                )
            except ValueError as exc:
                logger.debug("XMP conflict check skipped for %s: %s", p_str, exc)
                continue

            if res.get("has_conflict"):
                conflicts.append(res)

        return {
            "ok": True,
            "checked": len(validated_paths),
            "conflict_count": len(conflicts),
            "conflicts": conflicts,
        }

    @router.post("/api/xmp/conflicts/resolve")
    def post_xmp_conflicts_resolve(req: XmpConflictsResolveRequest) -> dict[str, Any]:
        if len(req.paths) > 500:
            raise HTTPException(status_code=400, detail="Maximum 500 paths per resolve request")
        validated_paths: list[str] = []
        for raw_p in req.paths:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False, allow_reference=True)
            if req.direction == "keep_glassbox" and ctx.is_path_protected(p_str):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot edit XMP metadata inside a protected reference folder",
                )
            validated_paths.append(p_str)

        if not validated_paths:
            raise HTTPException(status_code=400, detail="No valid paths provided")

        with ctx.lock:
            naming = normalize_xmp_naming(ctx.settings.get("xmp_sidecar_naming", "filename"))

        lib_store = ctx.get_library_store() if hasattr(ctx, "get_library_store") else None
        items_map: dict[str, dict[str, Any]] = {}
        if lib_store is not None and hasattr(lib_store, "get_items_by_paths"):
            try:
                items_map = lib_store.get_items_by_paths(validated_paths)
            except Exception as exc:
                logger.debug("Batch library lookup for XMP conflict resolve skipped: %s", exc)

        resolved = 0
        errors: list[str] = []
        for p_str in validated_paths:
            try:
                if req.direction == "keep_glassbox":
                    item = _lookup_library_item(lib_store, items_map, p_str)
                    db_rating = 0
                    db_label = ""
                    db_tags: list[str] = []
                    if isinstance(item, dict):
                        raw_r = item.get("xmp_rating")
                        db_rating = 0 if raw_r is None else int(raw_r)
                        db_label = str(item.get("xmp_label") or "")
                        db_tags = list(item.get("xmp_tags") or [])
                    write_res = write_xmp_metadata(
                        p_str,
                        rating=db_rating,
                        label=db_label,
                        tags=db_tags,
                        naming=naming,
                    )
                    if lib_store is not None and hasattr(lib_store, "upsert_xmp_metadata_by_path"):
                        sc_path = write_res.get("sidecar_path")
                        sc_mtime = 0.0
                        if isinstance(sc_path, str) and sc_path:
                            try:
                                sc_mtime = float(os.stat(win_long_path(sc_path)).st_mtime)
                            except OSError:
                                sc_mtime = 0.0
                        lib_store.upsert_xmp_metadata_by_path(
                            p_str,
                            xmp_mtime=sc_mtime,
                        )
                    resolved += 1
                else:
                    meta = read_xmp_metadata(
                        p_str,
                        use_cache=False,
                        preferred_naming=naming,
                    )
                    tags = read_xmp_tags(
                        p_str,
                        use_cache=False,
                        preferred_naming=naming,
                    )
                    sc_path = meta.get("sidecar_path")
                    sc_mtime = 0.0
                    if isinstance(sc_path, str) and sc_path:
                        try:
                            sc_mtime = float(os.stat(win_long_path(sc_path)).st_mtime)
                        except OSError:
                            sc_mtime = 0.0
                    if lib_store is not None and hasattr(lib_store, "upsert_xmp_metadata_by_path"):
                        lib_store.upsert_xmp_metadata_by_path(
                            p_str,
                            rating=meta["rating"],
                            label=meta["label"],
                            title=meta["title"],
                            description=meta["description"],
                            xmp_tags=tags,
                            xmp_mtime=sc_mtime,
                        )
                    resolved += 1
            except Exception as exc:
                errors.append(f"{os.path.basename(p_str)}: {exc}")

        return {
            "ok": True,
            "direction": req.direction,
            "resolved": resolved,
            "errors": errors,
        }

    @router.get("/api/geo/search")
    def get_geo_search(
        q: str = Query(..., min_length=1, max_length=80),
        limit: int = Query(8, ge=1, le=20),
    ) -> dict[str, Any]:
        return {"ok": True, "results": search_cities_offline(q, limit=limit)}

    @router.get("/api/geo/reverse")
    def get_geo_reverse(
        lat: float = Query(..., ge=-90.0, le=90.0),
        lon: float = Query(..., ge=-180.0, le=180.0),
    ) -> dict[str, Any]:
        geo = reverse_geocode(lat, lon)
        city = str(geo.get("city") or "") if isinstance(geo, dict) else ""
        country = str(geo.get("country") or "") if isinstance(geo, dict) else ""
        label = str(geo.get("display") or geo.get("label") or "") if isinstance(geo, dict) else ""
        return {
            "ok": True,
            "lat": lat,
            "lon": lon,
            "city": city,
            "country": country,
            "label": label,
        }

    @router.post("/api/xmp/gps")
    def post_xmp_gps(payload: XmpGpsWriteRequest) -> dict[str, Any]:
        validated_paths: list[str] = []
        for raw_p in payload.paths:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False)
            if ctx.is_path_protected(p_str):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot edit XMP GPS inside a protected reference folder",
                )
            validated_paths.append(p_str)

        if not validated_paths:
            raise HTTPException(status_code=400, detail="No valid paths provided")

        lat_f: float | None = None
        lon_f: float | None = None
        city = ""
        country = ""
        label = ""

        if not payload.clear:
            if payload.gps_lat is None or payload.gps_lon is None:
                raise HTTPException(
                    status_code=400,
                    detail="Both gps_lat and gps_lon are required unless clear=True",
                )
            if isinstance(payload.gps_lat, bool) or isinstance(payload.gps_lon, bool):
                raise HTTPException(status_code=400, detail="Invalid GPS coordinates")
            lat_f = float(payload.gps_lat)
            lon_f = float(payload.gps_lon)
            if (
                not math.isfinite(lat_f)
                or not math.isfinite(lon_f)
                or not (-90.0 <= lat_f <= 90.0)
                or not (-180.0 <= lon_f <= 180.0)
            ):
                raise HTTPException(
                    status_code=400,
                    detail="GPS coordinates out of range (lat in [-90, 90], lon in [-180, 180])",
                )
            geo = reverse_geocode(lat_f, lon_f)
            if isinstance(geo, dict):
                city = str(geo.get("city") or "")
                country = str(geo.get("country") or "")
                label = str(geo.get("display") or geo.get("label") or "")

        with ctx.lock:
            default_naming = ctx.settings.get("xmp_sidecar_naming", "filename")
            pair_raw_jpeg = bool(ctx.settings.get("pair_raw_jpeg", True))
        naming = normalize_xmp_naming(payload.xmp_sidecar_naming or default_naming)

        if pair_raw_jpeg:
            expanded = expand_paths_with_pairs(validated_paths)
            safe_expanded: list[str] = []
            for ep in expanded:
                try:
                    require_allowed_path(ep, allow_vault=False)
                    if not ctx.is_path_protected(ep):
                        safe_expanded.append(ep)
                except Exception:
                    continue
            if safe_expanded:
                validated_paths = safe_expanded

        lib_store = ctx.get_library_store() if hasattr(ctx, "get_library_store") else None
        updated = 0
        preserved_existing_gps = 0
        preserved_files: list[str] = []
        errors: list[str] = []

        for p_str in validated_paths:
            try:
                embedded = _read_embedded_exif_gps(p_str)
                if embedded is not None:
                    # Protect original camera/phone EXIF GPS: never overwrite or clear it;
                    # instead sync the original embedded GPS into the .xmp sidecar & library.db.
                    orig_lat, orig_lon = embedded
                    write_xmp_gps(
                        p_str,
                        orig_lat,
                        orig_lon,
                        preferred_naming=naming,
                        clear=False,
                    )
                    orig_geo = reverse_geocode(orig_lat, orig_lon)
                    orig_city = str(orig_geo.get("city") or "") if isinstance(orig_geo, dict) else ""
                    orig_country = str(orig_geo.get("country") or "") if isinstance(orig_geo, dict) else ""
                    if lib_store is not None and hasattr(lib_store, "upsert_gps_by_path"):
                        try:
                            lib_store.upsert_gps_by_path(
                                p_str,
                                orig_lat,
                                orig_lon,
                                location_city=orig_city or None,
                                location_country=orig_country or None,
                            )
                        except Exception as exc:
                            logger.debug("Library GPS mirror skipped for %s: %s", p_str, exc)
                    preserved_existing_gps += 1
                    preserved_files.append(os.path.basename(p_str))
                    continue

                write_xmp_gps(
                    p_str,
                    lat_f,
                    lon_f,
                    preferred_naming=naming,
                    clear=bool(payload.clear),
                )
                if lib_store is not None and hasattr(lib_store, "upsert_gps_by_path"):
                    try:
                        lib_store.upsert_gps_by_path(
                            p_str,
                            lat_f,
                            lon_f,
                            location_city=city or None,
                            location_country=country or None,
                        )
                    except Exception as exc:
                        logger.debug("Library GPS mirror skipped for %s: %s", p_str, exc)
                updated += 1
            except Exception as exc:
                errors.append(f"{os.path.basename(p_str)}: {exc}")

        notice = ""
        if preserved_existing_gps > 0:
            notice = (
                f"Existing embedded EXIF GPS preserved for {preserved_existing_gps} photo(s) "
                "and synced to .xmp (original geotag cannot be overwritten)."
            )

        return {
            "ok": True,
            "updated": updated,
            "preserved_existing_gps": preserved_existing_gps,
            "preserved_files": preserved_files,
            "notice": notice,
            "gps_lat": lat_f,
            "gps_lon": lon_f,
            "city": city,
            "country": country,
            "label": label,
            "cleared": bool(payload.clear),
            "errors": errors,
        }

    def _extract_gpx_xml_list(payload: GpxGeotagRequest) -> list[str]:
        xml_list = [
            x for x in (payload.gpx_xmls or []) if isinstance(x, str) and x.strip()
        ]
        if not xml_list and isinstance(payload.gpx_xml, str) and payload.gpx_xml.strip():
            xml_list = [payload.gpx_xml]
        return xml_list

    @router.post("/api/geo/gpx/preview")
    def post_geo_gpx_preview(payload: GpxGeotagRequest) -> dict[str, Any]:
        validated_paths: list[str] = []
        for raw_p in payload.paths:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False)
            validated_paths.append(p_str)

        if not validated_paths:
            raise HTTPException(status_code=400, detail="No valid paths provided")

        xml_list = _extract_gpx_xml_list(payload)
        if not xml_list:
            raise HTTPException(status_code=400, detail="GPX XML payload is empty")

        try:
            parsed = parse_gpx_xml_list(xml_list)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        matches = match_photos_to_gpx(
            validated_paths,
            parsed["trackpoints"],
            timezone_offset_min=payload.timezone_offset_min,
            clock_drift_sec=payload.clock_drift_sec,
            max_gap_sec=payload.max_gap_sec,
            embedded_gps_reader=_read_embedded_exif_gps,
        )

        matched_count = sum(1 for m in matches if m.get("status") == "matched")
        preserved_existing_gps = sum(
            1 for m in matches if m.get("status") == "preserved_exif"
        )
        unmatched_count = sum(1 for m in matches if m.get("status") == "unmatched")

        return {
            "ok": True,
            "track_name": parsed["track_name"],
            "track_count": parsed.get("track_count", len(xml_list)),
            "trackpoint_count": parsed["trackpoint_count"],
            "track_start_utc": parsed["track_start_utc"],
            "track_end_utc": parsed["track_end_utc"],
            "polyline": parsed["polyline"],
            "matched_count": matched_count,
            "unmatched_count": unmatched_count,
            "preserved_existing_gps": preserved_existing_gps,
            "matches": matches,
        }

    @router.post("/api/geo/gpx/apply")
    def post_geo_gpx_apply(payload: GpxGeotagRequest) -> dict[str, Any]:
        validated_paths: list[str] = []
        for raw_p in payload.paths:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False)
            if ctx.is_path_protected(p_str):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot edit XMP GPS inside a protected reference folder",
                )
            validated_paths.append(p_str)

        if not validated_paths:
            raise HTTPException(status_code=400, detail="No valid paths provided")

        xml_list = _extract_gpx_xml_list(payload)
        if not xml_list:
            raise HTTPException(status_code=400, detail="GPX XML payload is empty")

        try:
            parsed = parse_gpx_xml_list(xml_list)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        with ctx.lock:
            default_naming = ctx.settings.get("xmp_sidecar_naming", "filename")
            pair_raw_jpeg = bool(ctx.settings.get("pair_raw_jpeg", True))
        naming = normalize_xmp_naming(payload.xmp_sidecar_naming or default_naming)

        if pair_raw_jpeg:
            expanded = expand_paths_with_pairs(validated_paths)
            safe_expanded: list[str] = []
            for ep in expanded:
                try:
                    require_allowed_path(ep, allow_vault=False)
                    if not ctx.is_path_protected(ep):
                        safe_expanded.append(ep)
                except Exception:
                    continue
            if safe_expanded:
                validated_paths = safe_expanded

        matches = match_photos_to_gpx(
            validated_paths,
            parsed["trackpoints"],
            timezone_offset_min=payload.timezone_offset_min,
            clock_drift_sec=payload.clock_drift_sec,
            max_gap_sec=payload.max_gap_sec,
            embedded_gps_reader=_read_embedded_exif_gps,
        )

        lib_store = ctx.get_library_store() if hasattr(ctx, "get_library_store") else None
        updated = 0
        preserved_existing_gps = 0
        unmatched = 0
        preserved_files: list[str] = []
        errors: list[str] = []
        matched_cmd_items: list[dict[str, Any]] = []
        matched_geo_by_path: dict[str, tuple[float, float, str, str]] = {}

        for item in matches:
            p_str = str(item.get("path") or "")
            status = item.get("status")
            lat_val = item.get("lat")
            lon_val = item.get("lon")
            if status not in ("matched", "preserved_exif") or lat_val is None or lon_val is None:
                unmatched += 1
                continue

            try:
                lat_f = float(lat_val)
                lon_f = float(lon_val)
                geo = reverse_geocode(lat_f, lon_f)
                city = str(geo.get("city") or "") if isinstance(geo, dict) else ""
                country = str(geo.get("country") or "") if isinstance(geo, dict) else ""

                if status == "preserved_exif":
                    # Embedded EXIF GPS is protected and synced directly (not part of undoable batch).
                    write_xmp_gps(
                        p_str,
                        lat_f,
                        lon_f,
                        preferred_naming=naming,
                        clear=False,
                    )
                    if lib_store is not None and hasattr(lib_store, "upsert_gps_by_path"):
                        try:
                            lib_store.upsert_gps_by_path(
                                p_str,
                                lat_f,
                                lon_f,
                                location_city=city or None,
                                location_country=country or None,
                            )
                        except Exception as exc:
                            logger.debug("Library GPS mirror skipped for %s: %s", p_str, exc)
                    preserved_existing_gps += 1
                    preserved_files.append(os.path.basename(p_str))
                else:
                    norm_p = os.path.normpath(p_str)
                    matched_geo_by_path[os.path.normcase(norm_p)] = (lat_f, lon_f, city, country)
                    matched_cmd_items.append(
                        {
                            "path": norm_p,
                            "gps_lat": lat_f,
                            "gps_lon": lon_f,
                            "gps_alt": item.get("ele"),
                            "clear": False,
                            "city": city,
                            "country": country,
                        }
                    )
            except Exception as exc:
                errors.append(f"{os.path.basename(p_str)}: {exc}")

        if matched_cmd_items:
            def _mirror_gpx_gps_to_library(action: str, touched_paths: list[str]) -> None:
                if lib_store is None or not hasattr(lib_store, "upsert_gps_by_path"):
                    return
                for tp in touched_paths:
                    try:
                        if action == "undo":
                            restored = read_xmp_metadata(tp, preferred_naming=naming)
                            r_lat = restored.get("gps_lat")
                            r_lon = restored.get("gps_lon")
                            if r_lat is not None and r_lon is not None:
                                r_geo = reverse_geocode(float(r_lat), float(r_lon))
                                r_city = str(r_geo.get("city") or "") if isinstance(r_geo, dict) else ""
                                r_country = str(r_geo.get("country") or "") if isinstance(r_geo, dict) else ""
                                lib_store.upsert_gps_by_path(
                                    tp,
                                    float(r_lat),
                                    float(r_lon),
                                    location_city=r_city or None,
                                    location_country=r_country or None,
                                )
                            else:
                                lib_store.upsert_gps_by_path(
                                    tp,
                                    None,
                                    None,
                                    location_city=None,
                                    location_country=None,
                                )
                        else:
                            entry = matched_geo_by_path.get(os.path.normcase(os.path.normpath(tp)))
                            if entry is not None:
                                e_lat, e_lon, e_city, e_country = entry
                                lib_store.upsert_gps_by_path(
                                    tp,
                                    e_lat,
                                    e_lon,
                                    location_city=e_city or None,
                                    location_country=e_country or None,
                                )
                    except Exception as exc:
                        logger.debug("Library GPX GPS mirror (%s) skipped for %s: %s", action, tp, exc)

            cmd = WriteXmpGpsBatchCommand(
                items=matched_cmd_items,
                naming=naming,
                source_label=parsed.get("track_name") or "GPX Track",
                on_complete=_mirror_gpx_gps_to_library,
            )
            ctx.state.execute_command(cmd)
            updated = int(cmd.files_written)
            errors.extend(cmd.errors)

        return {
            "ok": True,
            "updated": updated,
            "preserved_existing_gps": preserved_existing_gps,
            "unmatched": unmatched,
            "preserved_files": preserved_files,
            "can_undo": bool(ctx.state.can_undo()) if callable(getattr(ctx.state, "can_undo", None)) else False,
            "errors": errors,
        }

    def _get_template_store() -> XmpTemplateStore:
        get_app_dir = deps.get("get_app_dir")
        if callable(get_app_dir):
            base_dir = str(get_app_dir())
        else:
            from config import APP_DIR as _CFG_APP_DIR
            base_dir = str(_CFG_APP_DIR)
        return XmpTemplateStore(os.path.join(base_dir, "xmp_templates.json"))

    @router.get("/api/xmp/templates")
    def get_xmp_templates() -> dict[str, Any]:
        store = _get_template_store()
        templates = store.list_templates()
        return {"ok": True, "templates": templates, "count": len(templates)}

    @router.post("/api/xmp/templates")
    def post_xmp_template(payload: XmpTemplateUpsertRequest) -> dict[str, Any]:
        store = _get_template_store()
        try:
            saved = store.upsert_template(payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "template": saved, "templates": store.list_templates()}

    @router.delete("/api/xmp/templates/{template_id}")
    def delete_xmp_template(template_id: str) -> dict[str, Any]:
        store = _get_template_store()
        deleted = store.delete_template(template_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="XMP template not found")
        return {"ok": True, "deleted_id": template_id, "templates": store.list_templates()}

    @router.post("/api/xmp/templates/apply")
    def post_xmp_template_apply(payload: XmpTemplateApplyRequest) -> dict[str, Any]:
        validated_paths: list[str] = []
        for raw_p in payload.paths:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False)
            if ctx.is_path_protected(p_str):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot apply XMP template inside a protected reference folder",
                )
            validated_paths.append(p_str)

        if not validated_paths:
            raise HTTPException(status_code=400, detail="No valid paths provided")

        store = _get_template_store()
        tpl: dict[str, Any]
        if payload.template_id:
            found = store.get_template(payload.template_id)
            if found is None:
                raise HTTPException(status_code=404, detail="XMP template not found")
            tpl = found
        else:
            tpl = {
                "creator": payload.creator or "",
                "rights": payload.rights or "",
                "usage_terms": payload.usage_terms or "",
                "location": payload.location or "",
                "tags": payload.tags or [],
                "overwrite_existing": bool(payload.overwrite_existing),
            }

        with ctx.lock:
            default_naming = ctx.settings.get("xmp_sidecar_naming", "filename")
            pair_raw_jpeg = bool(ctx.settings.get("pair_raw_jpeg", True))
        naming = normalize_xmp_naming(payload.xmp_sidecar_naming or default_naming)

        if pair_raw_jpeg:
            expanded = expand_paths_with_pairs(validated_paths)
            safe_expanded: list[str] = []
            for ep in expanded:
                try:
                    require_allowed_path(ep, allow_vault=False)
                    if not ctx.is_path_protected(ep):
                        safe_expanded.append(ep)
                except Exception:
                    continue
            if safe_expanded:
                validated_paths = safe_expanded

        cmd = WriteXmpTemplateBatchCommand(
            paths=validated_paths,
            template=tpl,
            naming=naming,
            overwrite_existing=payload.overwrite_existing,
        )
        ctx.state.execute_command(cmd)
        # Mirror newly written XMP tags/metadata straight into library.db
        try:
            lib_store = ctx.get_library_store() if hasattr(ctx, "get_library_store") else None
            if lib_store is not None and hasattr(lib_store, "upsert_xmp_metadata_by_path"):
                for p_str in validated_paths:
                    meta = read_xmp_metadata(p_str, use_cache=False, preferred_naming=naming)
                    tags = read_xmp_tags(p_str, use_cache=False, preferred_naming=naming)
                    sc_path = meta.get("sidecar_path")
                    sc_mtime = 0.0
                    if isinstance(sc_path, str) and sc_path:
                        try:
                            sc_mtime = float(os.stat(win_long_path(sc_path)).st_mtime)
                        except OSError:
                            sc_mtime = 0.0
                    lib_store.upsert_xmp_metadata_by_path(
                        p_str,
                        rating=meta.get("rating"),
                        label=meta.get("label"),
                        title=meta.get("title"),
                        description=meta.get("description"),
                        xmp_tags=tags,
                        xmp_mtime=sc_mtime,
                    )
        except Exception:
            pass
        return {
            "ok": True,
            "updated": int(cmd.files_written),
            "sidecars": list(cmd.applied_sidecars),
            "errors": list(cmd.errors),
            "can_undo": bool(ctx.state.can_undo()) if callable(getattr(ctx.state, "can_undo", None)) else False,
            "undo_label": str(getattr(ctx.state, "undo_label", "") or cmd.undo_label),
            "template_name": str(tpl.get("name") or "Custom Template"),
        }

    return router
