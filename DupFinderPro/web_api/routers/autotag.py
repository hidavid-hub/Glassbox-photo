"""Zero-Clutter Auto-Tagging and Smart Highlights router extracted from web_api/server.py (v9.14.27)."""

from __future__ import annotations

import json
import logging
import os
from collections import defaultdict
from typing import Any, Optional

import numpy as np
from fastapi import APIRouter, HTTPException

from backend.auto_tagger import suggest_tags_batch
from backend.commands import WriteXmpTagsCommand
from backend.face_culling import (
    DEFAULT_BLINK_EAR_THRESHOLD,
    FACE_CACHE_ALGO,
    apply_blink_threshold_to_face_dict,
)
from backend.quality_utils import QUALITY_CACHE_ALGO, compute_image_quality
from backend.xmp_writer import normalize_xmp_naming
from config import SUPPORTED_IMAGE_EXTENSIONS
from utils.helpers import win_long_path
from web_api.schemas import (
    AutoTagApplyRequest,
    AutoTagSuggestRequest,
    HighlightsPickRequest,
)

logger = logging.getLogger(__name__)

_VALID_AUTO_TAG_LANGUAGES = ("en", "de")


def build_autotag_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    """Builds the FastAPI router for Auto-Tagging and Smart Highlights."""
    router = APIRouter()

    require_allowed_path = deps["require_allowed_path"]
    get_people_db = deps["get_people_db"]
    get_people_store = deps["get_people_store"]
    get_catalog_actions_file = deps["get_catalog_actions_file"]
    export_catalog_actions = deps["export_catalog_actions"]
    read_xmp_tags = deps["read_xmp_tags"]
    get_clip_text_encoder_cls = deps["get_clip_text_encoder_cls"]
    get_ai_embedding_engine_cls = deps["get_ai_embedding_engine_cls"]
    resolve_model_path = deps["resolve_model_path"]
    get_hash_cache = deps["get_hash_cache"]
    select_highlights_mmr = deps["select_highlights_mmr"]

    @router.post("/api/autotag/suggest")
    def autotag_suggest(payload: AutoTagSuggestRequest) -> dict[str, Any]:
        for p in payload.paths:
            require_allowed_path(p, allow_vault=False)

        with ctx.lock:
            settings_snap = dict(ctx.settings)
            compute_device = ctx.compute_device
            face_count_map: dict[str, int] = {}
            for dup_set in ctx.duplicates:
                for m in dup_set.get("metas", []):
                    mp = m.get("path")
                    fc = m.get("face_count")
                    if isinstance(mp, str) and isinstance(fc, int) and fc > 0:
                        face_count_map[os.path.normpath(mp)] = fc

        auto_thresh = (
            float(payload.auto_tag_threshold)
            if payload.auto_tag_threshold is not None
            else float(settings_snap.get("auto_tag_threshold", 0.26))
        )
        suggest_thresh = (
            float(payload.auto_tag_suggest_threshold)
            if payload.auto_tag_suggest_threshold is not None
            else float(settings_snap.get("auto_tag_suggest_threshold", 0.22))
        )
        max_per_photo = (
            int(payload.max_per_photo)
            if payload.max_per_photo is not None
            else int(settings_snap.get("auto_tag_max_per_photo", 5))
        )
        include_season = (
            bool(payload.include_season)
            if payload.include_season is not None
            else bool(settings_snap.get("auto_tag_include_season", False))
        )
        include_location = (
            bool(payload.include_location)
            if payload.include_location is not None
            else bool(settings_snap.get("auto_tag_include_location", True))
        )
        include_people = (
            bool(payload.include_people)
            if payload.include_people is not None
            else bool(settings_snap.get("auto_tag_include_people", True))
        )
        people_map: Optional[dict[str, list[dict[str, Any]]]] = None
        if include_people:
            try:
                people_map = get_people_store(get_people_db()).get_people_for_files(payload.paths)
            except Exception as e:
                logger.debug("PeopleStore lookup skipped in autotag_suggest: %s", e)
        language = (
            str(payload.language).strip().lower()
            if payload.language is not None
            else str(settings_snap.get("auto_tag_language", "en")).strip().lower()
        )
        if language not in _VALID_AUTO_TAG_LANGUAGES:
            language = "en"
        xmp_naming = normalize_xmp_naming(settings_snap.get("xmp_sidecar_naming", "filename"))

        active_adapter = ctx.get_active_catalog_adapter()
        catalog_lookup = active_adapter.lookup if active_adapter is not None else None

        result = suggest_tags_batch(
            payload.paths,
            auto_tag_threshold=auto_thresh,
            auto_tag_suggest_threshold=suggest_thresh,
            max_per_photo=max_per_photo,
            include_season=include_season,
            include_location=include_location,
            include_people=include_people,
            language=language,
            xmp_naming=xmp_naming,
            compute_device=compute_device,
            catalog_lookup=catalog_lookup,
            face_count_map=face_count_map,
            people_map=people_map,
        )
        return {
            "ok": True,
            "clip_ready": bool(result.get("clip_ready", False)),
            "language": result.get("language", language),
            "items": result.get("items", []),
        }

    @router.post("/api/autotag/apply")
    def autotag_apply(payload: AutoTagApplyRequest) -> dict[str, Any]:
        if not payload.items:
            return {
                "ok": True,
                "bridge_provider": None,
                "bridge_files": 0,
                "bridge_tags": 0,
                "xmp_files": 0,
                "xmp_tags": 0,
                "actions_file": None,
                "can_undo": ctx.state.can_undo(),
                "undo_label": ctx.state.undo_label,
                "redo_label": ctx.state.redo_label,
            }

        # Validate ALL paths upfront before performing any write
        cleaned_items: list[tuple[str, list[str]]] = []
        for raw_path, raw_tags in payload.items.items():
            require_allowed_path(raw_path, allow_vault=False)
            if ctx.is_path_protected(raw_path):
                raise HTTPException(
                    status_code=403,
                    detail="Access denied: path is in a protected folder",
                )
            norm_path = os.path.normpath(raw_path)
            clean_tags: list[str] = []
            seen_t: set[str] = set()
            for t in raw_tags or []:
                if not isinstance(t, str):
                    continue
                ct = t.strip()
                if ct and ct not in seen_t:
                    seen_t.add(ct)
                    clean_tags.append(ct)
            if clean_tags:
                cleaned_items.append((norm_path, clean_tags))

        active_adapter = ctx.get_active_catalog_adapter()
        bridge_tag_paths: dict[str, list[str]] = defaultdict(list)
        bridge_files_set: set[str] = set()
        bridge_tags_count = 0
        bridge_provider: Optional[str] = None
        xmp_tag_map: dict[str, list[str]] = {}

        for norm_path, clean_tags in cleaned_items:
            cat_meta = active_adapter.lookup(norm_path) if active_adapter is not None else None
            if cat_meta is not None:
                bridge_provider = str(cat_meta.source or ctx.get_catalog_provider()).strip().lower()
                bridge_files_set.add(norm_path)
                bridge_tags_count += len(clean_tags)
                for t in clean_tags:
                    bridge_tag_paths[t].append(norm_path)
            else:
                xmp_tag_map[norm_path] = clean_tags

        actions_file: Optional[str] = None
        if bridge_tag_paths:
            prov = bridge_provider or ctx.get_catalog_provider()
            tags_payload = [
                {"tag": tag_name, "paths": tag_paths}
                for tag_name, tag_paths in bridge_tag_paths.items()
            ]
            export_res = export_catalog_actions(
                provider=prov,
                tags=tags_payload,
                output_file=get_catalog_actions_file(),
            )
            actions_file = export_res.get("actions_file")
            # Mirror queued bridge tags into library.db so Library Grid & Inspector reflect them immediately
            try:
                lib_store = ctx.get_library_store()
                per_path_bridge: dict[str, list[str]] = defaultdict(list)
                for tag_name, tag_paths in bridge_tag_paths.items():
                    for bp in tag_paths:
                        per_path_bridge[bp].append(tag_name)
                for img_p, new_tags in per_path_bridge.items():
                    existing_it = (
                        lib_store.get_item_by_path(img_p) if hasattr(lib_store, "get_item_by_path") else None
                    )
                    merged: list[str] = []
                    seen_m: set[str] = set()
                    for t in list((existing_it or {}).get("xmp_tags") or []) + list(new_tags):
                        ct = str(t or "").strip()
                        if ct and ct.lower() not in seen_m:
                            seen_m.add(ct.lower())
                            merged.append(ct)
                    lib_store.upsert_xmp_metadata_by_path(img_p, xmp_tags=merged)
            except Exception as exc:
                logger.debug("Library bridge tags mirror skipped: %s", exc)

        xmp_files_count = 0
        xmp_tags_count = 0
        if xmp_tag_map:
            with ctx.lock:
                default_naming = ctx.settings.get("xmp_sidecar_naming", "filename")
            naming = normalize_xmp_naming(payload.xmp_sidecar_naming or default_naming)
            touched_paths = list(xmp_tag_map.keys())

            def _sync_library_xmp_tags(_op: str, _sidecar_paths: list[str]) -> None:
                try:
                    lib_store = ctx.get_library_store()
                    for img_p in touched_paths:
                        fresh_tags = read_xmp_tags(img_p, use_cache=False, preferred_naming=naming)
                        lib_store.upsert_xmp_metadata_by_path(img_p, xmp_tags=fresh_tags)
                except Exception as exc:
                    logger.debug("Library XMP tags mirror skipped: %s", exc)

            cmd = WriteXmpTagsCommand(xmp_tag_map, naming=naming, on_complete=_sync_library_xmp_tags)
            ok = ctx.state.execute_command(cmd)
            if ok:
                xmp_files_count = cmd.files_written
                xmp_tags_count = cmd.tags_written
                ctx.save_session()

        return {
            "ok": True,
            "bridge_provider": bridge_provider if bridge_files_set else None,
            "bridge_files": len(bridge_files_set),
            "bridge_tags": bridge_tags_count,
            "xmp_files": xmp_files_count,
            "xmp_tags": xmp_tags_count,
            "actions_file": actions_file,
            "can_undo": ctx.state.can_undo(),
            "undo_label": ctx.state.undo_label,
            "redo_label": ctx.state.redo_label,
        }

    @router.post("/api/highlights/pick")
    def pick_highlights(payload: HighlightsPickRequest) -> dict[str, Any]:
        if not payload.paths:
            return {"ok": True, "count": 0, "items": []}

        # Strict path scoping upfront: every path must be within allowed scan scope (403 otherwise)
        clean_paths: list[str] = []
        seen_paths: set[str] = set()
        for raw_p in payload.paths:
            if not isinstance(raw_p, str) or not raw_p.strip():
                raise HTTPException(status_code=403, detail="Access denied: path outside allowed scope")
            require_allowed_path(raw_p, allow_vault=False)
            norm = os.path.normpath(raw_p.strip())
            key = os.path.normcase(norm)
            if key in seen_paths:
                continue
            seen_paths.add(key)
            clean_paths.append(norm)

        cand_items: list[dict[str, Any]] = []
        for p in clean_paths:
            if not p.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
                continue
            lp = win_long_path(p)
            try:
                if not os.path.isfile(lp):
                    continue
                st = os.stat(lp)
                cand_items.append(
                    {
                        "path": p,
                        "name": os.path.basename(p),
                        "size": int(st.st_size),
                        "mtime": float(st.st_mtime),
                        "mtime_ns": int(st.st_mtime_ns),
                    }
                )
            except OSError:
                continue

        if not cand_items:
            return {"ok": True, "count": 0, "items": []}

        with ctx.lock:
            active_model = ctx.active_ai_model
            compute_device = ctx.compute_device
            blink_ear_threshold = float(
                ctx.settings.get("blink_ear_threshold", DEFAULT_BLINK_EAR_THRESHOLD)
            )

        clip_cls = get_clip_text_encoder_cls()
        eff_model = (
            clip_cls.paired_vision_model
            if resolve_model_path(clip_cls.paired_vision_model)
            else active_model
        )
        engine_cls = get_ai_embedding_engine_cls()
        engine = engine_cls(model_name=eff_model, compute_device=compute_device)
        try:
            valid_metas, valid_vecs = engine.compute_embeddings_batch(cand_items, batch_size=24)
        finally:
            engine.close()

        if not valid_metas or not valid_vecs:
            return {"ok": True, "count": 0, "items": []}

        cache = get_hash_cache()
        active_adapter = ctx.get_active_catalog_adapter()
        for meta in valid_metas:
            p = meta["path"]
            sz = meta.get("size", 0)
            mt_ns = meta.get("mtime_ns", 0)
            cached_q = cache.get(p, sz, mt_ns, QUALITY_CACHE_ALGO)
            if cached_q is not None:
                try:
                    qs_s, sh_s, ex_s = cached_q.split("|", 2)
                    meta["quality_score"] = float(qs_s)
                    meta["sharpness"] = float(sh_s)
                    meta["has_exif"] = ex_s == "1"
                except (ValueError, TypeError):
                    cached_q = None
            if cached_q is None:
                q_res = compute_image_quality(p, sz, meta.get("resolution"))
                meta["quality_score"] = q_res["quality_score"]
                meta["sharpness"] = q_res["sharpness"]
                meta["has_exif"] = q_res["has_exif"]
                cache.set(
                    p,
                    sz,
                    mt_ns,
                    QUALITY_CACHE_ALGO,
                    f"{q_res['quality_score']}|{q_res['sharpness']}|{1 if q_res['has_exif'] else 0}",
                )

            cached_face = cache.get(p, sz, mt_ns, FACE_CACHE_ALGO)
            if cached_face:
                try:
                    fraw = json.loads(cached_face)
                    if isinstance(fraw, dict):
                        finfo = apply_blink_threshold_to_face_dict(fraw, blink_ear_threshold)
                        meta.update(finfo)
                except Exception:
                    pass

            if active_adapter is not None:
                try:
                    cat_meta = active_adapter.lookup(p)
                except Exception:
                    cat_meta = None
                if cat_meta is not None:
                    meta["lr_rating"] = int(cat_meta.rating)
                    meta["lr_pick"] = int(cat_meta.pick)
                    meta["lr_edited"] = bool(cat_meta.edited)
                    meta["is_published"] = bool(cat_meta.is_published)
                    meta["lr_published"] = bool(cat_meta.is_published)
                    meta["is_stack_leader"] = bool(cat_meta.is_stack_leader)
                    meta["lr_stack_leader"] = bool(cat_meta.is_stack_leader)
                    meta["catalog_rejected"] = bool(cat_meta.rejected)

        mat = np.vstack(valid_vecs).astype(np.float32)
        picked = select_highlights_mmr(
            valid_metas,
            mat,
            count=max(1, min(500, int(payload.count or 25))),
            diversity=max(0.0, min(1.0, float(payload.diversity))),
            exclude_blinks=bool(payload.exclude_blinks),
            exclude_blurry=bool(payload.exclude_blurry),
            exclude_documents=bool(payload.exclude_documents),
        )
        for item in picked:
            res = item.get("resolution")
            if isinstance(res, tuple) and len(res) == 2:
                item["resolution"] = [int(res[0]), int(res[1])]

        return {
            "ok": True,
            "count": len(picked),
            "items": picked,
        }

    return router
