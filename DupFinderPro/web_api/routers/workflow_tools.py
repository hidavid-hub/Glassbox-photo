"""Workflow Tools FastAPI router for DupFinder Pro (Phase 1 Workflow Boost & SD-Card Ingest).

Endpoints:
- POST /api/actions/batch-rename/preview
- POST /api/actions/batch-rename/apply
- GET  /api/library/watcher/status
- POST /api/library/watcher/toggle
- GET  /api/ingest/drives
- POST /api/ingest/preview
- POST /api/ingest/run
- GET  /api/ingest/status
- POST /api/ingest/cancel
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.batch_rename import DEFAULT_RENAME_TEMPLATE, plan_batch_rename
from backend.card_ingest import (
    DEFAULT_INGEST_PATTERN,
    detect_media_drives,
    preview_card_ingest,
    run_card_ingest,
)
from backend.commands import BatchRenameCommand
from backend.raw_jpeg_pairing import (
    find_paired_jpeg_on_disk,
    find_paired_raw_on_disk,
    is_jpeg_path,
    is_raw_path,
)
from backend.xmp_templates import XmpTemplateStore
from backend.xmp_writer import normalize_xmp_naming
from utils.helpers import win_long_path

logger = logging.getLogger(__name__)


class BatchRenameRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=10000)
    template: str = Field(default=DEFAULT_RENAME_TEMPLATE, max_length=256)
    start_seq: int = Field(default=1, ge=0, le=1000000)


class WatcherToggleRequest(BaseModel):
    enabled: bool
    interval_sec: Optional[int] = Field(default=None, ge=1, le=3600)


class CardIngestPreviewRequest(BaseModel):
    source_dir: str = Field(..., min_length=1, max_length=1024)
    dest_root: str = Field(..., min_length=1, max_length=1024)
    event_name: str = Field(default="", max_length=128)
    date_pattern: str = Field(default=DEFAULT_INGEST_PATTERN, max_length=128)
    include_videos: bool = Field(default=True)
    skip_duplicates: bool = Field(default=True)


class CardIngestRunRequest(CardIngestPreviewRequest):
    auto_index: bool = Field(default=True)
    sync: bool = Field(default=False)
    xmp_template_id: Optional[str] = Field(default=None, max_length=64)


def build_workflow_tools_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    router = APIRouter()
    require_allowed_path = deps["require_allowed_path"]
    on_rename_complete = deps.get("on_rename_complete")

    def _collect_validated_paths(raw_paths: list[str]) -> list[str]:
        clean_paths: list[str] = []
        seen: set[str] = set()
        for raw in raw_paths:
            if not isinstance(raw, str) or not raw.strip():
                continue
            p = raw.strip()
            require_allowed_path(p, allow_vault=False)
            key = os.path.normcase(os.path.normpath(p))
            if key not in seen:
                seen.add(key)
                clean_paths.append(p)
        return clean_paths

    def _fetch_metadata_map(paths: list[str]) -> dict[str, dict[str, Any]]:
        if not paths:
            return {}
        try:
            store = ctx.get_library_store()
            return store.get_items_by_paths(paths)
        except Exception as exc:
            logger.debug("Batch rename metadata lookup skipped: %s", exc)
            return {}

    def _append_paired_jpeg_renames(
        plan: list[dict[str, Any]],
        *,
        allow_protected: bool = False,
    ) -> list[dict[str, Any]]:
        with ctx.lock:
            pair_enabled = bool(ctx.settings.get("pair_raw_jpeg", False))
        if not pair_enabled or not plan:
            return plan

        existing_src_keys = {
            os.path.normcase(os.path.normpath(e["src"]))
            for e in plan
            if isinstance(e.get("src"), str) and e["src"]
        }
        reserved_dst_keys = {
            os.path.normcase(os.path.normpath(e["dst"]))
            for e in plan
            if isinstance(e.get("dst"), str) and e["dst"]
        }

        out = list(plan)
        for entry in plan:
            if not (entry.get("changed") and entry.get("status") == "ok"):
                continue
            src = str(entry.get("src") or "")
            dst = str(entry.get("dst") or "")
            if not src or not dst:
                continue
            if is_raw_path(src):
                paired_companion = find_paired_jpeg_on_disk(src)
            elif is_jpeg_path(src):
                paired_companion = find_paired_raw_on_disk(src)
            else:
                continue
            if not paired_companion:
                continue
            paired_norm = os.path.normpath(paired_companion)
            paired_key = os.path.normcase(paired_norm)
            if paired_key in existing_src_keys:
                continue
            if not ctx.is_path_allowed(paired_norm, allow_vault=False):
                continue
            if not allow_protected and ctx.is_path_protected(paired_norm):
                continue

            dst_dir = os.path.dirname(dst)
            new_stem, _ = os.path.splitext(os.path.basename(dst))
            paired_old_name = os.path.basename(paired_norm)
            _, paired_ext = os.path.splitext(paired_old_name)
            paired_new_name = f"{new_stem}{paired_ext}"
            paired_dst = os.path.normpath(os.path.join(dst_dir, paired_new_name))
            paired_dst_key = os.path.normcase(paired_dst)

            if paired_dst_key in reserved_dst_keys:
                continue
            if (
                paired_dst_key != paired_key
                and paired_dst_key not in existing_src_keys
                and os.path.exists(win_long_path(paired_dst))
            ):
                continue

            existing_src_keys.add(paired_key)
            reserved_dst_keys.add(paired_dst_key)
            changed = paired_norm != paired_dst
            out.append(
                {
                    "src": paired_norm,
                    "dst": paired_dst,
                    "old_name": paired_old_name,
                    "new_name": paired_new_name,
                    "changed": changed,
                    "status": "ok" if changed else "unchanged",
                    "is_paired_companion": True,
                }
            )
        return out

    @router.post("/api/actions/batch-rename/preview")
    def batch_rename_preview(req: BatchRenameRequest) -> dict[str, Any]:
        clean_paths = _collect_validated_paths(req.paths)
        meta_map = _fetch_metadata_map(clean_paths)
        plan = plan_batch_rename(
            clean_paths,
            template=req.template,
            start_seq=req.start_seq,
            metadata_by_path=meta_map,
        )
        plan = _append_paired_jpeg_renames(plan, allow_protected=True)

        items: list[dict[str, Any]] = []
        rename_count = 0
        protected_count = 0
        for entry in plan:
            is_prot = bool(ctx.is_path_protected(entry["src"]))
            enriched = dict(entry)
            enriched["protected"] = is_prot
            if is_prot:
                protected_count += 1
            elif enriched["changed"] and enriched["status"] == "ok":
                rename_count += 1
            items.append(enriched)

        return {
            "ok": True,
            "items": items,
            "rename_count": rename_count,
            "protected_count": protected_count,
        }

    @router.post("/api/actions/batch-rename/apply")
    def batch_rename_apply(req: BatchRenameRequest) -> dict[str, Any]:
        clean_paths = _collect_validated_paths(req.paths)
        unprotected_paths: list[str] = []
        skipped_protected = 0

        for p in clean_paths:
            if ctx.is_path_protected(p):
                skipped_protected += 1
            else:
                unprotected_paths.append(p)

        if clean_paths and not unprotected_paths:
            raise HTTPException(
                status_code=403,
                detail="Cannot rename files inside a protected reference folder",
            )

        meta_map = _fetch_metadata_map(unprotected_paths)
        plan = plan_batch_rename(
            unprotected_paths,
            template=req.template,
            start_seq=req.start_seq,
            metadata_by_path=meta_map,
        )
        plan = _append_paired_jpeg_renames(plan, allow_protected=False)
        pairs = [
            (entry["src"], entry["dst"])
            for entry in plan
            if entry["changed"] and entry["status"] == "ok"
        ]

        if not pairs:
            return {
                "ok": True,
                "renamed": 0,
                "skipped_protected": skipped_protected,
                "errors": [],
                "can_undo": ctx.state.can_undo(),
                "can_redo": ctx.state.can_redo(),
                "undo_label": ctx.state.undo_label,
                "redo_label": ctx.state.redo_label,
            }

        with ctx.lock:
            raw_exts = ctx.settings.get("sidecar_extensions")
            sidecar_extensions = list(raw_exts) if raw_exts is not None else None

        def _on_batch_renamed(moved_pairs: list[tuple[str, str]]) -> None:
            if callable(on_rename_complete):
                for src_p, dst_p in moved_pairs:
                    try:
                        on_rename_complete("batch_rename", src_p, dst_p)
                    except Exception as exc:
                        logger.debug("Batch rename UI sync skipped for %s: %s", src_p, exc)

        cmd = BatchRenameCommand(
            pairs=pairs,
            sync_sidecars=True,
            sidecar_extensions=sidecar_extensions,
            on_renamed=_on_batch_renamed,
        )
        ctx.state.execute_command(cmd)
        ctx.save_session()

        return {
            "ok": True,
            "renamed": len(cmd._done_pairs),
            "skipped_protected": skipped_protected,
            "errors": list(cmd.errors),
            "can_undo": ctx.state.can_undo(),
            "can_redo": ctx.state.can_redo(),
            "undo_label": ctx.state.undo_label,
            "redo_label": ctx.state.redo_label,
        }

    @router.get("/api/library/watcher/status")
    def library_watcher_status() -> dict[str, Any]:
        watcher = ctx.get_folder_watcher()
        return {"ok": True, **watcher.get_status()}

    @router.post("/api/library/watcher/toggle")
    def library_watcher_toggle(req: WatcherToggleRequest) -> dict[str, Any]:
        watcher = ctx.get_folder_watcher()
        if req.enabled:
            cur_interval = int(watcher.get_status().get("interval_sec", 30))
            eff_interval = int(req.interval_sec) if req.interval_sec is not None else cur_interval
            status = watcher.start(interval_sec=eff_interval)
        else:
            status = watcher.stop()
        with ctx.lock:
            ctx.settings["library_auto_watch"] = bool(req.enabled)
        ctx._save_settings()
        return {"ok": True, **status}

    # -- Read-Only SD-Card / Camera-Folder Ingest API (v9.14.3) ---------------
    ingest_lock = getattr(ctx, "_ingest_lock", None)
    if ingest_lock is None:
        ingest_lock = threading.Lock()
        ctx._ingest_lock = ingest_lock
    ingest_cancel = getattr(ctx, "_ingest_cancel", None)
    if ingest_cancel is None:
        ingest_cancel = threading.Event()
        ctx._ingest_cancel = ingest_cancel
    ingest_state: dict[str, Any]
    existing_ingest_state = getattr(ctx, "_ingest_state", None)
    if existing_ingest_state is None:
        ingest_state = {
            "running": False,
            "done": 0,
            "total": 0,
            "current_file": "",
            "result": None,
            "error": None,
        }
        ctx._ingest_state = ingest_state
    else:
        ingest_state = existing_ingest_state

    @router.get("/api/ingest/drives")
    def ingest_drives() -> dict[str, Any]:
        return {"ok": True, "drives": detect_media_drives()}

    @router.post("/api/ingest/preview")
    async def ingest_preview(req: CardIngestPreviewRequest) -> dict[str, Any]:
        store = ctx.get_library_store()
        try:
            return await asyncio.to_thread(
                preview_card_ingest,
                req.source_dir,
                req.dest_root,
                event_name=req.event_name,
                date_pattern=req.date_pattern,
                include_videos=req.include_videos,
                skip_duplicates=req.skip_duplicates,
                store=store,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/ingest/run")
    def ingest_run(req: CardIngestRunRequest) -> dict[str, Any]:
        is_protected = getattr(ctx, "is_path_protected", None)
        if callable(is_protected) and is_protected(req.dest_root):
            raise HTTPException(
                status_code=403,
                detail="Cannot ingest into a protected reference folder",
            )
        get_busy = getattr(ctx, "get_active_write_jobs", None)
        if callable(get_busy):
            busy = [j for j in get_busy(exclude="card_ingest") if j in ("Library Sync", "3-2-1 Backup Sync")]
            if busy:
                raise HTTPException(
                    status_code=409,
                    detail=f"Cannot start SD-Card Ingest while {', '.join(busy)} is running",
                )
        store = ctx.get_library_store()
        with ingest_lock:
            if ingest_state["running"]:
                raise HTTPException(status_code=409, detail="SD card ingest is already running")
            ingest_cancel.clear()
            ingest_state["running"] = True
            ingest_state["done"] = 0
            ingest_state["total"] = 0
            ingest_state["current_file"] = ""
            ingest_state["result"] = None
            ingest_state["error"] = None

        def _on_progress(done: int, total: int, filename: str) -> None:
            with ingest_lock:
                ingest_state["done"] = int(done)
                ingest_state["total"] = int(total)
                ingest_state["current_file"] = str(filename or "")
            ctx.broadcast(
                "action_progress",
                {
                    "action": "card_ingest",
                    "done": int(done),
                    "total": int(total),
                    "pct": round(int(done) / max(1, int(total)) * 100.0, 1),
                    "file": str(filename or ""),
                },
            )

        def _apply_ingest_xmp_template(res: dict[str, Any]) -> None:
            tpl_id = str(req.xmp_template_id or "").strip()
            imported = res.get("imported_paths") or []
            if not tpl_id or not imported:
                return
            try:
                get_app_dir = deps.get("get_app_dir")
                if callable(get_app_dir):
                    base_dir = str(get_app_dir())
                else:
                    from config import APP_DIR as _CFG_APP_DIR
                    base_dir = str(_CFG_APP_DIR)
                tpl_store = XmpTemplateStore(os.path.join(base_dir, "xmp_templates.json"))
                tpl = tpl_store.get_template(tpl_id)
                if tpl is None:
                    return
                with ctx.lock:
                    naming = normalize_xmp_naming(ctx.settings.get("xmp_sidecar_naming", "filename"))
                apply_res = tpl_store.apply_template_to_paths(
                    tpl,
                    [str(p) for p in imported if str(p).strip()],
                    preferred_naming=naming,
                )
                res["xmp_template_applied"] = int(apply_res.get("updated", 0))
                res["xmp_template_name"] = str(tpl.get("name") or "")
            except Exception as exc:
                logger.warning("Post-ingest XMP template apply skipped: %s", exc)

        if req.sync:
            try:
                res = run_card_ingest(
                    req.source_dir,
                    req.dest_root,
                    event_name=req.event_name,
                    date_pattern=req.date_pattern,
                    include_videos=req.include_videos,
                    skip_duplicates=req.skip_duplicates,
                    auto_index=req.auto_index,
                    store=store,
                    cancel_event=ingest_cancel,
                    progress_cb=_on_progress,
                )
                _apply_ingest_xmp_template(res)
                copied = res.get("imported_paths") or []
                if copied and hasattr(ctx, "thumb_prewarmer") and ctx.thumb_prewarmer is not None:
                    res["prewarm_queued"] = ctx.thumb_prewarmer.enqueue(copied)
            except ValueError as exc:
                with ingest_lock:
                    ingest_state["running"] = False
                    ingest_state["error"] = str(exc)
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except Exception as exc:
                logger.warning("Synchronous card ingest failed: %s", exc)
                with ingest_lock:
                    ingest_state["running"] = False
                    ingest_state["error"] = str(exc)
                raise HTTPException(status_code=500, detail="Card ingest failed") from exc

            with ingest_lock:
                ingest_state["running"] = False
                ingest_state["result"] = res
                ingest_state["error"] = None
            if res.get("root_id") is not None:
                ctx.invalidate_allowed_roots_cache()
            return {"ok": True, "started": False, "result": res}

        def _run_bg() -> None:
            try:
                res = run_card_ingest(
                    req.source_dir,
                    req.dest_root,
                    event_name=req.event_name,
                    date_pattern=req.date_pattern,
                    include_videos=req.include_videos,
                    skip_duplicates=req.skip_duplicates,
                    auto_index=req.auto_index,
                    store=store,
                    cancel_event=ingest_cancel,
                    progress_cb=_on_progress,
                )
                _apply_ingest_xmp_template(res)
                copied = res.get("imported_paths") or []
                if copied and hasattr(ctx, "thumb_prewarmer") and ctx.thumb_prewarmer is not None:
                    res["prewarm_queued"] = ctx.thumb_prewarmer.enqueue(copied)
                with ingest_lock:
                    ingest_state["running"] = False
                    ingest_state["result"] = res
                    ingest_state["error"] = None
                if res.get("root_id") is not None:
                    ctx.invalidate_allowed_roots_cache()
                ctx.broadcast("ingest_complete", res)
            except Exception as exc:
                logger.warning("Background card ingest failed: %s", exc)
                with ingest_lock:
                    ingest_state["running"] = False
                    ingest_state["error"] = str(exc)
                ctx.broadcast("ingest_complete", {"ok": False, "error": str(exc)})

        t = threading.Thread(target=_run_bg, daemon=True, name="dupfinder-card-ingest")
        t.start()
        return {"ok": True, "started": True}

    @router.get("/api/ingest/status")
    def ingest_status() -> dict[str, Any]:
        with ingest_lock:
            return {
                "ok": True,
                "running": bool(ingest_state["running"]),
                "done": int(ingest_state["done"]),
                "total": int(ingest_state["total"]),
                "current_file": str(ingest_state["current_file"]),
                "result": ingest_state["result"],
                "error": ingest_state["error"],
            }

    @router.post("/api/ingest/cancel")
    def ingest_cancel_endpoint() -> dict[str, Any]:
        ingest_cancel.set()
        return {"ok": True, "cancelling": True}

    return router
