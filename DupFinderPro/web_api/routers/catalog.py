"""Unified Catalog Bridge FastAPI router for DupFinder Pro (Lightroom Classic & darktable).

Endpoints:
- GET    /api/catalog/status
- GET    /api/catalog/detect
- POST   /api/catalog/connect
- DELETE /api/catalog/connect
- POST   /api/catalog/export-rejects
- POST   /api/catalog/export-actions
- GET    /api/catalog/audit
- POST   /api/catalog/open-plugin-folder
- POST   /api/catalog/refresh
- POST   /api/catalog/install-lua-bridge
"""

from __future__ import annotations

import logging
import os
import sqlite3
import subprocess
import sys
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query

from backend.catalog_bridge import (
    BaseCatalogAdapter,
    export_catalog_actions as _default_export_catalog_actions,
    install_darktable_lua_bridge as _default_install_darktable_lua_bridge,
)
from backend.catalog_previews import (
    get_catalog_preview_cache_status as _default_get_catalog_preview_cache_status,
    invalidate_catalog_preview_caches as _default_invalidate_catalog_preview_caches,
)
from config import (
    CATALOG_ACTIONS_FILE,
    DARKTABLE_PLUGIN_DIR,
    LIGHTROOM_PLUGIN_DIR,
    SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
)
from web_api.schemas import (
    CatalogConnectRequest,
    CatalogExportActionsRequest,
    CatalogExportRejectsRequest,
    CatalogOpenPluginFolderRequest,
)

logger = logging.getLogger(__name__)


