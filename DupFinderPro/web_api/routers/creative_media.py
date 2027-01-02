"""Creative media, offline OCR, map, video, jobs, reverse face, personal taste,
photobook sequencer, and time-travel FastAPI router for GlassBox Photo.
"""

from __future__ import annotations

import base64
from collections import defaultdict
from datetime import datetime
from io import BytesIO
import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from PIL import Image

from backend.face_culling import FACE_CACHE_ALGO
from backend.face_identity import get_people_store, reverse_search_faces_from_image
from backend.hashing_utils import get_hash_cache
from backend.ocr_engine import (
    OCR_PACKAGES_DIR,
    ensure_ocr_packages_on_path,
    extract_text_batch,
    extract_text_for_photo,
    get_ocr_backend_info,
    group_similar_documents,
    set_preferred_ocr_engine,
)
from backend.text_search import get_semantic_encoder_info
from backend.video_search import grab_video_frame_as_jpg, index_video_scenes_batch
from config import (
    APP_DIR,
    APP_SLUG,
    APP_VERSION,
    MODELS_DIR,
    PEOPLE_DB,
    SUPPORTED_IMAGE_EXTENSIONS,
)
from utils.helpers import win_long_path
from utils.image_io import open_image_header_safe, open_image_safe
from web_api.schemas import (
    GalleryExportRequest,
    MapSettingsRequest,
    OcrBatchRequest,
    OcrDocDedupRequest,
    OcrEngineSelectRequest,
    OcrExtractRequest,
    PeopleRebuildPrototypesRequest,
    PhotobookPrintCheckRequest,
    PhotobookSequenceRequest,
    ReverseFaceSavePersonRequest,
    ReverseFaceSearchRequest,
    TasteTrainRequest,
    VideoGrabFrameRequest,
    VideoSceneIndexRequest,
)

from collections import OrderedDict

logger = logging.getLogger(__name__)

_MAP_TILE_MEM_MAX = 256
_MAP_TILE_MEM_LOCK = threading.Lock()
_MAP_TILE_MEM_CACHE: OrderedDict[tuple[str, int, int, int], bytes] = OrderedDict()
_MAP_TILE_INFLIGHT: dict[tuple[str, int, int, int], threading.Event] = {}
_MAP_TILE_PRUNE_LOCK = threading.Lock()
_MAP_TILE_LAST_PRUNE_TS = 0.0
_MAP_TILE_HTTP_LOCK = threading.Lock()
_MAP_TILE_HTTP_CLIENT: Any = None


def _get_map_tile_http_client(user_agent: str) -> Any:
    """Returns a shared keep-alive httpx.Client for fast concurrent map tile fetches."""
    global _MAP_TILE_HTTP_CLIENT
    with _MAP_TILE_HTTP_LOCK:
        if _MAP_TILE_HTTP_CLIENT is not None:
            return _MAP_TILE_HTTP_CLIENT
        try:
            import httpx as _httpx

            logging.getLogger("httpx").setLevel(logging.WARNING)
            logging.getLogger("httpcore").setLevel(logging.WARNING)
            _MAP_TILE_HTTP_CLIENT = _httpx.Client(
                timeout=_httpx.Timeout(6.0, connect=3.5),
                limits=_httpx.Limits(max_connections=16, max_keepalive_connections=12),
                headers={"User-Agent": user_agent},
                follow_redirects=True,
            )
            return _MAP_TILE_HTTP_CLIENT
        except Exception:
            return None


def _map_tile_mem_get(key: tuple[str, int, int, int]) -> Optional[bytes]:
    with _MAP_TILE_MEM_LOCK:
        data = _MAP_TILE_MEM_CACHE.get(key)
        if data is not None:
            _MAP_TILE_MEM_CACHE.move_to_end(key)
        return data


def _map_tile_mem_put(key: tuple[str, int, int, int], data: bytes) -> None:
    if not data:
        return
    with _MAP_TILE_MEM_LOCK:
        _MAP_TILE_MEM_CACHE[key] = data
        _MAP_TILE_MEM_CACHE.move_to_end(key)
        while len(_MAP_TILE_MEM_CACHE) > _MAP_TILE_MEM_MAX:
            _MAP_TILE_MEM_CACHE.popitem(last=False)


def _schedule_map_tile_prune(cache_root: str, min_interval_s: float = 120.0) -> None:
    """Runs cache pruning asynchronously at most once per `min_interval_s`."""
    global _MAP_TILE_LAST_PRUNE_TS
    now = time.monotonic()
    with _MAP_TILE_PRUNE_LOCK:
        if now - _MAP_TILE_LAST_PRUNE_TS < min_interval_s:
            return
        _MAP_TILE_LAST_PRUNE_TS = now
    threading.Thread(
        target=_prune_map_tile_cache,
        args=(cache_root,),
        daemon=True,
        name="map-tile-prune",
    ).start()


def _prune_map_tile_cache(cache_root: str, max_bytes: int = 64 * 1024 * 1024) -> None:
    """Evicts oldest cached map tiles when total cache size exceeds `max_bytes`."""
    try:
        if not os.path.isdir(cache_root):
            return
        files: list[tuple[float, int, str]] = []
        total = 0
        for root_dir, _, fnames in os.walk(cache_root):
            for fn in fnames:
                if not fn.endswith(".png"):
                    continue
                fp = os.path.join(root_dir, fn)
                try:
                    st = os.stat(fp)
                    files.append((float(st.st_mtime), int(st.st_size), fp))
                    total += int(st.st_size)
                except OSError:
                    continue
        if total <= max_bytes:
            return
        files.sort(key=lambda item: item[0])
        target = int(max_bytes * 0.85)
        for _, sz, fp in files:
            if total <= target:
                break
            try:
                os.remove(fp)
                total -= sz
            except OSError:
                continue
    except Exception as e:
        logger.debug("Map tile cache prune skipped: %s", e)


def _collect_catalog_taste_signals(ctx: Any, store: Any) -> dict[str, dict[str, Any]]:
    """Collects read-only catalog ratings/picks from connected Lightroom or darktable adapters."""
    catalog_signals: dict[str, dict[str, Any]] = {}
    connected_adapters: list[Any] = []
    try:
        if ctx.lightroom_adapter.is_connected():
            connected_adapters.append(ctx.lightroom_adapter)
    except Exception:
        pass
    try:
        if ctx.darktable_adapter.is_connected():
            connected_adapters.append(ctx.darktable_adapter)
    except Exception:
        pass

    if not connected_adapters:
        return catalog_signals

    for item in store.list_all_items_for_taste():
        cpath = str(item.get("canonical_path") or "")
        if not cpath:
            continue
        for adapter in connected_adapters:
            try:
                cmeta = adapter.lookup(cpath)
            except Exception:
                cmeta = None
            if cmeta is not None:
                nk = os.path.normcase(os.path.normpath(cpath))
                catalog_signals[nk] = {
                    "rating": int(getattr(cmeta, "rating", 0) or 0),
                    "pick": int(getattr(cmeta, "pick", 0) or 0),
                    "rejected": bool(getattr(cmeta, "rejected", False)),
                    "is_published": bool(getattr(cmeta, "is_published", False)),
                }
                break
    return catalog_signals


