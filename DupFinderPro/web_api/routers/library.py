"""Persistent Library Mode FastAPI router for DupFinder Pro.

Endpoints:
- GET    /api/library/roots
- POST   /api/library/roots
- DELETE /api/library/roots/{root_id}
- POST   /api/library/sync
- GET    /api/library/sync/status
- POST   /api/library/sync/cancel
- GET    /api/library/query
- POST   /api/library/highlights
- GET    /api/library/dashboard
- GET    /api/library/timeline
- GET    /api/library/facets
- GET    /api/library/collections
- POST   /api/library/collections
- PATCH  /api/library/collections/{collection_id}
- DELETE /api/library/collections/{collection_id}
- POST   /api/library/collections/{collection_id}/items
- DELETE /api/library/collections/{collection_id}/items
"""

from __future__ import annotations

import logging
import math
import os
import re
import threading
import time
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
import numpy as np

from backend.bracket_detector import detect_bracket_sets
from backend.catalog_bridge import export_catalog_actions
from backend.highlight_picker import select_highlights_mmr as _default_select_highlights_mmr
from backend.library_stacks import cluster_library_stacks
from backend.raw_jpeg_pairing import (
    collapse_raw_jpeg_pairs,
    collapse_raw_jpeg_pairs_with_indices,
)
from backend.library_sync import (
    LibrarySyncWorker,
    resolve_active_library_vector_model,
)
from backend.text_search import ClipTextEncoder, normalize_sensitivity
from backend.xmp_writer import normalize_xmp_naming
from utils.helpers import win_long_path
from web_api.schemas import (
    CollectionCreateRequest,
    CollectionItemsRequest,
    CollectionUpdateRequest,
    LibraryBracketsExportRequest,
    LibraryBracketsRequest,
    LibraryHighlightsRequest,
    LibraryRootAddRequest,
    LibraryStacksRequest,
    LibrarySyncRequest,
    StackExclusionRequest,
)

logger = logging.getLogger(__name__)


