"""Diagnostics, AI Models, Cache Maintenance, Ignored Sets, Profiles & Utility Actions router (v9.14.27)."""

from __future__ import annotations

import json
import logging
import os
import platform
import secrets
import sys
import time
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from backend.ai_embeddings import (
    get_ai_engine_info,
    get_gpu_acceleration_info,
    is_valid_model_name,
    list_available_models,
)
from backend.audio_utils import get_audio_backend_info
from backend.face_culling import get_face_culling_status
from backend.text_search import delete_catalog_model, download_catalog_model, get_model_catalog
from backend.video_utils import get_video_backend_info
from config import APP_NAME, APP_VERSION, SUPPORTED_RAW_EXTENSIONS
from utils.image_io import HEIC_SUPPORTED
from web_api.schemas import (
    DeleteEmptyRequest,
    DeviceSelectRequest,
    IgnoreSetRequest,
    InstanceFocusRequest,
    ModelCatalogActionRequest,
    ModelSelectRequest,
    OpenActionRequest,
    ProfileSaveRequest,
    SemanticEncoderSelectRequest,
)

logger = logging.getLogger(__name__)

_NOISY_THIRD_PARTY_LOGGERS = (
    "PIL",
    "PIL.TiffImagePlugin",
    "PIL.PngImagePlugin",
    "PIL.JpegImagePlugin",
    "urllib3",
    "httpcore",
    "httpx",
    "multipart",
    "asyncio",
)


