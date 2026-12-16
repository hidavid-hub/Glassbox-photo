"""Workflow Tools FastAPI router for DupFinder Pro (Phase 1 Workflow Boost).

Endpoints:
- POST /api/actions/batch-rename/preview
- POST /api/actions/batch-rename/apply
- GET  /api/library/watcher/status
- POST /api/library/watcher/toggle
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.batch_rename import DEFAULT_RENAME_TEMPLATE, plan_batch_rename
from backend.commands import BatchRenameCommand

logger = logging.getLogger(__name__)


class BatchRenameRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=10000)
    template: str = Field(default=DEFAULT_RENAME_TEMPLATE, max_length=256)
    start_seq: int = Field(default=1, ge=0, le=1000000)


class WatcherToggleRequest(BaseModel):
    enabled: bool
    interval_sec: Optional[int] = Field(default=None, ge=1, le=3600)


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

    return router