def build_library_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    """Creates the FastAPI router for Persistent Library Mode endpoints."""
    router = APIRouter()
    _text_encoder_lock = threading.Lock()
    _text_encoder_state: dict[str, Any] = {"key": None, "encoder": None}

    def _get_cached_text_encoder(active_sem_name: str, m_dir: str) -> tuple[Any, str]:
        if active_sem_name == "siglip2":
            from backend.text_search import Siglip2TextEncoder

            enc_cls: Any = Siglip2TextEncoder
            sem_lbl = "SigLIP 2"
        else:
            enc_cls = get_clip_text_encoder_cls()
            sem_lbl = "CLIP"
        cache_key = (active_sem_name, str(m_dir or ""), enc_cls)
        if _text_encoder_state["key"] == cache_key and _text_encoder_state["encoder"] is not None:
            return _text_encoder_state["encoder"], sem_lbl
        prev = _text_encoder_state.get("encoder")
        if prev is not None:
            try:
                prev.close()
            except Exception:
                pass
        enc = enc_cls(models_dir=m_dir) if active_sem_name == "siglip2" else enc_cls()
        _text_encoder_state["key"] = cache_key
        _text_encoder_state["encoder"] = enc
        return enc, sem_lbl
    require_allowed_path = deps["require_allowed_path"]
    get_people_db = deps["get_people_db"]
    get_models_dir = deps["get_models_dir"]
    get_hash_cache = deps["get_hash_cache"]
    get_people_store = deps["get_people_store"]
    get_semantic_encoder_info = deps["get_semantic_encoder_info"]
    resolve_catalog_and_xmp_edit_meta = deps["resolve_catalog_and_xmp_edit_meta"]
    get_library_sync_worker_cls = deps.get("get_library_sync_worker_cls", lambda: LibrarySyncWorker)
    get_clip_text_encoder_cls = deps.get("get_clip_text_encoder_cls", lambda: ClipTextEncoder)
    select_highlights_mmr_fn = deps.get("select_highlights_mmr", _default_select_highlights_mmr)

    @router.get("/api/library/roots")
    def get_library_roots() -> dict[str, Any]:
        store = ctx.get_library_store()
        return {
            "ok": True,
            "roots": store.list_roots(),
            "stats": store.get_stats(),
        }

    @router.post("/api/library/roots")
    def add_library_root(req: LibraryRootAddRequest) -> dict[str, Any]:
        raw_p = req.path.strip()
        if not raw_p or not os.path.isdir(win_long_path(raw_p)):
            raise HTTPException(
                status_code=400, detail="Library root path must be an existing directory"
            )
        store = ctx.get_library_store()
        root = store.add_root(
            path=raw_p,
            label=req.label,
            is_protected=bool(req.is_protected),
        )
        return {"ok": True, "root": root}

    @router.delete("/api/library/roots/{root_id}")
    def delete_library_root(root_id: int) -> dict[str, Any]:
        store = ctx.get_library_store()
        removed = store.remove_root(int(root_id))
        if not removed:
            raise HTTPException(status_code=404, detail="Library root not found")
        return {"ok": True, "removed": True}

    @router.post("/api/library/sync")
    def start_library_sync(req: LibrarySyncRequest) -> dict[str, Any]:
        get_busy = getattr(ctx, "get_active_write_jobs", None)
        if callable(get_busy):
            busy = [j for j in get_busy(exclude="library_sync") if j in ("SD-Card Ingest", "3-2-1 Backup Sync")]
            if busy:
                raise HTTPException(
                    status_code=409,
                    detail=f"Cannot start Library Sync while {', '.join(busy)} is running",
                )
        with ctx._library_sync_lock:
            if ctx._library_sync_status.get("running"):
                raise HTTPException(status_code=409, detail="Library sync is already running")
            ctx._library_sync_cancel.clear()
            ctx._library_sync_status = {
                "running": True,
                "phase": "starting",
                "processed": 0,
                "total": 0,
                "last_summary": ctx._library_sync_status.get("last_summary"),
                "error": None,
                "started_at": time.time(),
                "finished_at": 0.0,
            }

        def _on_progress(info: dict[str, Any]) -> None:
            with ctx._library_sync_lock:
                ctx._library_sync_status["phase"] = str(info.get("phase") or "indexing")
                if "processed" in info:
                    ctx._library_sync_status["processed"] = int(info["processed"])
                if "total" in info:
                    ctx._library_sync_status["total"] = int(info["total"])

        def _run_sync() -> None:
            try:
                store = ctx.get_library_store()
                m_dir = get_models_dir()
                with ctx.lock:
                    pref_sem = str(ctx.settings.get("semantic_encoder") or "auto")
                target_model_id = resolve_active_library_vector_model(pref_sem, models_dir=m_dir)
                worker_cls = get_library_sync_worker_cls()
                worker = worker_cls(
                    store=store,
                    hash_cache=get_hash_cache(),
                    people_store=get_people_store(get_people_db()),
                )
                summary = worker.sync(
                    root_id=req.root_id,
                    force_reindex=bool(req.force_reindex),
                    compute_clip=bool(req.compute_clip),
                    model_id=target_model_id,
                    models_dir=m_dir,
                    cancel_event=ctx._library_sync_cancel,
                    progress_cb=_on_progress,
                )
                with ctx._library_sync_lock:
                    ctx._library_sync_status["running"] = False
                    ctx._library_sync_status["phase"] = (
                        "cancelled" if summary.get("cancelled") else "done"
                    )
                    ctx._library_sync_status["last_summary"] = summary
                    ctx._library_sync_status["finished_at"] = time.time()
            except Exception as e:
                logger.warning("Library sync worker error: %s", e)
                with ctx._library_sync_lock:
                    ctx._library_sync_status["running"] = False
                    ctx._library_sync_status["phase"] = "error"
                    ctx._library_sync_status["error"] = "Library sync failed"
                    ctx._library_sync_status["finished_at"] = time.time()

        t = threading.Thread(target=_run_sync, daemon=True, name="dupfinder-library-sync")
        with ctx._library_sync_lock:
            ctx._library_sync_thread = t
        t.start()
        return {"ok": True, "started": True}

    @router.get("/api/library/sync/status")
    def get_library_sync_status() -> dict[str, Any]:
        with ctx._library_sync_lock:
            snap = dict(ctx._library_sync_status)
        return {"ok": True, **snap}

    @router.post("/api/library/sync/cancel")
    def cancel_library_sync() -> dict[str, Any]:
        ctx._library_sync_cancel.set()
        return {"ok": True, "cancelling": True}

    # -- Library Compound Query Parser & Shared Execution -------------------

    def _parse_library_compound_query(raw_q: str) -> dict[str, Any]:
        """Parses structured EXIF/Face/Clutter/OCR/People tokens from Library `q`."""
        res: dict[str, Any] = {
            "year": None,
            "focal_min": None,
            "focal_max": None,
            "aperture_min": None,
            "aperture_max": None,
            "iso_min": None,
            "iso_max": None,
            "is_blink": None,
            "any_smile": None,
            "any_eye_contact": None,
            "any_talking": None,
            "is_blurry": None,
            "clutter_type": None,
            "exposure_status": None,
            "ocr_query": None,
            "person_terms": [],
            "tag_terms": [],
            "exclude_terms": [],
            "remaining_terms": [],
            "sources": [],
            "summary_parts": [],
        }
        q_str = str(raw_q or "").strip()
        if not q_str:
            return res

        # Load known named people (fast read-only SQLite lookup)
        named_people: list[str] = []
        people_db_path = get_people_db()
        try:
            if os.path.isfile(people_db_path):
                for p_row in get_people_store(people_db_path).list_people():
                    if p_row.get("is_named") and p_row.get("name"):
                        named_people.append(str(p_row["name"]).strip())
        except Exception:
            named_people = []

        # Split on commas or '+' first, preserving quoted phrases
        raw_segments: list[str] = []
        for seg in re.split(r"[,;]+", q_str):
            s = seg.strip()
            if not s:
                continue
            # Also split explicit +term and space-prefixed -term tokens while preserving ranges like 24-70mm
            parts = re.split(r"\s*\+\s*", s) if "+" in s else [s]
            for part in parts:
                p_clean = part.strip()
                if not p_clean:
                    continue
                # Split on whitespace before a leading '-' exclude token (e.g. "boy -flower -car")
                sub_parts = re.split(r"\s+(?=-[A-Za-zÀ-ÿ0-9\"'])", p_clean)
                for sp in sub_parts:
                    sp_clean = sp.strip()
                    if sp_clean:
                        raw_segments.append(sp_clean)

        def _add_source(src: str) -> None:
            if src not in res["sources"]:
                res["sources"].append(src)

        for seg in raw_segments:
            low = seg.lower().strip()
            if not low:
                continue

            # 0. Negative / exclude term: -flower, -"red car"
            if seg.startswith("-") and len(seg) > 1 and not re.fullmatch(r"-\d+(?:\.\d+)?", seg):
                neg_term = seg[1:].strip().strip("\"'").strip()
                if neg_term:
                    res["exclude_terms"].append(neg_term)
                    res["summary_parts"].append(f"\u2212{neg_term}")
                continue

            # 1. OCR operator: text:<word> / ocr:<word>
            m_ocr = re.match(r"^(?:text|ocr):(.+)$", seg, flags=re.IGNORECASE)
            if m_ocr:
                term = m_ocr.group(1).strip()
                if term:
                    res["ocr_query"] = term
                    _add_source("OCR")
                    res["summary_parts"].append(f"OCR: {term}")
                continue

            # 2. Year (4-digit 1990..2099)
            if re.fullmatch(r"(199\d|20\d{2})", low):
                res["year"] = int(low)
                _add_source("EXIF")
                res["summary_parts"].append(low)
                continue

            # 3. Focal length: 50mm, >85mm, <35mm, 24-70mm
            m_frange = re.fullmatch(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*mm", low)
            if m_frange:
                res["focal_min"] = float(m_frange.group(1))
                res["focal_max"] = float(m_frange.group(2))
                _add_source("EXIF")
                res["summary_parts"].append(f"{m_frange.group(1)}–{m_frange.group(2)}mm")
                continue
            m_foc = re.fullmatch(r"([<>]=?)?\s*(\d+(?:\.\d+)?)\s*mm", low)
            if m_foc:
                op = m_foc.group(1) or ""
                val = float(m_foc.group(2))
                if op in (">", ">="):
                    res["focal_min"] = val
                elif op in ("<", "<="):
                    res["focal_max"] = val
                else:
                    tol = max(2.0, val * 0.05)
                    res["focal_min"] = round(val - tol, 1)
                    res["focal_max"] = round(val + tol, 1)
                _add_source("EXIF")
                res["summary_parts"].append(f"{op}{int(val) if val.is_integer() else val}mm")
                continue

            # 4. Aperture: f/1.8, f2.8, <f/2.8, >f/8
            m_ap = re.fullmatch(r"([<>]=?)?\s*f/?\s*(\d+(?:\.\d+)?)", low)
            if m_ap:
                op = m_ap.group(1) or ""
                val = float(m_ap.group(2))
                if op in (">", ">="):
                    res["aperture_min"] = val
                elif op in ("<", "<="):
                    res["aperture_max"] = val
                else:
                    res["aperture_min"] = max(0.7, round(val - 0.15, 2))
                    res["aperture_max"] = round(val + 0.15, 2)
                _add_source("EXIF")
                res["summary_parts"].append(f"{op}f/{val:g}")
                continue

            # 5. ISO: iso3200, >iso1600, iso>=1600
            m_iso = re.fullmatch(r"([<>]=?)?\s*iso\s*([<>]=?)?\s*(\d{2,6})", low)
            if m_iso:
                op = m_iso.group(1) or m_iso.group(2) or ""
                val = int(m_iso.group(3))
                if op in (">", ">="):
                    res["iso_min"] = val
                elif op in ("<", "<="):
                    res["iso_max"] = val
                else:
                    res["iso_min"] = int(val * 0.85)
                    res["iso_max"] = int(val * 1.15)
                _add_source("EXIF")
                res["summary_parts"].append(f"ISO {op}{val}")
                continue

            # 6. Face AI expressions
            if low in ("smile", "smiling", "lächeln", "laecheln", "lachend"):
                res["any_smile"] = True
                _add_source("Face AI")
                res["summary_parts"].append("Smiling")
                continue
            if low in (
                "eyecontact",
                "eye contact",
                "eye-contact",
                "blickkontakt",
                "looking at camera",
            ):
                res["any_eye_contact"] = True
                _add_source("Face AI")
                res["summary_parts"].append("Eye Contact")
                continue
            if low in ("blink", "blinks", "blinzeln", "eyes closed", "geschlossene augen"):
                res["is_blink"] = True
                _add_source("Face AI")
                res["summary_parts"].append("Blinks")
                continue
            if low in ("talking", "open mouth", "mouth open", "redend", "offener mund"):
                res["any_talking"] = True
                _add_source("Face AI")
                res["summary_parts"].append("Talking")
                continue

            # 7. Clutter / Blur / Exposure
            if low in ("screenshot", "screenshots", "bildschirmfoto"):
                res["clutter_type"] = "screenshot"
                _add_source("Clutter")
                res["summary_parts"].append("Screenshot")
                continue
            if low in ("document", "documents", "dokument", "dokumente"):
                res["clutter_type"] = "document"
                _add_source("Clutter")
                res["summary_parts"].append("Document")
                continue
            if low in ("meme", "memes"):
                res["clutter_type"] = "meme"
                _add_source("Clutter")
                res["summary_parts"].append("Meme")
                continue
            if low in ("clutter", "müll", "muell"):
                res["clutter_type"] = "any"
                _add_source("Clutter")
                res["summary_parts"].append("Clutter")
                continue
            if low in ("blurry", "soft", "unscharf", "verwackelt"):
                res["is_blurry"] = True
                _add_source("Quality")
                res["summary_parts"].append("Blurry")
                continue
            if low in ("sharp", "scharf"):
                res["is_blurry"] = False
                _add_source("Quality")
                res["summary_parts"].append("Sharp")
                continue
            if low in ("overexposed", "überbelichtet", "ueberbelichtet"):
                res["exposure_status"] = "overexposed"
                _add_source("Exposure")
                res["summary_parts"].append("Overexposed")
                continue
            if low in ("underexposed", "unterbelichtet"):
                res["exposure_status"] = "underexposed"
                _add_source("Exposure")
                res["summary_parts"].append("Underexposed")
                continue
            if low in ("backlit", "gegenlicht"):
                res["exposure_status"] = "backlit"
                _add_source("Exposure")
                res["summary_parts"].append("Backlit")
                continue

            # 8. Named People match (exact or prefix >= 3 chars)
            matched_person: Optional[str] = None
            for pname in named_people:
                pl = pname.lower()
                if low == pl or (len(low) >= 3 and pl.startswith(low)):
                    matched_person = pname
                    break
            if matched_person is not None:
                res["person_terms"].append(matched_person)
                _add_source("People")
                res["summary_parts"].append(f"Person: {matched_person}")
                continue

            res["remaining_terms"].append(seg)

        return res

    def _parse_root_ids_param(
        root_id: Optional[int] = None,
        root_ids: Optional[str] = None,
    ) -> Optional[list[int]]:
        parsed: list[int] = []
        if root_id is not None:
            parsed.append(int(root_id))
        if root_ids:
            for tok in str(root_ids).split(","):
                s = tok.strip()
                if s.isdigit():
                    val = int(s)
                    if val not in parsed:
                        parsed.append(val)
        return parsed or None

    _VALID_CATALOG_STATUSES = (
        "in_catalog",
        "untracked",
        "catalog_edited",
        "catalog_rejected",
    )

    def _compute_library_catalog_sets(
        target_store: Any,
        active_adapter: Any,
        root_ids_tuple: Optional[tuple[int, ...]] = None,
        include_offline: bool = False,
    ) -> dict[str, set[int]]:
        in_cat: set[int] = set()
        untracked: set[int] = set()
        cat_edited: set[int] = set()
        cat_rejected: set[int] = set()
        id_paths = target_store.get_scoped_id_paths(
            root_ids=list(root_ids_tuple) if root_ids_tuple else None,
            include_offline=include_offline,
        )
        for mid, cpath in id_paths:
            meta = active_adapter.lookup(cpath)
            if meta is not None:
                in_cat.add(mid)
                is_edited = (
                    bool(meta.get("edited"))
                    if isinstance(meta, dict)
                    else bool(getattr(meta, "edited", False))
                )
                is_rejected = (
                    bool(meta.get("rejected") or meta.get("pick") == -1)
                    if isinstance(meta, dict)
                    else bool(
                        getattr(meta, "rejected", False) or getattr(meta, "pick", 0) == -1
                    )
                )
                if is_edited:
                    cat_edited.add(mid)
                if is_rejected:
                    cat_rejected.add(mid)
            else:
                untracked.add(mid)
        return {
            "in_catalog": in_cat,
            "untracked": untracked,
            "catalog_edited": cat_edited,
            "catalog_rejected": cat_rejected,
        }

    def _run_library_query_core(
        *,
        q: str = "",
        semantic: bool = False,
        sensitivity: str = "balanced",
        root_id: Optional[int] = None,
        root_ids: Optional[list[int]] = None,
        year: Optional[int] = None,
        month: Optional[int] = None,
        date_from: Optional[float] = None,
        date_to: Optional[float] = None,
        camera: Optional[str] = None,
        lens: Optional[str] = None,
        place: Optional[str] = None,
        person: Optional[str] = None,
        tag: Optional[str] = None,
        is_blink: Optional[bool] = None,
        any_smile: Optional[bool] = None,
        any_eye_contact: Optional[bool] = None,
        clutter_type: Optional[str] = None,
        exposure_status: Optional[str] = None,
        edited_only: Optional[bool] = None,
        lat_min: Optional[float] = None,
        lat_max: Optional[float] = None,
        lon_min: Optional[float] = None,
        lon_max: Optional[float] = None,
        media_type: Optional[str] = None,
        collection_id: Optional[int] = None,
        min_rating: Optional[int] = None,
        xmp_label: Optional[str] = None,
        survey_mark: Optional[str] = None,
        catalog_status: Optional[str] = None,
        include_offline: bool = False,
        sort: str = "date_desc",
        limit: int = 100,
        offset: int = 0,
        cursor: Optional[str] = None,
        skip_count: bool = False,
    ) -> dict[str, Any]:
        store = ctx.get_library_store()
        smart_q_hydrated = False
        if collection_id is not None:
            try:
                smart_col = store.get_collection(int(collection_id))
                if smart_col and smart_col.get("kind") == "smart":
                    sq = smart_col.get("query") or {}
                    if not (q or "").strip() and sq.get("q"):
                        q = str(sq["q"])
                        smart_q_hydrated = True
                    if not semantic and sq.get("semantic"):
                        semantic = True
                    if not catalog_status and sq.get("catalog_status"):
                        catalog_status = str(sq["catalog_status"])
            except Exception:
                pass

        active_adapter = (
            ctx.get_active_catalog_adapter()
            if hasattr(ctx, "get_active_catalog_adapter")
            else None
        )
        allowed_media_ids: Optional[set[int]] = None
        cs_clean = str(catalog_status or "").strip().lower()
        if cs_clean in _VALID_CATALOG_STATUSES and active_adapter is not None and active_adapter.is_connected():
            active_adapter.refresh_if_changed()
            scoped_roots: set[int] = set()
            if root_id is not None:
                scoped_roots.add(int(root_id))
            if root_ids:
                for rid in root_ids:
                    if rid is not None:
                        scoped_roots.add(int(rid))
            cat_sets = _compute_library_catalog_sets(
                store,
                active_adapter,
                root_ids_tuple=tuple(sorted(scoped_roots)) if scoped_roots else None,
                include_offline=include_offline,
            )
            allowed_media_ids = cat_sets[cs_clean]
        eff_sens = normalize_sensitivity(sensitivity)
        parsed = _parse_library_compound_query(q)
        parsed_sources: list[str] = list(parsed["sources"])
        summary_parts: list[str] = list(parsed["summary_parts"])

        eff_year = year if year is not None else parsed["year"]
        eff_blink = is_blink if is_blink is not None else parsed["is_blink"]
        eff_smile = any_smile if any_smile is not None else parsed["any_smile"]
        eff_eye = any_eye_contact if any_eye_contact is not None else parsed["any_eye_contact"]
        eff_clutter = clutter_type if clutter_type else parsed["clutter_type"]
        eff_exp = exposure_status if exposure_status else parsed["exposure_status"]
        eff_ocr = parsed["ocr_query"]
        eff_person_terms = list(parsed["person_terms"])
        eff_tag_terms = list(parsed["tag_terms"])
        eff_exclude_terms = list(parsed["exclude_terms"])
        remaining_text = " ".join(parsed["remaining_terms"]).strip()
        had_structured = bool(parsed_sources) or bool(eff_exclude_terms)

        semantic_used = False
        vector_scores: Optional[dict[int, float]] = None
        video_timestamps: Optional[dict[int, float]] = None
        effective_q = remaining_text if had_structured else q
        effective_sort = sort

        # Determine active semantic encoder (CLIP vs SigLIP 2) & sensitivity threshold
        models_dir = get_models_dir()
        with ctx.lock:
            pref_sem = str(ctx.settings.get("semantic_encoder") or "auto")
        sem_info = get_semantic_encoder_info(pref_sem, models_dir=models_dir)
        active_sem = str(sem_info.get("active") or "clip")
        active_model_id = str(sem_info.get("active_model_id") or "clip-vit-b32")
        vec_index = store.get_vector_index(active_model_id)
        has_img_vecs = vec_index.count() > 0
        has_vid_vecs = store.get_video_frame_count(active_model_id) > 0
        # Graceful fallback: if SigLIP 2 is installed but Library hasn't been re-indexed yet,
        # keep existing CLIP Library vectors searchable instead of returning 0 semantic hits.
        if active_sem == "siglip2" and not has_img_vecs and not has_vid_vecs:
            clip_idx = store.get_vector_index("clip-vit-b32")
            clip_has_img = clip_idx.count() > 0
            clip_has_vid = store.get_video_frame_count("clip-vit-b32") > 0
            if clip_has_img or clip_has_vid:
                active_sem = "clip"
                active_model_id = "clip-vit-b32"
                vec_index = clip_idx
                has_img_vecs = clip_has_img
                has_vid_vecs = clip_has_vid

        if (
            semantic
            and remaining_text
            and (has_img_vecs or has_vid_vecs)
            and (allowed_media_ids is None or len(allowed_media_ids) > 0)
        ):
            clip_thresholds = {"strict": 0.27, "balanced": 0.22, "broad": 0.17}
            min_sim = clip_thresholds.get(eff_sens, 0.22)
            if active_sem == "siglip2":
                min_sim = {"strict": 0.12, "balanced": 0.08, "broad": 0.04}.get(eff_sens, 0.08)
            try:
                q_vec = None
                neg_vecs: list[Any] = []
                sem_label = "SigLIP 2" if active_sem == "siglip2" else "CLIP"
                with _text_encoder_lock:
                    encoder, sem_label = _get_cached_text_encoder(active_sem, models_dir)
                    if encoder.is_ready():
                        q_vec = encoder.encode_query(remaining_text)
                        for neg_term in eff_exclude_terms:
                            nv = encoder.encode_query(neg_term)
                            if nv is not None and getattr(nv, "size", 0) > 0:
                                neg_vecs.append(nv)
                if q_vec is not None and getattr(q_vec, "size", 0) > 0:
                        merged_scores: dict[int, float] = {}
                        if has_img_vecs:
                            for mid, score in vec_index.search(
                                q_vec,
                                allowed_ids=allowed_media_ids,
                                top_k=400,
                                min_sim=min_sim,
                            ):
                                merged_scores[mid] = score
                        if has_vid_vecs:
                            vid_hits = store.search_video_frames(
                                q_vec,
                                allowed_media_ids=allowed_media_ids,
                                top_k=100,
                                min_sim=min_sim,
                                model_id=active_model_id,
                            )
                            if vid_hits:
                                video_timestamps = {}
                                for mid, (v_score, v_ts) in vid_hits.items():
                                    video_timestamps[mid] = v_ts
                                    if mid not in merged_scores or v_score > merged_scores[mid]:
                                        merged_scores[mid] = v_score
                        if neg_vecs and merged_scores:
                            excluded_mids: set[int] = set()
                            for nv in neg_vecs:
                                if has_img_vecs:
                                    for mid, n_score in vec_index.search(
                                        nv, top_k=1000, min_sim=min_sim
                                    ):
                                        pos_s = merged_scores.get(mid)
                                        if pos_s is not None and n_score >= max(min_sim, pos_s * 0.90):
                                            excluded_mids.add(mid)
                                if has_vid_vecs:
                                    neg_vid = store.search_video_frames(
                                        nv, top_k=200, min_sim=min_sim, model_id=active_model_id
                                    )
                                    for mid, (nv_score, _) in (neg_vid or {}).items():
                                        pos_s = merged_scores.get(mid)
                                        if pos_s is not None and nv_score >= max(min_sim, pos_s * 0.90):
                                            excluded_mids.add(mid)
                            for mid in excluded_mids:
                                merged_scores.pop(mid, None)
                                if video_timestamps is not None:
                                    video_timestamps.pop(mid, None)
                        vector_scores = merged_scores
                        effective_q = ""
                        if str(sort or "").strip().lower() in (
                            "",
                            "date_desc",
                            "relevance",
                            "semantic",
                        ):
                            effective_sort = "semantic"
                        semantic_used = True
                        if sem_label not in parsed_sources:
                            parsed_sources.append(sem_label)
                        summary_parts.append(f"{sem_label}: {remaining_text}")
            except Exception as e:
                logger.debug("Library hybrid semantic search fallback to SQL: %s", e)
                vector_scores = None
                video_timestamps = None
                effective_q = remaining_text if had_structured else q
                effective_sort = sort
                semantic_used = False

        res = store.query_items(
            q=effective_q,
            root_id=root_id,
            root_ids=root_ids,
            year=eff_year,
            month=month,
            date_from=date_from,
            date_to=date_to,
            camera=camera,
            lens=lens,
            place=place,
            person=person,
            tag=tag,
            is_blink=eff_blink,
            any_smile=eff_smile,
            any_eye_contact=eff_eye,
            clutter_type=eff_clutter,
            exposure_status=eff_exp,
            edited_only=edited_only,
            lat_min=lat_min,
            lat_max=lat_max,
            lon_min=lon_min,
            lon_max=lon_max,
            media_type=media_type,
            collection_id=collection_id,
            min_rating=min_rating,
            xmp_label=xmp_label,
            survey_mark=survey_mark,
            focal_min=parsed["focal_min"],
            focal_max=parsed["focal_max"],
            aperture_min=parsed["aperture_min"],
            aperture_max=parsed["aperture_max"],
            iso_min=parsed["iso_min"],
            iso_max=parsed["iso_max"],
            is_blurry=parsed["is_blurry"],
            any_talking=parsed["any_talking"],
            ocr_query=eff_ocr,
            person_terms=eff_person_terms or None,
            tag_terms=eff_tag_terms or None,
            exclude_terms=eff_exclude_terms or None,
            skip_smart_q=smart_q_hydrated,
            include_offline=include_offline,
            sort=effective_sort,
            limit=limit,
            offset=offset,
            cursor=cursor,
            skip_count=skip_count,
            vector_scores=vector_scores,
            video_timestamps=video_timestamps,
            allowed_media_ids=allowed_media_ids,
        )
        items = list(res["items"])
        if items:
            with ctx.lock:
                naming = normalize_xmp_naming(ctx.settings.get("xmp_sidecar_naming", "filename"))
            for idx, item in enumerate(items):
                item_path = str(item.get("path") or item.get("canonical_path") or "")
                should_check_xmp = idx < 200 and not bool(item.get("is_offline"))
                edit_meta = resolve_catalog_and_xmp_edit_meta(
                    ctx,
                    item_path,
                    naming=naming,
                    active_adapter=active_adapter,
                    check_xmp=should_check_xmp,
                )
                item.update(edit_meta)

        return {
            "total": None if res.get("total_skipped") else int(res["total"]),
            "total_skipped": bool(res.get("total_skipped", False)),
            "items": items,
            "next_cursor": res.get("next_cursor"),
            "semantic_used": semantic_used,
            "parsed_sources": parsed_sources,
            "parsed_summary": " · ".join(summary_parts),
            "sensitivity": eff_sens,
            "active_model_id": active_model_id,
        }

    @router.get("/api/library/query")
    def query_library(
        q: str = "",
        semantic: bool = False,
        sensitivity: str = "balanced",
        root_id: Optional[int] = None,
        root_ids: Optional[str] = None,
        year: Optional[int] = None,
        month: Optional[int] = None,
        date_from: Optional[float] = None,
        date_to: Optional[float] = None,
        camera: Optional[str] = None,
        lens: Optional[str] = None,
        place: Optional[str] = None,
        person: Optional[str] = None,
        tag: Optional[str] = None,
        is_blink: Optional[bool] = None,
        any_smile: Optional[bool] = None,
        any_eye_contact: Optional[bool] = None,
        clutter_type: Optional[str] = None,
        exposure_status: Optional[str] = None,
        edited_only: Optional[bool] = None,
        lat_min: Optional[float] = None,
        lat_max: Optional[float] = None,
        lon_min: Optional[float] = None,
        lon_max: Optional[float] = None,
        media_type: Optional[str] = None,
        collection_id: Optional[int] = None,
        min_rating: Optional[int] = None,
        xmp_label: Optional[str] = None,
        survey_mark: Optional[str] = Query(default=None),
        catalog_status: Optional[str] = Query(default=None),
        include_offline: bool = False,
        sort: str = "date_desc",
        limit: int = 100,
        offset: int = 0,
        cursor: Optional[str] = None,
        skip_count: bool = Query(default=False),
        pair_raw_jpeg: Optional[bool] = Query(default=None),
    ) -> dict[str, Any]:
        eff_survey_mark: Optional[str] = None
        if survey_mark is not None and str(survey_mark).strip():
            sm_val = str(survey_mark).strip().lower()
            if sm_val not in ("winner", "loser"):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid survey_mark: must be 'winner' or 'loser'",
                )
            eff_survey_mark = sm_val
        eff_catalog_status: Optional[str] = None
        if catalog_status is not None and str(catalog_status).strip():
            cs_val = str(catalog_status).strip().lower()
            if cs_val not in _VALID_CATALOG_STATUSES:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Invalid catalog_status: must be 'in_catalog', 'untracked', "
                        "'catalog_edited', or 'catalog_rejected'"
                    ),
                )
            eff_catalog_status = cs_val
        t0 = time.perf_counter()
        eff_limit = max(1, min(500, int(limit or 100)))
        eff_offset = max(0, int(offset or 0))
        q_res = _run_library_query_core(
            q=q,
            semantic=semantic,
            sensitivity=sensitivity,
            root_id=root_id,
            root_ids=_parse_root_ids_param(root_id, root_ids),
            year=year,
            month=month,
            date_from=date_from,
            date_to=date_to,
            camera=camera,
            lens=lens,
            place=place,
            person=person,
            tag=tag,
            is_blink=is_blink,
            any_smile=any_smile,
            any_eye_contact=any_eye_contact,
            clutter_type=clutter_type,
            exposure_status=exposure_status,
            edited_only=edited_only,
            lat_min=lat_min,
            lat_max=lat_max,
            lon_min=lon_min,
            lon_max=lon_max,
            media_type=media_type,
            collection_id=collection_id,
            min_rating=min_rating,
            xmp_label=xmp_label,
            survey_mark=eff_survey_mark,
            catalog_status=eff_catalog_status,
            include_offline=include_offline,
            sort=sort,
            limit=eff_limit,
            offset=eff_offset,
            cursor=cursor,
            skip_count=skip_count,
        )
        with ctx.lock:
            eff_pair = (
                bool(pair_raw_jpeg)
                if pair_raw_jpeg is not None
                else bool(ctx.settings.get("pair_raw_jpeg", False))
            )
        items = q_res["items"]
        paired_count = 0
        if eff_pair:
            items, paired_count = collapse_raw_jpeg_pairs(items, check_disk_fallback=True)
        took_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": True,
            "total": q_res["total"],
            "total_skipped": bool(q_res.get("total_skipped", False)),
            "items": items,
            "next_cursor": q_res.get("next_cursor"),
            "took_ms": took_ms,
            "semantic_used": q_res["semantic_used"],
            "parsed_sources": q_res["parsed_sources"],
            "parsed_summary": q_res["parsed_summary"],
            "sensitivity": q_res["sensitivity"],
            "pair_raw_jpeg": eff_pair,
            "paired_count": paired_count,
        }

    def _select_best_vector_index_for_candidates(
        target_store: Any,
        preferred_id: str,
        cand_items: list[dict[str, Any]],
    ) -> tuple[str, list[int], np.ndarray, int]:
        """Picks the vector index with the highest actual ID coverage for `cand_items`.

        Prevents a stale partial index (e.g. an older `library_clip.npy` when newer folders
        were synced under `siglip2-base-multilingual` or `mobilenetv2-12`) from masking a
        complete index when switching between `main.py` and standalone Lite/Full `.exe` builds.
        """
        cand_id_set = {int(it["id"]) for it in cand_items if it.get("id") is not None}
        probe_order: list[str] = []
        for m_id in (preferred_id, "siglip2-base-multilingual", "clip-vit-b32", "mobilenetv2-12"):
            clean_m = str(m_id or "").strip()
            if clean_m and clean_m not in probe_order:
                probe_order.append(clean_m)

        best_model = preferred_id
        best_ids: list[int] = []
        best_mat = np.zeros((0, 0), dtype=np.float16)
        best_cov = -1

        for idx_pos, m_id in enumerate(probe_order):
            f_ids, f_mat = target_store.get_vector_index(m_id).load_all()
            if f_mat.ndim != 2 or f_mat.shape[0] == 0 or not f_ids:
                continue
            cov = sum(1 for mid in f_ids if int(mid) in cand_id_set)
            if cov > best_cov:
                best_cov = cov
                best_model = m_id
                best_ids = f_ids
                best_mat = f_mat
            if idx_pos == 0 and cand_id_set and cov >= len(cand_id_set):
                break

        return best_model, best_ids, best_mat, max(0, best_cov)

    @router.post("/api/library/highlights")
    def post_library_highlights(req: LibraryHighlightsRequest) -> dict[str, Any]:
        """Smart Highlights ('Pick Best N') directly over the filtered Library view."""
        t0 = time.perf_counter()
        store = ctx.get_library_store()
        # Fetch up to 4,000 image candidates in paginated 500-item slices (query_items caps limit=500)
        candidates: list[dict[str, Any]] = []
        active_model_id = "clip-vit-b32"
        max_candidates = 4000
        for page_offset in range(0, max_candidates, 500):
            page = _run_library_query_core(
                q=req.q,
                semantic=req.semantic,
                sensitivity=req.sensitivity,
                root_id=req.root_id,
                root_ids=req.root_ids,
                year=req.year,
                month=req.month,
                camera=req.camera,
                lens=req.lens,
                place=req.place,
                person=req.person,
                tag=req.tag,
                media_type="image",
                collection_id=req.collection_id,
                min_rating=req.min_rating,
                xmp_label=req.xmp_label,
                catalog_status=req.catalog_status,
                lat_min=req.lat_min,
                lat_max=req.lat_max,
                lon_min=req.lon_min,
                lon_max=req.lon_max,
                include_offline=req.include_offline,
                sort="quality_desc",
                limit=500,
                offset=page_offset,
            )
            active_model_id = page["active_model_id"]
            batch_items = page["items"]
            candidates.extend(batch_items)
            if len(batch_items) < 500 or len(candidates) >= page["total"]:
                break

        if not candidates:
            return {
                "ok": True,
                "items": [],
                "total": 0,
                "candidate_count": 0,
                "took_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "diagnostics": {"used_embeddings": 0, "model_id": active_model_id},
            }

        # Batch-load cached normalized embeddings without re-decoding any images
        # (coverage-aware fallback across SigLIP 2 <-> CLIP <-> MobileNetV2 lite index)
        active_model_id, vec_ids, vec_mat, _ = _select_best_vector_index_for_candidates(
            store, active_model_id, candidates
        )
        row_by_id = {int(mid): idx for idx, mid in enumerate(vec_ids)}
        vec_dim = int(vec_mat.shape[1]) if (vec_mat.ndim == 2 and vec_mat.shape[0] > 0) else 0

        # Build aligned (N, D) embeddings; if some/all items lack vectors, use orthogonal fallback slots
        # so select_highlights_mmr gracefully ranks by quality/aesthetic/taste without crashing!
        n_cands = len(candidates)
        used_embs = 0
        if vec_dim > 0:
            emb_mat = np.zeros((n_cands, vec_dim), dtype=np.float32)
            for i, item in enumerate(candidates):
                r_idx = row_by_id.get(int(item["id"]))
                if r_idx is not None:
                    emb_mat[i] = np.asarray(vec_mat[r_idx], dtype=np.float32)
                    used_embs += 1
                else:
                    # Unit basis fallback so unembedded items don't falsely collide
                    emb_mat[i, i % vec_dim] = 1.0
        else:
            fallback_dim = min(max(8, n_cands), 64)
            emb_mat = np.zeros((n_cands, fallback_dim), dtype=np.float32)
            for i in range(n_cands):
                emb_mat[i, i % fallback_dim] = 1.0

        # Align field names expected by select_highlights_mmr
        mmr_cands: list[dict[str, Any]] = []
        for item in candidates:
            mmr_cands.append(
                {
                    **item,
                    "any_eyes_closed": bool(item.get("is_blink")),
                    "any_smiling": bool(item.get("any_smile")),
                    "any_looking_at_camera": bool(item.get("any_eye_contact")),
                    "any_mouth_open": bool(item.get("any_talking")),
                    "lr_rating": int(item.get("xmp_rating") or 0),
                }
            )

        picked = select_highlights_mmr_fn(
            mmr_cands,
            emb_mat,
            count=int(req.count),
            diversity=float(req.diversity),
            exclude_blinks=bool(req.exclude_blinks),
            exclude_blurry=bool(req.exclude_blurry),
            exclude_documents=bool(req.exclude_documents),
            aesthetic_weight=float(req.aesthetic_weight),
            personal_taste_weight=float(req.personal_taste_weight),
        )
        took_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": True,
            "items": picked,
            "total": len(picked),
            "candidate_count": n_cands,
            "took_ms": took_ms,
            "diagnostics": {
                "used_embeddings": used_embs,
                "model_id": active_model_id,
                "aesthetic_weight": float(req.aesthetic_weight),
                "personal_taste_weight": float(req.personal_taste_weight),
            },
        }

    @router.post("/api/library/stacks")
    def post_library_stacks(req: LibraryStacksRequest) -> dict[str, Any]:
        """Groups similar photos (visual or time-burst) into collapsible stacks over the filtered Library view."""
        t0 = time.perf_counter()
        store = ctx.get_library_store()
        eff_survey_mark: Optional[str] = None
        if req.survey_mark is not None and str(req.survey_mark).strip():
            sm_val = str(req.survey_mark).strip().lower()
            if sm_val in ("winner", "loser"):
                eff_survey_mark = sm_val
        eff_catalog_status: Optional[str] = None
        if req.catalog_status is not None and str(req.catalog_status).strip():
            cs_val = str(req.catalog_status).strip().lower()
            if cs_val in _VALID_CATALOG_STATUSES:
                eff_catalog_status = cs_val

        def _opt_float(val: Any) -> Optional[float]:
            if val is None or val == "":
                return None
            try:
                return float(val)
            except (TypeError, ValueError):
                return None

        eff_date_from = _opt_float(req.date_from)
        eff_date_to = _opt_float(req.date_to)

        # Fetch up to 4,000 image candidates in paginated 500-item slices preserving caller sort order
        candidates: list[dict[str, Any]] = []
        active_model_id = "clip-vit-b32"
        max_candidates = 4000
        for page_offset in range(0, max_candidates, 500):
            page = _run_library_query_core(
                q=req.q,
                semantic=req.semantic,
                sensitivity=req.sensitivity,
                root_id=req.root_id,
                root_ids=req.root_ids,
                year=req.year,
                month=req.month,
                date_from=eff_date_from,
                date_to=eff_date_to,
                camera=req.camera,
                lens=req.lens,
                place=req.place,
                person=req.person,
                tag=req.tag,
                is_blink=req.is_blink,
                any_smile=req.any_smile,
                any_eye_contact=req.any_eye_contact,
                clutter_type=req.clutter_type,
                exposure_status=req.exposure_status,
                edited_only=req.edited_only,
                media_type="image",
                collection_id=req.collection_id,
                min_rating=req.min_rating,
                xmp_label=req.xmp_label,
                survey_mark=eff_survey_mark,
                catalog_status=eff_catalog_status,
                lat_min=req.lat_min,
                lat_max=req.lat_max,
                lon_min=req.lon_min,
                lon_max=req.lon_max,
                include_offline=req.include_offline,
                sort=req.sort or "date_desc",
                limit=500,
                offset=page_offset,
            )
            active_model_id = page["active_model_id"]
            batch_items = page["items"]
            candidates.extend(batch_items)
            if len(batch_items) < 500 or len(candidates) >= page["total"]:
                break

        with ctx.lock:
            eff_pair = (
                bool(req.pair_raw_jpeg)
                if req.pair_raw_jpeg is not None
                else bool(ctx.settings.get("pair_raw_jpeg", False))
            )
        exclusions = store.list_stack_exclusions()
        n_cands = len(candidates)
        if n_cands == 0:
            return {
                "ok": True,
                "mode": req.mode,
                "sensitivity": req.stack_sensitivity,
                "threshold": 0.88,
                "time_window_sec": int(req.time_window_sec),
                "total_items": 0,
                "stack_count": 0,
                "stacked_items": 0,
                "single_count": 0,
                "entries": [],
                "excluded_count": len(exclusions),
                "took_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "used_embeddings": 0,
                "model_id": active_model_id,
                "pair_raw_jpeg": eff_pair,
                "paired_count": 0,
            }

        active_model_id, vec_ids, vec_mat, best_cov = _select_best_vector_index_for_candidates(
            store, active_model_id, candidates
        )

        # On-demand vector hydration: if current candidates lack indexed vectors (e.g. synced while
        # AI Search was unchecked or newly imported), compute/load embeddings automatically.
        if best_cov < min(n_cands, 2) and 0 < n_cands <= 1200:
            with ctx._library_sync_lock:
                sync_busy = bool(ctx._library_sync_status.get("running"))
            if not sync_busy:
                try:
                    m_dir = get_models_dir()
                    with ctx.lock:
                        pref_sem = str(ctx.settings.get("semantic_encoder") or "auto")
                    hydrate_model_id = resolve_active_library_vector_model(pref_sem, models_dir=m_dir)
                    worker = get_library_sync_worker_cls()(store=store, hash_cache=get_hash_cache())
                    worker._rebuild_clip_vectors(
                        compute_clip=True,
                        model_id=hydrate_model_id,
                        models_dir=m_dir,
                        cancel_event=ctx._library_sync_cancel,
                    )
                    active_model_id, vec_ids, vec_mat, _ = _select_best_vector_index_for_candidates(
                        store, hydrate_model_id, candidates
                    )
                except Exception as exc:
                    logger.debug("On-demand stack vector hydration skipped: %s", exc)

        row_by_id = {int(mid): idx for idx, mid in enumerate(vec_ids)}
        vec_dim = int(vec_mat.shape[1]) if (vec_mat.ndim == 2 and vec_mat.shape[0] > 0) else 0

        used_embs = 0
        if vec_dim > 0:
            emb_mat = np.zeros((n_cands, vec_dim), dtype=np.float32)
            for i, item in enumerate(candidates):
                r_idx = row_by_id.get(int(item["id"]))
                if r_idx is not None:
                    emb_mat[i] = np.asarray(vec_mat[r_idx], dtype=np.float32)
                    used_embs += 1
        else:
            emb_mat = np.zeros((n_cands, 0), dtype=np.float32)

        paired_count = 0
        if eff_pair:
            candidates, keep_indices, paired_count = collapse_raw_jpeg_pairs_with_indices(
                candidates,
                check_disk_fallback=True,
            )
            if keep_indices:
                emb_mat = emb_mat[keep_indices]
            else:
                emb_mat = emb_mat[:0]

        clustered = cluster_library_stacks(
            candidates,
            emb_mat,
            mode=req.mode,
            sensitivity=req.stack_sensitivity,
            time_window_sec=int(req.time_window_sec),
            min_stack_size=int(req.min_stack_size),
            only_stacks=bool(req.only_stacks),
            excluded_paths=set(exclusions),
        )
        took_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": True,
            **clustered,
            "excluded_count": len(exclusions),
            "took_ms": took_ms,
            "used_embeddings": used_embs,
            "model_id": active_model_id,
            "pair_raw_jpeg": eff_pair,
            "paired_count": paired_count,
        }

    @router.get("/api/library/stacks/unstacked")
    def get_library_stacks_unstacked() -> dict[str, Any]:
        store = ctx.get_library_store()
        paths = store.list_stack_exclusions()
        return {
            "ok": True,
            "paths": paths,
            "count": store.count_stack_exclusions(),
        }

    @router.post("/api/library/stacks/unstack")
    def post_library_stacks_unstack(req: StackExclusionRequest) -> dict[str, Any]:
        raw_p = str(req.path or "").strip()
        if not raw_p:
            raise HTTPException(status_code=400, detail="path must be non-empty")
        require_allowed_path(raw_p, allow_vault=False, allow_reference=True)
        store = ctx.get_library_store()
        store.add_stack_exclusion(raw_p)
        return {
            "ok": True,
            "path": raw_p,
            "excluded_count": store.count_stack_exclusions(),
        }

    @router.delete("/api/library/stacks/unstack")
    def delete_library_stacks_unstack(path: Optional[str] = Query(default=None)) -> dict[str, Any]:
        store = ctx.get_library_store()
        if path is not None and str(path).strip():
            removed = store.remove_stack_exclusion(str(path).strip())
            cleared_count = 1 if removed else 0
        else:
            cleared_count = store.clear_stack_exclusions()
        return {
            "ok": True,
            "cleared": cleared_count,
            "excluded_count": store.count_stack_exclusions(),
        }

    @router.post("/api/library/brackets/detect")
    def post_library_brackets_detect(req: LibraryBracketsRequest) -> dict[str, Any]:
        """Detects HDR/AEB, Focus-Stack, and Panorama Sweep sets across the Library (v9.17.0)."""
        t0 = time.perf_counter()
        store = ctx.get_library_store()
        res = store.query_items(
            root_id=req.root_id,
            root_ids=req.root_ids,
            media_type="image",
            include_offline=bool(req.include_offline),
            sort="date_asc",
            limit=int(req.limit),
            offset=0,
        )
        items = res.get("items") or []
        detected = detect_bracket_sets(
            items,
            hdr_max_gap_sec=float(req.hdr_max_gap_sec),
            focus_max_gap_sec=float(req.focus_max_gap_sec),
            pano_max_gap_sec=float(req.pano_max_gap_sec),
            min_hdr_ev_span=float(req.min_hdr_ev_span),
            enrich_exif=bool(req.enrich_exif),
        )
        took_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": True,
            **detected,
            "scanned_items": len(items),
            "took_ms": took_ms,
        }

    @router.post("/api/library/brackets/export-catalog")
    def post_library_brackets_export_catalog(
        req: LibraryBracketsExportRequest,
    ) -> dict[str, Any]:
        """Exports detected HDR / Focus-Stack / Pano sets as named groups & tags to darktable / Lightroom (v9.17.2)."""
        store = ctx.get_library_store()
        res = store.query_items(
            root_id=req.root_id,
            root_ids=req.root_ids,
            media_type="image",
            include_offline=bool(req.include_offline),
            sort="date_asc",
            limit=int(req.limit),
            offset=0,
        )
        items = res.get("items") or []
        detected = detect_bracket_sets(items)
        allowed_kinds = {str(k).strip().lower() for k in (req.kinds or []) if str(k).strip()}
        if not allowed_kinds:
            allowed_kinds = {"hdr", "focus_stack", "pano"}

        selected_sets = [
            s for s in (detected.get("sets") or []) if str(s.get("kind") or "").lower() in allowed_kinds
        ]
        if not selected_sets:
            return {
                "ok": True,
                "exported_sets": 0,
                "exported_frames": 0,
                "provider": req.provider or "darktable",
                "actions_file": "",
                "message": "No HDR / Focus-Stack / Panorama sets detected to export.",
            }

        with ctx.lock:
            default_prov = str(ctx.settings.get("catalog_provider") or "darktable").strip().lower()
        provider = str(req.provider or default_prov or "darktable").strip().lower()
        if provider not in ("darktable", "lightroom"):
            provider = "darktable"

        tag_map = {
            "hdr": "GlassBox|HDR",
            "focus_stack": "GlassBox|FocusStack",
            "pano": "GlassBox|Pano",
        }
        groups_payload: list[dict[str, Any]] = []
        paths_by_tag: dict[str, list[str]] = {}
        total_frames = 0
        for idx, s in enumerate(selected_sets, start=1):
            kind = str(s.get("kind") or "hdr").lower()
            label = str(s.get("label") or kind.upper())
            paths = [str(p) for p in (s.get("paths") or []) if str(p).strip()]
            if len(paths) < 2:
                continue
            groups_payload.append(
                {
                    "leader": paths[0],
                    "members": paths[1:],
                    "label": f"GlassBox {label} #{idx} ({len(paths)} frames)",
                }
            )
            tag_name = tag_map.get(kind, "GlassBox|Bracket")
            paths_by_tag.setdefault(tag_name, []).extend(paths)
            total_frames += len(paths)

        tags_payload = [{"tag": t, "paths": ps} for t, ps in paths_by_tag.items() if ps]
        get_actions_file = deps.get("get_catalog_actions_file")
        out_file = get_actions_file() if callable(get_actions_file) else None

        if isinstance(out_file, str) and out_file.strip():
            export_res = export_catalog_actions(
                provider=provider,
                groups=groups_payload,
                tags=tags_payload,
                output_file=out_file,
            )
        else:
            export_res = export_catalog_actions(
                provider=provider,
                groups=groups_payload,
                tags=tags_payload,
            )
        return {
            "ok": True,
            "provider": provider,
            "exported_sets": len(groups_payload),
            "exported_frames": total_frames,
            "groups": groups_payload,
            "actions_file": export_res.get("actions_file") or "",
        }

    @router.get("/api/library/dashboard")
    def get_library_dashboard(include_offline: bool = False) -> dict[str, Any]:
        """Pure-SQL Library Dashboard Overview (storage, roots, types, health)."""
        store = ctx.get_library_store()
        overview = store.get_dashboard_overview(include_offline=include_offline)
        total_items = int(overview["summary"]["total_items"])
        return {
            "ok": True,
            "has_data": total_items > 0,
            "source": "library",
            "summary": overview["summary"],
            "space_by_folder": overview["space_by_folder"],
            "folder_meta": overview["folder_meta"],
            "space_by_type": overview["space_by_type"],
            "health_issues": overview["health_issues"],
            "cloned_folders": [],
        }

    @router.get("/api/library/timeline")
    def get_library_timeline(
        granularity: str = "month",
        root_id: Optional[int] = None,
        root_ids: Optional[str] = None,
        include_offline: bool = False,
    ) -> dict[str, Any]:
        gran = "year" if str(granularity or "month").strip().lower() == "year" else "month"
        store = ctx.get_library_store()
        buckets = store.get_timeline(
            granularity=gran,
            root_id=root_id,
            root_ids=_parse_root_ids_param(root_id, root_ids),
            include_offline=include_offline,
        )
        return {
            "ok": True,
            "granularity": gran,
            "buckets": buckets,
        }

    @router.get("/api/library/facets")
    def get_library_facets(
        root_id: Optional[int] = None,
        root_ids: Optional[str] = None,
        include_offline: bool = False,
    ) -> dict[str, Any]:
        store = ctx.get_library_store()
        parsed_roots = _parse_root_ids_param(root_id, root_ids)
        facets = store.get_facets(
            root_id=root_id,
            root_ids=parsed_roots,
            include_offline=include_offline,
        )
        active_adapter = (
            ctx.get_active_catalog_adapter()
            if hasattr(ctx, "get_active_catalog_adapter")
            else None
        )
        if active_adapter is not None and active_adapter.is_connected():
            active_adapter.refresh_if_changed()
            cat_sets = _compute_library_catalog_sets(
                store,
                active_adapter,
                root_ids_tuple=tuple(sorted(parsed_roots)) if parsed_roots else None,
                include_offline=include_offline,
            )
            facets["catalog"] = {
                "connected": True,
                "provider": str(active_adapter.provider or ""),
                "in_catalog": len(cat_sets["in_catalog"]),
                "untracked": len(cat_sets["untracked"]),
                "catalog_edited": len(cat_sets["catalog_edited"]),
                "catalog_rejected": len(cat_sets["catalog_rejected"]),
            }
        else:
            facets["catalog"] = {
                "connected": False,
                "provider": "",
                "in_catalog": 0,
                "untracked": 0,
                "catalog_edited": 0,
                "catalog_rejected": 0,
            }
        return {
            "ok": True,
            "facets": facets,
        }

    # -- Virtual Collections (Manual & Smart Albums) ------------------------

    @router.get("/api/library/collections")
    def list_library_collections() -> dict[str, Any]:
        store = ctx.get_library_store()
        return {"ok": True, "collections": store.list_collections()}

    @router.post("/api/library/collections")
    def create_library_collection(req: CollectionCreateRequest) -> dict[str, Any]:
        kind = str(req.kind or "manual").strip().lower()
        if kind not in ("manual", "smart"):
            raise HTTPException(status_code=400, detail="kind must be 'manual' or 'smart'")
        validated_paths: list[str] = []
        for raw_p in req.paths or []:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False, allow_reference=True)
            validated_paths.append(p_str)
        store = ctx.get_library_store()
        try:
            col = store.create_collection(
                name=req.name,
                kind=kind,
                query=req.query if kind == "smart" else None,
                paths=validated_paths if kind == "manual" else None,
            )
            return {"ok": True, "collection": col}
        except ValueError as e:
            msg = str(e)
            status = 409 if "already exists" in msg.lower() else 400
            raise HTTPException(status_code=status, detail=msg) from e

    @router.patch("/api/library/collections/{collection_id}")
    def update_library_collection(
        collection_id: int,
        req: CollectionUpdateRequest,
    ) -> dict[str, Any]:
        store = ctx.get_library_store()
        try:
            col = store.update_collection(
                collection_id=collection_id,
                name=req.name,
                query=req.query,
            )
        except ValueError as e:
            msg = str(e)
            status = 409 if "already exists" in msg.lower() else 400
            raise HTTPException(status_code=status, detail=msg) from e
        if col is None:
            raise HTTPException(status_code=404, detail="Collection not found")
        return {"ok": True, "collection": col}

    @router.delete("/api/library/collections/{collection_id}")
    def delete_library_collection(collection_id: int) -> dict[str, Any]:
        store = ctx.get_library_store()
        deleted = store.delete_collection(collection_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Collection not found")
        return {"ok": True, "deleted": True}

    @router.post("/api/library/collections/{collection_id}/items")
    def add_library_collection_items(
        collection_id: int,
        req: CollectionItemsRequest,
    ) -> dict[str, Any]:
        validated_paths: list[str] = []
        for raw_p in req.paths:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False, allow_reference=True)
            validated_paths.append(p_str)
        if not validated_paths:
            raise HTTPException(status_code=400, detail="No valid paths provided")
        store = ctx.get_library_store()
        try:
            res = store.add_collection_items(collection_id, validated_paths)
            return {"ok": True, **res}
        except KeyError as e:
            raise HTTPException(status_code=404, detail="Collection not found") from e
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @router.delete("/api/library/collections/{collection_id}/items")
    def remove_library_collection_items(
        collection_id: int,
        req: CollectionItemsRequest,
    ) -> dict[str, Any]:
        validated_paths: list[str] = []
        for raw_p in req.paths:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False, allow_reference=True)
            validated_paths.append(p_str)
        store = ctx.get_library_store()
        try:
            res = store.remove_collection_items(collection_id, validated_paths)
            return {"ok": True, **res}
        except KeyError as e:
            raise HTTPException(status_code=404, detail="Collection not found") from e

    @router.get("/api/library/prewarm/status")
    def get_library_prewarm_status() -> dict[str, Any]:
        prewarmer = getattr(ctx, "thumb_prewarmer", None)
        if prewarmer is None:
            return {
                "ok": True,
                "running": False,
                "paused": False,
                "queued": 0,
                "warmed": 0,
                "skipped": 0,
                "failed": 0,
                "cache_enabled": False,
            }
        return {"ok": True, **prewarmer.get_status()}

    def _get_culling_rule_store():
        from backend.culling_rules import CullingRuleStore

        store = getattr(ctx, "_culling_rule_store", None)
        if store is None:
            store = CullingRuleStore()
            ctx._culling_rule_store = store
        return store

    @router.get("/api/library/culling-rules")
    def list_culling_rules() -> dict[str, Any]:
        from backend.culling_rules import STARTER_CULLING_PRESETS

        rstore = _get_culling_rule_store()
        return {
            "ok": True,
            "rules": rstore.list_rules(),
            "presets": list(STARTER_CULLING_PRESETS),
        }

    @router.post("/api/library/culling-rules")
    def upsert_culling_rule(payload: dict[str, Any]) -> dict[str, Any]:
        rstore = _get_culling_rule_store()
        try:
            saved = rstore.upsert_rule(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "rule": saved, "rules": rstore.list_rules()}

    @router.delete("/api/library/culling-rules/{rule_id}")
    def delete_culling_rule(rule_id: str) -> dict[str, Any]:
        rstore = _get_culling_rule_store()
        if not rstore.delete_rule(rule_id):
            raise HTTPException(status_code=404, detail="Culling rule not found")
        return {"ok": True, "deleted_id": rule_id, "rules": rstore.list_rules()}

    @router.post("/api/library/culling-rules/dry-run")
    def dry_run_culling_rule(payload: dict[str, Any]) -> dict[str, Any]:
        from backend.culling_rules import evaluate_culling_rule

        rstore = _get_culling_rule_store()
        rule_obj = payload.get("rule")
        if rule_obj is None and payload.get("rule_id"):
            rule_obj = rstore.get_rule(str(payload.get("rule_id") or ""))
        if not isinstance(rule_obj, dict):
            raise HTTPException(status_code=400, detail="A valid 'rule' object or 'rule_id' is required.")

        lib_store = ctx.get_library_store()
        root_id = payload.get("root_id")
        max_items = max(1, min(4000, int(payload.get("limit") or 1000)))
        items: list[dict[str, Any]] = []
        for offset in range(0, max_items, 500):
            page = lib_store.query_items(
                root_id=int(root_id) if root_id is not None else None,
                limit=min(500, max_items - offset),
                offset=offset,
            )
            batch = page.get("items") or []
            for it in batch:
                p_str = str(it.get("path") or it.get("canonical_path") or "")
                it["is_protected"] = bool(p_str and ctx.is_path_protected(p_str))
            items.extend(batch)
            if len(batch) < 500:
                break

        try:
            result = evaluate_culling_rule(rule_obj, items)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, **result}

    @router.post("/api/library/culling-rules/apply")
    def apply_culling_rule(payload: dict[str, Any]) -> dict[str, Any]:
        from backend.commands import ApplyCullingRuleCommand
        from backend.culling_rules import evaluate_culling_rule

        rstore = _get_culling_rule_store()
        rule_obj = payload.get("rule")
        if rule_obj is None and payload.get("rule_id"):
            rule_obj = rstore.get_rule(str(payload.get("rule_id") or ""))
        if not isinstance(rule_obj, dict):
            raise HTTPException(status_code=400, detail="A valid 'rule' object or 'rule_id' is required.")

        lib_store = ctx.get_library_store()
        root_id = payload.get("root_id")
        max_items = max(1, min(4000, int(payload.get("limit") or 1000)))
        items: list[dict[str, Any]] = []
        for offset in range(0, max_items, 500):
            page = lib_store.query_items(
                root_id=int(root_id) if root_id is not None else None,
                limit=min(500, max_items - offset),
                offset=offset,
            )
            batch = page.get("items") or []
            for it in batch:
                p_str = str(it.get("path") or it.get("canonical_path") or "")
                it["is_protected"] = bool(p_str and ctx.is_path_protected(p_str))
            items.extend(batch)
            if len(batch) < 500:
                break

        try:
            dry_res = evaluate_culling_rule(rule_obj, items)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        matched_paths = []
        for p in dry_res["matched_paths"]:
            try:
                require_allowed_path(p, allow_vault=False)
                if not ctx.is_path_protected(p):
                    matched_paths.append(p)
            except HTTPException:
                continue

        with ctx.lock:
            naming = normalize_xmp_naming(ctx.settings.get("xmp_sidecar_naming", "filename"))

        actions = dry_res["actions"]
        darktable_queued = 0
        if matched_paths and any(a.get("type") == "queue_darktable" for a in actions):
            get_actions_file = deps.get("get_catalog_actions_file")
            out_file = get_actions_file() if callable(get_actions_file) else None
            tag_entry = [{"tag": f"GlassBox|{dry_res['rule_name']}", "paths": matched_paths}]
            if isinstance(out_file, str) and out_file.strip():
                export_catalog_actions(provider="darktable", tags=tag_entry, output_file=out_file)
            else:
                export_catalog_actions(provider="darktable", tags=tag_entry)
            darktable_queued = len(matched_paths)

        exported_count = 0
        export_output_dir = ""
        export_action = next((a for a in actions if a.get("type") == "export_preset"), None)
        if matched_paths and export_action is not None:
            from pathlib import Path as _Path
            from backend.export_pipeline import (
                PrivacyExportOptions,
                export_privacy_safe_batch,
                resolve_export_preset,
            )
            from backend.local_hooks import get_hook_manager

            raw_preset_id = str(export_action.get("value") or "web_2048_no_gps")
            preset_id = "".join(c if (c.isalnum() or c in "_-") else "_" for c in raw_preset_id)[:40] or "web_2048_no_gps"
            preset = resolve_export_preset(preset_id) or {}
            get_exports = deps.get("get_exports_dir")
            exports_root = _Path(get_exports()) if callable(get_exports) else (_Path.home() / ".GlassBoxPhoto" / "exports")
            safe_rule = "".join(c if (c.isalnum() or c in "_-") else "_" for c in str(dry_res["rule_id"]))[:40]
            out_dir = (exports_root / f"rule_{safe_rule}_{preset_id}").resolve()
            if not out_dir.is_relative_to(exports_root.resolve()):
                raise HTTPException(status_code=400, detail="Invalid export preset directory.")
            exp_opts = PrivacyExportOptions(
                output_dir=str(out_dir),
                fmt=str(preset.get("fmt") or "jpeg"),
                quality=int(preset.get("quality") or 88),
                max_edge=int(preset.get("max_edge") or 2048),
                strip_all_exif=bool(preset.get("strip_all_exif", True)),
                strip_gps=bool(preset.get("strip_gps", True)),
                strip_serials=bool(preset.get("strip_serials", True)),
                watermark_enabled=bool(preset.get("watermark_enabled", False)),
            )
            exp_res = export_privacy_safe_batch(matched_paths, exp_opts)
            exported_count = int(exp_res.get("exported_count") or 0)
            export_output_dir = str(exp_res.get("output_dir") or out_dir)
            get_hook_manager().dispatch_async(
                "export.completed",
                {
                    "source": "culling_rule",
                    "rule_id": dry_res["rule_id"],
                    "preset_id": preset_id,
                    "exported_count": exported_count,
                    "output_dir": export_output_dir,
                },
            )

        cmd = ApplyCullingRuleCommand(
            matched_paths,
            actions,
            rule_name=dry_res["rule_name"],
            naming=naming,
            library_store=lib_store,
        )
        executed = False
        if matched_paths:
            executed = bool(ctx.state.execute_command(cmd))

        return {
            "ok": True,
            "rule_id": dry_res["rule_id"],
            "rule_name": dry_res["rule_name"],
            "matched_count": len(matched_paths),
            "protected_skipped": dry_res["protected_skipped"],
            "xmp_written": cmd.xmp_written,
            "survey_updated": cmd.survey_updated,
            "darktable_queued": darktable_queued,
            "exported_count": exported_count,
            "export_output_dir": export_output_dir,
            "undo_available": bool(executed),
        }

    @router.get("/api/library/optical-lab-v2")
    def get_library_optical_lab_v2(
        lens: str = "",
        camera: str = "",
        include_offline: bool = True,
        min_samples: int = 2,
        sharp_threshold: float = 60.0,
        sample_af: bool = False,
        max_af_samples: int = 80,
        force: bool = False,
    ) -> dict[str, Any]:
        from backend.optical_lab_v2 import analyze_library_optical_lab_v2

        if not math.isfinite(float(sharp_threshold)):
            raise HTTPException(status_code=400, detail="sharp_threshold must be finite.")
        lib_store = ctx.get_library_store()
        return analyze_library_optical_lab_v2(
            lib_store,
            lens=lens,
            camera=camera,
            include_offline=include_offline,
            min_samples_per_stop=max(1, min(50, int(min_samples))),
            sharp_threshold=max(5.0, min(500.0, float(sharp_threshold))),
            sample_af_from_disk=bool(sample_af),
            max_disk_samples=max(10, min(250, int(max_af_samples))),
            force=bool(force),
        )

    @router.get("/api/library/trips")
    def get_library_trips(
        gap_hours: float = 36.0,
        min_photos: int = 3,
        year: Optional[int] = None,
        include_offline: bool = True,
        max_highlights: int = 6,
        max_trips: int = 50,
    ) -> dict[str, Any]:
        from backend.trip_chapters import detect_library_trips

        if not math.isfinite(float(gap_hours)):
            raise HTTPException(status_code=400, detail="gap_hours must be finite.")
        lib_store = ctx.get_library_store()
        return detect_library_trips(
            lib_store,
            gap_hours=max(1.0, min(720.0, float(gap_hours))),
            min_photos_per_trip=max(1, min(100, int(min_photos))),
            year=year,
            include_offline=include_offline,
            max_highlights_per_day=max(1, min(24, int(max_highlights))),
            max_trips=max(1, min(200, int(max_trips))),
        )

    @router.post("/api/library/trips/preview-story")
    def preview_library_trip_story(payload: dict[str, Any]) -> dict[str, Any]:
        from backend.trip_chapters import _build_story_route_svg, detect_library_trips

        trip_id = str(payload.get("trip_id") or "").strip()
        if not trip_id:
            raise HTTPException(status_code=400, detail="trip_id is required.")
        try:
            max_per_day = max(1, min(16, int(payload.get("max_photos_per_day") or 6)))
            raw_gap = payload.get("gap_hours")
            gap_hours = 36.0 if raw_gap is None else float(raw_gap)
            if not math.isfinite(gap_hours):
                raise ValueError("gap_hours must be finite.")
            gap_hours = max(1.0, min(720.0, gap_hours))
            raw_year = payload.get("year")
            year_val = int(raw_year) if raw_year is not None and str(raw_year).strip() else None
        except (TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail="Invalid trip preview parameters.") from exc
        lib_store = ctx.get_library_store()
        detected = detect_library_trips(
            lib_store,
            gap_hours=gap_hours,
            year=year_val,
            min_photos_per_trip=1,
            max_trips=200,
            max_highlights_per_day=max_per_day,
        )
        trip = next((t for t in detected.get("trips") or [] if t.get("trip_id") == trip_id), None)
        if trip is None:
            raise HTTPException(status_code=404, detail="Trip not found.")
        route_svg = _build_story_route_svg(
            trip.get("route_points") or [],
            places=trip.get("places") or [],
            distance_km=float(trip.get("distance_km") or 0.0),
        )
        return {
            "ok": True,
            "trip_id": trip_id,
            "title": str(trip.get("title") or "GlassBox Travel Story"),
            "day_count": int(trip.get("day_count") or 0),
            "photo_count": int(trip.get("photo_count") or 0),
            "distance_km": float(trip.get("distance_km") or 0.0),
            "places": list(trip.get("places") or []),
            "people": list(trip.get("people") or []),
            "route_svg": route_svg,
            "chapters": list(trip.get("chapters") or []),
        }

    @router.post("/api/library/trips/export-story")
    def export_library_trip_story(payload: dict[str, Any]) -> dict[str, Any]:
        from pathlib import Path as _Path
        from backend.trip_chapters import detect_library_trips, export_trip_story_html

        trip_id = str(payload.get("trip_id") or "").strip()
        if not trip_id:
            raise HTTPException(status_code=400, detail="trip_id is required.")
        try:
            max_per_day = max(1, min(16, int(payload.get("max_photos_per_day") or 6)))
            max_dim_val = int(payload.get("max_dim") or 960)
            raw_gap = payload.get("gap_hours")
            gap_hours = 36.0 if raw_gap is None else float(raw_gap)
            if not math.isfinite(gap_hours):
                raise ValueError("gap_hours must be finite.")
            gap_hours = max(1.0, min(720.0, gap_hours))
            raw_year = payload.get("year")
            year_val = int(raw_year) if raw_year is not None and str(raw_year).strip() else None
        except (TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail="Invalid trip export parameters.") from exc
        lib_store = ctx.get_library_store()
        detected = detect_library_trips(
            lib_store,
            gap_hours=gap_hours,
            year=year_val,
            min_photos_per_trip=1,
            max_trips=200,
            max_highlights_per_day=max_per_day,
        )
        trip = next((t for t in detected.get("trips") or [] if t.get("trip_id") == trip_id), None)
        if trip is None:
            raise HTTPException(status_code=404, detail="Trip not found.")
        custom_title = str(payload.get("title") or "").strip()
        if custom_title:
            trip = {**trip, "title": custom_title[:140]}

        get_exports = deps.get("get_exports_dir")
        exports_root = _Path(get_exports()) if callable(get_exports) else (_Path.home() / ".GlassBoxPhoto" / "exports")
        safe_id = "".join(c if (c.isalnum() or c in "_-") else "_" for c in trip_id)[:40]
        out_path = exports_root / f"GlassBox_Travel_Story_{safe_id}.html"
        res = export_trip_story_html(
            trip,
            out_path,
            max_dim=max_dim_val,
            max_photos_per_day=max_per_day,
        )
        return {"ok": True, **res}

    return router


create_library_router = build_library_router
