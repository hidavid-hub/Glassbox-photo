"""Isolated LAN Mobile Companion server for GlassBox Photo (v9.11.0).

Security architecture:
- OFF by default (main desktop app always stays bound strictly to 127.0.0.1).
- When started on user click, launches a separate, minimal FastAPI sub-app on
  the selected local LAN IPv4 interface and an ephemeral port.
- The LAN sub-app ONLY mounts Safe-Scope endpoints (browse Library, render
  previews, mark Winner/Reject, non-destructive XMP 1★–5★ rating, and
  PC -> Phone downloads). Zero delete/trash/settings/VLM/system endpoints exist.
- Authentication uses a 10-minute single-use pairing token embedded in an
  offline-generated QR SVG. First visit exchanges the token for a 256-bit
  HttpOnly, SameSite=Strict session cookie and redirects to /mobile.
"""

from __future__ import annotations

from datetime import datetime
import hmac
import io
import logging
import mimetypes
import os
import re
import secrets
import socket
import stat
import tempfile
import threading
import time
import zipfile
from typing import Any, Callable, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from backend.qr_svg import render_qr_data_uri
from backend.xmp_writer import normalize_xmp_naming, read_xmp_metadata, write_xmp_metadata
from config import (
    APP_NAME,
    APP_VERSION,
    SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
    WEB_UI_DIR,
)
from utils.helpers import win_long_path
from utils.image_io import open_image_safe

logger = logging.getLogger(__name__)

MOBILE_COOKIE_NAME = "dupfinder_mobile_sid"
PAIR_TOKEN_TTL_SEC = 600.0  # 10 minutes
SESSION_TTL_SEC = 43200.0  # 12 hours
MAX_ZIP_FILES = 100
MAX_ZIP_BYTES = 500 * 1024 * 1024  # 500 MB
MAX_UPLOAD_BYTES = 500 * 1024 * 1024  # 500 MB per uploaded photo/video
_ALLOWED_STATIC_FILES = frozenset({"mobile.css", "mobile.js", "styles_tokens.css", "glassbox_icon.png"})
_ALLOWED_UPLOAD_EXTS = frozenset(
    ext.lower()
    for ext in (*SUPPORTED_IMAGE_EXTENSIONS, *SUPPORTED_VIDEO_EXTENSIONS, ".tif", ".tiff", ".gif")
)
_IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
_SAFE_FILENAME_RE = re.compile(r'[^A-Za-z0-9._\- ()]+')
_CANONICAL_XMP_LABELS: dict[str, str] = {
    "": "",
    "red": "Red",
    "yellow": "Yellow",
    "green": "Green",
    "blue": "Blue",
    "purple": "Purple",
}
_VALID_CATALOG_PROVIDERS = ("lightroom", "darktable")
_VALID_CATALOG_STATUSES = ("in_catalog", "untracked", "catalog_edited", "catalog_rejected")


class MobileMarkRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    mark: str = Field(..., pattern=r"^(winner|reject|clear)$")


class MobileRateRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    rating: Optional[int] = Field(None, ge=-1, le=5)
    label: Optional[str] = Field(None, max_length=32)


class MobileZipDownloadRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=MAX_ZIP_FILES)
    scope: Optional[str] = Field(default=None, pattern=r"^(all|winners|rejects|unmarked|album|session)$")
    album_id: Optional[int] = Field(default=None, ge=1)


def _is_usable_lan_ipv4(ip: str) -> bool:
    if not ip or not _IPV4_RE.match(ip):
        return False
    parts = [int(p) for p in ip.split(".")]
    if any(p < 0 or p > 255 for p in parts):
        return False
    if parts[0] in (0, 127):
        return False
    if parts[0] == 169 and parts[1] == 254:
        return False
    return True


def detect_local_lan_ips() -> list[dict[str, Any]]:
    """Detects local non-loopback IPv4 addresses, putting the default-route IP first."""
    primary_ip: Optional[str] = None
    for probe_target in (("10.255.255.255", 1), ("192.168.1.1", 1)):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(0.2)
                s.connect(probe_target)
                cand = s.getsockname()[0]
                if _is_usable_lan_ipv4(cand):
                    primary_ip = cand
                    break
        except OSError:
            continue

    seen: list[str] = []
    if primary_ip:
        seen.append(primary_ip)

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0])
            if _is_usable_lan_ipv4(ip) and ip not in seen:
                seen.append(ip)
    except OSError:
        pass

    results: list[dict[str, Any]] = []
    for idx, ip in enumerate(seen):
        is_primary = (ip == primary_ip) or (primary_ip is None and idx == 0)
        label = f"{ip} (Recommended)" if is_primary else ip
        results.append({"ip": ip, "primary": is_primary, "label": label})
    return results


