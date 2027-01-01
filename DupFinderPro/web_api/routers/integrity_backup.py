"""Silent Bit-Rot Integrity Watch & Offline 3-2-1 Backup Auditor routes."""

from contextlib import closing
import csv
from datetime import datetime, timezone
import json
import logging
import os
import threading
import time
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query

import backend.backup_auditor as _backup_mod
from backend.commands import CopyFilesCommand
from backend.hashing_utils import get_hash_cache
import backend.integrity_scrub as _integrity_mod
from config import APP_VERSION
from utils.helpers import win_long_path
from web_api.schemas import (
    BackupExportRequest,
    BackupSyncRequest,
    IntegrityExportRequest,
    IntegrityScrubRequest,
)

logger = logging.getLogger(__name__)


def build_integrity_backup_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    """Build the FastAPI APIRouter for `/api/integrity/*` and `/api/backup/*` endpoints."""
    require_allowed_path = deps["require_allowed_path"]
    get_exports_dir = deps["get_exports_dir"]
    router = APIRouter()

    # -- Silent Bit-Rot & Archive Integrity Watch API (v9.6.0) ----------------

    @router.post("/api/integrity/scrub")
    def start_integrity_scrub(req: IntegrityScrubRequest) -> dict[str, Any]:
        store = ctx.get_library_store()
        with ctx._integrity_lock:
            if ctx._integrity_status.get("running"):
                raise HTTPException(status_code=409, detail="Archive integrity scrub is already running")
            ctx._integrity_cancel.clear()
            ctx._integrity_status = {
                "running": True,
                "processed": 0,
                "total": 0,
                "ok": 0,
                "suspected_bitrot": 0,
                "unreadable": 0,
                "zero_byte": 0,
                "modified": 0,
                "baselined": 0,
                "error": None,
                "started_at": time.time(),
                "finished_at": 0.0,
            }

        def _on_progress(prog: dict[str, Any]) -> None:
            with ctx._integrity_lock:
                ctx._integrity_status["processed"] = int(prog.get("processed") or 0)
                ctx._integrity_status["total"] = int(prog.get("total") or 0)
                ctx._integrity_status["ok"] = int(prog.get("ok") or 0)
                ctx._integrity_status["suspected_bitrot"] = int(prog.get("suspected_bitrot") or 0)
                ctx._integrity_status["unreadable"] = int(prog.get("unreadable") or 0)
                ctx._integrity_status["zero_byte"] = int(prog.get("zero_byte") or 0)
                ctx._integrity_status["modified"] = int(prog.get("modified") or 0)
                ctx._integrity_status["baselined"] = int(prog.get("baselined") or 0)

        def _run_scrub() -> None:
            try:
                worker = _integrity_mod.IntegrityScrubWorker(store=store, hash_cache=get_hash_cache())
                summary = worker.scrub(
                    root_id=req.root_id,
                    only_unscrubbed=bool(req.only_unscrubbed),
                    max_files=req.max_files,
                    cancel_event=ctx._integrity_cancel,
                    progress_cb=_on_progress,
                )
                with ctx._integrity_lock:
                    ctx._integrity_status["running"] = False
                    ctx._integrity_status["processed"] = int(summary["processed"])
                    ctx._integrity_status["total"] = int(summary["total"])
                    ctx._integrity_status["ok"] = int(summary["ok"])
                    ctx._integrity_status["suspected_bitrot"] = int(summary["suspected_bitrot"])
                    ctx._integrity_status["unreadable"] = int(summary["unreadable"])
                    ctx._integrity_status["zero_byte"] = int(summary["zero_byte"])
                    ctx._integrity_status["modified"] = int(summary["modified"])
                    ctx._integrity_status["baselined"] = int(summary["baselined"])
                    ctx._integrity_status["finished_at"] = time.time()
            except Exception as exc:
                logger.warning("Integrity scrub error: %s", exc)
                with ctx._integrity_lock:
                    ctx._integrity_status["running"] = False
                    ctx._integrity_status["error"] = "Integrity scrub failed"
                    ctx._integrity_status["finished_at"] = time.time()

        t = threading.Thread(target=_run_scrub, daemon=True, name="dupfinder-integrity-scrub")
        with ctx._integrity_lock:
            ctx._integrity_thread = t
        t.start()
        return {"ok": True, "started": True}

    @router.get("/api/integrity/status")
    def get_integrity_status(root_id: Optional[int] = Query(default=None)) -> dict[str, Any]:
        store = ctx.get_library_store()
        with ctx._integrity_lock:
            job = dict(ctx._integrity_status)
        summary = store.get_integrity_summary(root_id=root_id, limit_issues=200)
        return {
            "ok": True,
            "job": job,
            "running": bool(job.get("running")),
            "processed": int(job.get("processed") or 0),
            "total": int(job.get("total") or 0),
            **summary,
        }

    @router.post("/api/integrity/cancel")
    def cancel_integrity_scrub() -> dict[str, Any]:
        ctx._integrity_cancel.set()
        return {"ok": True, "cancelling": True}

    @router.post("/api/integrity/export")
    def export_integrity_report(req: IntegrityExportRequest) -> dict[str, Any]:
        """Writes the Archive Integrity & Bit-Rot report directly to EXPORTS_DIR (PyWebView-safe)."""
        fmt = str(req.format or "json").strip().lower()
        if fmt not in ("csv", "json"):
            raise HTTPException(status_code=400, detail="Format must be 'csv' or 'json'")

        store = ctx.get_library_store()
        with ctx._integrity_lock:
            job = dict(ctx._integrity_status)
        summary = store.get_integrity_summary(root_id=req.root_id, limit_issues=5000)
        issues = list(summary.get("issues") or [])

        exports_dir = get_exports_dir()
        os.makedirs(exports_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(exports_dir, f"dupfinder_integrity_{timestamp}.{fmt}")

        if fmt == "csv":
            with open(win_long_path(out_path), "w", encoding="utf-8", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(["status", "filename", "size", "path"])
                if issues:
                    for it in issues:
                        writer.writerow([
                            str(it.get("status") or ""),
                            str(it.get("filename") or ""),
                            int(it.get("size") or 0),
                            str(it.get("path") or ""),
                        ])
                else:
                    verified_ok = int(summary.get("ok") or summary.get("scrubbed") or 0)
                    ts_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                    writer.writerow([
                        "ok",
                        f"ALL_VERIFIED_OK ({verified_ok} files)",
                        0,
                        f"No bit-rot or unreadable files detected ({ts_utc})",
                    ])
        else:
            payload = {
                "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "app_version": APP_VERSION,
                "job": job,
                **summary,
            }
            with open(win_long_path(out_path), "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)

        return {
            "ok": True,
            "format": fmt,
            "path": out_path,
            "issues_count": len(issues),
        }

    # -- Offline 3-2-1 Backup & Redundancy Auditor API (v9.10.0) --------------

    def _default_collect_catalog_important_paths(min_rating: int = 4) -> set[str]:
        """Read-only collection of normcase paths for picks/published/4★+ photos from connected catalogs."""
        important: set[str] = set()
        adapters: list[Any] = []
        for attr in ("lightroom_adapter", "darktable_adapter"):
            try:
                adapter = getattr(ctx, attr, None)
                if adapter is not None and adapter.is_connected():
                    adapters.append(adapter)
            except Exception:
                continue
        for adapter in adapters:
            try:
                indexed = adapter.get_indexed_paths() or []
            except Exception:
                continue
            for p in indexed:
                if not p or not isinstance(p, str):
                    continue
                try:
                    meta = adapter.lookup(p)
                except Exception:
                    continue
                if meta is None:
                    continue
                if (
                    int(getattr(meta, "pick", 0) or 0) > 0
                    or bool(getattr(meta, "is_published", False))
                    or int(getattr(meta, "rating", 0) or 0) >= int(min_rating)
                ):
                    important.add(os.path.normcase(os.path.normpath(p)))
        return important

    collect_catalog_important_paths = deps.get(
        "collect_catalog_important_paths",
        _default_collect_catalog_important_paths,
    )

    @router.get("/api/backup/audit")
    def get_backup_audit(
        scope: str = Query(default="important"),
        min_rating: int = Query(default=4, ge=1, le=5),
        root_id: Optional[int] = Query(default=None),
        include_offline: bool = Query(default=True),
        limit: int = Query(default=100, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        store = ctx.get_library_store()
        catalog_important = collect_catalog_important_paths(min_rating=min_rating)
        result = _backup_mod.audit_backup_redundancy(
            store,
            scope=scope,
            min_rating=min_rating,
            root_id=root_id,
            include_offline=include_offline,
            limit=limit,
            offset=offset,
            hash_cache=get_hash_cache(),
            catalog_important_paths=catalog_important or None,
        )
        return {"ok": True, **result}

    @router.post("/api/backup/sync-to-target")
    def start_backup_sync(req: BackupSyncRequest) -> dict[str, Any]:
        raw_target = str(req.target_dir or "").strip()
        if not raw_target or "\x00" in raw_target:
            raise HTTPException(status_code=400, detail="target_dir must be a non-empty folder path")
        target_dir = os.path.normpath(raw_target)
        if ctx.is_path_protected(target_dir):
            raise HTTPException(
                status_code=403,
                detail="Backup target folder is protected and cannot be written to",
            )

        store = ctx.get_library_store()
        candidate_paths: list[str] = []
        seen_keys: set[str] = set()

        if req.paths:
            for raw in req.paths:
                if not isinstance(raw, str) or not raw.strip():
                    continue
                p = raw.strip()
                require_allowed_path(p, allow_vault=False, allow_reference=True)
                norm = os.path.normpath(p)
                key = os.path.normcase(norm)
                if key not in seen_keys:
                    seen_keys.add(key)
                    candidate_paths.append(norm)
        elif req.scope:
            catalog_important = collect_catalog_important_paths(min_rating=req.min_rating)
            audit_res = _backup_mod.audit_backup_redundancy(
                store,
                scope=req.scope,
                min_rating=req.min_rating,
                root_id=req.root_id,
                include_offline=True,
                limit=req.max_files,
                offset=0,
                hash_cache=get_hash_cache(),
                catalog_important_paths=catalog_important or None,
            )
            for it in audit_res.get("spof_items") or []:
                p = str(it.get("canonical_path") or it.get("path") or "").strip()
                if not p:
                    continue
                norm = os.path.normpath(p)
                key = os.path.normcase(norm)
                if key not in seen_keys:
                    seen_keys.add(key)
                    candidate_paths.append(norm)
        else:
            raise HTTPException(
                status_code=400,
                detail="Provide either paths or scope for backup sync.",
            )

        online_paths: list[str] = []
        skipped_offline = 0
        for p in candidate_paths:
            if os.path.isfile(win_long_path(p)):
                online_paths.append(p)
            else:
                skipped_offline += 1

        if not online_paths:
            return {
                "ok": True,
                "started": False,
                "copied_count": 0,
                "skipped_offline": skipped_offline,
                "message": "No online files available to copy.",
            }

        if not req.allow_same_drive:
            target_serial = _backup_mod.get_windows_volume_serial(target_dir)
            target_drive = _backup_mod.resolve_physical_drive_id(target_dir, target_serial)
            roots = store.list_roots()
            root_entries: list[tuple[str, Optional[str]]] = []
            for r in roots:
                rp = str(r.get("path") or "").strip()
                if rp:
                    root_entries.append((os.path.normcase(os.path.normpath(rp)), r.get("volume_serial")))
            root_entries.sort(key=lambda x: len(x[0]), reverse=True)

            for src_p in online_paths:
                src_norm = os.path.normcase(os.path.normpath(src_p))
                src_serial: Optional[str] = None
                for r_norm, r_serial in root_entries:
                    try:
                        if os.path.commonpath([src_norm, r_norm]) == r_norm:
                            src_serial = r_serial
                            break
                    except ValueError:
                        continue
                if not src_serial:
                    src_serial = _backup_mod.get_windows_volume_serial(src_p)
                src_drive = _backup_mod.resolve_physical_drive_id(src_p, src_serial)
                if src_drive and target_drive and src_drive == target_drive:
                    raise HTTPException(
                        status_code=400,
                        detail="Backup target must be on a different physical drive than the source files.",
                    )

        with ctx._backup_sync_lock:
            if ctx._backup_sync_status.get("running"):
                raise HTTPException(status_code=409, detail="A backup sync job is already running")
            ctx._backup_sync_cancel.clear()
            ctx._backup_sync_status = {
                "running": True,
                "processed": 0,
                "total": len(online_paths),
                "copied_count": 0,
                "sidecars_copied_count": 0,
                "skipped_offline": skipped_offline,
                "target_dir": target_dir,
                "error": None,
                "cancelled": False,
            }

        with ctx.lock:
            raw_exts = ctx.settings.get("sidecar_extensions")
            sidecar_exts = tuple(raw_exts) if raw_exts is not None else None

        def _run_backup_sync() -> None:
            try:
                if ctx._backup_sync_cancel.is_set():
                    with ctx._backup_sync_lock:
                        ctx._backup_sync_status["running"] = False
                        ctx._backup_sync_status["cancelled"] = True
                    return

                cmd = CopyFilesCommand(
                    file_paths=online_paths,
                    target_dir=target_dir,
                    organize_by_date=bool(req.organize_by_date),
                    sync_xmp=bool(req.sync_sidecars),
                    sidecar_extensions=sidecar_exts,
                )
                ok = ctx.state.execute_command(cmd)
                if ok:
                    try:
                        ctx.save_session()
                    except Exception:
                        pass

                if req.register_target_root and cmd.copied_files:
                    source_to_dest: list[tuple[str, str]] = []
                    dst_idx = 0
                    copied_list = list(cmd.copied_files)
                    for src in cmd.file_paths:
                        src_stem, src_ext = os.path.splitext(os.path.basename(src))
                        src_stem_l = src_stem.lower()
                        src_ext_l = src_ext.lower()
                        for j in range(dst_idx, len(copied_list)):
                            cand = copied_list[j]
                            cand_stem, cand_ext = os.path.splitext(os.path.basename(cand))
                            if cand_ext.lower() == src_ext_l and cand_stem.lower().startswith(src_stem_l):
                                source_to_dest.append((src, cand))
                                dst_idx = j + 1
                                break
                    if source_to_dest:
                        try:
                            _backup_mod.register_backup_copies_in_library(store, target_dir, source_to_dest)
                        except Exception as reg_exc:
                            logger.warning("Failed to register backup copies in library: %s", reg_exc)

                with ctx._backup_sync_lock:
                    ctx._backup_sync_status["running"] = False
                    ctx._backup_sync_status["processed"] = len(online_paths)
                    ctx._backup_sync_status["copied_count"] = int(cmd.copied_count)
                    ctx._backup_sync_status["sidecars_copied_count"] = int(cmd.sidecars_copied_count)
                    ctx._backup_sync_status["cancelled"] = bool(ctx._backup_sync_cancel.is_set())
            except Exception as exc:
                logger.warning("Backup sync error: %s", exc)
                with ctx._backup_sync_lock:
                    ctx._backup_sync_status["running"] = False
                    ctx._backup_sync_status["error"] = f"Backup sync failed: {exc}"
                    ctx._backup_sync_status["cancelled"] = bool(ctx._backup_sync_cancel.is_set())

        t = threading.Thread(target=_run_backup_sync, daemon=True, name="dupfinder-backup-sync")
        with ctx._backup_sync_lock:
            ctx._backup_sync_thread = t
        t.start()
        return {
            "ok": True,
            "started": True,
            "total": len(online_paths),
            "skipped_offline": skipped_offline,
            "target_dir": target_dir,
        }

    @router.get("/api/backup/sync/status")
    def get_backup_sync_status() -> dict[str, Any]:
        with ctx._backup_sync_lock:
            status = dict(ctx._backup_sync_status)
        return {
            "ok": True,
            **status,
            "can_undo": ctx.state.can_undo(),
            "undo_label": ctx.state.undo_label,
        }

    @router.post("/api/backup/sync/cancel")
    def cancel_backup_sync() -> dict[str, Any]:
        ctx._backup_sync_cancel.set()
        return {"ok": True, "cancelling": True}

    @router.post("/api/backup/export")
    def export_backup_audit(req: BackupExportRequest) -> dict[str, Any]:
        """Writes the 3-2-1 Backup & Redundancy Audit report directly to EXPORTS_DIR (PyWebView-safe)."""
        fmt = str(req.format or "json").strip().lower()
        if fmt not in ("csv", "json"):
            raise HTTPException(status_code=400, detail="Format must be 'csv' or 'json'")

        store = ctx.get_library_store()
        catalog_important = collect_catalog_important_paths(min_rating=req.min_rating)
        result = _backup_mod.audit_backup_redundancy(
            store,
            scope=req.scope,
            min_rating=req.min_rating,
            root_id=req.root_id,
            include_offline=req.include_offline,
            limit=10000,
            offset=0,
            hash_cache=get_hash_cache(),
            catalog_important_paths=catalog_important or None,
        )
        spof_items = list(result.get("spof_items") or [])
        summary = dict(result.get("summary") or {})

        exports_dir = get_exports_dir()
        os.makedirs(exports_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(exports_dir, f"dupfinder_backup_audit_{timestamp}.{fmt}")

        if fmt == "csv":
            with open(win_long_path(out_path), "w", encoding="utf-8", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(["drive_key", "size", "xmp_rating", "is_winner", "reasons", "canonical_path"])
                for it in spof_items:
                    reasons = it.get("reason_badges") or it.get("reasons") or []
                    reasons_str = "; ".join(str(r) for r in reasons) if isinstance(reasons, (list, tuple)) else str(reasons)
                    writer.writerow([
                        str(it.get("drive_key") or ""),
                        int(it.get("size") or 0),
                        int(it.get("xmp_rating") or 0),
                        bool(it.get("is_winner", False)),
                        reasons_str,
                        str(it.get("canonical_path") or it.get("path") or ""),
                    ])
        else:
            payload = {
                "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "app_version": APP_VERSION,
                "scope": req.scope,
                "summary": summary,
                "spof_items": spof_items,
            }
            with open(win_long_path(out_path), "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)

        return {
            "ok": True,
            "format": fmt,
            "path": out_path,
            "spof_count": len(spof_items),
        }

    @router.post("/api/backup/sidecar-diff")
    def backup_sidecar_diff(payload: dict[str, Any]) -> dict[str, Any]:
        """Read-only Primary vs. Backup sidecar & metadata drift diff (v9.24.0)."""
        from backend.backup_auditor import audit_sidecar_drift

        p_dir = str(payload.get("primary_dir") or "").strip()
        b_dir = str(payload.get("backup_dir") or "").strip()
        if not p_dir or not b_dir or "\x00" in p_dir or "\x00" in b_dir:
            raise HTTPException(
                status_code=400, detail="Both 'primary_dir' and 'backup_dir' are required."
            )
        require_allowed_path(p_dir, allow_vault=False, allow_reference=True)
        require_allowed_path(b_dir, allow_vault=False, allow_reference=True)
        try:
            limit = max(1, min(5000, int(payload.get("limit") or 500)))
        except (TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail="Invalid 'limit' parameter.") from exc
        try:
            return audit_sidecar_drift(p_dir, b_dir, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/integrity/repair")
    def repair_bitrot_file(payload: dict[str, Any]) -> dict[str, Any]:
        """Guided, double-verified bit-rot repair from a healthy backup copy (v9.24.1)."""
        from backend.backup_auditor import repair_bitrot_from_backup

        corrupt_path = str(payload.get("corrupt_path") or "").strip()
        healthy_backup_path = str(payload.get("healthy_backup_path") or "").strip()
        expected_sha256 = str(payload.get("expected_sha256") or "").strip() or None
        dry_run = bool(payload.get("dry_run", True))
        if not corrupt_path or not healthy_backup_path or "\x00" in corrupt_path or "\x00" in healthy_backup_path:
            raise HTTPException(
                status_code=400,
                detail="Both 'corrupt_path' and 'healthy_backup_path' are required.",
            )
        require_allowed_path(corrupt_path, allow_vault=False, allow_reference=False)
        require_allowed_path(healthy_backup_path, allow_vault=False, allow_reference=True)
        if ctx.is_path_protected(corrupt_path):
            raise HTTPException(
                status_code=403,
                detail="Cannot overwrite a file inside a protected reference folder.",
            )
        try:
            res = repair_bitrot_from_backup(
                corrupt_path,
                healthy_backup_path,
                expected_sha256=expected_sha256,
                dry_run=dry_run,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Bit-rot repair failed: {exc}") from exc

        if res.get("repaired"):
            try:
                store = ctx.get_library_store()
                with store._lock, store._connection() as conn:
                    conn.execute(
                        "UPDATE media_items SET integrity_status = 'ok' WHERE canonical_path = ? COLLATE NOCASE",
                        (res["corrupt_path"],),
                    )
                    conn.commit()
                store.invalidate_facets_cache()
            except Exception as exc:
                logger.debug("Library integrity status refresh after repair skipped: %s", exc)
        return res

    @router.post("/api/backup/health-report")
    def export_archive_health_report(payload: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """Generates a self-contained Archive Health & 3-2-1 Compliance HTML report (v9.24.2)."""
        from backend.backup_auditor import (
            audit_backup_redundancy,
            audit_sidecar_drift,
            render_archive_health_report_html,
        )

        body = payload if isinstance(payload, dict) else {}
        scope = str(body.get("scope") or "important").strip().lower()
        store = ctx.get_library_store()
        integ = store.get_integrity_summary(limit_issues=250) if hasattr(store, "get_integrity_summary") else {}
        catalog_important = collect_catalog_important_paths(min_rating=4)
        backup = audit_backup_redundancy(
            store,
            scope=scope,
            hash_cache=get_hash_cache(),
            catalog_important_paths=catalog_important,
            limit=250,
        )
        sidecar_diff = None
        p_dir = str(body.get("primary_dir") or "").strip()
        b_dir = str(body.get("backup_dir") or "").strip()
        if p_dir and b_dir and os.path.isdir(p_dir) and os.path.isdir(b_dir):
            require_allowed_path(p_dir, allow_vault=False, allow_reference=True)
            require_allowed_path(b_dir, allow_vault=False, allow_reference=True)
            try:
                sidecar_diff = audit_sidecar_drift(p_dir, b_dir, limit=250)
            except ValueError:
                sidecar_diff = None

        html_doc = render_archive_health_report_html(
            integrity_summary=integ,
            backup_audit=backup,
            sidecar_diff=sidecar_diff,
            app_version=APP_VERSION,
        )
        exports_dir = get_exports_dir()
        os.makedirs(win_long_path(exports_dir), exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        fname = f"GlassBox_Archive_Health_Report_{ts}.html"
        out_path = os.path.join(exports_dir, fname)
        with open(win_long_path(out_path), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(html_doc)

        bsum = backup.get("summary") or {}
        return {
            "ok": True,
            "path": out_path,
            "filename": fname,
            "spof_count": int(bsum.get("spof_count", 0) or 0),
            "bitrot_count": int(integ.get("suspected_bitrot", 0) or 0),
        }

    return router
