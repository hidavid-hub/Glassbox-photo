"""FastAPI router for the Local Client & Family Proofing Portal (v9.26.0).

Exposes:
- Desktop management endpoints under `/api/proofing/*`
- Strictly isolated, read-only tokenized client endpoints under `/proofing/{token}`
  (zero access to delete, vault, rename, settings, or paths outside the session).
"""

from __future__ import annotations

import asyncio
import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Any, Optional
from urllib.parse import parse_qs

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from backend.proofing_portal import (
    DEFAULT_PROOFING_TTL_HOURS,
    MAX_NOTE_LEN,
    MAX_PROOFING_TTL_HOURS,
    MAX_REVIEWER_LEN,
    MIN_PROOFING_TTL_HOURS,
    ProofingSession,
    render_proofing_client_css,
    render_proofing_client_js,
    render_proofing_shell_html,
)

_PROOFING_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; "
        "script-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
}


class ProofingCreateRequest(BaseModel):
    title: str = Field(default="GlassBox Photo Proofing", max_length=120)
    paths: list[str] = Field(..., min_length=1, max_length=1000)
    pin: Optional[str] = Field(default=None, max_length=16)
    ttl_hours: float = Field(
        default=DEFAULT_PROOFING_TTL_HOURS,
        ge=MIN_PROOFING_TTL_HOURS,
        le=MAX_PROOFING_TTL_HOURS,
    )
    allow_download: bool = Field(default=False)


class ProofingUnlockRequest(BaseModel):
    pin: str = Field(..., min_length=1, max_length=16)


class ProofingVoteRequest(BaseModel):
    favorite: Optional[bool] = None
    rating: Optional[int] = Field(default=None, ge=0, le=5)
    note: Optional[str] = Field(default=None, max_length=MAX_NOTE_LEN)
    reviewer: Optional[str] = Field(default=None, max_length=MAX_REVIEWER_LEN)


class ProofingSyncXmpRequest(BaseModel):
    naming: Optional[str] = Field(default=None, max_length=32)
    apply_favorites_tag: bool = Field(default=True)
    apply_ratings: bool = Field(default=True)
    apply_notes: bool = Field(default=True)
    dry_run: bool = Field(default=False)
    photo_ids: Optional[list[str]] = Field(default=None, max_length=1000)


class ProofingExportOfflineRequest(BaseModel):
    max_dim: int = Field(default=960, ge=320, le=1600)


class ProofingImportFeedbackRequest(BaseModel):
    reviewer: Optional[str] = Field(default=None, max_length=MAX_REVIEWER_LEN)
    votes: list[dict[str, Any]] = Field(..., max_length=1000)


def _require_accessible_session(mgr: Any, token: str) -> ProofingSession:
    sess = mgr.get_session(token)
    if sess is None:
        raise HTTPException(status_code=404, detail="Proofing session not found.")
    if not sess.active:
        raise HTTPException(status_code=410, detail="Proofing session has been closed.")
    if sess.is_expired():
        raise HTTPException(status_code=410, detail="Proofing session has expired.")
    return sess


def _require_unlocked(sess: ProofingSession, request: Request) -> None:
    if not sess.pin_required:
        return
    cookie_val = request.cookies.get(sess.cookie_name())
    if not sess.verify_unlock_cookie(cookie_val):
        raise HTTPException(status_code=401, detail="PIN unlock required for this proofing session.")


def _has_paired_mobile_devices(mc: Any) -> bool:
    paired_attr = getattr(mc, "paired_devices", None)
    if paired_attr is not None:
        return len(paired_attr) > 0
    if hasattr(mc, "get_status"):
        try:
            st = mc.get_status()
            if isinstance(st, dict):
                if "device_count" in st:
                    return int(st["device_count"] or 0) > 0
                if "devices" in st:
                    return len(st["devices"] or []) > 0
        except Exception:
            pass
    sessions_attr = getattr(mc, "_sessions", None)
    if sessions_attr is not None:
        return len(sessions_attr) > 0
    return False