def _parse_device_label(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    if "ipad" in ua:
        return "iPad"
    if "iphone" in ua:
        return "iPhone"
    if "android" in ua:
        return "Android Tablet" if "mobile" not in ua else "Android Phone"
    if "macintosh" in ua:
        return "Mac / iPad"
    if "windows" in ua:
        return "Windows Browser"
    if "linux" in ua:
        return "Linux Browser"
    return "Mobile Device"


def _sanitize_download_name(path: str) -> str:
    base = os.path.basename(path) or "photo.jpg"
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip(" .")
    return cleaned or "photo.jpg"


def _default_import_dir() -> str:
    home = os.path.expanduser("~")
    pictures = os.path.join(home, "Pictures")
    base = pictures if os.path.isdir(pictures) else home
    return os.path.join(base, "GlassBox_Mobile_Import")


def _compute_file_xxhash64(path: str) -> str:
    import xxhash

    h = xxhash.xxh64()
    with open(win_long_path(path), "rb") as f:
        while True:
            chunk = f.read(256 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _find_duplicate_in_dir(target_dir: str, file_size: int, digest: str) -> Optional[str]:
    """Quickly checks existing files in `target_dir` matching `file_size` for an identical `xxhash64`."""
    if not os.path.isdir(win_long_path(target_dir)):
        return None
    try:
        with os.scandir(win_long_path(target_dir)) as it:
            for entry in it:
                if not entry.is_file() or entry.name.startswith(".tmp_upload_"):
                    continue
                try:
                    if entry.stat().st_size != file_size:
                        continue
                    existing_hash = _compute_file_xxhash64(entry.path)
                    if existing_hash == digest:
                        return os.path.join(target_dir, entry.name)
                except OSError:
                    continue
    except OSError:
        return None
    return None


def _find_free_lan_port(bind_ip: str) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((bind_ip, 0))
        return int(s.getsockname()[1])


def _get_ctx_settings(ctx: Any) -> dict[str, Any]:
    get_fn = getattr(ctx, "get_settings", None)
    if callable(get_fn):
        try:
            res = get_fn()
            if isinstance(res, dict):
                return res
        except Exception:
            pass
    raw = getattr(ctx, "settings", None)
    if isinstance(raw, dict):
        lock = getattr(ctx, "lock", None)
        if lock is not None:
            with lock:
                return dict(raw)
        return dict(raw)
    return {}


def _broadcast_mobile_activity(ctx: Any, payload: dict[str, Any]) -> None:
    bcast = getattr(ctx, "broadcast", None)
    if callable(bcast):
        try:
            bcast("mobile_activity", payload)
        except Exception:
            pass


def _canonicalize_xmp_label(raw_label: str) -> str:
    cleaned = str(raw_label or "").strip().lower()
    if cleaned not in _CANONICAL_XMP_LABELS:
        raise HTTPException(
            status_code=400,
            detail="Invalid XMP color label. Allowed values: Red, Yellow, Green, Blue, Purple, or empty string.",
        )
    return _CANONICAL_XMP_LABELS[cleaned]


def _get_preview_cache_context(ctx: Any) -> tuple[bool, str]:
    settings = _get_ctx_settings(ctx)
    show_edited = bool(settings.get("show_catalog_edited_previews", True))
    get_adapter = getattr(ctx, "get_active_catalog_adapter", None)
    if callable(get_adapter):
        raw_prov = str(settings.get("catalog_provider") or "lightroom").strip().lower()
        cat_provider = raw_prov if raw_prov in _VALID_CATALOG_PROVIDERS else "lightroom"
        try:
            adapter = get_adapter(refresh=False)
        except TypeError:
            adapter = get_adapter()
        active_prov = (
            str(getattr(adapter, "provider", "") or cat_provider).strip().lower()
            if adapter is not None
            else cat_provider
        )
        if active_prov not in _VALID_CATALOG_PROVIDERS:
            active_prov = cat_provider
        return show_edited, f"{active_prov}{1 if adapter is not None else 0}"

    dt_adapter = getattr(ctx, "darktable_adapter", None)
    lr_index = getattr(ctx, "lightroom_index", None)
    if dt_adapter is not None:
        return show_edited, "darktable1"
    if lr_index is not None:
        return show_edited, "lightroom1"
    return show_edited, ""


def _etag_matches(if_none_match: Optional[str], etag: str) -> bool:
    if not if_none_match:
        return False
    raw = if_none_match.strip()
    if raw == "*" or raw == etag:
        return True
    target_opaque = etag[2:] if etag.startswith("W/") else etag
    for tok in raw.split(","):
        t = tok.strip()
        if t == etag or t == "*":
            return True
        t_opaque = t[2:] if t.startswith("W/") else t
        if t_opaque == target_opaque:
            return True
    return False


def _authorize_library_path(ctx: Any, raw_path: str) -> str:
    if not isinstance(raw_path, str) or not raw_path or "\x00" in raw_path:
        raise HTTPException(status_code=400, detail="Invalid file path")
    resolved = os.path.realpath(os.path.abspath(raw_path))

    allowed = False
    is_allowed_fn = getattr(ctx, "is_path_allowed", None)
    if callable(is_allowed_fn):
        try:
            allowed = bool(is_allowed_fn(resolved, allow_vault=False, allow_reference=False))
        except TypeError:
            allowed = bool(is_allowed_fn(resolved))

    if not allowed:
        allowed_roots: list[str] = []
        try:
            store = ctx.get_library_store()
            for root in store.list_roots():
                rp = str(root.get("path") or "")
                if rp:
                    allowed_roots.append(rp)
        except Exception:
            pass
        lock = getattr(ctx, "lock", None)
        if lock is not None:
            with lock:
                for f in (getattr(ctx, "folders", None) or []):
                    if f:
                        allowed_roots.append(str(f))
        else:
            for f in (getattr(ctx, "folders", None) or []):
                if f:
                    allowed_roots.append(str(f))

        resolved_nc = os.path.normcase(resolved)
        for root_path in allowed_roots:
            try:
                resolved_root_nc = os.path.normcase(os.path.realpath(root_path))
                if os.path.commonpath([resolved_nc, resolved_root_nc]) == resolved_root_nc:
                    allowed = True
                    break
            except (ValueError, OSError):
                continue

    if not allowed:
        raise HTTPException(status_code=403, detail="Path outside indexed Library or active Session folders")
    return resolved


def _require_library_path_with_stat(ctx: Any, raw_path: str) -> tuple[str, os.stat_result]:
    resolved = _authorize_library_path(ctx, raw_path)
    try:
        st = os.stat(win_long_path(resolved))
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail="File not found")
    if not stat.S_ISREG(st.st_mode):
        raise HTTPException(status_code=404, detail="File not found")
    return resolved, st


def _require_library_path(ctx: Any, raw_path: str) -> str:
    resolved, _st = _require_library_path_with_stat(ctx, raw_path)
    return resolved


def _render_preview_jpeg(
    path: str,
    max_dim: int,
    ctx: Any,
) -> bytes:
    """Renders a crisp EXIF-oriented JPEG preview (respecting catalog edited previews)."""
    max_dim = max(160, min(1600, int(max_dim)))
    settings = _get_ctx_settings(ctx)
    show_edited = bool(settings.get("show_catalog_edited_previews", True))

    if show_edited:
        try:
            from backend.catalog_previews import (
                resolve_catalog_edited_preview,
                resolve_darktable_edited_preview,
                resolve_lightroom_edited_preview,
            )

            get_adapter = getattr(ctx, "get_active_catalog_adapter", None)
            if callable(get_adapter):
                try:
                    adapter = get_adapter(refresh=False)
                except TypeError:
                    adapter = get_adapter()
                if adapter is not None:
                    resolved_ed = resolve_catalog_edited_preview(
                        adapter, path, target_size=max_dim, enabled=True
                    )
                    if resolved_ed is not None:
                        return resolved_ed[0]

            lock = getattr(ctx, "lock", None)
            if lock is not None:
                with lock:
                    dt_adapter = getattr(ctx, "darktable_adapter", None)
                    lr_index = getattr(ctx, "lightroom_index", None)
            else:
                dt_adapter = getattr(ctx, "darktable_adapter", None)
                lr_index = getattr(ctx, "lightroom_index", None)
            if dt_adapter is not None and hasattr(dt_adapter, "lookup") and getattr(dt_adapter, "catalog_path", None):
                dt_meta = dt_adapter.lookup(path)
                dt_edited = bool(dt_meta.get("edited")) if isinstance(dt_meta, dict) else bool(getattr(dt_meta, "edited", False))
                dt_img_id = dt_meta.get("image_id") if isinstance(dt_meta, dict) else getattr(dt_meta, "image_id", None)
                if dt_meta is not None and dt_edited:
                    dt_jpg = resolve_darktable_edited_preview(
                        dt_adapter.catalog_path,
                        dt_img_id,
                        target_size=max_dim,
                    )
                    if dt_jpg:
                        return dt_jpg
            if lr_index is not None and hasattr(lr_index, "lookup") and getattr(lr_index, "catalog_path", None):
                lr_meta = lr_index.lookup(path)
                lr_edited = bool(lr_meta.get("edited")) if isinstance(lr_meta, dict) else bool(getattr(lr_meta, "edited", False))
                lr_img_id = lr_meta.get("image_id") if isinstance(lr_meta, dict) else getattr(lr_meta, "image_id", None)
                if lr_meta is not None and lr_edited:
                    lr_jpg = resolve_lightroom_edited_preview(
                        lr_index.catalog_path,
                        lr_img_id,
                        target_size=max_dim,
                    )
                    if lr_jpg:
                        return lr_jpg
        except Exception as exc:
            logger.debug("Mobile edited preview lookup skipped for %s: %s", path, exc)

    if path.lower().endswith(SUPPORTED_VIDEO_EXTENSIONS):
        from backend.video_utils import extract_video_thumbnail

        frame = extract_video_thumbnail(path, (max_dim, max_dim))
        if frame is None:
            raise RuntimeError("Video thumbnail unavailable")
        if frame.mode != "RGB":
            frame = frame.convert("RGB")
        buf_v = io.BytesIO()
        frame.save(buf_v, format="JPEG", quality=84, optimize=False)
        return buf_v.getvalue()

    with open_image_safe(win_long_path(path), max_dim=max_dim) as img:
        exif = img.getexif()
        orientation = int(exif.get(274, 1) or 1) if exif else 1
        if getattr(img, "format", None) == "JPEG":
            try:
                img.draft("RGB", (int(max_dim * 2), int(max_dim * 2)))
            except Exception:
                pass
        if max(img.width, img.height) > max_dim:
            img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS, reducing_gap=2.0)
        if orientation != 1:
            try:
                img = ImageOps.exif_transpose(img)
            except Exception:
                pass
        if img.mode != "RGB":
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=84, optimize=False)
        return buf.getvalue()