def build_creative_media_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    """Builds the APIRouter for OCR, Map, Video, Jobs, Reverse Face, Taste, Photobook, and Time Travel."""
    router = APIRouter()

    def _default_require_allowed_path(
        path: str,
        allow_vault: bool = True,
        allow_reference: bool = False,
    ) -> None:
        if not ctx.is_path_allowed(path, allow_vault=allow_vault, allow_reference=allow_reference):
            raise HTTPException(
                status_code=403,
                detail="Access denied: path outside allowed scope",
            )

    def _get_str_dep(getter_key: str, default: str) -> str:
        getter = deps.get(getter_key)
        if callable(getter):
            return str(getter())
        return default

    def _get_fn(key: str, fallback: Callable[..., Any]) -> Callable[..., Any]:
        fn = deps.get(key)
        return fn if callable(fn) else fallback

    require_allowed_path: Callable[..., None] = _get_fn(
        "require_allowed_path",
        _default_require_allowed_path,
    )

    def _get_app_dir() -> str:
        return _get_str_dep("get_app_dir", APP_DIR)

    def _get_exports_dir() -> str:
        return _get_str_dep("get_exports_dir", os.path.join(_get_app_dir(), "exports"))

    def _get_models_dir() -> str:
        return _get_str_dep("get_models_dir", MODELS_DIR)

    def _get_people_db() -> str:
        return _get_str_dep("get_people_db", PEOPLE_DB)

    def _get_ocr_packages_dir() -> str:
        return _get_str_dep("get_ocr_packages_dir", OCR_PACKAGES_DIR)

    def _get_app_version() -> str:
        return _get_str_dep("get_app_version", APP_VERSION)

    def _get_offline_map_geojson_path() -> Optional[str]:
        cand = os.path.join(_get_models_dir(), "world_countries_110m.geojson")
        return cand if os.path.isfile(cand) else None

    def _resolve_taste_model_id(
        requested_model_id: Optional[str] = None,
        *,
        prefer_trained: bool = False,
    ) -> str:
        override = deps.get("resolve_taste_model_id")
        if callable(override):
            return str(override(requested_model_id))
        if isinstance(requested_model_id, str) and requested_model_id.strip():
            return requested_model_id.strip()
        with ctx.lock:
            pref = str(ctx.settings.get("semantic_encoder", "auto") or "auto")
        info = _get_fn("get_semantic_encoder_info", get_semantic_encoder_info)(
            pref,
            models_dir=_get_models_dir(),
        )
        preferred = str(info.get("active_model_id") or "clip-vit-b32")

        probe_order: list[str] = []
        for m_id in (preferred, "siglip2-base-multilingual", "clip-vit-b32", "mobilenetv2-12"):
            if m_id and m_id not in probe_order:
                probe_order.append(m_id)

        try:
            store = ctx.get_library_store()
            item_id_set = {int(it["id"]) for it in store.list_all_items_for_taste() if it.get("id") is not None}
            best_model = preferred
            best_cov = -1
            for idx_pos, m_id in enumerate(probe_order):
                f_ids, f_mat = store.get_vector_index(m_id).load_all()
                if f_mat.ndim != 2 or f_mat.shape[0] == 0 or not f_ids:
                    continue
                cov = sum(1 for mid in f_ids if int(mid) in item_id_set) if item_id_set else len(f_ids)
                if cov > best_cov:
                    best_cov = cov
                    best_model = m_id
                if idx_pos == 0 and item_id_set and cov >= len(item_id_set):
                    break

            if prefer_trained:
                from backend.personal_taste import get_personal_taste_status

                app_dir = _get_app_dir()
                if best_cov > 0 and get_personal_taste_status(model_id=best_model, app_dir=app_dir).get("trained"):
                    return best_model
                for m_id in probe_order:
                    if get_personal_taste_status(model_id=m_id, app_dir=app_dir).get("trained"):
                        return m_id
            if best_cov > 0:
                return best_model
        except Exception:
            pass
        return preferred

    def _resolve_photobook_items(
        paths: list[str],
        collection_id: Optional[int],
    ) -> list[dict[str, Any]]:
        store = ctx.get_library_store()
        lib_meta_by_norm: dict[str, dict[str, Any]] = {}
        raw_paths: list[str] = []

        if paths:
            raw_paths = [str(p).strip() for p in paths if isinstance(p, str) and p.strip()]
        elif collection_id is not None:
            q_res = store.query_items(collection_id=int(collection_id), limit=300)
            for it in q_res.get("items") or []:
                p = str(it.get("path") or it.get("canonical_path") or "").strip()
                if p:
                    raw_paths.append(p)
                    lib_meta_by_norm[os.path.normcase(os.path.normpath(os.path.abspath(p)))] = it

        if not raw_paths:
            return []

        # Strictly validate EVERY path (403 on out-of-scope!)
        dedup_paths: list[str] = []
        seen: set[str] = set()
        for p in raw_paths[:300]:
            require_allowed_path(p, allow_vault=False, allow_reference=True)
            nk = os.path.normcase(os.path.normpath(os.path.abspath(p)))
            if nk not in seen:
                seen.add(nk)
                dedup_paths.append(p)

        # Hydrate metadata from LibraryStore for directly passed paths
        if paths and dedup_paths:
            try:
                all_lib = store.query_items(limit=500).get("items") or []
                for it in all_lib:
                    cp = str(it.get("path") or it.get("canonical_path") or "")
                    if cp:
                        lib_meta_by_norm.setdefault(
                            os.path.normcase(os.path.normpath(os.path.abspath(cp))),
                            it,
                        )
            except Exception:
                pass

        items_out: list[dict[str, Any]] = []
        for p in dedup_paths:
            nk = os.path.normcase(os.path.normpath(os.path.abspath(p)))
            lib_it = lib_meta_by_norm.get(nk)
            if lib_it is not None:
                items_out.append(
                    {
                        "path": p,
                        "filename": str(lib_it.get("filename") or os.path.basename(p)),
                        "width": int(lib_it.get("width") or 0),
                        "height": int(lib_it.get("height") or 0),
                        "exif_ts": lib_it.get("exif_ts"),
                        "mtime": float(lib_it.get("mtime") or 0.0),
                        "size": int(lib_it.get("size") or 0),
                        "focal_35mm": lib_it.get("focal_35mm"),
                        "exposure_status": str(lib_it.get("exposure_status") or ""),
                    }
                )
            else:
                size = 0
                mtime = 0.0
                mtime_ns = 0
                w = 0
                h = 0
                lp = win_long_path(p)
                try:
                    st = os.stat(lp)
                    size = int(st.st_size)
                    mtime = float(st.st_mtime)
                    mtime_ns = int(st.st_mtime_ns)
                except OSError:
                    pass
                try:
                    with open_image_header_safe(lp) as im:
                        w, h = im.size
                except Exception:
                    pass
                items_out.append(
                    {
                        "path": p,
                        "filename": os.path.basename(p),
                        "width": w,
                        "height": h,
                        "exif_ts": None,
                        "mtime": mtime,
                        "mtime_ns": mtime_ns,
                        "size": size,
                        "focal_35mm": None,
                        "exposure_status": "",
                    }
                )
        return items_out

    # -- Offline OCR & Document Deduplication API (v9.2.0 Phase 3) ----------

    @router.get("/api/ocr/status")
    def get_ocr_status() -> dict[str, Any]:
        info = _get_fn("get_ocr_backend_info", get_ocr_backend_info)()
        with ctx._ocr_lock:
            job = dict(ctx._ocr_status)
        return {"ok": True, **info, **job}

    @router.post("/api/ocr/engine")
    def select_ocr_engine(req: OcrEngineSelectRequest) -> dict[str, Any]:
        candidate = str(req.engine or "").strip().lower()
        if candidate not in ("auto", "windows_ocr", "rapidocr"):
            raise HTTPException(
                status_code=400,
                detail="Invalid OCR engine: must be 'auto', 'windows_ocr', or 'rapidocr'.",
            )
        cur_info = _get_fn("get_ocr_backend_info", get_ocr_backend_info)()
        if candidate == "rapidocr" and not cur_info.get("rapidocr_installed"):
            raise HTTPException(
                status_code=400,
                detail="rapidocr-onnxruntime is not installed. Run: pip install rapidocr-onnxruntime",
            )
        if candidate == "windows_ocr" and not cur_info.get("windows_ocr_available"):
            raise HTTPException(
                status_code=400,
                detail="Windows OCR is only available on Windows 10/11.",
            )
        updated = _get_fn("set_preferred_ocr_engine", set_preferred_ocr_engine)(candidate)
        import backend.ocr_engine as _ocr_mod

        _inv_ocr = getattr(_ocr_mod, "invalidate_ocr_backend_cache", None)
        if callable(_inv_ocr):
            _inv_ocr()
        with ctx.lock:
            ctx.settings["ocr_engine"] = candidate
        ctx._save_settings()
        return {"ok": True, **updated}

    @router.post("/api/ocr/install-rapidocr")
    def install_rapidocr_package() -> dict[str, Any]:
        """Explicit user-triggered 1-click installation of optional `rapidocr-onnxruntime`."""
        if getattr(sys, "frozen", False):
            raise HTTPException(
                status_code=400,
                detail="One-click package install is only available when running from Python source. Windows OCR is already built in.",
            )
        cur_info = _get_fn("get_ocr_backend_info", get_ocr_backend_info)()
        if cur_info.get("rapidocr_installed"):
            return {"ok": True, "already_installed": True, **cur_info}

        with ctx._ocr_lock:
            if ctx._ocr_status.get("installing_rapidocr"):
                raise HTTPException(status_code=409, detail="RapidOCR installation is already running.")
            ctx._ocr_status["installing_rapidocr"] = True
            ctx._ocr_status["install_error"] = None

        ocr_packages_dir = _get_ocr_packages_dir()

        def _install_worker() -> None:
            try:
                if os.environ.get("PYTEST_CURRENT_TEST"):
                    with ctx._ocr_lock:
                        ctx._ocr_status["installing_rapidocr"] = False
                        ctx._ocr_status["install_error"] = "Skipped inside pytest"
                    return
                import importlib
                import importlib.util

                os.makedirs(ocr_packages_dir, exist_ok=True)
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                # Install into isolated `~/.GlassBoxPhoto/ocr_packages` with `--no-deps` so pip
                # NEVER overwrites already-loaded `.pyd` DLLs (numpy/Pillow/onnxruntime-directml)
                # in the running `.venv` (which causes WinError 5 / "Check the permissions").
                pkgs = ["rapidocr-onnxruntime", "pyclipper", "shapely", "opencv-python-headless"]
                if importlib.util.find_spec("yaml") is None:
                    pkgs.append("PyYAML")
                if importlib.util.find_spec("six") is None:
                    pkgs.append("six")
                proc = subprocess.run(  # nosec B603
                    [
                        sys.executable,
                        "-m",
                        "pip",
                        "install",
                        "--no-input",
                        "--disable-pip-version-check",
                        "--no-deps",
                        "--upgrade",
                        "--target",
                        ocr_packages_dir,
                        *pkgs,
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=300,
                    creationflags=creationflags,
                    check=False,
                )
                if proc.returncode != 0:
                    err_tail = (proc.stderr or proc.stdout or "").strip().splitlines()
                    msg = err_tail[-1] if err_tail else f"pip exited with code {proc.returncode}"
                    with ctx._ocr_lock:
                        ctx._ocr_status["installing_rapidocr"] = False
                        ctx._ocr_status["install_error"] = msg[:260]
                    return
                _get_fn("ensure_ocr_packages_on_path", ensure_ocr_packages_on_path)()
                importlib.invalidate_caches()
                updated = _get_fn("set_preferred_ocr_engine", set_preferred_ocr_engine)("rapidocr")
                import backend.ocr_engine as _ocr_mod

                _inv_ocr = getattr(_ocr_mod, "invalidate_ocr_backend_cache", None)
                if callable(_inv_ocr):
                    _inv_ocr()
                with ctx.lock:
                    ctx.settings["ocr_engine"] = "rapidocr"
                ctx._save_settings()
                with ctx._ocr_lock:
                    ctx._ocr_status["installing_rapidocr"] = False
                    ctx._ocr_status["install_error"] = None
                logger.info("Installed rapidocr-onnxruntime via 1-click installer (engine=%s)", updated.get("engine"))
            except Exception as exc:
                logger.warning("RapidOCR 1-click install failed: %s", exc)
                with ctx._ocr_lock:
                    ctx._ocr_status["installing_rapidocr"] = False
                    ctx._ocr_status["install_error"] = "Installation failed. Please check your internet connection."

        threading.Thread(target=_install_worker, name="dupfinder-rapidocr-install", daemon=True).start()
        return {"ok": True, "started": True}

    @router.post("/api/ocr/open-windows-languages")
    def open_windows_ocr_languages() -> dict[str, Any]:
        """Opens Windows Language & Region settings so users can add German/other offline OCR packs."""
        if os.name != "nt":
            raise HTTPException(status_code=400, detail="Windows Language settings are only available on Windows.")
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return {"ok": True, "opened": False}
        try:
            os.startfile("ms-settings:regionlanguage")  # nosec B606
            return {"ok": True, "opened": True}
        except Exception as exc:
            logger.debug("Could not open Windows language settings: %s", exc)
            raise HTTPException(status_code=500, detail="Could not open Windows Language settings.")

    @router.post("/api/ocr/extract")
    def ocr_extract_single(req: OcrExtractRequest) -> dict[str, Any]:
        raw_p = req.path.strip()
        require_allowed_path(raw_p, allow_vault=False, allow_reference=True)
        if not os.path.isfile(win_long_path(raw_p)):
            raise HTTPException(status_code=404, detail="Image file not found")
        res = _get_fn("extract_text_for_photo", extract_text_for_photo)(
            raw_p,
            use_cache=not bool(req.force),
        )
        try:
            ctx.get_library_store().upsert_ocr_by_path(raw_p, str(res.get("text") or ""))
        except Exception as e:
            logger.debug("Library FTS5 OCR mirror skipped for %s: %s", raw_p, e)
        return {"ok": True, **res}

    @router.post("/api/ocr/scan-batch")
    def ocr_scan_batch(req: OcrBatchRequest) -> dict[str, Any]:
        target_paths: list[str] = []
        seen: set[str] = set()
        if req.paths:
            for raw_p in req.paths:
                if not isinstance(raw_p, str) or not raw_p.strip():
                    continue
                p = raw_p.strip()
                require_allowed_path(p, allow_vault=False, allow_reference=True)
                nk = os.path.normcase(os.path.normpath(p))
                if nk not in seen and p.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
                    seen.add(nk)
                    target_paths.append(p)
                    if len(target_paths) >= 500:
                        break
        else:
            src = str(req.source or "library").strip().lower()
            if src == "library":
                store = ctx.get_library_store()
                for _, cp in store.get_all_online_id_paths():
                    if cp.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
                        nk = os.path.normcase(os.path.normpath(cp))
                        if nk not in seen:
                            seen.add(nk)
                            target_paths.append(cp)
                            if len(target_paths) >= 500:
                                break
            if not target_paths:
                with ctx.lock:
                    raw_dups = list(ctx.duplicates)
                    processed = set(ctx.state.processed_paths)
                for ds in raw_dups:
                    for m in ds.get("metas", []):
                        p = m.get("path")
                        if (
                            isinstance(p, str)
                            and p
                            and p not in processed
                            and p.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)
                        ):
                            nk = os.path.normcase(os.path.normpath(p))
                            if nk not in seen:
                                seen.add(nk)
                                target_paths.append(p)
                                if len(target_paths) >= 500:
                                    break
                    if len(target_paths) >= 500:
                        break

        with ctx._ocr_lock:
            if ctx._ocr_status.get("running"):
                raise HTTPException(status_code=409, detail="OCR batch job is already running")
            ctx._ocr_cancel.clear()
            ctx._ocr_status = {
                "running": True,
                "processed": 0,
                "total": len(target_paths),
                "extracted": 0,
                "error": None,
                "started_at": time.time(),
                "finished_at": 0.0,
            }

        def _on_ocr_progress(done: int, tot: int) -> None:
            with ctx._ocr_lock:
                ctx._ocr_status["processed"] = int(done)
                ctx._ocr_status["total"] = int(tot)

        extract_batch_fn = _get_fn("extract_text_batch", extract_text_batch)

        def _run_ocr_job() -> None:
            try:
                out_map = extract_batch_fn(
                    target_paths,
                    use_cache=True,
                    cancel_event=ctx._ocr_cancel,
                    progress_cb=_on_ocr_progress,
                )
                store = ctx.get_library_store()
                extracted_cnt = 0
                for p_item, o_res in out_map.items():
                    txt = str(o_res.get("text") or "")
                    if txt:
                        extracted_cnt += 1
                    try:
                        store.upsert_ocr_by_path(p_item, txt)
                    except Exception:
                        pass
                with ctx._ocr_lock:
                    ctx._ocr_status["running"] = False
                    ctx._ocr_status["processed"] = len(out_map)
                    ctx._ocr_status["extracted"] = extracted_cnt
                    ctx._ocr_status["finished_at"] = time.time()
            except Exception as e:
                logger.warning("OCR batch job error: %s", e)
                with ctx._ocr_lock:
                    ctx._ocr_status["running"] = False
                    ctx._ocr_status["error"] = "OCR batch failed"
                    ctx._ocr_status["finished_at"] = time.time()

        t = threading.Thread(target=_run_ocr_job, daemon=True, name="dupfinder-ocr-batch")
        with ctx._ocr_lock:
            ctx._ocr_thread = t
        t.start()
        return {"ok": True, "started": True, "total": len(target_paths)}

    @router.post("/api/ocr/cancel")
    def ocr_cancel() -> dict[str, Any]:
        ctx._ocr_cancel.set()
        return {"ok": True, "cancelling": True}

    @router.post("/api/ocr/document-dups")
    def ocr_document_dups(req: OcrDocDedupRequest) -> dict[str, Any]:
        target_paths: list[str] = []
        seen: set[str] = set()
        if req.paths:
            for raw_p in req.paths:
                if not isinstance(raw_p, str) or not raw_p.strip():
                    continue
                p = raw_p.strip()
                require_allowed_path(p, allow_vault=False, allow_reference=True)
                nk = os.path.normcase(os.path.normpath(p))
                if nk not in seen and p.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
                    seen.add(nk)
                    target_paths.append(p)
                    if len(target_paths) >= 500:
                        break
        else:
            with ctx.lock:
                raw_dups = list(ctx.duplicates)
                processed = set(ctx.state.processed_paths)
            for ds in raw_dups:
                for m in ds.get("metas", []):
                    p = m.get("path")
                    if (
                        isinstance(p, str)
                        and p
                        and p not in processed
                        and p.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)
                    ):
                        nk = os.path.normcase(os.path.normpath(p))
                        if nk not in seen:
                            seen.add(nk)
                            target_paths.append(p)
                            if len(target_paths) >= 500:
                                break
                if len(target_paths) >= 500:
                    break

        if not target_paths:
            return {"ok": True, "sets": [], "scanned": 0, "matched_docs": 0}

        ocr_map = _get_fn("extract_text_batch", extract_text_batch)(target_paths, use_cache=True)
        path_to_text = {p: str(res.get("text") or "") for p, res in ocr_map.items()}
        sets = _get_fn("group_similar_documents", group_similar_documents)(
            path_to_text,
            min_jaccard=float(req.min_jaccard),
        )
        return {
            "ok": True,
            "sets": sets,
            "scanned": len(target_paths),
            "matched_docs": sum(int(s["doc_count"]) for s in sets),
        }

    @router.post("/api/people/rebuild-prototypes")
    def rebuild_people_prototypes(req: PeopleRebuildPrototypesRequest) -> dict[str, Any]:
        store = _get_fn("get_people_store", get_people_store)(_get_people_db())
        max_p = max(1, min(5, int(req.max_prototypes or 5)))
        if req.person_id and str(req.person_id).strip():
            pid = str(req.person_id).strip()
            if store.get_person(pid) is None:
                raise HTTPException(status_code=404, detail="Person not found")
            cnt = store.rebuild_prototypes_for_person(pid, max_prototypes=max_p)
            return {
                "ok": True,
                "persons_updated": 1 if cnt > 0 else 0,
                "total_prototypes": int(cnt),
            }
        res = store.rebuild_all_prototypes(named_only=True, max_prototypes=max_p)
        return {
            "ok": True,
            "persons_updated": int(res["persons_updated"]),
            "total_prototypes": int(res["total_prototypes"]),
        }

    # -- Offline World Map & Cached Tile Proxy (v9.3.0 / Phase 5a) ----------

    @router.get("/api/map/geojson")
    def get_map_geojson() -> Response:
        gj_path = _get_offline_map_geojson_path()
        if gj_path is None:
            return Response(
                content=json.dumps({"ok": True, "installed": False, "features": []}),
                media_type="application/json",
            )
        try:
            with open(gj_path, "r", encoding="utf-8") as fh:
                parsed = json.load(fh)
            if isinstance(parsed, dict):
                parsed["ok"] = True
                parsed["installed"] = True
                return Response(
                    content=json.dumps(parsed, separators=(",", ":")),
                    media_type="application/json",
                    headers={"Cache-Control": "public, max-age=86400"},
                )
        except Exception as e:
            logger.warning("Failed to read offline map GeoJSON %s: %s", gj_path, e)
        return Response(
            content=json.dumps({"ok": True, "installed": False, "features": []}),
            media_type="application/json",
        )

    @router.post("/api/map/settings")
    def post_map_settings(req: MapSettingsRequest) -> dict[str, Any]:
        style = str(req.tile_style or "dark").strip().lower()
        if style not in ("dark", "light", "osm"):
            raise HTTPException(
                status_code=400,
                detail="tile_style must be one of 'dark', 'light', or 'osm'",
            )
        online = bool(req.online_tiles)
        with ctx.lock:
            ctx.settings["map_online_tiles"] = online
            ctx.settings["map_tile_style"] = style
        ctx._save_settings()
        return {
            "ok": True,
            "online_tiles": online,
            "tile_style": style,
            "offline_geojson_installed": _get_offline_map_geojson_path() is not None,
        }

    @router.get("/api/map/tile/{style}/{z}/{x}/{y}")
    def get_map_tile(style: str, z: int, x: int, y: int) -> Response:
        with ctx.lock:
            online_enabled = bool(ctx.settings.get("map_online_tiles", False))
        if not online_enabled:
            raise HTTPException(
                status_code=403,
                detail="Online map tiles are disabled. Enable opt-in Street Map first.",
            )
        clean_style = str(style or "").strip().lower()
        if clean_style not in ("dark", "light", "osm"):
            raise HTTPException(status_code=400, detail="Invalid tile style; expected 'dark', 'light', or 'osm'")
        if not (0 <= z <= 18):
            raise HTTPException(status_code=400, detail="Tile zoom z must be between 0 and 18")
        limit_xy = 1 << z
        if not (0 <= x < limit_xy and 0 <= y < limit_xy):
            raise HTTPException(status_code=400, detail="Tile coordinates x, y out of range for zoom level")

        cache_root = os.path.join(_get_app_dir(), "map_tiles")
        mem_key = (clean_style, z, x, y)
        cached_mem = _map_tile_mem_get(mem_key) or _map_tile_mem_get(("osm", z, x, y))
        if cached_mem is not None:
            return Response(
                content=cached_mem,
                media_type="image/png",
                headers={"Cache-Control": "public, max-age=604800, immutable"},
            )

        # All 3 street styles share free OpenStreetMap tiles (dark/light are styled client-side
        # via CSS filters so zero paid API keys are ever required!). Check legacy style-specific
        # cache path first for test compatibility, then unified `osm` cache path.
        tile_path = os.path.join(cache_root, clean_style, str(z), str(x), f"{y}.png")
        shared_osm_path = os.path.join(cache_root, "osm", str(z), str(x), f"{y}.png")
        for candidate_path in (tile_path, shared_osm_path):
            if os.path.isfile(candidate_path):
                try:
                    with open(candidate_path, "rb") as fh:
                        disk_bytes = fh.read()
                    if disk_bytes:
                        _map_tile_mem_put(mem_key, disk_bytes)
                        return Response(
                            content=disk_bytes,
                            media_type="image/png",
                            headers={"Cache-Control": "public, max-age=604800, immutable"},
                        )
                except OSError:
                    pass

        if os.environ.get("PYTEST_CURRENT_TEST"):
            raise HTTPException(status_code=503, detail="Online tile fetch disabled during tests")

        # Deduplicate concurrent requests for the same uncached tile
        osm_key = ("osm", z, x, y)
        wait_event: Optional[threading.Event] = None
        is_owner = False
        with _MAP_TILE_MEM_LOCK:
            existing_ev = _MAP_TILE_INFLIGHT.get(osm_key)
            if existing_ev is not None:
                wait_event = existing_ev
            else:
                wait_event = threading.Event()
                _MAP_TILE_INFLIGHT[osm_key] = wait_event
                is_owner = True

        if not is_owner and wait_event is not None:
            wait_event.wait(timeout=7.0)
            after_mem = _map_tile_mem_get(osm_key)
            if after_mem is not None:
                return Response(
                    content=after_mem,
                    media_type="image/png",
                    headers={"Cache-Control": "public, max-age=604800, immutable"},
                )

        tile_url = f"https://tile.openstreetmap.org/{z}/{x}/{y}.png"
        tile_path = shared_osm_path
        user_agent = f"{APP_SLUG}/{_get_app_version()} (+https://github.com/hidavid-hub/Glassbox-photo)"

        try:
            png_bytes = b""
            http_client = _get_map_tile_http_client(user_agent)
            if http_client is not None:
                resp = http_client.get(tile_url)
                if resp.status_code == 200:
                    png_bytes = resp.content
                else:
                    raise HTTPException(status_code=502, detail=f"Tile upstream HTTP {resp.status_code}")
            else:
                import ssl as _ssl
                import urllib.request as _urlreq

                req_obj = _urlreq.Request(tile_url, headers={"User-Agent": user_agent})
                ssl_ctx = _ssl.create_default_context()
                with _urlreq.urlopen(req_obj, timeout=6, context=ssl_ctx) as resp:  # nosec B310 - allowlisted HTTPS tile URLs only
                    png_bytes = resp.read()
            if not png_bytes:
                raise HTTPException(status_code=502, detail="Empty tile response")

            _map_tile_mem_put(osm_key, png_bytes)
            os.makedirs(os.path.dirname(tile_path), exist_ok=True)
            part_path = f"{tile_path}.{os.getpid()}.{threading.get_ident()}.part"
            try:
                with open(part_path, "wb") as fh:
                    fh.write(png_bytes)
                os.replace(part_path, tile_path)
            finally:
                if os.path.isfile(part_path):
                    try:
                        os.remove(part_path)
                    except OSError:
                        pass
            _schedule_map_tile_prune(cache_root)
            return Response(
                content=png_bytes,
                media_type="image/png",
                headers={"Cache-Control": "public, max-age=604800, immutable"},
            )
        except HTTPException:
            raise
        except Exception as e:
            logger.debug("Online map tile fetch failed (%s): %s", tile_url, e)
            raise HTTPException(status_code=502, detail="Failed to fetch map tile") from e
        finally:
            if is_owner and wait_event is not None:
                with _MAP_TILE_MEM_LOCK:
                    _MAP_TILE_INFLIGHT.pop(osm_key, None)
                wait_event.set()

    @router.get("/api/library/map")
    def get_library_map(
        zoom: float = 2.0,
        root_id: Optional[int] = None,
        root_ids: Optional[str] = None,
        include_offline: bool = False,
        lat_min: Optional[float] = None,
        lat_max: Optional[float] = None,
        lon_min: Optional[float] = None,
        lon_max: Optional[float] = None,
    ) -> dict[str, Any]:
        parsed_roots: list[int] = []
        if root_id is not None:
            parsed_roots.append(int(root_id))
        if root_ids:
            for tok in str(root_ids).split(","):
                s = tok.strip()
                if s.isdigit() and int(s) not in parsed_roots:
                    parsed_roots.append(int(s))
        store = ctx.get_library_store()
        data = store.get_map_clusters(
            zoom=zoom,
            root_id=root_id,
            root_ids=parsed_roots or None,
            include_offline=include_offline,
            lat_min=lat_min,
            lat_max=lat_max,
            lon_min=lon_min,
            lon_max=lon_max,
        )
        with ctx.lock:
            online_tiles = bool(ctx.settings.get("map_online_tiles", False))
            tile_style = str(ctx.settings.get("map_tile_style") or "dark")
        return {
            "ok": True,
            **data,
            "online_tiles": online_tiles,
            "tile_style": tile_style,
            "offline_geojson_installed": _get_offline_map_geojson_path() is not None,
        }

    # -- Multi-Scene Video Search & 1-Click Frame Grab (v9.3.0 Phase 4) -----

    @router.post("/api/video/index-scenes")
    def start_video_scene_indexing(req: VideoSceneIndexRequest) -> dict[str, Any]:
        store = ctx.get_library_store()
        online_videos = store.get_all_online_video_id_paths()
        id_by_norm = {
            os.path.normcase(os.path.normpath(vp)): mid
            for mid, vp in online_videos
        }

        video_items: list[tuple[int, str]] = []
        seen: set[str] = set()
        if req.paths:
            for raw_p in req.paths:
                if not isinstance(raw_p, str) or not raw_p.strip():
                    continue
                p = raw_p.strip()
                require_allowed_path(p, allow_vault=False, allow_reference=True)
                nk = os.path.normcase(os.path.normpath(p))
                if nk in seen:
                    continue
                mid = id_by_norm.get(nk)
                if mid is not None:
                    seen.add(nk)
                    video_items.append((mid, p))
                    if len(video_items) >= 200:
                        break
        else:
            video_items = online_videos[:200]

        with ctx._video_index_lock:
            if ctx._video_index_status.get("running"):
                raise HTTPException(status_code=409, detail="Video scene indexing is already running")
            ctx._video_index_cancel.clear()
            ctx._video_index_status = {
                "running": True,
                "processed": 0,
                "total": len(video_items),
                "frames_indexed": 0,
                "error": None,
                "started_at": time.time(),
                "finished_at": 0.0,
            }

        def _on_vid_progress(done: int, tot: int) -> None:
            with ctx._video_index_lock:
                ctx._video_index_status["processed"] = int(done)
                ctx._video_index_status["total"] = int(tot)

        index_scenes_fn = _get_fn("index_video_scenes_batch", index_video_scenes_batch)
        with ctx.lock:
            vid_pref = str(ctx.settings.get("semantic_encoder", "auto") or "auto")
        vid_sem_info = _get_fn("get_semantic_encoder_info", get_semantic_encoder_info)(
            vid_pref,
            models_dir=_get_models_dir(),
        )
        active_vid_model_id = str(vid_sem_info.get("active_model_id") or "clip-vit-b32")

        def _run_vid_index() -> None:
            try:
                import inspect

                call_kwargs: dict[str, Any] = {
                    "store": store,
                    "video_items": video_items,
                    "interval_sec": float(req.interval_sec),
                    "max_frames": int(req.max_frames),
                    "cancel_event": ctx._video_index_cancel,
                    "progress_cb": _on_vid_progress,
                }
                try:
                    sig_params = inspect.signature(index_scenes_fn).parameters
                    if "model_id" in sig_params:
                        call_kwargs["model_id"] = active_vid_model_id
                    if "models_dir" in sig_params:
                        call_kwargs["models_dir"] = _get_models_dir()
                except (TypeError, ValueError):
                    pass
                summary = index_scenes_fn(**call_kwargs)
                with ctx._video_index_lock:
                    ctx._video_index_status["running"] = False
                    ctx._video_index_status["processed"] = int(summary["processed"])
                    ctx._video_index_status["frames_indexed"] = int(summary["frames_indexed"])
                    ctx._video_index_status["finished_at"] = time.time()
            except Exception as e:
                logger.warning("Video scene indexing error: %s", e)
                with ctx._video_index_lock:
                    ctx._video_index_status["running"] = False
                    ctx._video_index_status["error"] = "Video scene indexing failed"
                    ctx._video_index_status["finished_at"] = time.time()

        t = threading.Thread(target=_run_vid_index, daemon=True, name="dupfinder-video-index")
        with ctx._video_index_lock:
            ctx._video_index_thread = t
        t.start()
        return {"ok": True, "started": True, "total": len(video_items)}

    @router.get("/api/video/index-status")
    def get_video_index_status() -> dict[str, Any]:
        store = ctx.get_library_store()
        with ctx.lock:
            vid_pref = str(ctx.settings.get("semantic_encoder", "auto") or "auto")
        vid_sem_info = _get_fn("get_semantic_encoder_info", get_semantic_encoder_info)(
            vid_pref,
            models_dir=_get_models_dir(),
        )
        active_vid_model_id = str(vid_sem_info.get("active_model_id") or "clip-vit-b32")
        frame_cnt = store.get_video_frame_count(active_vid_model_id)
        if frame_cnt == 0:
            for fb_mid in ("siglip2-base-multilingual", "clip-vit-b32"):
                if fb_mid != active_vid_model_id:
                    fb_cnt = store.get_video_frame_count(fb_mid)
                    if fb_cnt > 0:
                        frame_cnt = fb_cnt
                        break
        with ctx._video_index_lock:
            snap = dict(ctx._video_index_status)
        return {
            "ok": True,
            **snap,
            "total_frames_in_db": frame_cnt,
            "active_model_id": active_vid_model_id,
        }

    @router.post("/api/video/index-cancel")
    def cancel_video_index() -> dict[str, Any]:
        ctx._video_index_cancel.set()
        return {"ok": True, "cancelling": True}

    @router.post("/api/video/grab-frame")
    def post_video_grab_frame(req: VideoGrabFrameRequest) -> dict[str, Any]:
        raw_p = req.path.strip()
        require_allowed_path(raw_p, allow_vault=False, allow_reference=True)
        if ctx.is_path_protected(raw_p):
            raise HTTPException(
                status_code=403,
                detail="Cannot save frame grab into a protected reference folder",
            )
        if not os.path.isfile(win_long_path(raw_p)):
            raise HTTPException(status_code=404, detail="Video file not found")
        try:
            res = _get_fn("grab_video_frame_as_jpg", grab_video_frame_as_jpg)(
                raw_p,
                timestamp_sec=float(req.timestamp_sec),
            )
            return {"ok": True, **res}
        except HTTPException:
            raise
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Video file not found")
        except Exception as e:
            logger.warning("Video frame grab failed for %s: %s", raw_p, e)
            raise HTTPException(status_code=500, detail="Video frame grab failed") from e

    # -- Unified Background Jobs Status -------------------------------------

    @router.get("/api/jobs/status")
    async def get_unified_jobs_status() -> dict[str, Any]:
        """Aggregates active background jobs across Library Sync, OCR, and Video Indexing."""
        jobs: list[dict[str, Any]] = []

        with ctx._library_sync_lock:
            ls = dict(ctx._library_sync_status)
        if ls.get("running"):
            jobs.append(
                {
                    "id": "library_sync",
                    "label": f"Library Sync ({ls.get('phase') or 'scanning'})",
                    "processed": int(ls.get("processed") or 0),
                    "total": int(ls.get("total") or 0),
                    "cancellable": True,
                    "cancel_url": "/api/library/sync/cancel",
                }
            )

        with ctx._ocr_lock:
            ocr = dict(ctx._ocr_status)
        if ocr.get("running"):
            jobs.append(
                {
                    "id": "ocr_batch",
                    "label": "Offline OCR Scan",
                    "processed": int(ocr.get("processed") or 0),
                    "total": int(ocr.get("total") or 0),
                    "cancellable": True,
                    "cancel_url": "/api/ocr/cancel",
                }
            )
        if ocr.get("installing_rapidocr"):
            jobs.append(
                {
                    "id": "ocr_install",
                    "label": "Installing RapidOCR",
                    "processed": 0,
                    "total": 0,
                    "cancellable": False,
                    "cancel_url": None,
                }
            )

        with ctx._video_index_lock:
            vid = dict(ctx._video_index_status)
        if vid.get("running"):
            jobs.append(
                {
                    "id": "video_index",
                    "label": "Video Scene Indexing",
                    "processed": int(vid.get("processed") or 0),
                    "total": int(vid.get("total") or 0),
                    "cancellable": True,
                    "cancel_url": "/api/video/index-cancel",
                }
            )

        with ctx._integrity_lock:
            integ = dict(ctx._integrity_status)
        if integ.get("running"):
            jobs.append(
                {
                    "id": "integrity_scrub",
                    "label": "Archive Integrity Scrub",
                    "processed": int(integ.get("processed") or 0),
                    "total": int(integ.get("total") or 0),
                    "cancellable": True,
                    "cancel_url": "/api/integrity/cancel",
                }
            )

        with ctx._backup_sync_lock:
            bsync = dict(ctx._backup_sync_status)
        if bsync.get("running"):
            jobs.append(
                {
                    "id": "backup_sync",
                    "label": "3-2-1 Backup Sync",
                    "processed": int(bsync.get("processed") or 0),
                    "total": int(bsync.get("total") or 0),
                    "cancellable": True,
                    "cancel_url": "/api/backup/sync/cancel",
                }
            )

        if ctx._vlm_ollama_installer is not None:
            oi = ctx._vlm_ollama_installer.get_status()
            if oi.get("running"):
                jobs.append(
                    {
                        "id": "ollama_install",
                        "job_type": "ollama_install",
                        "label": str(oi.get("message") or "Installing Ollama (Windows)"),
                        "processed": int(round(float(oi.get("pct") or 0.0))),
                        "total": 100,
                        "cancel_url": "/api/vlm/ollama/install/cancel",
                    }
                )

        if ctx._vlm_pull_manager is not None:
            vp = ctx._vlm_pull_manager.get_status()
            if vp.get("running"):
                jobs.append(
                    {
                        "id": "vlm_pull",
                        "job_type": "vlm_pull",
                        "label": f"Downloading VLM ({vp.get('model') or 'model'})",
                        "processed": int(round(float(vp.get("pct") or 0.0))),
                        "total": 100,
                        "cancellable": True,
                        "cancel_url": "/api/vlm/models/pull/cancel",
                    }
                )

        with ctx._vlm_job_lock:
            vj = dict(ctx._vlm_job_status)
        if vj.get("running"):
            vlabel = (
                "VLM Auto-Caption"
                if vj.get("kind") == "caption"
                else ("VLM Logical Filter" if vj.get("kind") == "filter" else "VLM Co-Pilot")
            )
            jobs.append(
                {
                    "id": "vlm_job",
                    "job_type": "vlm_job",
                    "label": vlabel,
                    "processed": int(vj.get("processed") or 0),
                    "total": int(vj.get("total") or 0),
                    "cancellable": True,
                    "cancel_url": "/api/vlm/job/cancel",
                }
            )

        return {"ok": True, "active": bool(jobs), "jobs": jobs}

    # -- Reverse Face Search ("Find Person by Photo") (v9.5.0 Step 1) -------

    @router.post("/api/people/reverse-search")
    def post_people_reverse_search(req: ReverseFaceSearchRequest) -> dict[str, Any]:
        """Reverse Face Search ('Find Person by Photo') — 100% in-RAM query, zero disk writes."""
        has_b64 = isinstance(req.image_b64, str) and bool(req.image_b64.strip())
        has_path = isinstance(req.path, str) and bool(req.path.strip())
        if not has_b64 and not has_path:
            raise HTTPException(
                status_code=400,
                detail="Provide either 'image_b64' or 'path' for reverse face search.",
            )

        pil_img: Optional[Image.Image] = None
        if has_b64:
            raw_b64 = str(req.image_b64).strip()
            if "," in raw_b64 and raw_b64.lower().startswith("data:"):
                raw_b64 = raw_b64.split(",", 1)[1].strip()
            # Quick pre-check before base64 decode (base64 expands ~4/3x)
            max_decoded_bytes = 25 * 1024 * 1024
            if len(raw_b64) > int(max_decoded_bytes * 1.4):
                raise HTTPException(
                    status_code=413,
                    detail="Uploaded reference image exceeds the 25 MB limit.",
                )
            try:
                img_bytes = base64.b64decode(raw_b64, validate=True)
            except Exception as e:
                raise HTTPException(status_code=400, detail="Invalid base64 image payload.") from e
            if len(img_bytes) > max_decoded_bytes:
                raise HTTPException(
                    status_code=413,
                    detail="Uploaded reference image exceeds the 25 MB limit.",
                )
            try:
                with Image.open(BytesIO(img_bytes)) as opened:
                    opened.load()
                    pil_img = opened.copy()
            except Exception as e:
                raise HTTPException(status_code=400, detail="Unreadable reference image.") from e
        else:
            raw_p = str(req.path).strip()
            require_allowed_path(raw_p, allow_vault=False, allow_reference=True)
            if not os.path.isfile(win_long_path(raw_p)):
                raise HTTPException(status_code=404, detail="Reference image not found.")
            try:
                with open_image_safe(win_long_path(raw_p), max_dim=1600) as opened:
                    if getattr(opened, "format", None) == "JPEG":
                        try:
                            opened.draft("RGB", (1600, 1600))
                        except Exception:
                            pass
                    pil_img = opened.copy()
            except Exception as e:
                raise HTTPException(status_code=400, detail="Unreadable reference image.") from e

        store = _get_fn("get_people_store", get_people_store)(_get_people_db())
        reverse_search_fn = _get_fn("reverse_search_faces_from_image", reverse_search_faces_from_image)
        try:
            return reverse_search_fn(
                pil_img,
                people_store=store,
                allowed_path_predicate=lambda p: ctx.is_path_allowed(p),
                face_index=req.face_index,
                threshold=float(req.threshold),
                max_results=int(req.max_results),
                models_dir=_get_models_dir(),
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except RuntimeError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        finally:
            if pil_img is not None:
                try:
                    pil_img.close()
                except Exception:
                    pass

    @router.post("/api/people/reverse-search/save")
    def post_people_reverse_search_save(req: ReverseFaceSavePersonRequest) -> dict[str, Any]:
        """Saves reverse-face-search matches to an existing or newly created named person."""
        clean_name = req.name.strip()[:120]
        if not clean_name:
            raise HTTPException(status_code=400, detail="Person name must not be empty.")

        validated_paths: list[str] = []
        seen_norms: set[str] = set()
        for raw_p in req.paths:
            p_str = str(raw_p or "").strip()
            if not p_str:
                continue
            require_allowed_path(p_str, allow_vault=False, allow_reference=True)
            nk = os.path.normcase(os.path.normpath(p_str))
            if nk not in seen_norms:
                seen_norms.add(nk)
                validated_paths.append(p_str)
        if not validated_paths:
            raise HTTPException(status_code=400, detail="No valid paths provided.")

        store = _get_fn("get_people_store", get_people_store)(_get_people_db())
        target_pid: Optional[str] = None
        if req.merge_person_id and req.merge_person_id.strip():
            cand_pid = req.merge_person_id.strip()
            existing_person = store.get_person(cand_pid)
            if existing_person is None:
                raise HTTPException(status_code=404, detail="Target merge_person_id not found.")
            target_pid = cand_pid

        # Map each path to its stored face assignments (default face_index=0)
        all_rows = store.get_all_face_embeddings()
        faces_by_norm: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in all_rows:
            if row["path"]:
                faces_by_norm[os.path.normcase(os.path.normpath(row["path"]))].append(row)

        assigned_count = 0
        for p_str in validated_paths:
            nk = os.path.normcase(os.path.normpath(p_str))
            path_faces = faces_by_norm.get(nk) or []
            face_idx = int(path_faces[0]["face_index"]) if path_faces else 0
            emb = path_faces[0]["embedding"] if path_faces else None
            bbox = path_faces[0]["bbox"] if path_faces else None

            if target_pid is None:
                res = store.assign_face(
                    file_path=p_str,
                    face_index=face_idx,
                    new_person_name=clean_name,
                    embedding=emb,
                    bbox=bbox,
                )
                created_pid = (res.get("person") or {}).get("person_id") if isinstance(res, dict) else None
                if created_pid:
                    target_pid = str(created_pid)
                    assigned_count += 1
            else:
                res = store.assign_face(
                    file_path=p_str,
                    face_index=face_idx,
                    target_person_id=target_pid,
                    embedding=emb,
                    bbox=bbox,
                )
                if res:
                    assigned_count += 1

        if target_pid is None:
            raise HTTPException(
                status_code=400,
                detail="Could not find face embeddings for the provided paths.",
            )

        store.rebuild_all_prototypes(named_only=True)
        ctx.invalidate_avatar_cache(None)
        final_person = store.get_person(target_pid)
        final_name = str(final_person["name"]) if final_person else clean_name
        return {
            "ok": True,
            "person_id": target_pid,
            "name": final_name,
            "assigned_count": assigned_count,
        }

    # -- Personal Taste Model ("Cull like Me") (v9.6.0 Step 2) --------------

    @router.get("/api/taste/status")
    def get_taste_status(model_id: Optional[str] = None) -> dict[str, Any]:
        from backend.personal_taste import get_personal_taste_status

        eff_model_id = _resolve_taste_model_id(model_id, prefer_trained=True)
        status = get_personal_taste_status(model_id=eff_model_id, app_dir=_get_app_dir())
        return {"ok": True, **status}

    @router.post("/api/taste/train")
    def post_taste_train(req: TasteTrainRequest) -> dict[str, Any]:
        from backend.personal_taste import (
            score_library_with_taste_model,
            train_personal_taste_model,
        )

        eff_model_id = _resolve_taste_model_id(req.model_id)
        store = ctx.get_library_store()
        app_dir = _get_app_dir()

        signals_fn = deps.get("collect_catalog_taste_signals")
        catalog_signals = (
            signals_fn(store)
            if callable(signals_fn)
            else _collect_catalog_taste_signals(ctx, store)
        )

        try:
            status = train_personal_taste_model(
                store,
                model_id=eff_model_id,
                album_ids=list(req.album_ids or []),
                use_unrated_background=bool(req.use_unrated_background),
                catalog_signals=catalog_signals,
                app_dir=app_dir,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

        scores_by_id = score_library_with_taste_model(
            store,
            model_id=eff_model_id,
            app_dir=app_dir,
        )
        scored_count = store.update_taste_scores_batch(scores_by_id)
        return {
            "ok": True,
            "scored_count": int(scored_count),
            **status,
        }

    @router.delete("/api/taste/model")
    def delete_taste_model(model_id: Optional[str] = None) -> dict[str, Any]:
        from backend.personal_taste import (
            delete_personal_taste_model,
            release_personal_taste_cache,
        )

        eff_model_id = _resolve_taste_model_id(model_id)
        deleted = delete_personal_taste_model(model_id=eff_model_id, app_dir=_get_app_dir())
        store = ctx.get_library_store()
        store.clear_taste_scores()
        release_personal_taste_cache()
        return {"ok": True, "deleted": bool(deleted)}

    # -- Smart Photobook & Print Sequencer (v9.6.0 Step 3) ------------------

    @router.post("/api/photobook/sequence")
    def post_photobook_sequence(req: PhotobookSequenceRequest) -> dict[str, Any]:
        from backend.photobook_sequencer import sequence_photobook

        items = _resolve_photobook_items(req.paths, req.collection_id)
        if not items:
            raise HTTPException(
                status_code=400,
                detail="Provide non-empty 'paths' or a non-empty 'collection_id'.",
            )
        hash_cache = _get_fn("get_hash_cache", get_hash_cache)()
        result = sequence_photobook(items, hash_cache=hash_cache)
        return {"ok": True, **result}

    @router.post("/api/photobook/print-check")
    def post_photobook_print_check(req: PhotobookPrintCheckRequest) -> dict[str, Any]:
        from backend.photobook_sequencer import check_print_readiness

        items = _resolve_photobook_items(req.paths, req.collection_id)
        if not items:
            raise HTTPException(
                status_code=400,
                detail="Provide non-empty 'paths' or a non-empty 'collection_id'.",
            )
        hash_cache = _get_fn("get_hash_cache", get_hash_cache)()
        results = check_print_readiness(items, hash_cache=hash_cache)
        return {"ok": True, "results": results}

    # -- Offline HTML Proofing Gallery & Print Contact Sheet Export ----------

    @router.post("/api/export/gallery")
    def post_export_gallery(req: GalleryExportRequest) -> dict[str, Any]:
        from backend.gallery_export import export_offline_gallery

        store = ctx.get_library_store()
        lib_meta_by_norm: dict[str, dict[str, Any]] = {}
        raw_paths: list[str] = []

        if req.paths:
            raw_paths = [str(p).strip() for p in req.paths if isinstance(p, str) and p.strip()]
        elif req.collection_id is not None:
            q_res = store.query_items(collection_id=int(req.collection_id), limit=200)
            for it in q_res.get("items") or []:
                p = str(it.get("path") or it.get("canonical_path") or "").strip()
                if p:
                    raw_paths.append(p)
                    lib_meta_by_norm[os.path.normcase(os.path.normpath(os.path.abspath(p)))] = it
        elif req.scope == "winners":
            q_res = store.query_items(survey_mark="winner", limit=200)
            for it in q_res.get("items") or []:
                p = str(it.get("path") or it.get("canonical_path") or "").strip()
                if p:
                    raw_paths.append(p)
                    lib_meta_by_norm[os.path.normcase(os.path.normpath(os.path.abspath(p)))] = it

        if not raw_paths:
            raise HTTPException(
                status_code=400,
                detail="No photos selected for gallery export. Provide 'paths', 'collection_id', or scope='winners'.",
            )

        dedup_paths: list[str] = []
        seen: set[str] = set()
        for p in raw_paths[:200]:
            require_allowed_path(p, allow_vault=False, allow_reference=True)
            nk = os.path.normcase(os.path.normpath(os.path.abspath(p)))
            if nk not in seen:
                seen.add(nk)
                dedup_paths.append(p)

        if req.paths and dedup_paths:
            try:
                all_lib = store.query_items(limit=500).get("items") or []
                for it in all_lib:
                    cp = str(it.get("path") or it.get("canonical_path") or "")
                    if cp:
                        lib_meta_by_norm.setdefault(
                            os.path.normcase(os.path.normpath(os.path.abspath(cp))),
                            it,
                        )
            except Exception:
                pass

        items_out: list[dict[str, Any]] = []
        for p in dedup_paths:
            nk = os.path.normcase(os.path.normpath(os.path.abspath(p)))
            lib_it = lib_meta_by_norm.get(nk)
            if lib_it is not None:
                exif_date = ""
                ts_val = lib_it.get("exif_ts") or lib_it.get("mtime")
                if ts_val:
                    try:
                        exif_date = datetime.fromtimestamp(float(ts_val)).strftime("%Y-%m-%d %H:%M")
                    except (TypeError, ValueError, OSError):
                        exif_date = ""
                items_out.append(
                    {
                        "path": p,
                        "filename": str(lib_it.get("filename") or os.path.basename(p)),
                        "camera": str(lib_it.get("camera") or ""),
                        "lens": str(lib_it.get("lens") or ""),
                        "exif_date": exif_date,
                        "xmp_rating": lib_it.get("xmp_rating"),
                        "xmp_title": str(lib_it.get("xmp_title") or ""),
                        "sharpness": lib_it.get("sharpness"),
                    }
                )
            else:
                items_out.append(
                    {
                        "path": p,
                        "filename": os.path.basename(p),
                    }
                )

        exports_dir = _get_exports_dir()
        os.makedirs(win_long_path(exports_dir), exist_ok=True)

        slug = re.sub(r"[^A-Za-z0-9_-]+", "_", req.title.strip()).strip("_")[:48] or "Selection"
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        prefix = "GlassBox_ContactSheet" if req.layout == "contact_sheet" else "GlassBox_Gallery"
        out_path = os.path.join(exports_dir, f"{prefix}_{slug}_{ts}.html")

        try:
            result = export_offline_gallery(
                items_out,
                out_path,
                title=req.title,
                layout=req.layout,
                max_dim=req.max_dim,
                quality=req.quality,
                include_exif=req.include_exif,
                columns=req.columns,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {"ok": True, **result}

    # -- Automatic "Then & Now" Time Travel API (v9.6.0) ----------------------

    @router.get("/api/library/time-travel/person/{person_id}")
    def get_person_time_travel(
        person_id: str,
        include_offline: bool = Query(default=False),
    ) -> dict[str, Any]:
        store = ctx.get_library_store()
        person_name = ""
        person_paths: list[str] = []

        # Resolve person_id via PeopleStore first; fall back to treating parameter as direct person name
        try:
            pstore = _get_fn("get_people_store", get_people_store)(_get_people_db())
            match = pstore.get_person(str(person_id))
            if match is not None:
                person_name = str(match.get("name") or "").strip()
                person_paths = list(pstore.get_files_for_person(str(match["person_id"])))
            else:
                person_name = str(person_id or "").strip()
        except Exception:
            person_name = str(person_id or "").strip()

        if not person_name and not person_paths:
            raise HTTPException(status_code=404, detail="Person not found")

        # Optional head-pose bonus from cached face:v3 (zero ONNX inference)
        face_pose_by_path: dict[str, str] = {}
        if person_paths:
            try:
                hc = _get_fn("get_hash_cache", get_hash_cache)()
                keys: list[tuple[str, int, int]] = []
                for p in person_paths[:2000]:
                    try:
                        st = os.stat(win_long_path(p))
                        keys.append((p, int(st.st_size), int(st.st_mtime_ns)))
                    except OSError:
                        continue
                if keys:
                    fmap = hc.get_many(FACE_CACHE_ALGO, keys)
                    for (p, _sz, _mt), raw_f in fmap.items():
                        if isinstance(raw_f, str) and raw_f.startswith("{"):
                            try:
                                fobj = json.loads(raw_f)
                                pose = str(fobj.get("head_pose") or "").strip().lower()
                                if pose:
                                    face_pose_by_path[p] = pose
                            except ValueError:
                                pass
            except Exception:
                pass

        res = store.get_person_yearly_evolution(
            person_name=person_name,
            person_paths=person_paths or None,
            include_offline=include_offline,
            face_pose_by_path=face_pose_by_path or None,
        )
        return {"ok": True, "person_id": str(person_id), **res}

    @router.get("/api/library/time-travel/location")
    def get_location_time_travel(
        lat: float = Query(..., ge=-90.0, le=90.0),
        lon: float = Query(..., ge=-180.0, le=180.0),
        radius_m: float = Query(default=150.0, ge=25.0, le=5000.0),
        include_offline: bool = Query(default=False),
    ) -> dict[str, Any]:
        store = ctx.get_library_store()
        try:
            res = store.get_location_time_travel(
                lat=lat,
                lon=lon,
                radius_m=radius_m,
                include_offline=include_offline,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, **res}

    @router.get("/api/export/presets")
    def get_export_presets() -> dict[str, Any]:
        from backend.export_pipeline import list_export_presets

        return {"ok": True, "presets": list_export_presets()}

    @router.post("/api/export/privacy-batch")
    def post_privacy_safe_export(payload: dict[str, Any]) -> dict[str, Any]:
        from backend.export_pipeline import (
            PrivacyExportOptions,
            export_privacy_safe_batch,
            resolve_export_preset,
        )

        raw_paths = payload.get("paths")
        if not isinstance(raw_paths, list) or not raw_paths:
            raise HTTPException(status_code=400, detail="At least one photo path is required.")
        clean_paths = [str(p).strip() for p in raw_paths if isinstance(p, str) and p.strip()][:1000]
        if not clean_paths:
            raise HTTPException(status_code=400, detail="At least one photo path is required.")
        for p in clean_paths:
            require_allowed_path(p, allow_vault=False, allow_reference=True)

        preset = resolve_export_preset(str(payload.get("preset_id") or "")) or {}
        out_dir = str(payload.get("output_dir") or "").strip()
        if "\x00" in out_dir:
            raise HTTPException(status_code=400, detail="Invalid output_dir path.")
        if out_dir and ctx.is_path_protected(out_dir):
            raise HTTPException(status_code=403, detail="Cannot export into a protected reference folder.")
        if not out_dir:
            get_exports = deps.get("get_exports_dir")
            out_dir = os.path.join(
                get_exports() if callable(get_exports) else os.path.expanduser("~/.GlassBoxPhoto/exports"),
                f"web_export_{time.strftime('%Y%m%d_%H%M%S')}",
            )

        try:
            raw_wm_op = payload.get("watermark_opacity") if payload.get("watermark_opacity") is not None else preset.get("watermark_opacity", 0.45)
            wm_op = float(raw_wm_op)
            if not math.isfinite(wm_op):
                raise ValueError("watermark_opacity must be finite.")
            opts = PrivacyExportOptions(
                output_dir=out_dir,
                fmt=str(payload.get("format") or preset.get("fmt") or "jpeg"),
                quality=int(payload.get("quality") if payload.get("quality") is not None else preset.get("quality", 88)),
                max_edge=int(payload.get("max_edge") if payload.get("max_edge") is not None else preset.get("max_edge", 2048)),
                convert_srgb=bool(payload.get("convert_srgb", preset.get("convert_srgb", True))),
                strip_all_exif=bool(payload.get("strip_all_exif", preset.get("strip_all_exif", True))),
                strip_gps=bool(payload.get("strip_gps", preset.get("strip_gps", True))),
                strip_serials=bool(payload.get("strip_serials", preset.get("strip_serials", True))),
                copyright_notice=str(payload.get("copyright_notice") or ""),
                watermark_enabled=bool(payload.get("watermark_enabled", preset.get("watermark_enabled", False))),
                watermark_text=str(payload.get("watermark_text") or ""),
                watermark_position=str(payload.get("watermark_position") or preset.get("watermark_position") or "bottom_right"),
                watermark_opacity=wm_op,
                dry_run=bool(payload.get("dry_run", False)),
            )
            res = export_privacy_safe_batch(clean_paths, opts)
        except (TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, **res}

    @router.get("/api/export/print-presets")
    def get_print_size_presets() -> dict[str, Any]:
        from backend.export_pipeline import list_print_size_presets

        return {"ok": True, "presets": list_print_size_presets()}

    @router.post("/api/export/print-check")
    def post_print_dpi_check(payload: dict[str, Any]) -> dict[str, Any]:
        from backend.export_pipeline import check_photos_print_readiness

        raw_paths = payload.get("paths")
        proofing_token = str(payload.get("proofing_token") or "").strip()
        clean_paths: list[str] = []
        if proofing_token:
            mgr = ctx.get_proofing_portal()
            fb = mgr.get_feedback_for_desktop(proofing_token)
            if fb is None:
                raise HTTPException(status_code=404, detail="Proofing session not found.")
            fav_only = bool(payload.get("favorites_only", True))
            for it in fb.get("items") or []:
                v = it.get("vote") or {}
                if not fav_only or v.get("favorite") or int(v.get("rating") or 0) >= 4:
                    if it.get("path"):
                        clean_paths.append(str(it["path"]))
        elif isinstance(raw_paths, list):
            clean_paths = [str(p).strip() for p in raw_paths if isinstance(p, str) and p.strip()][:1000]
            for p in clean_paths:
                require_allowed_path(p, allow_vault=False, allow_reference=True)

        if not clean_paths:
            raise HTTPException(status_code=400, detail="No photos provided for print DPI check.")

        try:
            bleed_val = float(payload.get("bleed_mm") if payload.get("bleed_mm") is not None else 3.0)
            if not math.isfinite(bleed_val):
                raise ValueError("bleed_mm must be finite.")
            res = check_photos_print_readiness(
                clean_paths,
                preset_id=str(payload.get("preset_id") or "20x30"),
                width_cm=payload.get("width_cm"),
                height_cm=payload.get("height_cm"),
                bleed_mm=bleed_val,
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, **res}

    return router