def build_maintenance_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    """Builds the FastAPI router for Diagnostics, Models, Cache, Profiles, and Utility Actions."""
    router = APIRouter()

    require_allowed_path = deps["require_allowed_path"]
    get_app_version = deps["get_app_version"]
    get_exports_dir = deps["get_exports_dir"]
    get_vault_dir = deps["get_vault_dir"]
    get_people_db = deps["get_people_db"]
    get_profiles_dir = deps["get_profiles_dir"]
    get_raw_supported = deps["get_raw_supported"]
    get_known_onnx_models = deps["get_known_onnx_models"]
    get_third_party_licenses = deps["get_third_party_licenses"]
    get_profile_name_re = deps["get_profile_name_re"]
    sanitize_profile_name = deps["sanitize_profile_name"]
    load_vault_metadata = deps["load_vault_metadata"]
    read_recent_logs = deps["read_recent_logs"]
    redact_diagnostics_text = deps.get("redact_diagnostics_text") or (lambda s: str(s or ""))
    get_hash_cache = deps["get_hash_cache"]
    get_people_store = deps["get_people_store"]
    get_ocr_backend_info = deps["get_ocr_backend_info"]
    get_semantic_encoder_info = deps["get_semantic_encoder_info"]
    is_siglip2_ready = deps["is_siglip2_ready"]
    is_text_search_ready = deps["is_text_search_ready"]
    resolve_model_path = deps["resolve_model_path"]
    open_path_in_os = deps["open_path_in_os"]
    reveal_path_in_file_manager = deps["reveal_path_in_file_manager"]

    # -- Diagnostics & Instance Focus ---------------------------------------

    @router.get("/api/diagnostics")
    def get_diagnostics() -> dict[str, Any]:
        app_version = get_app_version()
        vault_dir = get_vault_dir()
        vid_info = get_video_backend_info()
        audio_info = get_audio_backend_info()
        with ctx.lock:
            active_model = ctx.active_ai_model
            compute_device = ctx.compute_device
        ai_info = get_ai_engine_info(model_name=active_model, compute_device=compute_device)

        avail_models = list_available_models()
        avail_by_id = {m["name"]: m for m in avail_models if isinstance(m, dict) and m.get("name")}
        installed_models: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for mid, default_label in get_known_onnx_models():
            seen_ids.add(mid)
            if mid in avail_by_id:
                info = avail_by_id[mid]
                installed_models.append(
                    {
                        "id": mid,
                        "name": str(info.get("label") or default_label),
                        "size_mb": float(info.get("size_mb", 0.0)),
                        "installed": True,
                    }
                )
            else:
                installed_models.append(
                    {
                        "id": mid,
                        "name": default_label,
                        "size_mb": 0.0,
                        "installed": False,
                    }
                )
        for mid, info in avail_by_id.items():
            if mid not in seen_ids:
                installed_models.append(
                    {
                        "id": mid,
                        "name": str(info.get("label") or mid),
                        "size_mb": float(info.get("size_mb", 0.0)),
                        "installed": True,
                    }
                )

        cache_entries = 0
        cache_db_mb = 0.0
        try:
            cache_stats = get_hash_cache().get_stats()
            cache_entries = int(cache_stats.get("entry_count", 0))
            cache_db_mb = round(int(cache_stats.get("size_bytes", 0)) / (1024 * 1024), 2)
        except Exception as e:
            logger.debug("Diagnostics cache stats unavailable: %s", e)

        vault_count = 0
        vault_bytes = 0
        try:
            vault_data = load_vault_metadata()
            vault_count = len(vault_data)
            for vaulted_name in vault_data.keys():
                safe_name = os.path.basename(str(vaulted_name))
                vpath = os.path.join(vault_dir, safe_name)
                if os.path.isfile(vpath):
                    vault_bytes += int(os.path.getsize(vpath))
        except OSError as e:
            logger.debug("Diagnostics vault stats unavailable: %s", e)

        frozen = bool(getattr(sys, "frozen", False))
        py_ver = platform.python_version()
        plat_str = platform.platform()
        active_provider = str(ai_info.get("active_provider", "CPUExecutionProvider"))
        raw_providers = ai_info.get("providers")
        available_providers = list(raw_providers) if isinstance(raw_providers, list) else []
        ai_available = bool(ai_info.get("onnx_active"))

        engines = {
            "heic": bool(HEIC_SUPPORTED),
            "raw": bool(get_raw_supported()),
            "raw_extensions": list(SUPPORTED_RAW_EXTENSIONS),
            "video": bool(vid_info.get("supported")),
            "audio": bool(audio_info.get("supported")),
            "ai_available": ai_available,
            "active_model": active_model,
            "compute_device": str(ai_info.get("compute_device", compute_device)),
            "active_provider": active_provider,
            "available_providers": available_providers,
            "installed_models": installed_models,
        }
        storage = {
            "cache_entries": cache_entries,
            "cache_db_mb": cache_db_mb,
            "vault_count": vault_count,
            "vault_bytes": vault_bytes,
        }
        licenses = [dict(item) for item in get_third_party_licenses()]
        recent_logs = read_recent_logs(40)

        vault_mb = round(vault_bytes / (1024 * 1024), 2)
        model_lines = [
            f"  - {m['id']} ({m['name']}): {'installed' if m['installed'] else 'not installed'}"
            + (f" ({m['size_mb']:.2f} MB)" if m["installed"] else "")
            for m in installed_models
        ]
        summary_lines = [
            f"{APP_NAME} v{app_version} Diagnostics",
            f"Runtime: {'Frozen EXE' if frozen else 'Source'} | Python {py_ver} | {plat_str}",
            f"Engines: HEIC={'yes' if engines['heic'] else 'no'}, RAW={'yes' if engines['raw'] else 'no'} ({len(SUPPORTED_RAW_EXTENSIONS)} exts), Video={'yes' if engines['video'] else 'no'}, Audio={'yes' if engines['audio'] else 'no'}",
            f"AI: available={'yes' if ai_available else 'no'} | model={active_model or 'none'} | device={engines['compute_device']} | provider={active_provider}",
            f"Providers: {', '.join(available_providers) if available_providers else 'none'}",
            "Models:",
            *model_lines,
            f"Storage: HashCache={cache_entries} entries ({cache_db_mb:.2f} MB) | Vault={vault_count} files ({vault_mb:.2f} MB)",
        ]
        if recent_logs:
            summary_lines.append(f"Recent Logs (last {len(recent_logs)} lines, paths redacted):")
            summary_lines.extend(f"  {line}" for line in recent_logs)
        else:
            summary_lines.append("Recent Logs: (none)")

        with ctx.lock:
            raw_client_errors = list(getattr(ctx, "client_errors", []))
            raw_api_issues = list(getattr(ctx, "api_diagnostics", []))
        recent_api_issues = [
            {
                **ai,
                "path": redact_diagnostics_text(str(ai.get("path") or "")),
            }
            for ai in raw_api_issues
        ]
        recent_client_errors = [
            {
                **ce,
                "message": redact_diagnostics_text(str(ce.get("message") or "")),
                "source": redact_diagnostics_text(str(ce.get("source") or "")),
            }
            for ce in raw_client_errors
        ]
        verbose_logging = logging.getLogger().getEffectiveLevel() <= logging.DEBUG
        if recent_api_issues:
            summary_lines.append(f"Recent API Errors / Slow Requests ({len(recent_api_issues)}):")
            for ai in recent_api_issues[-10:]:
                summary_lines.append(
                    f"  [{ai.get('ts', '')}] {ai.get('method', '')} {ai.get('path', '')} -> {ai.get('status', '')} ({ai.get('elapsed_ms', 0)} ms)"
                )
        if recent_client_errors:
            summary_lines.append(f"Recent UI Errors ({len(recent_client_errors)}):")
            for ce in recent_client_errors[-10:]:
                summary_lines.append(
                    f"  [{ce.get('kind', 'error')}] {ce.get('message', '')} ({ce.get('source', '')})"
                )

        return {
            "app_version": app_version,
            "frozen": frozen,
            "python_version": py_ver,
            "platform": plat_str,
            "verbose_logging": verbose_logging,
            "engines": engines,
            "storage": storage,
            "licenses": licenses,
            "recent_logs": [redact_diagnostics_text(ln) for ln in recent_logs],
            "recent_api_issues": recent_api_issues,
            "recent_client_errors": recent_client_errors,
            "text": redact_diagnostics_text("\n".join(summary_lines)),
        }

    @router.get("/api/about/license-text")
    def get_about_license_text(doc: str = "notices") -> dict[str, Any]:
        """Returns the full text of a strictly allowlisted local license/notice document (100% offline)."""
        import sys as _sys
        from pathlib import Path as _Path

        allowed_docs: dict[str, tuple[str, str, list[str]]] = {
            "notices": (
                "Third-Party Licenses & Compliance Notices",
                "THIRD_PARTY_LICENSES.txt",
                ["THIRD_PARTY_LICENSES.txt"],
            ),
            "mit": (
                "GlassBox Photo — MIT License",
                "LICENSE",
                ["LICENSE", "../LICENSE"],
            ),
            "gpl3": (
                "GNU General Public License v3.0",
                "GPL-3.0.txt",
                ["licenses/GPL-3.0.txt"],
            ),
            "gpl2": (
                "GNU General Public License v2.0",
                "GPL-2.0.txt",
                ["licenses/GPL-2.0.txt"],
            ),
            "lgpl3": (
                "GNU Lesser General Public License v3.0",
                "LGPL-3.0.txt",
                ["licenses/LGPL-3.0.txt"],
            ),
            "lgpl21": (
                "GNU Lesser General Public License v2.1",
                "LGPL-2.1.txt",
                ["licenses/LGPL-2.1.txt"],
            ),
            "apache2": (
                "Apache License 2.0",
                "Apache-2.0.txt",
                ["licenses/Apache-2.0.txt"],
            ),
        }
        key = str(doc or "notices").strip().lower()
        spec = allowed_docs.get(key)
        if spec is None:
            raise HTTPException(status_code=400, detail="Unknown license document.")

        title, display_name, rel_candidates = spec
        search_roots: list[_Path] = []
        if getattr(_sys, "frozen", False):
            exe_dir = _Path(_sys.executable).resolve().parent
            search_roots.append(exe_dir)
            meipass = getattr(_sys, "_MEIPASS", None)
            if meipass:
                search_roots.append(_Path(meipass))
        app_root = _Path(__file__).resolve().parents[2]
        search_roots.append(app_root)
        search_roots.append(app_root.parent)

        content: Optional[str] = None
        for root in search_roots:
            for rel in rel_candidates:
                candidate = (root / rel).resolve()
                try:
                    if candidate.is_file():
                        content = candidate.read_text(encoding="utf-8", errors="replace")
                        break
                except OSError:
                    continue
            if content is not None:
                break

        if content is None:
            raise HTTPException(status_code=404, detail=f"License file '{display_name}' not found in this installation.")

        return {
            "ok": True,
            "doc": key,
            "title": title,
            "filename": display_name,
            "content": content,
        }

    @router.post("/api/system/open-bug-report")
    def post_system_open_bug_report() -> dict[str, Any]:
        """Opens the public GlassBox Photo GitHub Bug Report template in the system browser.

        Strictly hardcoded URL: sends zero user data, zero logs, and exposes zero personal email addresses.
        """
        import webbrowser as _webbrowser

        bug_url = "https://github.com/hidavid-hub/Glassbox-photo/issues/new?template=bug_report.yml"
        try:
            _webbrowser.open(bug_url, new=2)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Could not open browser: {e}") from e
        return {"ok": True, "url": bug_url}

    @router.post("/api/diagnostics/log-level")
    def set_diagnostics_log_level(payload: dict[str, Any]) -> dict[str, Any]:
        """Toggles runtime verbose DEBUG logging for app loggers while keeping noisy third-party libraries quiet."""
        verbose = bool(payload.get("verbose", False))
        target_level = logging.DEBUG if verbose else logging.INFO
        root_logger = logging.getLogger()
        root_logger.setLevel(target_level)
        for handler in root_logger.handlers:
            handler.setLevel(target_level)
        for noisy_name in _NOISY_THIRD_PARTY_LOGGERS:
            logging.getLogger(noisy_name).setLevel(logging.WARNING)
        logger.info("Runtime log level set to %s", "DEBUG" if verbose else "INFO")
        return {
            "ok": True,
            "verbose": verbose,
            "level": "DEBUG" if verbose else "INFO",
        }

    def _build_diagnostics_export_text() -> str:
        diag = get_diagnostics()
        deep_logs = read_recent_logs(200)
        # Strip the 40-line preview tail from diag["text"] so logs are not duplicated in the bundle
        base_lines = str(diag.get("text") or "").splitlines()
        trimmed_base: list[str] = []
        skip_tail = False
        for ln in base_lines:
            if ln.startswith("Recent Logs (") or ln.startswith("Recent Logs:"):
                skip_tail = True
                continue
            if skip_tail and ln.startswith("  "):
                continue
            skip_tail = False
            trimmed_base.append(ln)
        lines = [
            *trimmed_base,
            f"Verbose Logging: {'ON (DEBUG)' if diag.get('verbose_logging') else 'OFF (INFO)'}",
            "",
            f"Full Redacted Log Tail (last {len(deep_logs)} lines):",
            *[f"  {redact_diagnostics_text(ln)}" for ln in deep_logs],
        ]
        return redact_diagnostics_text("\n".join(lines)) + "\n"

    @router.get("/api/diagnostics/export")
    def export_diagnostics_bundle() -> Response:
        """Downloads a path-redacted deep diagnostics bundle (up to 200 log lines + API/UI errors)."""
        body = _build_diagnostics_export_text()
        return Response(
            content=body.encode("utf-8"),
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="GlassBoxPhoto_diagnostics.txt"',
                "Cache-Control": "no-store",
            },
        )

    @router.post("/api/diagnostics/export")
    def save_diagnostics_bundle() -> dict[str, Any]:
        """Writes the deep diagnostics bundle directly to EXPORTS_DIR (PyWebView-safe) and returns its path."""
        exports_dir = get_exports_dir()
        os.makedirs(exports_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(exports_dir, f"glassbox_diagnostics_{timestamp}.txt")
        body = _build_diagnostics_export_text()
        try:
            with open(out_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(body)
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"Failed to write diagnostics bundle: {e}") from e
        return {
            "ok": True,
            "path": out_path,
            "size_bytes": len(body.encode("utf-8")),
        }

    @router.post("/api/diagnostics/client-error")
    def report_client_error(payload: dict[str, Any]) -> dict[str, Any]:
        """Records bounded, sanitized frontend JS runtime errors into server logs & diagnostics."""
        kind = str(payload.get("kind") or "error")[:32]
        raw_message = str(payload.get("message") or "").strip()[:1000]
        raw_source = str(payload.get("source") or "").strip()[:500]
        line = payload.get("line")
        col = payload.get("col")
        if not raw_message:
            return {"ok": True, "recorded": False}

        message = redact_diagnostics_text(raw_message)[:400]
        source = redact_diagnostics_text(raw_source)[:160]

        loc = source
        if isinstance(line, int) and line > 0:
            loc = f"{source}:{line}" + (f":{col}" if isinstance(col, int) and col > 0 else "")

        entry = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "kind": kind,
            "message": message,
            "source": loc,
        }
        with ctx.lock:
            buf = getattr(ctx, "client_errors", None)
            if not isinstance(buf, list):
                buf = []
                setattr(ctx, "client_errors", buf)
            buf.append(entry)
            if len(buf) > 25:
                del buf[:-25]

        logger.warning("[WebUI %s] %s (%s)", kind, message, loc or "unknown")
        return {"ok": True, "recorded": True}

    @router.post("/api/instance/focus")
    def focus_instance(payload: InstanceFocusRequest) -> dict[str, Any]:
        if ctx.is_closing():
            raise HTTPException(status_code=503, detail="Instance is shutting down")
        if (
            not ctx.instance_token
            or not payload.token
            or not secrets.compare_digest(payload.token, ctx.instance_token)
        ):
            raise HTTPException(status_code=403, detail="Invalid instance token")

        valid_folders: list[str] = []
        seen: set[str] = set()
        for raw_folder in payload.folders:
            if not isinstance(raw_folder, str) or not raw_folder.strip():
                continue
            cleaned = raw_folder.strip().strip('"').strip("'")
            if not cleaned:
                continue
            norm = os.path.normpath(os.path.abspath(cleaned))
            if os.path.isdir(norm) and norm not in seen:
                seen.add(norm)
                valid_folders.append(norm)

        if valid_folders:
            with ctx.lock:
                existing = set(ctx.initial_folders)
                for folder in valid_folders:
                    if folder not in existing:
                        ctx.initial_folders.append(folder)
                        existing.add(folder)

        ctx.broadcast("external_folders", {"folders": valid_folders})

        valid_reverse_image: Optional[str] = None
        if isinstance(payload.reverse_image, str) and payload.reverse_image.strip():
            cleaned_rev = payload.reverse_image.strip().strip('"').strip("'")
            if cleaned_rev:
                norm_rev = os.path.normpath(os.path.abspath(cleaned_rev))
                if os.path.isfile(norm_rev):
                    valid_reverse_image = norm_rev
                    with ctx.lock:
                        ctx.initial_reverse_image = norm_rev
                        ctx.allowed_reference_paths.add(os.path.normcase(norm_rev))
                    ctx.broadcast("external_reverse_image", {"path": norm_rev})

        win = ctx.webview_window
        focused = False
        if win is not None:
            for method_name in ("restore", "show"):
                fn = getattr(win, method_name, None)
                if callable(fn):
                    try:
                        fn()
                        focused = True
                    except Exception as e:
                        logger.debug("webview_window.%s() failed: %s", method_name, e)

        return {
            "ok": True,
            "focused": focused,
            "added": len(valid_folders),
            "reverse_image": valid_reverse_image,
        }

    # -- AI Model Management ------------------------------------------------

    @router.get("/api/models")
    def get_models() -> dict[str, Any]:
        with ctx.lock:
            active_model = ctx.active_ai_model
            compute_device = ctx.compute_device
        info = get_ai_engine_info(model_name=active_model, compute_device=compute_device)
        gpu_info = get_gpu_acceleration_info()
        return {
            "active_model": active_model,
            "models": list_available_models(),
            "providers": info.get("providers", ["numpy"]),
            "compute_device": info.get("compute_device", compute_device),
            "gpu_available": bool(info.get("gpu_available", False)),
            "active_provider": info.get("active_provider", "CPUExecutionProvider"),
            "directml_available": bool(gpu_info["directml_available"]),
            "gpu_hint": str(gpu_info["gpu_hint"]),
            "gpu_info": gpu_info,
        }

    @router.post("/api/models/select")
    def select_model(payload: ModelSelectRequest) -> dict[str, Any]:
        candidate = payload.model_name.strip() if isinstance(payload.model_name, str) else ""
        if not is_valid_model_name(candidate):
            raise HTTPException(
                status_code=400,
                detail="Invalid model_name: must be a plain .onnx filename without path separators.",
            )
        resolved = resolve_model_path(candidate)
        if not resolved:
            raise HTTPException(status_code=404, detail="Model file not found in models directory.")
        selected_name = os.path.basename(resolved)
        with ctx.lock:
            ctx.active_ai_model = selected_name
            ctx.settings["active_ai_model"] = selected_name
            compute_device = ctx.compute_device
        ctx._save_settings()
        return {
            "ok": True,
            "active_model": selected_name,
            "ai_backend": get_ai_engine_info(model_name=selected_name, compute_device=compute_device),
        }

    @router.post("/api/models/device")
    def select_compute_device(payload: DeviceSelectRequest) -> dict[str, Any]:
        candidate = payload.device.strip().lower() if isinstance(payload.device, str) else ""
        if candidate not in ("auto", "cpu"):
            raise HTTPException(
                status_code=400,
                detail="Invalid device: must be 'auto' or 'cpu'.",
            )
        with ctx.lock:
            ctx.compute_device = candidate
            ctx.settings["compute_device"] = candidate
            active_model = ctx.active_ai_model
        ctx._save_settings()
        info = get_ai_engine_info(model_name=active_model, compute_device=candidate)
        return {
            "ok": True,
            "compute_device": info.get("compute_device", candidate),
            "active_provider": info.get("active_provider", "CPUExecutionProvider"),
            "gpu_available": bool(info.get("gpu_available", False)),
            "ai_backend": info,
        }

    @router.get("/api/models/catalog")
    def list_model_catalog() -> dict[str, Any]:
        with ctx.lock:
            pref_sem = str(ctx.settings.get("semantic_encoder") or "auto")
        return {
            "models": get_model_catalog(),
            "ocr": get_ocr_backend_info(),
            "semantic": get_semantic_encoder_info(pref_sem),
            "gpu_info": get_gpu_acceleration_info(),
        }

    @router.post("/api/models/semantic-encoder")
    def select_semantic_encoder(req: SemanticEncoderSelectRequest) -> dict[str, Any]:
        enc = str(req.encoder or "").strip().lower()
        if enc not in ("auto", "clip", "siglip2"):
            raise HTTPException(
                status_code=400,
                detail="encoder must be one of 'auto', 'clip', or 'siglip2'",
            )
        if enc == "siglip2" and not is_siglip2_ready():
            raise HTTPException(
                status_code=400,
                detail="SigLIP 2 multilingual pack is not installed. Download it in Model Manager first.",
            )
        with ctx.lock:
            ctx.settings["semantic_encoder"] = enc
        ctx._save_settings()
        return {"ok": True, **get_semantic_encoder_info(enc)}

    @router.post("/api/models/download")
    def download_model(payload: ModelCatalogActionRequest) -> dict[str, Any]:
        model_id = payload.model_id.strip() if isinstance(payload.model_id, str) else ""
        if not model_id:
            raise HTTPException(status_code=400, detail="model_id is required.")

        catalog_by_id = {m["id"]: m for m in get_model_catalog()}
        entry = catalog_by_id.get(model_id)
        if entry is None:
            raise HTTPException(status_code=400, detail=f"Unknown model_id: {model_id}")
        if not entry.get("downloadable"):
            raise HTTPException(
                status_code=400,
                detail=f"Model '{model_id}' is not currently downloadable.",
            )

        action_label = f"model_download:{model_id}"
        total_files = max(1, len(entry.get("files") or []))

        def _on_dl_progress(done: int, total: int, filename: str) -> None:
            ctx.broadcast(
                "action_progress",
                {
                    "action": action_label,
                    "model_id": model_id,
                    "done": done,
                    "total": total,
                    "pct": round(done / max(1, total) * 100.0, 1),
                    "file": filename,
                },
            )

        try:
            result = download_catalog_model(model_id, progress_cb=_on_dl_progress)
        except ValueError as e:
            ctx.broadcast(
                "action_complete",
                {"action": action_label, "model_id": model_id, "total": total_files, "ok": False},
            )
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            logger.error("Model download failed for %s: %s", model_id, e, exc_info=True)
            ctx.broadcast(
                "action_complete",
                {"action": action_label, "model_id": model_id, "total": total_files, "ok": False},
            )
            raise HTTPException(status_code=502, detail=f"Model download failed: {e}")

        with ctx.lock:
            if not ctx.active_ai_model:
                resolved = resolve_model_path(None)
                if resolved:
                    ctx.active_ai_model = os.path.basename(resolved)
                    ctx.settings["active_ai_model"] = ctx.active_ai_model

        ctx.broadcast(
            "action_complete",
            {"action": action_label, "model_id": model_id, "total": total_files, "ok": True},
        )
        return {
            "ok": True,
            "model_id": model_id,
            "files": result.get("files", []),
            "models": get_model_catalog(),
            "text_encoder_ready": is_text_search_ready(),
            "face_culling_ready": bool(get_face_culling_status()["ready"]),
        }

    @router.post("/api/models/delete")
    def delete_model(payload: ModelCatalogActionRequest) -> dict[str, Any]:
        model_id = payload.model_id.strip() if isinstance(payload.model_id, str) else ""
        if not model_id:
            raise HTTPException(status_code=400, detail="model_id is required.")

        try:
            result = delete_catalog_model(model_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except OSError as e:
            logger.error("Failed to delete model %s: %s", model_id, e)
            raise HTTPException(status_code=500, detail=f"Failed to delete model: {e}")

        deleted_set = {f.lower() for f in result.get("deleted_files", [])}
        updated_active = False
        with ctx.lock:
            if ctx.active_ai_model and ctx.active_ai_model.lower() in deleted_set:
                fallback = resolve_model_path(None)
                ctx.active_ai_model = os.path.basename(fallback) if fallback else None
                ctx.settings["active_ai_model"] = ctx.active_ai_model
                updated_active = True
        if updated_active:
            ctx._save_settings()

        return {
            "ok": True,
            "model_id": model_id,
            "deleted_files": result.get("deleted_files", []),
            "models": get_model_catalog(),
            "text_encoder_ready": is_text_search_ready(),
            "face_culling_ready": bool(get_face_culling_status()["ready"]),
        }

    # -- Hash Cache & Offline Thumb Cache Maintenance -----------------------

    @router.get("/api/cache/stats")
    def get_cache_stats() -> dict[str, Any]:
        return get_hash_cache().get_stats()

    @router.post("/api/cache/prune")
    def prune_cache() -> dict[str, Any]:
        return get_hash_cache().prune_missing()

    @router.post("/api/cache/clear")
    def clear_cache() -> dict[str, Any]:
        return get_hash_cache().clear()

    @router.post("/api/cache/compact")
    def compact_cache() -> dict[str, Any]:
        hc_res = get_hash_cache().compact_and_check()
        lib_res: dict[str, Any] = {"ok": True, "integrity": "skipped", "reclaimed_bytes": 0}
        try:
            lib_res = ctx.get_library_store().compact_and_check()
        except Exception as e:
            logger.debug("Library DB compact skipped: %s", e)
            lib_res = {"ok": False, "integrity": "error", "reclaimed_bytes": 0}

        ppl_res: dict[str, Any] = {"ok": True, "integrity": "skipped", "reclaimed_bytes": 0}
        try:
            people_db = get_people_db()
            if people_db and os.path.isfile(people_db):
                ppl_res = get_people_store(people_db).compact_and_check()
        except Exception as e:
            logger.debug("People DB compact skipped: %s", e)
            ppl_res = {"ok": False, "integrity": "error", "reclaimed_bytes": 0}

        total_reclaimed = (
            int(hc_res.get("reclaimed_bytes", 0))
            + int(lib_res.get("reclaimed_bytes", 0))
            + int(ppl_res.get("reclaimed_bytes", 0))
        )
        return {
            **hc_res,
            "databases": {
                "hash_cache": hc_res,
                "library": lib_res,
                "people": ppl_res,
            },
            "total_reclaimed_bytes": total_reclaimed,
        }

    @router.get("/api/cache/offline-thumbs/stats")
    def get_offline_thumb_cache_stats() -> dict[str, Any]:
        return {"ok": True, **ctx.offline_thumb_cache.get_stats()}

    @router.post("/api/cache/offline-thumbs/clear")
    def clear_offline_thumb_cache() -> dict[str, Any]:
        cleared = ctx.offline_thumb_cache.clear()
        return {"ok": True, **cleared, **ctx.offline_thumb_cache.get_stats()}

    # -- Ignored Sets Whitelist ---------------------------------------------

    @router.post("/api/sets/ignore")
    def ignore_set(payload: IgnoreSetRequest) -> dict[str, Any]:
        paths = [p for p in payload.paths if isinstance(p, str) and p.strip()]
        if not paths:
            raise HTTPException(status_code=400, detail="At least one path is required.")
        for p in paths:
            require_allowed_path(p, allow_vault=False)
        cache = get_hash_cache()
        cache.add_ignored_set(paths)
        return {"ok": True, "ignored_count": cache.get_ignored_count()}

    @router.get("/api/sets/ignored/stats")
    def get_ignored_sets_stats() -> dict[str, int]:
        return {"ignored_count": get_hash_cache().get_ignored_count()}

    @router.delete("/api/sets/ignored")
    def clear_ignored_sets() -> dict[str, Any]:
        removed = get_hash_cache().clear_ignored_sets()
        return {"ok": True, "removed": removed}

    # -- Scan Profiles CRUD -------------------------------------------------

    @router.get("/api/profiles")
    def list_profiles() -> dict[str, list[dict[str, Any]]]:
        profiles_dir = get_profiles_dir()
        profile_name_re = get_profile_name_re()
        profiles: list[dict[str, Any]] = []
        if os.path.isdir(profiles_dir):
            for fname in sorted(os.listdir(profiles_dir)):
                if not fname.endswith(".json"):
                    continue
                stem = fname[:-5]
                if not profile_name_re.fullmatch(stem):
                    continue
                fpath = os.path.join(profiles_dir, fname)
                try:
                    with open(fpath, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, dict):
                        data.setdefault("name", stem)
                        data.setdefault("protected_folders", [])
                        data.setdefault("burst_mode", False)
                        profiles.append(data)
                except (OSError, json.JSONDecodeError) as e:
                    logger.warning("Skipping invalid profile %s: %s", fname, e)
        return {"profiles": profiles}

    @router.post("/api/profiles")
    def save_profile(payload: ProfileSaveRequest) -> dict[str, Any]:
        profiles_dir = get_profiles_dir()
        safe_name = sanitize_profile_name(payload.name)
        os.makedirs(profiles_dir, exist_ok=True)
        profile_data = {
            "name": safe_name,
            "folders": [os.path.normpath(f.strip()) for f in payload.folders if f and f.strip()],
            "protected_folders": [
                os.path.normpath(f.strip()) for f in payload.protected_folders if f and f.strip()
            ],
            "mode": payload.mode if payload.mode in ("exact", "similar", "empty", "videos", "audio") else "exact",
            "exact_algo": payload.exact_algo,
            "similar_algo": payload.similar_algo,
            "threshold": max(0, min(20, int(payload.threshold))),
            "exclude_patterns": payload.exclude_patterns or "",
            "burst_mode": bool(payload.burst_mode),
        }
        target_path = os.path.join(profiles_dir, f"{safe_name}.json")
        tmp_path = f"{target_path}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(profile_data, f, indent=2)
            os.replace(tmp_path, target_path)
        except OSError as e:
            logger.error("Failed to save profile %s: %s", safe_name, e)
            raise HTTPException(status_code=500, detail="Failed to save profile")
        return {"ok": True, "profile": profile_data}

    @router.delete("/api/profiles/{name}")
    def delete_profile(name: str) -> dict[str, Any]:
        profiles_dir = get_profiles_dir()
        safe_name = sanitize_profile_name(name)
        target_path = os.path.join(profiles_dir, f"{safe_name}.json")
        if not os.path.isfile(target_path):
            raise HTTPException(status_code=404, detail="Profile not found")
        try:
            os.remove(target_path)
        except OSError as e:
            logger.error("Failed to delete profile %s: %s", safe_name, e)
            raise HTTPException(status_code=500, detail="Failed to delete profile")
        return {"ok": True, "deleted": safe_name}

    # -- Utility File Actions -----------------------------------------------

    @router.post("/api/actions/open")
    def open_path(payload: OpenActionRequest) -> dict[str, bool]:
        require_allowed_path(payload.path, allow_vault=True, allow_reference=True, allow_exports=True)
        if not payload.path or not os.path.exists(payload.path):
            raise HTTPException(status_code=404, detail="Path does not exist")

        norm = os.path.normpath(payload.path)
        opened = (
            reveal_path_in_file_manager(norm)
            if payload.target == "folder"
            else open_path_in_os(norm)
        )
        if not opened:
            logger.error("Failed to open path %s (target=%s)", norm, payload.target)
            raise HTTPException(status_code=500, detail="Could not open path")
        return {"ok": True}

    @router.post("/api/actions/delete_empty")
    def delete_empty_folders(payload: DeleteEmptyRequest) -> dict[str, int]:
        for folder in payload.paths:
            require_allowed_path(folder, allow_vault=False)
            if ctx.is_path_protected(folder):
                raise HTTPException(
                    status_code=403,
                    detail="Cannot modify file inside a protected reference folder",
                )
        deleted = 0
        for folder in payload.paths:
            try:
                if os.path.isdir(folder) and not os.listdir(folder):
                    os.rmdir(folder)
                    ctx.state.processed_paths.add(folder)
                    deleted += 1
            except OSError as e:
                logger.warning("Could not delete empty folder %s: %s", folder, e)
        with ctx.lock:
            ctx.empty_folders = [p for p in ctx.empty_folders if p not in ctx.state.processed_paths]
        if deleted > 0:
            ctx.save_session()
        return {"deleted": deleted}

    @router.get("/api/system/upgrade-backups")
    def get_upgrade_backups() -> dict[str, Any]:
        from backend.upgrade_safety import list_upgrade_snapshots
        from config import APP_DIR

        snaps = list_upgrade_snapshots(APP_DIR)
        return {
            "ok": True,
            "app_dir": APP_DIR,
            "count": len(snaps),
            "snapshots": snaps,
        }

    # -- Stable /api/v1 Contract Metadata & Opt-In Local Hooks (v9.30.1) ----

    @router.get("/api/v1/schema/meta")
    def get_api_v1_schema_meta() -> dict[str, Any]:
        from backend.local_hooks import HOOK_EVENTS

        return {
            "ok": True,
            "api_version": "1.0",
            "app_name": APP_NAME,
            "app_version": APP_VERSION,
            "frozen_contracts": [
                "GET /api/v1/schema/meta",
                "GET /api/v1/hooks",
                "POST /api/v1/hooks",
                "DELETE /api/v1/hooks/{hook_id}",
                "POST /api/v1/hooks/test",
                "GET /api/library/trips",
                "POST /api/library/trips/preview-story",
                "POST /api/library/trips/export-story",
                "GET /api/library/optical-lab-v2",
                "POST /api/export/privacy-batch",
                "POST /api/export/print-check",
                "GET /api/export/presets",
            ],
            "hook_events": list(HOOK_EVENTS),
            "cli_entrypoint": "glassbox_cli.py",
        }

    @router.get("/api/v1/hooks")
    def list_local_hooks() -> dict[str, Any]:
        from backend.local_hooks import HOOK_EVENTS, get_hook_manager

        mgr = get_hook_manager()
        return {
            "ok": True,
            "events": list(HOOK_EVENTS),
            "hooks": mgr.list_hooks(),
            "history": mgr.list_history(),
        }

    @router.post("/api/v1/hooks")
    def register_local_hook(payload: dict[str, Any]) -> dict[str, Any]:
        from backend.local_hooks import get_hook_manager

        mgr = get_hook_manager()
        try:
            hook = mgr.register_hook(
                event=str(payload.get("event") or ""),
                kind=str(payload.get("kind") or ""),
                target=str(payload.get("target") or ""),
                enabled=bool(payload.get("enabled", True)),
                timeout_sec=float(payload.get("timeout_sec") or 5.0),
                label=str(payload.get("label") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "hook": hook}

    @router.delete("/api/v1/hooks/{hook_id}")
    def delete_local_hook(hook_id: str) -> dict[str, Any]:
        from backend.local_hooks import get_hook_manager

        mgr = get_hook_manager()
        removed = mgr.remove_hook(hook_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Hook not found.")
        return {"ok": True, "removed": True, "hook_id": hook_id}

    @router.post("/api/v1/hooks/test")
    def test_local_hooks(payload: dict[str, Any]) -> dict[str, Any]:
        from backend.local_hooks import get_hook_manager

        event = str(payload.get("event") or "library.sync.completed").strip()
        mgr = get_hook_manager()
        try:
            results = mgr.dispatch_sync(event, {"source": "api_v1_test", "test": True})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "event": event, "results": results}

    return router