def create_mobile_subapp(
    manager: "MobileCompanionManager",
    ctx: Any,
    web_ui_dir: Optional[str] = None,
) -> FastAPI:
    """Builds the isolated Safe-Scope FastAPI sub-app for LAN phone/tablet access."""
    ui_root = web_ui_dir or WEB_UI_DIR
    subapp = FastAPI(
        title=f"{APP_NAME} Mobile Companion",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @subapp.middleware("http")
    async def _mobile_security_headers(request: Request, call_next: Callable[..., Any]) -> Response:
        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "img-src 'self' data: blob:; "
            "style-src 'self'; "
            "script-src 'self'; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "frame-ancestors 'none'"
        )
        return response

    def _require_session(request: Request) -> dict[str, Any]:
        sid = request.cookies.get(MOBILE_COOKIE_NAME, "")
        sess = manager.validate_session(sid)
        if sess is None:
            raise HTTPException(
                status_code=401,
                detail="Not paired or session disconnected. Please scan the QR code on your PC.",
            )
        return sess

    def _collect_session_paths() -> list[str]:
        """Returns unique active Session photo paths (excluding processed/deleted paths)."""
        raw_dups: list[Any] = []
        processed: set[str] = set()
        lock = getattr(ctx, "lock", None)
        if lock is not None:
            with lock:
                raw_dups = list(getattr(ctx, "duplicates", None) or [])
                st_obj = getattr(ctx, "state", None)
                if st_obj is not None:
                    processed = {os.path.normcase(str(p)) for p in (getattr(st_obj, "processed_paths", None) or [])}
        else:
            raw_dups = list(getattr(ctx, "duplicates", None) or [])

        seen: set[str] = set()
        out: list[str] = []
        for entry in raw_dups:
            candidates: list[Any] = []
            if isinstance(entry, dict):
                metas = entry.get("metas")
                if isinstance(metas, list):
                    for m in metas:
                        if isinstance(m, dict) and isinstance(m.get("path"), str):
                            candidates.append(m["path"])
                else:
                    candidates = list(entry.get("files") or entry.get("paths") or [])
            elif isinstance(entry, (list, tuple)):
                if len(entry) == 2 and isinstance(entry[1], (list, tuple)):
                    candidates = list(entry[1])
                else:
                    candidates = list(entry)
            else:
                continue
            for p in candidates:
                ps = str(p or "").strip()
                if not ps:
                    continue
                norm = os.path.normcase(ps)
                if norm in processed or norm in seen:
                    continue
                seen.add(norm)
                out.append(ps)
        return out

    @subapp.get("/")
    def mobile_root() -> RedirectResponse:
        return RedirectResponse(url="/mobile", status_code=302)

    _pair_fail_lock = threading.Lock()
    _pair_failures: dict[str, list[float]] = {}
    _pair_rate_window_sec = 300.0
    _pair_rate_max_fails = 10

    @subapp.get("/mobile", response_model=None)
    def mobile_index(
        request: Request,
        token: Optional[str] = Query(default=None),
    ) -> Response:
        if token:
            remote_ip = request.client.host if request.client else "unknown"
            now = time.monotonic()
            with _pair_fail_lock:
                recent = [t for t in _pair_failures.get(remote_ip, []) if (now - t) < _pair_rate_window_sec]
                if len(recent) >= _pair_rate_max_fails:
                    _pair_failures[remote_ip] = recent
                    raise HTTPException(
                        status_code=429,
                        detail="Too many failed pairing attempts. Try again in a few minutes.",
                    )
                if recent:
                    _pair_failures[remote_ip] = recent
                else:
                    _pair_failures.pop(remote_ip, None)

            ua = request.headers.get("user-agent", "")
            session_token = manager.consume_pairing_token(token, remote_ip=remote_ip, user_agent=ua)
            if session_token is not None:
                with _pair_fail_lock:
                    _pair_failures.pop(remote_ip, None)
                resp = RedirectResponse(url="/mobile", status_code=302)
                resp.set_cookie(
                    key=MOBILE_COOKIE_NAME,
                    value=session_token,
                    max_age=int(SESSION_TTL_SEC),
                    httponly=True,
                    samesite="strict",
                    path="/",
                )
                return resp

            with _pair_fail_lock:
                _pair_failures.setdefault(remote_ip, []).append(time.monotonic())

        html_path = os.path.join(ui_root, "mobile.html")
        if not os.path.isfile(html_path):
            raise HTTPException(status_code=404, detail="mobile.html not found")
        with open(html_path, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())

    @subapp.get("/mobile/manifest.json")
    def mobile_manifest() -> JSONResponse:
        return JSONResponse(
            content={
                "name": f"{APP_NAME} Mobile",
                "short_name": "GlassBox",
                "start_url": "/mobile",
                "display": "standalone",
                "background_color": "#0b1120",
                "theme_color": "#0b1120",
                "icons": [
                    {
                        "src": "/mobile/static/glassbox_icon.png",
                        "sizes": "256x256",
                        "type": "image/png",
                        "purpose": "any maskable",
                    }
                ],
            }
        )

    @subapp.get("/mobile/static/{filename}")
    def mobile_static(filename: str) -> FileResponse:
        if filename not in _ALLOWED_STATIC_FILES:
            raise HTTPException(status_code=404, detail="Static asset not found")
        full_path = os.path.join(ui_root, filename)
        if not os.path.isfile(full_path):
            raise HTTPException(status_code=404, detail="Static asset missing")
        if filename.endswith(".css"):
            media_type = "text/css"
        elif filename.endswith(".png"):
            media_type = "image/png"
        else:
            media_type = "application/javascript"
        return FileResponse(full_path, media_type=media_type)

    @subapp.get("/mobile/api/status")
    def mobile_api_status(request: Request) -> dict[str, Any]:
        sess = _require_session(request)
        store = ctx.get_library_store()
        all_res = store.query_items(limit=1, offset=0)
        win_res = store.query_items(survey_mark="winner", limit=1, offset=0)
        rej_res = store.query_items(survey_mark="loser", limit=1, offset=0)
        unmarked_cnt = (
            int(store.count_unmarked_online_items())
            if callable(getattr(store, "count_unmarked_online_items", None))
            else int(store.query_items(survey_mark="unmarked", limit=1, offset=0).get("total", 0))
        )
        collections = store.list_collections()
        albums_out: list[dict[str, Any]] = []
        for c in collections:
            ckind = str(c.get("kind") or "manual")
            if ckind not in ("manual", "smart"):
                continue
            cid = int(c["id"])
            cnt = int(c.get("item_count") or 0)
            if ckind == "smart" and cnt == 0:
                try:
                    cnt = int(store.query_items(collection_id=cid, limit=1, offset=0).get("total", 0))
                except Exception:
                    cnt = 0
            albums_out.append(
                {
                    "id": cid,
                    "name": str(c.get("name") or ""),
                    "kind": ckind,
                    "count": cnt,
                    "item_count": cnt,
                }
            )
        session_paths = _collect_session_paths()
        return {
            "paired": True,
            "app_version": APP_VERSION,
            "device_id": sess["device_id"],
            "device_label": sess["device_label"],
            "library_total": int(all_res.get("total", 0)),
            "session_count": len(session_paths),
            "winners_count": int(win_res.get("total", 0)),
            "rejects_count": int(rej_res.get("total", 0)),
            "unmarked_count": unmarked_cnt,
            "albums": albums_out,
        }

    def _compute_smart_album_catalog_ids(store: Any, smart_query: dict[str, Any]) -> Optional[set[int]]:
        cs_clean = str(smart_query.get("catalog_status") or "").strip().lower()
        if cs_clean not in _VALID_CATALOG_STATUSES:
            return None
        get_adapter = getattr(ctx, "get_active_catalog_adapter", None)
        adapter = get_adapter() if callable(get_adapter) else None
        if adapter is None or not adapter.is_connected():
            return None
        adapter.refresh_if_changed()
        scoped_roots: list[int] = []
        if smart_query.get("root_id") is not None:
            scoped_roots.append(int(smart_query["root_id"]))
        for rid in smart_query.get("root_ids") or []:
            if rid is not None and int(rid) not in scoped_roots:
                scoped_roots.append(int(rid))
        id_paths = store.get_scoped_id_paths(
            root_ids=scoped_roots or None,
            include_offline=False,
        )
        matched: set[int] = set()
        for mid, cpath in id_paths:
            meta = adapter.lookup(cpath)
            if cs_clean == "untracked":
                if meta is None:
                    matched.add(mid)
            elif meta is not None:
                if cs_clean == "in_catalog":
                    matched.add(mid)
                elif cs_clean == "catalog_edited":
                    is_ed = bool(meta.get("edited")) if isinstance(meta, dict) else bool(getattr(meta, "edited", False))
                    if is_ed:
                        matched.add(mid)
                elif cs_clean == "catalog_rejected":
                    is_rej = (
                        bool(meta.get("rejected") or meta.get("pick") == -1)
                        if isinstance(meta, dict)
                        else bool(getattr(meta, "rejected", False) or getattr(meta, "pick", 0) == -1)
                    )
                    if is_rej:
                        matched.add(mid)
        return matched

    @subapp.get("/mobile/api/photos")
    def mobile_api_photos(
        request: Request,
        scope: str = Query(default="all", pattern=r"^(all|session|winners|rejects|losers|unmarked|album)$"),
        album_id: Optional[int] = Query(default=None, ge=1),
        q: str = Query(default=""),
        rating_min: Optional[int] = Query(default=None, ge=1, le=5),
        xmp_label: str = Query(default=""),
        limit: int = Query(default=60, ge=1, le=120),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        _require_session(request)
        store = ctx.get_library_store()
        q_clean = str(q or "").strip()[:200]
        label_clean = str(xmp_label or "").strip()

        if scope == "session":
            session_paths = _collect_session_paths()
            indexed_by_norm = (
                store.get_items_by_paths(session_paths)
                if session_paths and callable(getattr(store, "get_items_by_paths", None))
                else {}
            )
            settings = _get_ctx_settings(ctx)
            naming = normalize_xmp_naming(settings.get("xmp_sidecar_naming", "filename"))
            xmp_names_by_dir: dict[str, set[str]] = {}
            xmp_meta_by_norm: dict[str, dict[str, Any]] = {}

            for p in session_paths:
                canon_norm = os.path.normcase(os.path.normpath(os.path.abspath(p)))
                if canon_norm in indexed_by_norm:
                    continue
                parent_dir = os.path.dirname(p)
                dir_key = os.path.normcase(os.path.normpath(parent_dir))
                if dir_key not in xmp_names_by_dir:
                    names_set: set[str] = set()
                    try:
                        with os.scandir(win_long_path(parent_dir)) as it_dir:
                            for ent in it_dir:
                                if ent.name.lower().endswith(".xmp"):
                                    names_set.add(ent.name.lower())
                    except OSError:
                        pass
                    xmp_names_by_dir[dir_key] = names_set
                dir_xmps = xmp_names_by_dir[dir_key]
                if dir_xmps:
                    base_low = os.path.basename(p).lower()
                    stem_low = os.path.splitext(base_low)[0]
                    if f"{base_low}.xmp" in dir_xmps or f"{stem_low}.xmp" in dir_xmps:
                        try:
                            xmp_meta_by_norm[canon_norm] = read_xmp_metadata(p, preferred_naming=naming)
                        except Exception:
                            pass

            needle = q_clean.lower()
            label_low = label_clean.lower()
            filtered_entries: list[tuple[str, Optional[dict[str, Any]], Optional[int], str]] = []
            for p in session_paths:
                canon_norm = os.path.normcase(os.path.normpath(os.path.abspath(p)))
                idx_item = indexed_by_norm.get(canon_norm)
                disk_xmp = xmp_meta_by_norm.get(canon_norm)
                if idx_item is not None:
                    it_rating = idx_item.get("xmp_rating")
                    it_label = str(idx_item.get("xmp_label") or "")
                elif disk_xmp is not None:
                    it_rating = disk_xmp.get("rating")
                    it_label = str(disk_xmp.get("label") or "")
                else:
                    it_rating = None
                    it_label = ""

                if needle:
                    matched_q = needle in os.path.basename(p).lower() or needle in p.lower()
                    if not matched_q and idx_item is not None:
                        matched_q = (
                            needle in str(idx_item.get("place_tag") or "").lower()
                            or needle in str(idx_item.get("ocr_text") or "").lower()
                            or any(needle in str(t).lower() for t in (idx_item.get("xmp_tags") or []))
                        )
                    if not matched_q:
                        continue
                if rating_min is not None:
                    if it_rating is None or int(it_rating) < int(rating_min):
                        continue
                if label_low:
                    if it_label.strip().lower() != label_low:
                        continue
                filtered_entries.append((p, idx_item, it_rating, it_label))

            total = len(filtered_entries)
            page_entries = filtered_entries[offset : offset + limit]
            marks_data = store.get_survey_marks()
            win_set = {os.path.normcase(p) for p in marks_data.get("winners", [])}
            rej_set = {os.path.normcase(p) for p in marks_data.get("losers", [])}
            items: list[dict[str, Any]] = []
            for idx, (p, idx_item, it_rating, it_label) in enumerate(page_entries):
                norm = os.path.normcase(os.path.normpath(os.path.abspath(p)))
                raw_norm = os.path.normcase(p)
                if norm in win_set or raw_norm in win_set:
                    ui_mark = "winner"
                elif norm in rej_set or raw_norm in rej_set:
                    ui_mark = "reject"
                else:
                    ui_mark = ""
                fsize = int(idx_item.get("size") or 0) if idx_item is not None else 0
                if fsize <= 0:
                    try:
                        fsize = os.path.getsize(win_long_path(p))
                    except OSError:
                        fsize = 0
                items.append(
                    {
                        "id": int(idx_item["id"]) if (idx_item and idx_item.get("id") is not None) else -(offset + idx + 1),
                        "canonical_path": p,
                        "filename": os.path.basename(p),
                        "ext": os.path.splitext(p)[1].lower(),
                        "size": fsize,
                        "width": int(idx_item.get("width") or 0) if idx_item else 0,
                        "height": int(idx_item.get("height") or 0) if idx_item else 0,
                        "exif_ts": idx_item.get("exif_ts") if idx_item else None,
                        "camera_model": str(idx_item.get("camera") or "") if idx_item else "",
                        "lens_model": str(idx_item.get("lens") or "") if idx_item else "",
                        "sharpness": idx_item.get("sharpness") if idx_item else None,
                        "quality_score": idx_item.get("quality_score") if idx_item else None,
                        "xmp_rating": it_rating,
                        "xmp_label": it_label,
                        "survey_mark": ui_mark,
                    }
                )
            return {
                "items": items,
                "total": total,
                "offset": offset,
                "limit": limit,
                "has_more": (offset + len(items)) < total,
            }

        if scope == "album" and album_id is None:
            return {
                "items": [],
                "total": 0,
                "offset": offset,
                "limit": limit,
                "has_more": False,
            }

        query_kwargs: dict[str, Any] = {
            "limit": limit,
            "offset": offset,
            "sort": "date_desc",
        }
        if scope == "winners":
            query_kwargs["survey_mark"] = "winner"
        elif scope in ("rejects", "losers"):
            query_kwargs["survey_mark"] = "loser"
        elif scope == "unmarked":
            query_kwargs["survey_mark"] = "unmarked"

        if album_id is not None:
            col = store.get_collection(int(album_id)) if callable(getattr(store, "get_collection", None)) else None
            if col is None:
                return {
                    "items": [],
                    "total": 0,
                    "offset": offset,
                    "limit": limit,
                    "has_more": False,
                }
            query_kwargs["collection_id"] = int(album_id)
            if str(col.get("kind") or "") == "smart":
                sq = col.get("query") or {}
                if sq.get("sort"):
                    query_kwargs["sort"] = str(sq["sort"])
                cat_allowed = _compute_smart_album_catalog_ids(store, sq)
                if cat_allowed is not None:
                    query_kwargs["allowed_media_ids"] = cat_allowed

        if rating_min is not None:
            query_kwargs["min_rating"] = int(rating_min)
        if label_clean:
            query_kwargs["xmp_label"] = label_clean
        if q_clean:
            query_kwargs["q"] = q_clean

        res = store.query_items(**query_kwargs)
        raw_items = list(res.get("items") or [])

        items = []
        for it in raw_items:
            raw_mark = str(it.get("survey_mark") or "")
            ui_mark = "reject" if raw_mark == "loser" else raw_mark
            items.append(
                {
                    "id": it.get("id"),
                    "canonical_path": it.get("canonical_path") or "",
                    "filename": it.get("filename") or os.path.basename(it.get("canonical_path") or ""),
                    "ext": it.get("ext") or "",
                    "size": int(it.get("size") or 0),
                    "width": int(it.get("width") or 0),
                    "height": int(it.get("height") or 0),
                    "exif_ts": it.get("exif_ts"),
                    "camera_model": it.get("camera_model") or it.get("camera") or "",
                    "lens_model": it.get("lens_model") or it.get("lens") or "",
                    "sharpness": it.get("sharpness"),
                    "quality_score": it.get("quality_score"),
                    "xmp_rating": it.get("xmp_rating"),
                    "xmp_label": str(it.get("xmp_label") or ""),
                    "survey_mark": ui_mark,
                }
            )
        total = int(res.get("total", len(items)))
        return {
            "items": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": (offset + len(items)) < total,
        }

    @subapp.get("/mobile/api/preview")
    def mobile_api_preview(
        request: Request,
        path: str = Query(..., min_length=1, max_length=4096),
        max_dim: Optional[int] = Query(default=None),
        dim: Optional[int] = Query(default=None),
    ) -> Response:
        _require_session(request)
        target, st = _require_library_path_with_stat(ctx, path)
        raw_dim = max_dim if max_dim is not None else (dim if dim is not None else 480)
        eff_dim = max(160, min(1600, int(raw_dim or 480)))

        mtime_ns = int(st.st_mtime_ns)
        file_size = int(st.st_size)
        etag = f'W/"m-{mtime_ns:x}-{file_size:x}-{eff_dim}"'
        resp_headers = {
            "Cache-Control": "private, max-age=120",
            "ETag": etag,
        }

        if _etag_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=resp_headers)

        show_edited, cat_sig = _get_preview_cache_context(ctx)
        cache_key = (os.path.normcase(target), eff_dim, mtime_ns, file_size, show_edited, cat_sig)

        get_thumb = getattr(ctx, "get_thumb_bytes", None)
        put_thumb = getattr(ctx, "put_thumb_bytes", None)
        get_prev = getattr(ctx, "get_preview_bytes", None)
        put_prev = getattr(ctx, "put_preview_bytes", None)

        if eff_dim <= 512 and callable(get_thumb):
            cached = get_thumb(cache_key)
            if cached is not None:
                return Response(content=cached, media_type="image/jpeg", headers=resp_headers)
        elif eff_dim > 512 and callable(get_prev):
            cached = get_prev(cache_key)
            if cached is not None:
                return Response(content=cached, media_type="image/jpeg", headers=resp_headers)

        try:
            jpg = _render_preview_jpeg(target, max_dim=eff_dim, ctx=ctx)
        except Exception as exc:
            logger.debug("Mobile preview failed for %s: %s", target, exc)
            raise HTTPException(status_code=500, detail="Preview render failed")

        if eff_dim <= 512 and callable(put_thumb):
            put_thumb(cache_key, jpg)
        elif eff_dim > 512 and callable(put_prev):
            put_prev(cache_key, jpg)

        return Response(
            content=jpg,
            media_type="image/jpeg",
            headers=resp_headers,
        )

    @subapp.post("/mobile/api/mark")
    def mobile_api_mark(request: Request, req: MobileMarkRequest) -> dict[str, Any]:
        _require_session(request)
        target = _require_library_path(ctx, req.path)
        store = ctx.get_library_store()
        saved = store.set_survey_mark(target, None if req.mark == "clear" else req.mark)
        applied = "reject" if saved == "loser" else saved
        _broadcast_mobile_activity(
            ctx,
            {"action": "mark", "path": target, "mark": saved},
        )
        return {"ok": True, "path": target, "survey_mark": applied}

    @subapp.post("/mobile/api/rate")
    def mobile_api_rate(request: Request, req: MobileRateRequest) -> dict[str, Any]:
        _require_session(request)
        if req.rating is None and req.label is None:
            raise HTTPException(
                status_code=400,
                detail="At least one of 'rating' or 'label' must be provided.",
            )
        canon_label: Optional[str] = None
        if req.label is not None:
            canon_label = _canonicalize_xmp_label(req.label)

        target, _st = _require_library_path_with_stat(ctx, req.path)
        settings = _get_ctx_settings(ctx)
        naming = normalize_xmp_naming(settings.get("xmp_sidecar_naming", "filename"))

        xmp_kwargs: dict[str, Any] = {"naming": naming}
        if req.rating is not None:
            xmp_kwargs["rating"] = int(req.rating)
        if canon_label is not None:
            xmp_kwargs["label"] = canon_label

        try:
            write_res = write_xmp_metadata(target, **xmp_kwargs)
        except Exception as exc:
            logger.warning("Mobile XMP metadata write failed for %s: %s", target, exc)
            raise HTTPException(status_code=500, detail="Failed to write XMP sidecar")

        sidecar_path = str(write_res.get("sidecar_path") or "")
        sc_mtime: Optional[float] = None
        if sidecar_path:
            try:
                sc_mtime = float(os.stat(win_long_path(sidecar_path)).st_mtime)
            except OSError:
                sc_mtime = None

        store = ctx.get_library_store()
        try:
            if req.rating is not None and canon_label is not None:
                if callable(getattr(store, "update_xmp_rating_and_label", None)):
                    store.update_xmp_rating_and_label(
                        target,
                        rating=int(req.rating),
                        label=canon_label,
                        xmp_mtime=sc_mtime,
                    )
                else:
                    store.upsert_xmp_metadata_by_path(target, rating=int(req.rating), label=canon_label)
            elif req.rating is not None:
                if callable(getattr(store, "update_xmp_rating", None)):
                    store.update_xmp_rating(target, int(req.rating), xmp_mtime=sc_mtime)
                else:
                    store.upsert_xmp_metadata_by_path(target, rating=int(req.rating))
            elif canon_label is not None:
                if callable(getattr(store, "update_xmp_label", None)):
                    store.update_xmp_label(target, canon_label, xmp_mtime=sc_mtime)
                else:
                    store.upsert_xmp_metadata_by_path(target, label=canon_label)
        except Exception:
            pass

        final_rating = int(req.rating) if req.rating is not None else write_res.get("rating")
        final_label = canon_label if canon_label is not None else str(write_res.get("label") or "")

        rate_event: dict[str, Any] = {
            "action": "rate",
            "path": target,
            "has_rating": req.rating is not None,
            "has_label": canon_label is not None,
        }
        if req.rating is not None:
            rate_event["rating"] = final_rating
        if canon_label is not None:
            rate_event["label"] = canon_label
        _broadcast_mobile_activity(ctx, rate_event)

        return {
            "ok": True,
            "path": target,
            "rating": final_rating,
            "xmp_rating": final_rating,
            "label": final_label,
            "xmp_label": final_label,
            "sidecar_path": sidecar_path,
        }

    @subapp.get("/mobile/api/download")
    def mobile_api_download(
        request: Request,
        path: str = Query(..., min_length=1, max_length=4096),
    ) -> FileResponse:
        _require_session(request)
        resolved, _st = _require_library_path_with_stat(ctx, path)
        long_p = win_long_path(resolved)
        fname = _sanitize_download_name(resolved)
        mime_type, _ = mimetypes.guess_type(resolved)
        return FileResponse(
            path=long_p,
            media_type=mime_type or "application/octet-stream",
            filename=fname,
        )

    @subapp.post("/mobile/api/download-zip")
    def mobile_api_download_zip(
        request: Request,
        req: MobileZipDownloadRequest,
    ) -> StreamingResponse:
        _require_session(request)
        store = ctx.get_library_store()
        candidate_paths: list[str] = []
        if req.paths:
            for p in req.paths[:MAX_ZIP_FILES]:
                candidate_paths.append(_require_library_path(ctx, p))
        elif req.scope == "winners":
            res = store.query_items(survey_mark="winner", limit=MAX_ZIP_FILES, offset=0)
            for it in res.get("items") or []:
                p = str(it.get("canonical_path") or "")
                if p:
                    candidate_paths.append(_authorize_library_path(ctx, p))
        elif req.scope == "rejects":
            res = store.query_items(survey_mark="loser", limit=MAX_ZIP_FILES, offset=0)
            for it in res.get("items") or []:
                p = str(it.get("canonical_path") or "")
                if p:
                    candidate_paths.append(_authorize_library_path(ctx, p))
        elif req.scope == "unmarked":
            res = store.query_items(survey_mark="unmarked", limit=MAX_ZIP_FILES, offset=0)
            for it in res.get("items") or []:
                p = str(it.get("canonical_path") or "")
                if p:
                    candidate_paths.append(_authorize_library_path(ctx, p))
        elif req.scope == "all":
            res = store.query_items(limit=MAX_ZIP_FILES, offset=0)
            for it in res.get("items") or []:
                p = str(it.get("canonical_path") or "")
                if p:
                    candidate_paths.append(_authorize_library_path(ctx, p))
        elif req.scope == "album" and req.album_id is not None:
            res = store.query_items(collection_id=req.album_id, limit=MAX_ZIP_FILES, offset=0)
            for it in res.get("items") or []:
                p = str(it.get("canonical_path") or "")
                if p:
                    candidate_paths.append(_authorize_library_path(ctx, p))
        elif req.scope == "session":
            for p in _collect_session_paths()[:MAX_ZIP_FILES]:
                candidate_paths.append(_authorize_library_path(ctx, p))

        if not candidate_paths:
            raise HTTPException(status_code=400, detail="No photos selected for download")

        spooled = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024)
        total_bytes = 0
        used_names: dict[str, int] = {}
        added = 0
        with zipfile.ZipFile(spooled, mode="w", compression=zipfile.ZIP_STORED) as zf:
            for p in candidate_paths:
                long_p = win_long_path(p)
                if not os.path.isfile(long_p):
                    continue
                fsize = os.path.getsize(long_p)
                if total_bytes + fsize > MAX_ZIP_BYTES:
                    break
                base = _sanitize_download_name(p)
                if base in used_names:
                    used_names[base] += 1
                    stem, ext = os.path.splitext(base)
                    arcname = f"{stem}_{used_names[base]}{ext}"
                else:
                    used_names[base] = 0
                    arcname = base
                zf.write(long_p, arcname=arcname)
                total_bytes += fsize
                added += 1

        if added == 0:
            spooled.close()
            raise HTTPException(status_code=404, detail="No readable files found for ZIP")

        spooled.seek(0)

        def _iter_zip() -> Any:
            try:
                while True:
                    chunk = spooled.read(256 * 1024)
                    if not chunk:
                        break
                    yield chunk
            finally:
                spooled.close()

        zip_label = "GlassBox_Winners.zip" if req.scope == "winners" else "GlassBox_Photos.zip"
        return StreamingResponse(
            _iter_zip(),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{zip_label}"'},
        )

    @subapp.post("/mobile/api/upload")
    async def mobile_api_upload(
        request: Request,
        filename: Optional[str] = Query(default=None, max_length=255),
    ) -> dict[str, Any]:
        """Streams a photo/video from Phone -> PC into import_dir with instant xxHash64 duplicate check."""
        _require_session(request)
        raw_name = (filename or request.headers.get("x-filename") or "upload.jpg").strip()
        clean_name = _sanitize_download_name(raw_name)
        ext = os.path.splitext(clean_name)[1].lower()
        if ext not in _ALLOWED_UPLOAD_EXTS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type '{ext or '(none)'}'. Only photos and videos are allowed.",
            )

        import_dir = manager.get_import_dir()
        os.makedirs(win_long_path(import_dir), exist_ok=True)

        import xxhash

        hasher = xxhash.xxh64()
        tmp_name = f".tmp_upload_{secrets.token_hex(8)}{ext}"
        tmp_path = os.path.join(import_dir, tmp_name)
        total_bytes = 0
        try:
            with open(win_long_path(tmp_path), "wb") as out_f:
                async for chunk in request.stream():
                    if not chunk:
                        continue
                    total_bytes += len(chunk)
                    if total_bytes > MAX_UPLOAD_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail="File exceeds 500 MB per-file upload limit.",
                        )
                    hasher.update(chunk)
                    out_f.write(chunk)

            if total_bytes == 0:
                raise HTTPException(status_code=400, detail="Uploaded file is empty.")

            digest = hasher.hexdigest()

            # Instant xxHash64 duplicate check against Library + existing import folder
            store = ctx.get_library_store()
            existing = store.find_path_by_xxhash(digest)
            if not existing:
                existing = _find_duplicate_in_dir(import_dir, total_bytes, digest)
            if existing:
                try:
                    os.remove(win_long_path(tmp_path))
                except OSError:
                    pass
                manager.record_import_event(
                    status="duplicate_skipped",
                    filename=clean_name,
                    size=total_bytes,
                )
                return {
                    "ok": True,
                    "status": "duplicate_skipped",
                    "filename": clean_name,
                    "existing_filename": os.path.basename(existing),
                    "xxhash": digest,
                    "size": total_bytes,
                }

            # Collision-safe destination filename (serialized under manager._lock to prevent TOCTOU overwrites)
            with manager._lock:
                dest_name = clean_name
                dest_path = os.path.join(import_dir, dest_name)
                stem, dot_ext = os.path.splitext(clean_name)
                counter = 1
                while os.path.exists(win_long_path(dest_path)):
                    dest_name = f"{stem}_{counter}{dot_ext}"
                    dest_path = os.path.join(import_dir, dest_name)
                    counter += 1

                os.replace(win_long_path(tmp_path), win_long_path(dest_path))
            resolved_dest = os.path.realpath(dest_path)

            # Auto-index into library.db if dest_path falls inside any registered Library root
            library_indexed = False
            try:
                matched_root_id: Optional[int] = None
                matched_root_len = -1
                for root in store.list_roots():
                    rpath = str(root.get("path") or "").strip()
                    if not rpath:
                        continue
                    resolved_root = os.path.realpath(rpath)
                    try:
                        if os.path.commonpath([
                            os.path.normcase(resolved_dest),
                            os.path.normcase(resolved_root),
                        ]) == os.path.normcase(resolved_root):
                            if len(resolved_root) > matched_root_len:
                                matched_root_len = len(resolved_root)
                                matched_root_id = int(root["id"])
                    except ValueError:
                        continue

                if matched_root_id is not None:
                    try:
                        st_dest = os.stat(win_long_path(resolved_dest))
                        file_mtime = float(st_dest.st_mtime)
                        file_size = int(st_dest.st_size)
                        file_mtime_ns = int(st_dest.st_mtime_ns)
                    except OSError:
                        file_mtime = time.time()
                        file_size = int(total_bytes)
                        file_mtime_ns = int(file_mtime * 1_000_000_000)

                    media_type = "video" if ext in SUPPORTED_VIDEO_EXTENSIONS else "image"
                    meta_fields: dict[str, Any] = {}
                    if media_type == "image":
                        try:
                            from backend.library_sync import _extract_basic_image_meta

                            meta_fields = _extract_basic_image_meta(resolved_dest) or {}
                        except Exception as meta_exc:
                            logger.debug(
                                "Mobile upload EXIF extract skipped for %s: %s",
                                resolved_dest,
                                meta_exc,
                            )
                            meta_fields = {}

                    exif_ts = meta_fields.get("exif_ts")
                    ts_for_ym = float(exif_ts) if exif_ts is not None else file_mtime
                    try:
                        dt = datetime.fromtimestamp(ts_for_ym)
                        yr: Optional[int] = int(dt.year)
                        mo: Optional[int] = int(dt.month)
                    except (OSError, OverflowError, ValueError):
                        yr = None
                        mo = None

                    upserted = store.upsert_items(
                        [
                            {
                                "canonical_path": resolved_dest,
                                "root_id": matched_root_id,
                                "filename": dest_name,
                                "ext": ext,
                                "media_type": media_type,
                                "size": file_size,
                                "mtime": file_mtime,
                                "width": int(meta_fields.get("width") or 0),
                                "height": int(meta_fields.get("height") or 0),
                                "exif_ts": exif_ts,
                                "year": yr,
                                "month": mo,
                                "camera": str(meta_fields.get("camera") or ""),
                                "lens": str(meta_fields.get("lens") or ""),
                                "focal_35mm": meta_fields.get("focal_35mm"),
                                "aperture": meta_fields.get("aperture"),
                                "exposure_time_sec": meta_fields.get("exposure_time_sec"),
                                "iso": meta_fields.get("iso"),
                                "lat": meta_fields.get("lat"),
                                "lon": meta_fields.get("lon"),
                                "place_tag": str(meta_fields.get("place_tag") or ""),
                            }
                        ]
                    )
                    library_indexed = upserted > 0
                    if library_indexed and callable(getattr(store, "set_item_xxhash", None)):
                        store.set_item_xxhash(
                            resolved_dest,
                            digest=digest,
                            size=file_size,
                            mtime_ns=file_mtime_ns,
                        )
            except Exception as idx_exc:
                logger.debug("Mobile upload auto-index skipped for %s: %s", dest_path, idx_exc)
                library_indexed = False

            manager.record_import_event(
                status="imported",
                filename=dest_name,
                size=total_bytes,
            )
            _broadcast_mobile_activity(
                ctx,
                {
                    "action": "upload",
                    "path": resolved_dest,
                    "filename": os.path.basename(resolved_dest),
                    "bytes": int(total_bytes),
                    "library_indexed": bool(library_indexed),
                },
            )
            return {
                "ok": True,
                "status": "imported",
                "filename": dest_name,
                "saved_filename": dest_name,
                "xxhash": digest,
                "size": total_bytes,
                "library_indexed": library_indexed,
            }
        except HTTPException:
            if os.path.exists(win_long_path(tmp_path)):
                try:
                    os.remove(win_long_path(tmp_path))
                except OSError:
                    pass
            raise
        except Exception as exc:
            if os.path.exists(win_long_path(tmp_path)):
                try:
                    os.remove(win_long_path(tmp_path))
                except OSError:
                    pass
            logger.warning("Mobile upload failed for %s: %s", clean_name, exc)
            raise HTTPException(status_code=500, detail="Failed to save uploaded file")

    # Mount strictly read-only Client Proofing Portal routes (/proofing/{token}/*) on the LAN server
    try:
        from web_api.routers.proofing import build_public_proofing_router

        subapp.include_router(build_public_proofing_router(ctx))
    except Exception as _pr_exc:
        logger.debug("Public proofing routes not mounted on LAN server: %s", _pr_exc)

    return subapp