def _ensure_lan_base_url(ctx: Any, request: Request, *, auto_start: bool = True) -> tuple[str, bool]:
    """Return a LAN-reachable `http://<lan_ip>:<port>` base URL for phone/tablet QR scanning."""
    get_mc = getattr(ctx, "get_mobile_companion", None)
    mc = get_mc() if callable(get_mc) else getattr(ctx, "mobile_companion", None)
    if mc is not None and hasattr(mc, "get_status"):
        try:
            st = mc.get_status()
            if st.get("running") and st.get("bind_ip") and st.get("port"):
                return f"http://{st['bind_ip']}:{int(st['port'])}", True
            if auto_start and not os.environ.get("PYTEST_CURRENT_TEST") and hasattr(mc, "start"):
                started = mc.start()
                if started.get("running") and started.get("bind_ip") and started.get("port"):
                    try:
                        setattr(ctx, "_lan_started_by_proofing", True)
                    except Exception:
                        pass
                    return f"http://{started['bind_ip']}:{int(started['port'])}", True
        except Exception:
            pass
    return str(request.base_url).rstrip("/"), False


def build_public_proofing_router(ctx: Any) -> APIRouter:
    """Strictly isolated read-only client endpoints (`/proofing/{token}/*`) for both Desktop & LAN servers."""
    pub = APIRouter(tags=["proofing-public"])

    @pub.get("/proofing/{token}", response_class=HTMLResponse)
    def proofing_portal_page(token: str, request: Request) -> HTMLResponse:
        mgr = ctx.get_proofing_portal()
        sess = _require_accessible_session(mgr, token)
        unlocked = sess.verify_unlock_cookie(request.cookies.get(sess.cookie_name()))
        html_doc = render_proofing_shell_html(sess, unlocked=unlocked)
        return HTMLResponse(content=html_doc, headers=_PROOFING_SECURITY_HEADERS)

    @pub.get("/proofing/{token}/style.css")
    def proofing_portal_css(token: str) -> Response:
        mgr = ctx.get_proofing_portal()
        _require_accessible_session(mgr, token)
        return Response(
            content=render_proofing_client_css(),
            media_type="text/css; charset=utf-8",
            headers=_PROOFING_SECURITY_HEADERS,
        )

    @pub.get("/proofing/{token}/app.js")
    def proofing_portal_js(token: str, request: Request) -> Response:
        mgr = ctx.get_proofing_portal()
        sess = _require_accessible_session(mgr, token)
        _require_unlocked(sess, request)
        return Response(
            content=render_proofing_client_js(),
            media_type="application/javascript; charset=utf-8",
            headers=_PROOFING_SECURITY_HEADERS,
        )

    _pin_fail_lock = threading.Lock()
    _pin_failures: dict[tuple[str, str], list[float]] = {}

    @pub.post("/proofing/{token}/unlock")
    async def proofing_portal_unlock(token: str, request: Request) -> Response:
        mgr = ctx.get_proofing_portal()
        sess = _require_accessible_session(mgr, token)
        client_ip = str(getattr(request.client, "host", "") or "unknown")
        rate_key = (token, client_ip)
        now = time.monotonic()
        with _pin_fail_lock:
            recent = [t for t in _pin_failures.get(rate_key, []) if (now - t) < 300.0]
            if len(recent) >= 10:
                _pin_failures[rate_key] = recent
                raise HTTPException(status_code=429, detail="Too many PIN attempts. Try again in a few minutes.")
            _pin_failures[rate_key] = recent
        content_type = (request.headers.get("content-type") or "").lower()
        body_bytes = await request.body()
        if len(body_bytes) > 4096:
            raise HTTPException(status_code=413, detail="Unlock payload too large.")
        raw_body = body_bytes.decode("utf-8", errors="ignore")
        is_form = "application/x-www-form-urlencoded" in content_type
        candidate = ""
        if is_form:
            parsed = parse_qs(raw_body, keep_blank_values=False)
            candidate = str((parsed.get("pin") or [""])[0])
        elif raw_body.strip():
            try:
                data = json.loads(raw_body)
                if isinstance(data, dict):
                    candidate = str(data.get("pin") or "")
            except json.JSONDecodeError:
                candidate = ""
        ok_pin = await asyncio.to_thread(sess.verify_pin, candidate)
        if not ok_pin:
            with _pin_fail_lock:
                _pin_failures.setdefault(rate_key, []).append(time.monotonic())
            raise HTTPException(status_code=403, detail="Invalid PIN.")
        with _pin_fail_lock:
            _pin_failures.pop(rate_key, None)
        cookie_val = sess.make_unlock_cookie_value()
        resp: Response = (
            RedirectResponse(
                url=f"/proofing/{sess.token}",
                status_code=303,
                headers=_PROOFING_SECURITY_HEADERS,
            )
            if is_form
            else JSONResponse(content={"status": "unlocked"}, headers=_PROOFING_SECURITY_HEADERS)
        )
        resp.set_cookie(
            key=sess.cookie_name(),
            value=cookie_val,
            httponly=True,
            samesite="strict",
            path=f"/proofing/{sess.token}",
            max_age=max(60, int(sess.expires_at - sess.created_at)),
        )
        return resp

    @pub.get("/proofing/{token}/api/items")
    def proofing_client_items(token: str, request: Request) -> JSONResponse:
        mgr = ctx.get_proofing_portal()
        sess = _require_accessible_session(mgr, token)
        _require_unlocked(sess, request)
        items = mgr.list_client_items(token)
        return JSONResponse(
            content={
                "title": sess.title,
                "allow_download": bool(sess.allow_download),
                "count": len(items),
                "items": items,
            },
            headers=_PROOFING_SECURITY_HEADERS,
        )

    @pub.get("/proofing/{token}/api/thumb/{photo_id}")
    def proofing_client_thumb(
        token: str,
        photo_id: str,
        request: Request,
        size: int = Query(default=960, ge=160, le=1600),
    ) -> Response:
        mgr = ctx.get_proofing_portal()
        sess = _require_accessible_session(mgr, token)
        _require_unlocked(sess, request)
        jpeg_bytes = mgr.render_thumb_jpeg(token, photo_id, max_dim=size)
        if jpeg_bytes is None:
            raise HTTPException(status_code=404, detail="Photo not found in proofing session.")
        return Response(
            content=jpeg_bytes,
            media_type="image/jpeg",
            headers={**_PROOFING_SECURITY_HEADERS, "Cache-Control": "private, max-age=300"},
        )

    @pub.post("/proofing/{token}/api/vote/{photo_id}")
    def proofing_client_vote(
        token: str,
        photo_id: str,
        req: ProofingVoteRequest,
        request: Request,
    ) -> JSONResponse:
        mgr = ctx.get_proofing_portal()
        sess = _require_accessible_session(mgr, token)
        _require_unlocked(sess, request)
        updated = mgr.record_vote(
            token,
            photo_id,
            favorite=req.favorite,
            rating=req.rating,
            note=req.note,
            reviewer=req.reviewer,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Photo not found in proofing session.")
        return JSONResponse(content={"status": "ok", **updated}, headers=_PROOFING_SECURITY_HEADERS)

    return pub


def build_proofing_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    router = APIRouter()

    # ------------------------------------------------------------------
    # Desktop Management Endpoints (/api/proofing/*)
    # ------------------------------------------------------------------
    @router.get("/api/proofing/sessions")
    def proofing_list_sessions(request: Request) -> dict[str, Any]:
        mgr = ctx.get_proofing_portal()
        base_url = str(request.base_url).rstrip("/")
        return {"sessions": mgr.list_sessions(base_url=base_url)}

    @router.post("/api/proofing/sessions")
    def proofing_create_session(req: ProofingCreateRequest, request: Request) -> dict[str, Any]:
        req_allowed = deps.get("require_allowed_path")
        if callable(req_allowed):
            for raw_p in req.paths:
                p_str = str(raw_p or "").strip()
                if p_str:
                    req_allowed(p_str, allow_vault=False, allow_reference=True)
        mgr = ctx.get_proofing_portal()
        base_url, is_lan = _ensure_lan_base_url(ctx, request, auto_start=True)
        try:
            summary = mgr.create_session(
                title=req.title,
                paths=req.paths,
                pin=req.pin,
                ttl_hours=req.ttl_hours,
                allow_download=req.allow_download,
                base_url=base_url,
            )
            lan_url = f"{base_url}/proofing/{summary['token']}"
            return {"status": "ok", "session": summary, "lan_url": lan_url, "lan_active": is_lan}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/api/proofing/sessions/{token}/feedback")
    def proofing_get_feedback(token: str) -> dict[str, Any]:
        mgr = ctx.get_proofing_portal()
        data = mgr.get_feedback_for_desktop(token)
        if data is None:
            raise HTTPException(status_code=404, detail="Proofing session not found.")
        return data

    @router.post("/api/proofing/sessions/{token}/sync-xmp")
    def proofing_sync_xmp(token: str, req: ProofingSyncXmpRequest) -> dict[str, Any]:
        mgr = ctx.get_proofing_portal()
        eff_naming = str(req.naming or "").strip()
        if not eff_naming:
            try:
                eff_naming = str(ctx.get_settings().get("xmp_sidecar_naming") or "filename").strip() or "filename"
            except Exception:
                eff_naming = "filename"
        try:
            from backend.xmp_writer import normalize_xmp_naming

            eff_naming = normalize_xmp_naming(eff_naming)
        except Exception:
            pass
        res = mgr.sync_feedback_to_xmp(
            token,
            naming=eff_naming,
            apply_favorites_tag=req.apply_favorites_tag,
            apply_ratings=req.apply_ratings,
            apply_notes=req.apply_notes,
            dry_run=req.dry_run,
            photo_ids=req.photo_ids,
            is_path_protected=getattr(ctx, "is_path_protected", None),
        )
        if res is None:
            raise HTTPException(status_code=404, detail="Proofing session not found.")
        # Mirror newly written XMP metadata straight into library.db so the UI reflects
        # favorites (Green label + GlassBox|Proofing|Favorite tag), ratings & notes immediately.
        if not req.dry_run and res.get("synced"):
            try:
                lib_store = ctx.get_library_store() if hasattr(ctx, "get_library_store") else None
                if lib_store is not None and hasattr(lib_store, "upsert_xmp_metadata_by_path"):
                    for row in res["synced"]:
                        p_str = str(row.get("path") or "").strip()
                        if not p_str:
                            continue
                        sc_path = str(row.get("xmp_path") or "").strip()
                        sc_mtime = 0.0
                        if sc_path and os.path.isfile(sc_path):
                            try:
                                sc_mtime = float(os.stat(sc_path).st_mtime)
                            except OSError:
                                sc_mtime = 0.0
                        lib_store.upsert_xmp_metadata_by_path(
                            p_str,
                            rating=row.get("final_rating"),
                            label=row.get("final_label"),
                            title=row.get("final_title"),
                            description=row.get("final_description"),
                            xmp_tags=row.get("final_tags"),
                            xmp_mtime=sc_mtime,
                        )
            except Exception:
                pass
        return {"status": "ok", **res}

    @router.get("/api/proofing/sessions/{token}/qr.svg")
    def proofing_session_qr_svg(token: str, request: Request) -> Response:
        """100% Offline SVG QR Code for scanning a Client Proofing session on phone/tablet."""
        from backend.qr_svg import render_qr_svg

        mgr = ctx.get_proofing_portal()
        _require_accessible_session(mgr, token)
        base, _is_lan = _ensure_lan_base_url(ctx, request, auto_start=True)
        url = f"{base}/proofing/{token}"
        svg = render_qr_svg(url, border=2)
        return Response(
            content=svg,
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/api/proofing/sessions/{token}/export-offline")
    def proofing_export_offline(token: str, req: ProofingExportOfflineRequest) -> dict[str, Any]:
        mgr = ctx.get_proofing_portal()
        get_exports = deps.get("get_exports_dir")
        exports_root = Path(get_exports()) if callable(get_exports) else (Path.home() / ".GlassBoxPhoto" / "exports")
        ts = time.strftime("%Y%m%d_%H%M%S")
        out_path = exports_root / f"proofing_offline_{token[:8]}_{ts}.html"
        res = mgr.export_offline_proofing_html(token, out_path, max_dim=req.max_dim)
        if res is None:
            raise HTTPException(status_code=404, detail="Proofing session not found.")
        return {"status": "ok", **res}

    @router.post("/api/proofing/sessions/{token}/import-feedback")
    def proofing_import_feedback(token: str, req: ProofingImportFeedbackRequest) -> dict[str, Any]:
        mgr = ctx.get_proofing_portal()
        try:
            res = mgr.import_offline_feedback_json(
                token,
                {"reviewer": req.reviewer or "", "votes": req.votes},
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if res is None:
            raise HTTPException(status_code=404, detail="Proofing session not found.")
        return {"status": "ok", **res}

    @router.post("/api/proofing/sessions/{token}/export-favorites")
    def proofing_export_favorites(token: str, payload: dict[str, Any]) -> dict[str, Any]:
        """1-Click Synergy: Export Proofing ♥ Favorites via Privacy-Safe Web/Social Pipeline."""
        from backend.export_pipeline import PrivacyExportOptions, export_privacy_safe_batch

        mgr = ctx.get_proofing_portal()
        fb = mgr.get_feedback_for_desktop(token)
        if fb is None:
            raise HTTPException(status_code=404, detail="Proofing session not found.")
        try:
            min_rating = max(1, min(5, int(payload.get("min_rating") or 4)))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Invalid min_rating value.") from exc
        fav_paths = [
            str(it["path"])
            for it in (fb.get("items") or [])
            if it.get("path")
            and ((it.get("vote") or {}).get("favorite") or int((it.get("vote") or {}).get("rating") or 0) >= min_rating)
        ]
        if not fav_paths:
            raise HTTPException(status_code=400, detail="No favorites or high-rated photos in this proofing session yet.")

        out_dir = str(payload.get("output_dir") or "").strip()
        if "\x00" in out_dir:
            raise HTTPException(status_code=400, detail="Invalid output_dir path.")
        if out_dir and hasattr(ctx, "is_path_protected") and ctx.is_path_protected(out_dir):
            raise HTTPException(status_code=403, detail="Cannot export into a protected reference folder.")
        if not out_dir:
            get_exports = deps.get("get_exports_dir")
            exports_root = Path(get_exports()) if callable(get_exports) else (Path.home() / ".GlassBoxPhoto" / "exports")
            out_dir = str(exports_root / f"proofing_favorites_{token[:8]}_{time.strftime('%Y%m%d_%H%M%S')}")

        try:
            opts = PrivacyExportOptions(
                output_dir=out_dir,
                fmt=str(payload.get("format") or "jpeg"),
                quality=int(payload.get("quality") or 88),
                max_edge=int(payload.get("max_edge") if payload.get("max_edge") is not None else 2048),
                convert_srgb=bool(payload.get("convert_srgb", True)),
                strip_all_exif=bool(payload.get("strip_all_exif", True)),
                strip_gps=bool(payload.get("strip_gps", True)),
                strip_serials=bool(payload.get("strip_serials", True)),
                copyright_notice=str(payload.get("copyright_notice") or ""),
                dry_run=bool(payload.get("dry_run", False)),
            )
            res = export_privacy_safe_batch(fav_paths, opts)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "ok", "token": token, **res}

    @router.delete("/api/proofing/sessions/{token}")
    def proofing_revoke_session(token: str) -> dict[str, Any]:
        mgr = ctx.get_proofing_portal()
        if not mgr.revoke_session(token):
            raise HTTPException(status_code=404, detail="Proofing session not found.")
        lan_stopped = False
        has_active = any(
            bool(s.get("active")) and not bool(s.get("expired"))
            for s in mgr.list_sessions()
        )
        if not has_active and bool(getattr(ctx, "_lan_started_by_proofing", False)):
            get_mc = getattr(ctx, "get_mobile_companion", None)
            mc = get_mc() if callable(get_mc) else getattr(ctx, "mobile_companion", None)
            if mc is not None and hasattr(mc, "stop"):
                try:
                    if not _has_paired_mobile_devices(mc):
                        mc.stop()
                        lan_stopped = True
                        try:
                            setattr(ctx, "_lan_started_by_proofing", False)
                        except Exception:
                            pass
                except Exception:
                    pass
        return {"status": "revoked", "token": token, "lan_stopped": lan_stopped}

    router.include_router(build_public_proofing_router(ctx))
    return router