def build_catalog_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    """Creates the FastAPI router for unified Lightroom Classic / darktable catalog endpoints."""
    router = APIRouter()
    require_allowed_path = deps["require_allowed_path"]
    get_catalog_actions_file = deps.get("get_catalog_actions_file", lambda: CATALOG_ACTIONS_FILE)
    get_darktable_plugin_dir = deps.get("get_darktable_plugin_dir", lambda: DARKTABLE_PLUGIN_DIR)
    get_lightroom_plugin_dir = deps.get("get_lightroom_plugin_dir", lambda: LIGHTROOM_PLUGIN_DIR)
    export_catalog_actions_fn = deps.get("export_catalog_actions", _default_export_catalog_actions)
    install_darktable_lua_bridge_fn = deps.get(
        "install_darktable_lua_bridge", _default_install_darktable_lua_bridge
    )
    get_preview_cache_status_fn = deps.get(
        "get_catalog_preview_cache_status", _default_get_catalog_preview_cache_status
    )
    invalidate_preview_caches_fn = deps.get(
        "invalidate_catalog_preview_caches", _default_invalidate_catalog_preview_caches
    )

    def _resolve_catalog_adapter(provider: Optional[str] = None) -> BaseCatalogAdapter:
        try:
            if provider is not None and str(provider).strip():
                return ctx.get_catalog_adapter(provider)
            active = ctx.get_active_catalog_adapter()
            if active is not None:
                return active
            return ctx.get_catalog_adapter(None)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @router.get("/api/catalog/status")
    def get_catalog_status(provider: Optional[str] = Query(default=None)) -> dict[str, Any]:
        adapter = _resolve_catalog_adapter(provider)
        if adapter.is_connected():
            adapter.refresh_if_changed()
        st = adapter.get_status()
        st["photo_count"] = int(st.get("indexed_count", 0))
        st["preview_cache"] = get_preview_cache_status_fn(adapter)
        return st

    @router.get("/api/catalog/detect")
    def detect_catalogs(provider: Optional[str] = Query(default=None)) -> dict[str, Any]:
        try:
            adapter = ctx.get_catalog_adapter(provider)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {
            "provider": adapter.provider,
            "catalogs": adapter.detect_catalogs(),
        }

    @router.post("/api/catalog/connect")
    def connect_catalog(payload: CatalogConnectRequest) -> dict[str, Any]:
        try:
            adapter = ctx.get_catalog_adapter(payload.provider)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        path_setting_key = (
            "darktable_catalog_path"
            if adapter.provider == "darktable"
            else "lightroom_catalog_path"
        )
        raw_val = payload.catalog_path if payload.catalog_path is not None else payload.path
        raw = raw_val if isinstance(raw_val, str) else ""
        cleaned = raw.strip()
        if not cleaned:
            adapter.disconnect()
            invalidate_preview_caches_fn()
            ctx.clear_thumb_caches()
            with ctx.lock:
                ctx.settings[path_setting_key] = None
            ctx._save_settings()
            st = adapter.get_status()
            st["photo_count"] = int(st.get("indexed_count", 0))
            st["preview_cache"] = get_preview_cache_status_fn(adapter)
            return st

        try:
            stats = adapter.load_catalog_readonly(cleaned)
        except (ValueError, OSError, sqlite3.Error) as e:
            raise HTTPException(status_code=400, detail=str(e))

        invalidate_preview_caches_fn()
        ctx.clear_thumb_caches()
        with ctx.lock:
            ctx.settings["catalog_provider"] = adapter.provider
            ctx.settings[path_setting_key] = stats["catalog_path"]
        ctx._save_settings()
        st = adapter.get_status()
        st["photo_count"] = int(st.get("indexed_count", 0))
        st["preview_cache"] = get_preview_cache_status_fn(adapter)
        return st

    @router.delete("/api/catalog/connect")
    def disconnect_catalog(provider: Optional[str] = Query(default=None)) -> dict[str, Any]:
        adapter = _resolve_catalog_adapter(provider)
        path_setting_key = (
            "darktable_catalog_path"
            if adapter.provider == "darktable"
            else "lightroom_catalog_path"
        )
        adapter.disconnect()
        invalidate_preview_caches_fn()
        ctx.clear_thumb_caches()
        with ctx.lock:
            ctx.settings[path_setting_key] = None
        ctx._save_settings()
        st = adapter.get_status()
        st["photo_count"] = int(st.get("indexed_count", 0))
        st["preview_cache"] = get_preview_cache_status_fn(adapter)
        return st

    @router.post("/api/catalog/export-rejects")
    def catalog_export_rejects(payload: CatalogExportRejectsRequest) -> dict[str, Any]:
        adapter = _resolve_catalog_adapter(payload.provider)
        clean_paths = [p for p in payload.paths if isinstance(p, str) and p.strip()]
        for p in clean_paths:
            require_allowed_path(p, allow_vault=False)
            if ctx.is_path_protected(p):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot export file inside a protected reference folder",
                )
        try:
            res = adapter.export_rejects(clean_paths)
        except OSError as e:
            logger.error("Failed to export %s rejects: %s", adapter.provider, e)
            raise HTTPException(status_code=500, detail=f"Failed to write rejects file: {e}")
        return {
            "ok": True,
            "provider": adapter.provider,
            "exported": int(res["exported"]),
            "rejects_file": res["rejects_file"],
        }

    @router.post("/api/catalog/export-actions")
    def catalog_export_actions(payload: CatalogExportActionsRequest) -> dict[str, Any]:
        adapter = _resolve_catalog_adapter(payload.provider)
        clean_picks = (
            [p.strip() for p in payload.pick_paths if isinstance(p, str) and p.strip()]
            if payload.include_picks
            else []
        )
        clean_rejects = (
            [p.strip() for p in payload.reject_paths if isinstance(p, str) and p.strip()]
            if payload.include_rejects
            else []
        )

        clean_groups: list[dict[str, Any]] = []
        if payload.include_groups:
            for grp in payload.groups:
                raw_leader = grp.leader or grp.best_path
                leader = raw_leader.strip() if isinstance(raw_leader, str) else ""
                raw_members = grp.members if grp.members else grp.paths
                members = [m.strip() for m in raw_members if isinstance(m, str) and m.strip()]
                raw_label = grp.label or grp.name
                if leader:
                    clean_groups.append(
                        {
                            "leader": leader,
                            "members": members,
                            "label": raw_label.strip() if isinstance(raw_label, str) else "",
                        }
                    )

        clean_tags: list[dict[str, Any]] = []
        if payload.include_tags:
            for item in payload.tags:
                tag_name = item.tag.strip() if isinstance(item.tag, str) else ""
                tag_paths = [p.strip() for p in item.paths if isinstance(p, str) and p.strip()]
                if tag_name and tag_paths:
                    clean_tags.append({"tag": tag_name, "paths": tag_paths})
            if isinstance(payload.tag, str) and payload.tag.strip() and payload.tag_paths:
                single_paths = [p.strip() for p in payload.tag_paths if isinstance(p, str) and p.strip()]
                if single_paths:
                    clean_tags.append({"tag": payload.tag.strip(), "paths": single_paths})

        all_paths: list[str] = list(clean_picks) + list(clean_rejects)
        for grp in clean_groups:
            all_paths.append(grp["leader"])
            all_paths.extend(grp["members"])
        for item in clean_tags:
            all_paths.extend(item["paths"])

        for p in all_paths:
            require_allowed_path(p, allow_vault=False)

        for p in clean_rejects:
            if ctx.is_path_protected(p):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot export file inside a protected reference folder",
                )

        labels = (
            {"green": clean_picks, "red": clean_rejects}
            if payload.include_labels
            else {"green": [], "red": []}
        )

        try:
            res = export_catalog_actions_fn(
                provider=adapter.provider,
                picks=clean_picks,
                rejects=clean_rejects,
                labels=labels,
                groups=clean_groups,
                tags=clean_tags,
                output_file=get_catalog_actions_file(),
            )
            if clean_rejects:
                adapter.export_rejects(clean_rejects)
        except OSError as e:
            logger.error("Failed to export %s catalog actions: %s", adapter.provider, e)
            raise HTTPException(
                status_code=500, detail=f"Failed to write catalog actions file: {e}"
            )

        counts = res["counts"]
        return {
            "ok": True,
            "provider": res["provider"],
            "actions_file": res["actions_file"],
            "counts": counts,
            "picks": int(counts.get("picks", 0)),
            "rejects": int(counts.get("rejects", 0)),
            "groups": int(counts.get("groups", 0)),
            "tags": int(counts.get("tags", 0)),
        }

    @router.get("/api/catalog/audit")
    def catalog_audit(
        provider: Optional[str] = Query(default=None),
        limit: int = Query(default=250, ge=1, le=2000),
    ) -> dict[str, Any]:
        adapter = _resolve_catalog_adapter(provider)
        with ctx.lock:
            folders = list(ctx.folders)
        if not adapter.is_connected() or not folders:
            return {
                "connected": adapter.is_connected(),
                "provider": adapter.provider,
                "folders_audited": folders,
                "untracked_count": 0,
                "missing_count": 0,
                "untracked": [],
                "missing": [],
                "truncated": False,
            }
        return adapter.audit_folders(
            folders=folders,
            media_extensions=(*SUPPORTED_IMAGE_EXTENSIONS, *SUPPORTED_VIDEO_EXTENSIONS),
            limit=limit,
        )

    @router.post("/api/catalog/open-plugin-folder")
    def catalog_open_plugin_folder(
        payload: Optional[CatalogOpenPluginFolderRequest] = None,
    ) -> dict[str, Any]:
        raw_provider = payload.provider if payload is not None else None
        adapter = _resolve_catalog_adapter(raw_provider)
        target_dir = (
            get_darktable_plugin_dir()
            if adapter.provider == "darktable"
            else get_lightroom_plugin_dir()
        )
        if not os.path.isdir(target_dir):
            parent_dir = os.path.dirname(target_dir)
            if os.path.isdir(parent_dir):
                target_dir = parent_dir
            else:
                raise HTTPException(
                    status_code=404,
                    detail=f"{adapter.provider} plugin directory not found",
                )

        norm = os.path.normpath(target_dir)
        try:
            if os.name == "nt":
                subprocess.Popen(["explorer", norm])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", norm])
            else:
                subprocess.Popen(["xdg-open", norm])
            return {"ok": True, "provider": adapter.provider, "plugin_dir": norm}
        except Exception as e:
            logger.error("Failed to open %s plugin folder %s: %s", adapter.provider, norm, e)
            raise HTTPException(status_code=500, detail=f"Could not open plugin folder: {e}")

    @router.post("/api/catalog/refresh")
    def catalog_refresh(
        payload: Optional[CatalogOpenPluginFolderRequest] = None,
        provider: Optional[str] = Query(default=None),
    ) -> dict[str, Any]:
        raw_provider = (
            payload.provider
            if (payload is not None and payload.provider is not None)
            else provider
        )
        adapter = _resolve_catalog_adapter(raw_provider)
        refreshed = False
        if adapter.is_connected():
            refreshed = adapter.refresh_if_changed(min_interval_s=0.0)
            if not refreshed:
                cur_path = adapter.get_status().get("catalog_path")
                if isinstance(cur_path, str) and cur_path and os.path.isfile(cur_path):
                    try:
                        adapter.load_catalog_readonly(cur_path)
                        refreshed = True
                    except Exception as e:
                        raise HTTPException(
                            status_code=500, detail=f"Catalog refresh failed: {e}"
                        )
        invalidate_preview_caches_fn()
        ctx.clear_thumb_caches()
        status = adapter.get_status()
        status["preview_cache"] = get_preview_cache_status_fn(adapter)
        return {"ok": True, "refreshed": refreshed, **status}

    @router.post("/api/catalog/install-lua-bridge")
    def catalog_install_lua_bridge() -> dict[str, Any]:
        try:
            return install_darktable_lua_bridge_fn(plugin_dir=get_darktable_plugin_dir())
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            logger.error("Failed to install darktable Lua bridge: %s", e)
            raise HTTPException(
                status_code=500, detail=f"Could not install darktable Lua bridge: {e}"
            )

    return router


create_catalog_router = build_catalog_router