class MobileCompanionManager:
    """Lifecycle, pairing token, and device session manager for the LAN Mobile Companion."""

    def __init__(self, ctx: Any, web_ui_dir: Optional[str] = None) -> None:
        self._ctx = ctx
        self._web_ui_dir = web_ui_dir or WEB_UI_DIR
        self._lock = threading.RLock()
        self._running = False
        self._bind_ip: Optional[str] = None
        self._port: int = 0
        self._server: Any = None
        self._thread: Optional[threading.Thread] = None
        self._pair_token: Optional[str] = None
        self._pair_token_expires: float = 0.0
        self._sessions: dict[str, dict[str, Any]] = {}
        self._import_dir_override: Optional[str] = None
        self._imported_count: int = 0
        self._duplicates_skipped: int = 0
        self._last_import_name: str = ""
        self._last_import_at: float = 0.0

    def get_import_dir(self) -> str:
        with self._lock:
            if self._import_dir_override:
                return self._import_dir_override
        settings = self._ctx.get_settings() if hasattr(self._ctx, "get_settings") else {}
        saved = str(settings.get("mobile_import_dir") or "").strip()
        if saved:
            return os.path.abspath(saved)
        return _default_import_dir()

    def set_import_dir(self, path: str) -> str:
        clean = os.path.abspath(str(path or "").strip())
        if not clean or "\x00" in clean:
            raise ValueError("Invalid import folder path.")
        os.makedirs(win_long_path(clean), exist_ok=True)
        with self._lock:
            self._import_dir_override = clean
        if hasattr(self._ctx, "update_settings"):
            try:
                self._ctx.update_settings({"mobile_import_dir": clean})
            except Exception:
                pass
        return clean

    def record_import_event(self, status: str, filename: str, size: int = 0) -> None:
        with self._lock:
            if status == "imported":
                self._imported_count += 1
            elif status == "duplicate_skipped":
                self._duplicates_skipped += 1
            self._last_import_name = str(filename or "")
            self._last_import_at = time.time()

    def _issue_token_locked(self) -> tuple[str, float]:
        token = secrets.token_urlsafe(24)
        expires = time.time() + PAIR_TOKEN_TTL_SEC
        self._pair_token = token
        self._pair_token_expires = expires
        return token, expires

    def _prune_expired_sessions_locked(self) -> None:
        now = time.time()
        expired = [
            sid
            for sid, info in self._sessions.items()
            if (now - float(info.get("paired_at", 0.0))) > SESSION_TTL_SEC
        ]
        for sid in expired:
            self._sessions.pop(sid, None)

    def consume_pairing_token(
        self,
        token: str,
        remote_ip: str = "unknown",
        user_agent: str = "",
    ) -> Optional[str]:
        """Validates and consumes the one-time pairing token; returns a 256-bit session ID."""
        if not token:
            return None
        with self._lock:
            now = time.time()
            if (
                not self._pair_token
                or now > self._pair_token_expires
                or not hmac.compare_digest(token, self._pair_token)
            ):
                return None
            # Single-use: invalidate immediately after pairing
            self._pair_token = None
            self._pair_token_expires = 0.0
            self._prune_expired_sessions_locked()
            session_token = secrets.token_urlsafe(32)
            self._sessions[session_token] = {
                "device_id": secrets.token_hex(6),
                "remote_ip": str(remote_ip or "unknown"),
                "device_label": _parse_device_label(user_agent),
                "paired_at": now,
                "last_seen": now,
            }
            return session_token

    def validate_session(self, session_token: str) -> Optional[dict[str, Any]]:
        if not session_token:
            return None
        with self._lock:
            self._prune_expired_sessions_locked()
            for stored_sid, info in self._sessions.items():
                if hmac.compare_digest(session_token, stored_sid):
                    info["last_seen"] = time.time()
                    return dict(info)
            return None

    def get_status(self) -> dict[str, Any]:
        avail_ips = detect_local_lan_ips()
        with self._lock:
            self._prune_expired_sessions_locked()
            now = time.time()
            token_active = bool(self._pair_token and now < self._pair_token_expires)
            base_url = f"http://{self._bind_ip}:{self._port}/mobile" if self._running and self._bind_ip else ""
            pair_url = f"{base_url}?token={self._pair_token}" if (base_url and token_active) else ""
            qr_data_uri = render_qr_data_uri(pair_url) if pair_url else ""
            devices = [
                {
                    "device_id": info["device_id"],
                    "device_label": info["device_label"],
                    "remote_ip": info["remote_ip"],
                    "paired_at": info["paired_at"],
                    "last_seen": info["last_seen"],
                }
                for info in self._sessions.values()
            ]
            return {
                "running": self._running,
                "bind_ip": self._bind_ip or "",
                "port": self._port,
                "url": base_url,
                "pair_url": pair_url,
                "qr_svg_data_uri": qr_data_uri,
                "token_active": token_active,
                "token_expires_in_sec": max(0, int(self._pair_token_expires - now)) if token_active else 0,
                "devices": devices,
                "device_count": len(devices),
                "available_ips": avail_ips,
                "import_dir": self.get_import_dir(),
                "import_stats": {
                    "imported": self._imported_count,
                    "duplicates_skipped": self._duplicates_skipped,
                    "last_filename": self._last_import_name,
                    "last_at": self._last_import_at,
                },
            }

    def start(
        self,
        bind_ip: Optional[str] = None,
        port: int = 0,
        allow_loopback: bool = False,
    ) -> dict[str, Any]:
        avail_ips = detect_local_lan_ips()
        allowed_set = {entry["ip"] for entry in avail_ips}
        if allow_loopback:
            allowed_set.add("127.0.0.1")

        chosen_ip = (bind_ip or "").strip()
        if chosen_ip:
            if chosen_ip not in allowed_set:
                raise ValueError(f"Requested IP '{chosen_ip}' is not a detected local LAN interface.")
        else:
            if avail_ips:
                chosen_ip = avail_ips[0]["ip"]
            elif allow_loopback:
                chosen_ip = "127.0.0.1"
            else:
                raise RuntimeError("No active local Wi-Fi / LAN IPv4 address detected.")

        with self._lock:
            if self._running and self._bind_ip == chosen_ip:
                if not self._pair_token or time.time() >= self._pair_token_expires:
                    self._issue_token_locked()
                return self.get_status()
            if self._running:
                self.stop()

            chosen_port = int(port) if port > 0 else _find_free_lan_port(chosen_ip)
            self._issue_token_locked()

            import uvicorn

            subapp = create_mobile_subapp(self, self._ctx, web_ui_dir=self._web_ui_dir)
            cfg = uvicorn.Config(
                subapp,
                host=chosen_ip,
                port=chosen_port,
                log_level="warning",
                log_config=None,
            )
            server = uvicorn.Server(cfg)
            server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

            thread = threading.Thread(
                target=server.run,
                daemon=True,
                name="dupfinder-mobile-lan",
            )
            thread.start()

            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if getattr(server, "started", False):
                    break
                if not thread.is_alive():
                    raise RuntimeError(f"Mobile LAN server failed to bind {chosen_ip}:{chosen_port}")
                time.sleep(0.05)

            if not getattr(server, "started", False):
                server.should_exit = True
                raise RuntimeError(f"Timed out starting Mobile LAN server on {chosen_ip}:{chosen_port}")

            self._server = server
            self._thread = thread
            self._bind_ip = chosen_ip
            self._port = chosen_port
            self._running = True
            logger.info("Mobile Companion LAN server started on http://%s:%d/mobile", chosen_ip, chosen_port)
            return self.get_status()

    def regenerate_token(self) -> dict[str, Any]:
        with self._lock:
            if not self._running:
                raise RuntimeError("Mobile Companion is not running.")
            self._issue_token_locked()
            return self.get_status()

    def disconnect_device(self, device_id: str) -> dict[str, Any]:
        with self._lock:
            target_sid = None
            for sid, info in self._sessions.items():
                if info.get("device_id") == device_id:
                    target_sid = sid
                    break
            if target_sid is not None:
                self._sessions.pop(target_sid, None)
            return self.get_status()

    def disconnect_all(self) -> dict[str, Any]:
        with self._lock:
            self._sessions.clear()
            if self._running:
                self._issue_token_locked()
            return self.get_status()

    def stop(self) -> dict[str, Any]:
        server = None
        thread = None
        with self._lock:
            self._sessions.clear()
            self._pair_token = None
            self._pair_token_expires = 0.0
            server = self._server
            thread = self._thread
            self._server = None
            self._thread = None
            self._bind_ip = None
            self._port = 0
            self._running = False

        if server is not None:
            try:
                server.should_exit = True
            except Exception:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
            if thread.is_alive() and server is not None:
                try:
                    server.force_exit = True
                except Exception:
                    pass
                thread.join(timeout=1.0)
        logger.info("Mobile Companion LAN server stopped.")
        return self.get_status()
