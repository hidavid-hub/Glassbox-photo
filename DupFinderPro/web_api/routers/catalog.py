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
- POST   /api/catalog/install-lr-plugin
"""

from __future__ import annotations

import inspect
import logging
import os
import shutil
import sqlite3
import subprocess  # nosec B404
import sys
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.catalog_bridge import (
    BaseCatalogAdapter,
    export_catalog_actions as _default_export_catalog_actions,
    install_darktable_lua_bridge as _default_install_darktable_lua_bridge,
    install_lightroom_plugin as _default_install_lightroom_plugin,
)
from backend.catalog_previews import (
    get_catalog_preview_cache_status as _default_get_catalog_preview_cache_status,
    invalidate_catalog_preview_caches as _default_invalidate_catalog_preview_caches,
)
from backend.xmp_writer import normalize_xmp_naming, write_xmp_metadata
from config import (
    CATALOG_ACTIONS_FILE,
    DARKTABLE_PLUGIN_DIR,
    LIGHTROOM_PLUGIN_DIR,
    SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
)
from utils.helpers import open_path_in_os
from web_api.schemas import (
    CatalogConnectRequest,
    CatalogExportActionsRequest,
    CatalogExportRejectsRequest,
    CatalogOpenPluginFolderRequest,
)

logger = logging.getLogger(__name__)


class DarktableImportSelectionRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=2000)
    collection_name: str = Field(default="GlassBox Selection", max_length=120)
    write_xmp: bool = True
    launch_darktable: bool = False


def _find_darktable_executable() -> Optional[str]:
    """Safely locates the darktable executable without shell expansion."""
    found = shutil.which("darktable")
    if found and os.path.isfile(found):
        return found
    if os.name == "nt":
        candidates = [
            r"C:\Program Files\darktable\bin\darktable.exe",
            os.path.join(
                os.environ.get("ProgramFiles", r"C:\Program Files"),
                "darktable",
                "bin",
                "darktable.exe",
            ),
        ]
    else:
        candidates = [
            "/usr/bin/darktable",
            "/usr/local/bin/darktable",
            "/snap/bin/darktable",
            "/var/lib/flatpak/exports/bin/org.darktable.Darktable",
            os.path.expanduser("~/.local/share/flatpak/exports/bin/org.darktable.Darktable"),
            "/Applications/darktable.app/Contents/MacOS/darktable",
        ]
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    return None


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
    install_lightroom_plugin_fn = deps.get(
        "install_lightroom_plugin", _default_install_lightroom_plugin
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
            else "digikam_catalog_path"
            if adapter.provider == "digikam"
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
            else "digikam_catalog_path"
            if adapter.provider == "digikam"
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

        valid_colors = ("red", "yellow", "green", "blue", "purple")
        clean_ratings: dict[str, list[str]] = {}
        if payload.include_ratings and isinstance(payload.ratings, dict):
            for raw_rkey, raw_rpaths in payload.ratings.items():
                rk = str(raw_rkey or "").strip()
                if rk not in ("1", "2", "3", "4", "5") or not isinstance(raw_rpaths, list):
                    continue
                stripped_r = [p.strip() for p in raw_rpaths if isinstance(p, str) and p.strip()]
                if stripped_r:
                    dest_r = clean_ratings.setdefault(rk, [])
                    seen_r = {os.path.normcase(os.path.normpath(x)) for x in dest_r}
                    for sp in stripped_r:
                        nk = os.path.normcase(os.path.normpath(sp))
                        if nk not in seen_r:
                            seen_r.add(nk)
                            dest_r.append(sp)

        clean_color_labels: dict[str, list[str]] = {}
        if payload.include_labels and isinstance(payload.color_labels, dict):
            for raw_ckey, raw_cpaths in payload.color_labels.items():
                ck = str(raw_ckey or "").strip().lower()
                if ck not in valid_colors or not isinstance(raw_cpaths, list):
                    continue
                stripped_c = [p.strip() for p in raw_cpaths if isinstance(p, str) and p.strip()]
                if stripped_c:
                    dest_c = clean_color_labels.setdefault(ck, [])
                    seen_c = {os.path.normcase(os.path.normpath(x)) for x in dest_c}
                    for sp in stripped_c:
                        nk = os.path.normcase(os.path.normpath(sp))
                        if nk not in seen_c:
                            seen_c.add(nk)
                            dest_c.append(sp)

        all_paths: list[str] = list(clean_picks) + list(clean_rejects)
        for grp in clean_groups:
            all_paths.append(grp["leader"])
            all_paths.extend(grp["members"])
        for item in clean_tags:
            all_paths.extend(item["paths"])
        for r_paths in clean_ratings.values():
            all_paths.extend(r_paths)
        for c_paths in clean_color_labels.values():
            all_paths.extend(c_paths)

        for p in all_paths:
            require_allowed_path(p, allow_vault=False)

        for p in clean_rejects:
            if ctx.is_path_protected(p):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot export file inside a protected reference folder",
                )

        if payload.include_labels:
            labels: dict[str, list[str]] = {
                "green": list(clean_picks),
                "red": list(clean_rejects),
            }
            for ck, c_paths in clean_color_labels.items():
                merged_c = list(labels.get(ck, []))
                seen_norm = {os.path.normcase(os.path.normpath(x)) for x in merged_c}
                for cp in c_paths:
                    nk = os.path.normcase(os.path.normpath(cp))
                    if nk not in seen_norm:
                        seen_norm.add(nk)
                        merged_c.append(cp)
                labels[ck] = merged_c
        else:
            labels = {"green": [], "red": []}

        export_kwargs: dict[str, Any] = {
            "provider": adapter.provider,
            "picks": clean_picks,
            "rejects": clean_rejects,
            "labels": labels,
            "groups": clean_groups,
            "tags": clean_tags,
            "output_file": get_catalog_actions_file(),
        }
        try:
            sig = inspect.signature(export_catalog_actions_fn)
            if "ratings" in sig.parameters or any(
                param.kind == inspect.Parameter.VAR_KEYWORD
                for param in sig.parameters.values()
            ):
                export_kwargs["ratings"] = clean_ratings
        except (TypeError, ValueError):
            export_kwargs["ratings"] = clean_ratings

        try:
            res = export_catalog_actions_fn(**export_kwargs)
            if clean_rejects:
                adapter.export_rejects(clean_rejects)
        except OSError as e:
            logger.error("Failed to export %s catalog actions: %s", adapter.provider, e)
            raise HTTPException(
                status_code=500, detail=f"Failed to write catalog actions file: {e}"
            )

        xmp_synced = 0
        if adapter.provider == "digikam":
            with ctx.lock:
                naming = normalize_xmp_naming(
                    ctx.settings.get("xmp_sidecar_naming", "filename")
                )
            # Build merged per-path XMP updates (ratings, color labels, rejects, tags)
            xmp_plan: dict[str, dict[str, Any]] = {}

            def _slot(p_in: str) -> dict[str, Any]:
                nk = os.path.normcase(os.path.normpath(p_in))
                entry = xmp_plan.get(nk)
                if entry is None:
                    entry = {"path": p_in, "rating": None, "label": None, "tags": []}
                    xmp_plan[nk] = entry
                return entry

            for r_key, r_paths in clean_ratings.items():
                r_int = int(r_key)
                for rp in r_paths:
                    _slot(rp)["rating"] = r_int
            for c_key, c_paths in labels.items():
                c_title = c_key.capitalize()
                for cp in c_paths:
                    _slot(cp)["label"] = c_title
            for pp in clean_picks:
                sl = _slot(pp)
                if sl["rating"] is None:
                    sl["rating"] = 5
            for rp in clean_rejects:
                _slot(rp)["rating"] = -1
            for t_item in clean_tags:
                t_name = t_item["tag"]
                for tp in t_item["paths"]:
                    sl = _slot(tp)
                    if t_name not in sl["tags"]:
                        sl["tags"].append(t_name)

            for entry in xmp_plan.values():
                p_target = entry["path"]
                if ctx.is_path_protected(p_target) or not os.path.isfile(p_target):
                    continue
                try:
                    write_xmp_metadata(
                        p_target,
                        rating=entry["rating"],
                        label=entry["label"],
                        tags=entry["tags"] if entry["tags"] else None,
                        naming=naming,
                    )
                    xmp_synced += 1
                except Exception as exc:
                    logger.debug("digiKam XMP sync failed for %s: %s", p_target, exc)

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
            "ratings": int(counts.get("ratings", 0)),
            "color_labels": int(counts.get("color_labels", 0)),
            "xmp_synced": xmp_synced,
        }

    @router.get("/api/catalog/audit")
    def catalog_audit(
        provider: Optional[str] = Query(default=None),
        limit: int = Query(default=250, ge=1, le=2000),
    ) -> dict[str, Any]:
        adapter = _resolve_catalog_adapter(provider)
        with ctx.lock:
            folders = list(ctx.folders)
        if not folders and hasattr(ctx, "get_library_store"):
            try:
                lib_store = ctx.get_library_store()
                if lib_store is not None:
                    folders = [
                        str(r["path"])
                        for r in lib_store.list_roots()
                        if not r.get("is_offline") and os.path.isdir(str(r.get("path") or ""))
                    ]
            except Exception as e:
                logger.debug("Catalog audit library roots fallback skipped: %s", e)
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
                "sidecar_editors": {"rawtherapee": 0, "art": 0, "total": 0},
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
        if not open_path_in_os(norm):
            logger.error("Failed to open %s plugin folder %s", adapter.provider, norm)
            raise HTTPException(status_code=500, detail="Could not open plugin folder")
        return {"ok": True, "provider": adapter.provider, "plugin_dir": norm}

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

    @router.post("/api/catalog/install-lr-plugin")
    def catalog_install_lr_plugin() -> dict[str, Any]:
        try:
            return install_lightroom_plugin_fn(plugin_dir=get_lightroom_plugin_dir())
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            logger.error("Failed to install Lightroom Classic plugin: %s", e)
            raise HTTPException(
                status_code=500, detail=f"Could not install Lightroom Classic plugin: {e}"
            )

    @router.post("/api/catalog/darktable/import-selection")
    def catalog_darktable_import_selection(
        payload: DarktableImportSelectionRequest,
    ) -> dict[str, Any]:
        valid_paths: list[str] = []
        seen_norm: set[str] = set()
        for raw_p in payload.paths:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False)
            nk = os.path.normcase(os.path.normpath(p_str))
            if nk not in seen_norm:
                seen_norm.add(nk)
                valid_paths.append(p_str)

        if not valid_paths:
            raise HTTPException(status_code=400, detail="No valid paths provided")

        clean_collection = (
            str(payload.collection_name or "").strip() or "GlassBox Selection"
        )

        with ctx.lock:
            naming = normalize_xmp_naming(
                ctx.settings.get("xmp_sidecar_naming", "filename")
            )

        xmp_written = 0
        if payload.write_xmp:
            lib_store = (
                ctx.get_library_store() if hasattr(ctx, "get_library_store") else None
            )
            items_map: dict[str, dict[str, Any]] = {}
            if lib_store is not None and hasattr(lib_store, "get_items_by_paths"):
                try:
                    items_map = lib_store.get_items_by_paths(valid_paths)
                except Exception as exc:
                    logger.debug("Library lookup for darktable XMP write skipped: %s", exc)

            for p_str in valid_paths:
                if ctx.is_path_protected(p_str):
                    continue
                abs_key = os.path.normcase(os.path.normpath(os.path.abspath(p_str)))
                raw_key = os.path.normcase(os.path.normpath(p_str))
                item = items_map.get(abs_key) or items_map.get(raw_key)
                if item is None and lib_store is not None and hasattr(lib_store, "get_item_by_path"):
                    item = lib_store.get_item_by_path(p_str)
                db_rating = 0
                db_label = ""
                db_tags: list[str] = []
                if isinstance(item, dict):
                    raw_r = item.get("xmp_rating")
                    db_rating = 0 if raw_r is None else int(raw_r)
                    db_label = str(item.get("xmp_label") or "")
                    db_tags = list(item.get("xmp_tags") or [])
                try:
                    write_xmp_metadata(
                        p_str,
                        rating=db_rating,
                        label=db_label,
                        tags=db_tags,
                        naming=naming,
                    )
                    xmp_written += 1
                except Exception as exc:
                    logger.debug("Darktable selection XMP write failed for %s: %s", p_str, exc)

        export_kwargs: dict[str, Any] = {
            "provider": "darktable",
            "collections": [{"name": clean_collection, "paths": valid_paths}],
            "output_file": get_catalog_actions_file(),
        }
        try:
            sig = inspect.signature(export_catalog_actions_fn)
            if "collections" not in sig.parameters and not any(
                param.kind == inspect.Parameter.VAR_KEYWORD
                for param in sig.parameters.values()
            ):
                export_kwargs.pop("collections", None)
                export_kwargs["tags"] = [{"tag": clean_collection, "paths": valid_paths}]
        except (TypeError, ValueError):
            pass

        try:
            res = export_catalog_actions_fn(**export_kwargs)
        except OSError as e:
            logger.error("Failed to export darktable selection actions: %s", e)
            raise HTTPException(
                status_code=500, detail=f"Failed to write catalog actions file: {e}"
            )

        dt_exe = _find_darktable_executable()
        darktable_found = bool(dt_exe)
        launched = False
        if payload.launch_darktable and dt_exe:
            safe_launch_paths = [
                abs_p
                for p in valid_paths[:200]
                for abs_p in (os.path.abspath(p),)
                if abs_p and not abs_p.startswith("-") and os.path.isfile(abs_p)
            ]
            if safe_launch_paths:
                try:
                    subprocess.Popen([dt_exe, *safe_launch_paths])  # nosec B603
                    launched = True
                except OSError as exc:
                    logger.warning("Failed to launch darktable executable %s: %s", dt_exe, exc)

        return {
            "ok": True,
            "count": len(valid_paths),
            "xmp_written": xmp_written,
            "actions_file": res["actions_file"],
            "launched": launched,
            "darktable_found": darktable_found,
        }

    return router


create_catalog_router = build_catalog_router
