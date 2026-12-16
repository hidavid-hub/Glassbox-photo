"""Desktop-only FastAPI control router for the QR Mobile Companion (v9.11.0).

Mounted ONLY on the 127.0.0.1 desktop server — never on the LAN sub-app.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field


class MobileStartRequest(BaseModel):
    bind_ip: Optional[str] = Field(default=None, max_length=64)


class MobileImportDirRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=1024)


def build_mobile_companion_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/mobile-companion/status")
    def mobile_companion_status() -> dict[str, Any]:
        mgr = ctx.get_mobile_companion()
        return mgr.get_status()

    @router.post("/api/mobile-companion/start")
    def mobile_companion_start(req: MobileStartRequest) -> dict[str, Any]:
        mgr = ctx.get_mobile_companion()
        try:
            return mgr.start(bind_ip=req.bind_ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc))

    @router.post("/api/mobile-companion/stop")
    def mobile_companion_stop() -> dict[str, Any]:
        mgr = ctx.get_mobile_companion()
        return mgr.stop()

    @router.post("/api/mobile-companion/regenerate-token")
    def mobile_companion_regenerate_token() -> dict[str, Any]:
        mgr = ctx.get_mobile_companion()
        try:
            return mgr.regenerate_token()
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/api/mobile-companion/disconnect-all")
    def mobile_companion_disconnect_all() -> dict[str, Any]:
        mgr = ctx.get_mobile_companion()
        return mgr.disconnect_all()

    @router.delete("/api/mobile-companion/devices/{device_id}")
    def mobile_companion_disconnect_device(device_id: str) -> dict[str, Any]:
        mgr = ctx.get_mobile_companion()
        return mgr.disconnect_device(device_id)

    @router.post("/api/mobile-companion/import-dir")
    def mobile_companion_set_import_dir(req: MobileImportDirRequest) -> dict[str, Any]:
        mgr = ctx.get_mobile_companion()
        try:
            mgr.set_import_dir(req.path)
            return mgr.get_status()
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    return router
