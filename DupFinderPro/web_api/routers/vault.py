"""Vault Management and Persistent Scan Session router extracted from web_api/server.py (v9.14.27)."""

from __future__ import annotations

import json
import logging
import os
import shutil
from typing import Any

from fastapi import APIRouter, HTTPException

from config import SUPPORTED_IMAGE_EXTENSIONS, SUPPORTED_VIDEO_EXTENSIONS
from web_api.schemas import VaultNamesRequest

logger = logging.getLogger(__name__)


def build_vault_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    """Builds the FastAPI router for Vault Management and Persistent Scan Session."""
    router = APIRouter()

    get_vault_dir = deps["get_vault_dir"]
    get_vault_metadata_path = deps["get_vault_metadata_path"]
    load_vault_metadata = deps["load_vault_metadata"]
    save_vault_metadata = deps["save_vault_metadata"]
    make_action_progress_cb = deps["make_action_progress_cb"]
    emit_throttled_progress = deps["emit_throttled_progress"]
    get_last_session_file = deps["get_last_session_file"]

    # -- Persistent Scan Session --------------------------------------------

    @router.get("/api/session")
    def get_session() -> dict[str, Any]:
        last_session_file = get_last_session_file()
        if not os.path.isfile(last_session_file):
            return {"has_session": False}
        try:
            with open(last_session_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"has_session": False}
            processed = set(data.get("processed_paths") or [])
            raw_dups = data.get("duplicates") or []
            active_set_count = sum(
                1
                for s in raw_dups
                if sum(1 for m in s.get("metas", []) if m.get("path") not in processed) >= 2
            )
            raw_empty = [p for p in (data.get("empty_folders") or []) if p not in processed]
            return {
                "has_session": True,
                "saved_at": data.get("saved_at"),
                "mode": data.get("mode", "exact"),
                "folders": data.get("folders", []),
                "protected_folders": data.get("protected_folders", []),
                "exclude_patterns": data.get("exclude_patterns"),
                "total_sets": active_set_count,
                "total_wasted_space": int(data.get("total_wasted_space", 0)),
                "empty_count": len(raw_empty),
            }
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("Could not read saved session: %s", e)
            return {"has_session": False}

    @router.post("/api/session/restore")
    def restore_session() -> dict[str, Any]:
        last_session_file = get_last_session_file()
        if not os.path.isfile(last_session_file):
            raise HTTPException(status_code=404, detail="No saved session available")
        with ctx.lock:
            if ctx.scanning:
                raise HTTPException(status_code=409, detail="Cannot restore session while scanning")
        try:
            with open(last_session_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise HTTPException(status_code=404, detail="Saved session is invalid")
        except (OSError, json.JSONDecodeError) as e:
            raise HTTPException(status_code=500, detail=f"Failed to read saved session: {e}")

        with ctx.lock:
            ctx.mode = data.get("mode", "exact")
            ctx.folders = [os.path.normpath(p) for p in (data.get("folders") or []) if p]
            ctx.protected_folders = [
                os.path.normpath(p) for p in (data.get("protected_folders") or []) if p
            ]
            restored_query = data.get("query_image_path")
            ctx.query_image_path = (
                os.path.normpath(os.path.abspath(restored_query))
                if isinstance(restored_query, str) and restored_query.strip()
                else None
            )
            restored_qmeta = data.get("query_image_meta")
            ctx.query_image_meta = dict(restored_qmeta) if isinstance(restored_qmeta, dict) else None
            restored_kw = data.get("keyword_search_info")
            ctx.keyword_search_info = dict(restored_kw) if isinstance(restored_kw, dict) else None
            if ctx.mode == "reverse" and ctx.query_image_path:
                ctx.allowed_reference_paths.add(os.path.normcase(ctx.query_image_path))
            ctx.exclude_patterns = data.get("exclude_patterns")
            ctx.duplicates = list(data.get("duplicates") or [])
            ctx.total_wasted_space = int(data.get("total_wasted_space", 0))
            ctx.dashboard_stats = dict(data.get("dashboard_stats") or {"space_by_folder": {}, "space_by_type": {}})
            ctx.empty_folders = list(data.get("empty_folders") or [])
            ctx.health_issues = list(data.get("health_issues") or [])
            ctx.error = None
            ctx.progress = 1.0
            ctx.state.reset()
            ctx.state.processed_paths.update(data.get("processed_paths") or [])
            ctx.status = "Restored previous scan session"

        active_sets, total_wasted, _, active_empty = ctx.build_active_sets()
        return {
            "restored": True,
            "mode": ctx.mode,
            "folders": ctx.folders,
            "protected_folders": ctx.protected_folders,
            "exclude_patterns": ctx.exclude_patterns,
            "total_sets": len(active_sets),
            "total_wasted_space": total_wasted,
            "empty_count": len(active_empty),
        }

    @router.delete("/api/session")
    def delete_session() -> dict[str, bool]:
        last_session_file = get_last_session_file()
        try:
            if os.path.isfile(last_session_file):
                os.remove(last_session_file)
        except OSError as e:
            logger.warning("Could not delete saved session: %s", e)
            raise HTTPException(status_code=500, detail="Failed to delete saved session")
        return {"deleted": True}

    # -- Vault Management ---------------------------------------------------

    @router.get("/api/vault")
    def list_vault() -> dict[str, Any]:
        vault_dir = get_vault_dir()
        vault_data = load_vault_metadata()
        media_exts = (*SUPPORTED_IMAGE_EXTENSIONS, *SUPPORTED_VIDEO_EXTENSIONS)
        items = []
        total_bytes = 0
        for vaulted_name, info in vault_data.items():
            safe_name = os.path.basename(vaulted_name)
            vault_path = os.path.normpath(os.path.join(vault_dir, safe_name))
            exists = os.path.isfile(vault_path)
            size = int(os.path.getsize(vault_path)) if exists else 0
            total_bytes += size
            info_dict = info if isinstance(info, dict) else {}
            is_media = safe_name.lower().endswith(media_exts)
            items.append(
                {
                    "vaulted_name": safe_name,
                    "vault_path": vault_path,
                    "original_path": info_dict.get("original_path", ""),
                    "timestamp": info_dict.get("timestamp", ""),
                    "size": size,
                    "is_media": is_media,
                    "exists": exists,
                }
            )
        return {
            "items": items,
            "total_bytes": total_bytes,
            "count": len(items),
        }

    @router.post("/api/vault/empty")
    def empty_vault() -> dict[str, Any]:
        vault_dir = get_vault_dir()
        vault_metadata = get_vault_metadata_path()
        meta_basename_norm = os.path.normcase(os.path.basename(vault_metadata))
        meta_tmp_norm = os.path.normcase(f"{os.path.basename(vault_metadata)}.tmp")
        vault_files: list[str] = []
        if os.path.isdir(vault_dir):
            try:
                real_vault = os.path.realpath(vault_dir)
                for fname in sorted(os.listdir(vault_dir)):
                    fn_norm = os.path.normcase(fname)
                    if fn_norm in (meta_basename_norm, meta_tmp_norm):
                        continue
                    fpath = os.path.join(vault_dir, fname)
                    if os.path.islink(fpath):
                        continue
                    try:
                        real_f = os.path.realpath(fpath)
                        if os.path.commonpath([real_vault, real_f]) != real_vault:
                            continue
                    except (OSError, ValueError):
                        continue
                    if os.path.isfile(fpath):
                        vault_files.append(fpath)
            except OSError as e:
                logger.warning("Failed to list vault directory %s: %s", vault_dir, e)

        deleted = 0
        freed_bytes = 0
        total = len(vault_files)
        progress_cb = make_action_progress_cb("vault_empty")
        last_ts = 0.0

        for idx, fpath in enumerate(vault_files, start=1):
            try:
                fsize = os.path.getsize(fpath)
                os.remove(fpath)
                deleted += 1
                freed_bytes += int(fsize)
            except OSError as e:
                logger.warning("Failed to delete vault file %s: %s", fpath, e)
            finally:
                last_ts = emit_throttled_progress(progress_cb, idx, total, fpath, last_ts)

        try:
            save_vault_metadata({})
        except OSError as e:
            logger.error("Failed to reset vault metadata: %s", e)

        ctx.broadcast("action_complete", {"action": "vault_empty", "total": total})
        return {
            "ok": True,
            "deleted": deleted,
            "freed_bytes": freed_bytes,
        }

    @router.post("/api/vault/restore")
    def restore_vault_items(payload: VaultNamesRequest) -> dict[str, Any]:
        vault_dir = get_vault_dir()
        vault_data = load_vault_metadata()
        restored = 0
        errors: list[str] = []

        for raw_name in payload.vaulted_names:
            name = os.path.basename(raw_name)
            info = vault_data.get(name)
            if not info:
                errors.append(f"{name}: not found in vault metadata")
                continue

            src = os.path.join(vault_dir, name)
            dst = info.get("original_path", "")
            if not dst:
                errors.append(f"{name}: missing original_path")
                continue
            if not os.path.exists(src):
                errors.append(f"{name}: vaulted file missing")
                continue
            if os.path.exists(dst):
                errors.append(f"{name}: destination already exists ({dst})")
                continue

            try:
                parent = os.path.dirname(dst)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                shutil.move(src, dst)
                vault_data.pop(name, None)
                ctx.state.processed_paths.discard(dst)
                restored += 1
            except OSError as e:
                errors.append(f"{name}: {e}")

        save_vault_metadata(vault_data)
        return {"restored": restored, "errors": errors}

    @router.post("/api/vault/delete")
    def delete_vault_items(payload: VaultNamesRequest) -> dict[str, Any]:
        vault_dir = get_vault_dir()
        vault_data = load_vault_metadata()
        deleted = 0
        errors: list[str] = []

        for raw_name in payload.vaulted_names:
            name = os.path.basename(raw_name)
            if not name or name.lower() == "vault_metadata.json":
                continue
            src = os.path.join(vault_dir, name)
            try:
                if os.path.islink(src):
                    errors.append(f"{name}: symlinks are not deleted")
                    continue
                if os.path.isfile(src):
                    os.remove(src)
                if name in vault_data:
                    vault_data.pop(name, None)
                deleted += 1
            except OSError as e:
                errors.append(f"{name}: {e}")

        save_vault_metadata(vault_data)
        return {"deleted": deleted, "errors": errors}

    return router
