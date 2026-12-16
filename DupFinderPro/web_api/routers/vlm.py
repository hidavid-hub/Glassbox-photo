"""Local VLM Co-Pilot & Windows 1-Click LLM Manager routes."""

from datetime import datetime, timezone
import threading
import time
from typing import Any, Optional

from fastapi import APIRouter, HTTPException

import backend.vlm_copilot as _vlm_mod
from web_api.schemas import (
    VlmBenchmarkRequest,
    VlmCaptionRequest,
    VlmCompareRequest,
    VlmFilterRequest,
    VlmModelDeleteRequest,
    VlmModelPullRequest,
)


def build_vlm_router(ctx: Any, deps: dict[str, Any]) -> APIRouter:
    """Build the FastAPI APIRouter for `/api/vlm/*` endpoints."""
    require_allowed_path = deps["require_allowed_path"]
    router = APIRouter()

    def _get_vlm_pull_manager() -> Any:
        if ctx._vlm_pull_manager is None:
            ctx._vlm_pull_manager = _vlm_mod.VlmModelPullManager()
        return ctx._vlm_pull_manager

    def _get_vlm_ollama_installer() -> Any:
        if ctx._vlm_ollama_installer is None:
            ctx._vlm_ollama_installer = _vlm_mod.OllamaInstallManager()
        return ctx._vlm_ollama_installer

    def _resolve_vlm_config(
        provider: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        language: Optional[str] = None,
    ) -> tuple[str, str, str, str]:
        with ctx.lock:
            cfg_prov = str(ctx.settings.get("vlm_provider") or "ollama")
            cfg_url = str(ctx.settings.get("vlm_base_url") or _vlm_mod.DEFAULT_OLLAMA_BASE_URL)
            cfg_model = str(ctx.settings.get("vlm_model") or _vlm_mod.DEFAULT_VLM_MODEL)
            cfg_lang = str(ctx.settings.get("vlm_language") or "auto")

        eff_prov = "openai_compat" if str(provider or cfg_prov).strip().lower() == "openai_compat" else "ollama"
        eff_url = _vlm_mod.validate_loopback_base_url(base_url or cfg_url)
        eff_model = _vlm_mod.validate_vlm_model_name(model or cfg_model)
        eff_lang = str(language or cfg_lang).strip().lower()
        if eff_lang not in ("auto", "en", "de"):
            eff_lang = "auto"
        return eff_prov, eff_url, eff_model, eff_lang

    @router.get("/api/vlm/status")
    def get_vlm_status(
        provider: Optional[str] = None,
        base_url: Optional[str] = None,
        force: bool = False,
    ) -> dict[str, Any]:
        try:
            eff_prov, eff_url, eff_model, eff_lang = _resolve_vlm_config(
                provider=provider,
                base_url=base_url,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

        try:
            probe = _vlm_mod.probe_local_vlm(
                provider=eff_prov,
                base_url=eff_url,
                timeout=2.5,
                force=bool(force),
            )
        except TypeError:
            probe = _vlm_mod.probe_local_vlm(provider=eff_prov, base_url=eff_url, timeout=2.5)
        pull_st = _get_vlm_pull_manager().get_status()
        ollama_install_st = _get_vlm_ollama_installer().get_status()
        with ctx._vlm_job_lock:
            job_st = dict(ctx._vlm_job_status)
        with ctx.lock:
            enabled = bool(ctx.settings.get("vlm_enabled", False))
            raw_benches = ctx.settings.get("vlm_benchmarks") or {}
            benchmarks = {
                str(k): dict(v)
                for k, v in raw_benches.items()
                if isinstance(k, str) and isinstance(v, dict)
            }
        return {
            "ok": True,
            "enabled": enabled,
            "model": eff_model,
            "language": eff_lang,
            **probe,
            "benchmarks": benchmarks,
            "pull": pull_st,
            "ollama_install": ollama_install_st,
            "job": job_st,
        }

    @router.post("/api/vlm/ollama/start")
    def post_vlm_ollama_start() -> dict[str, Any]:
        try:
            _, eff_url, _, _ = _resolve_vlm_config(provider="ollama")
            res = _vlm_mod.start_local_ollama(base_url=eff_url)
            _inv = getattr(_vlm_mod, "invalidate_vlm_probe_cache", None)
            if callable(_inv):
                _inv()
            return res
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @router.post("/api/vlm/ollama/install")
    def post_vlm_ollama_install() -> dict[str, Any]:
        try:
            _, eff_url, _, _ = _resolve_vlm_config(provider="ollama")
        except ValueError:
            eff_url = "http://127.0.0.1:11434"
        return _get_vlm_ollama_installer().start_install(base_url=eff_url)

    @router.get("/api/vlm/ollama/install/status")
    def get_vlm_ollama_install_status() -> dict[str, Any]:
        return {"ok": True, **_get_vlm_ollama_installer().get_status()}

    @router.post("/api/vlm/ollama/install/cancel")
    def post_vlm_ollama_install_cancel() -> dict[str, Any]:
        return {"ok": True, **_get_vlm_ollama_installer().cancel()}

    @router.post("/api/vlm/models/pull")
    def post_vlm_model_pull(req: VlmModelPullRequest) -> dict[str, Any]:
        try:
            _, eff_url, eff_model, _ = _resolve_vlm_config(
                provider="ollama",
                base_url=req.base_url,
                model=req.model,
            )
            st = _get_vlm_pull_manager().start_pull(eff_model, base_url=eff_url)
            _inv = getattr(_vlm_mod, "invalidate_vlm_probe_cache", None)
            if callable(_inv):
                _inv()
            return {"ok": True, **st}
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except RuntimeError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e

    @router.get("/api/vlm/models/pull/status")
    def get_vlm_model_pull_status() -> dict[str, Any]:
        return {"ok": True, **_get_vlm_pull_manager().get_status()}

    @router.post("/api/vlm/models/pull/cancel")
    def post_vlm_model_pull_cancel() -> dict[str, Any]:
        return {"ok": True, **_get_vlm_pull_manager().cancel()}

    @router.post("/api/vlm/models/delete")
    def post_vlm_model_delete(req: VlmModelDeleteRequest) -> dict[str, Any]:
        try:
            _, eff_url, eff_model, _ = _resolve_vlm_config(
                provider="ollama",
                base_url=req.base_url,
                model=req.model,
            )
            res = _vlm_mod.delete_local_ollama_model(eff_model, base_url=eff_url)
            _inv = getattr(_vlm_mod, "invalidate_vlm_probe_cache", None)
            if callable(_inv):
                _inv()
            if isinstance(res, dict) and res.get("ok", True):
                raw_key = str(req.model or "").strip().lower()
                eff_key = str(eff_model or "").strip().lower()
                keys_to_remove = {k for k in (raw_key, eff_key) if k}
                for k in list(keys_to_remove):
                    if k.endswith(":latest"):
                        keys_to_remove.add(k[:-7])
                    elif ":" not in k:
                        keys_to_remove.add(f"{k}:latest")
                removed_bench = False
                with ctx.lock:
                    benches = dict(ctx.settings.get("vlm_benchmarks") or {})
                    for k in keys_to_remove:
                        if k in benches:
                            benches.pop(k, None)
                            removed_bench = True
                    if removed_bench:
                        ctx.settings["vlm_benchmarks"] = benches
                if removed_bench:
                    ctx._save_settings()
            return res
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"Failed to delete local VLM model: {e}") from e

    @router.post("/api/vlm/benchmark")
    def post_vlm_benchmark(req: VlmBenchmarkRequest) -> dict[str, Any]:
        try:
            eff_prov, eff_url, eff_model, _ = _resolve_vlm_config(
                provider=req.provider,
                base_url=req.base_url,
                model=req.model,
            )
            res = _vlm_mod.benchmark_local_vlm(
                eff_model,
                provider=eff_prov,
                base_url=eff_url,
                timeout=90.0,
            )
            if isinstance(res, dict) and res.get("ok"):
                bench_key = str(eff_model or "").strip().lower()
                if bench_key:
                    bench_entry = {
                        "infer_sec": res.get("infer_sec"),
                        "load_sec": res.get("load_sec"),
                        "tokens_per_sec": res.get("tokens_per_sec"),
                        "speed_tier": res.get("speed_tier"),
                        "sample_reply": str(res.get("sample_reply") or "")[:200],
                        "tested_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    }
                    with ctx.lock:
                        benches = ctx.settings.setdefault("vlm_benchmarks", {})
                        if not isinstance(benches, dict):
                            benches = {}
                            ctx.settings["vlm_benchmarks"] = benches
                        benches[bench_key] = bench_entry
                    ctx._save_settings()
            return res
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"Local VLM benchmark failed: {e}") from e

    @router.post("/api/vlm/compare")
    def post_vlm_compare(req: VlmCompareRequest) -> dict[str, Any]:
        validated: list[str] = []
        for raw_p in req.paths[:8]:
            p = str(raw_p or "").strip()
            if not p:
                continue
            require_allowed_path(p, allow_vault=False, allow_reference=True)
            validated.append(p)
        if len(validated) < 2:
            raise HTTPException(status_code=400, detail="Provide 2 to 8 valid photo paths to compare.")

        try:
            eff_prov, eff_url, eff_model, eff_lang = _resolve_vlm_config(
                provider=req.provider,
                base_url=req.base_url,
                model=req.model,
                language=req.language,
            )
            return _vlm_mod.compare_photos_vlm(
                validated,
                question=req.question,
                provider=eff_prov,
                base_url=eff_url,
                model=eff_model,
                language=eff_lang,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"Local VLM compare failed: {e}") from e

    @router.post("/api/vlm/caption")
    def post_vlm_caption(req: VlmCaptionRequest) -> dict[str, Any]:
        validated: list[str] = []
        for raw_p in req.paths[:20]:
            p = str(raw_p or "").strip()
            if not p:
                continue
            require_allowed_path(p, allow_vault=False, allow_reference=True)
            validated.append(p)
        if not validated:
            raise HTTPException(status_code=400, detail="Provide 1 to 20 valid photo paths.")

        try:
            eff_prov, eff_url, eff_model, _ = _resolve_vlm_config(
                provider=req.provider,
                base_url=req.base_url,
                model=req.model,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

        with ctx._vlm_job_lock:
            if ctx._vlm_job_status.get("running"):
                raise HTTPException(status_code=409, detail="A VLM Co-Pilot job is already running.")
            ctx._vlm_job_cancel.clear()
            ctx._vlm_job_status = {
                "running": True,
                "kind": "caption",
                "processed": 0,
                "total": len(validated),
                "results": [],
                "error": None,
                "cancelled": False,
                "started_at": time.time(),
                "finished_at": 0.0,
            }

        def _on_prog(done: int, tot: int) -> None:
            with ctx._vlm_job_lock:
                ctx._vlm_job_status["processed"] = int(done)
                ctx._vlm_job_status["total"] = int(tot)

        def _on_item(entry: dict[str, Any]) -> None:
            with ctx._vlm_job_lock:
                cur = list(ctx._vlm_job_status.get("results") or [])
                cur.append(entry)
                ctx._vlm_job_status["results"] = cur

        def _run_caption() -> None:
            try:
                res = _vlm_mod.caption_photos_vlm(
                    validated,
                    provider=eff_prov,
                    base_url=eff_url,
                    model=eff_model,
                    language=req.language,
                    style=req.style,
                    include_tags=bool(req.include_tags),
                    cancel_event=ctx._vlm_job_cancel,
                    progress_cb=_on_prog,
                    item_cb=_on_item,
                )
                with ctx._vlm_job_lock:
                    ctx._vlm_job_status["running"] = False
                    ctx._vlm_job_status["results"] = res
                    ctx._vlm_job_status["cancelled"] = ctx._vlm_job_cancel.is_set()
                    ctx._vlm_job_status["finished_at"] = time.time()
            except Exception as exc:
                with ctx._vlm_job_lock:
                    ctx._vlm_job_status["running"] = False
                    ctx._vlm_job_status["error"] = str(exc)[:240]
                    ctx._vlm_job_status["finished_at"] = time.time()

        t = threading.Thread(target=_run_caption, daemon=True, name="dupfinder-vlm-caption")
        with ctx._vlm_job_lock:
            ctx._vlm_job_thread = t
        t.start()
        return {"ok": True, "started": True, "kind": "caption", "total": len(validated)}

    @router.post("/api/vlm/filter")
    def post_vlm_filter(req: VlmFilterRequest) -> dict[str, Any]:
        validated: list[str] = []
        for raw_p in req.paths[:24]:
            p = str(raw_p or "").strip()
            if not p:
                continue
            require_allowed_path(p, allow_vault=False, allow_reference=True)
            validated.append(p)
        if not validated:
            raise HTTPException(status_code=400, detail="Provide 1 to 24 valid photo paths.")

        try:
            eff_prov, eff_url, eff_model, _ = _resolve_vlm_config(
                provider=req.provider,
                base_url=req.base_url,
                model=req.model,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

        with ctx._vlm_job_lock:
            if ctx._vlm_job_status.get("running"):
                raise HTTPException(status_code=409, detail="A VLM Co-Pilot job is already running.")
            ctx._vlm_job_cancel.clear()
            ctx._vlm_job_status = {
                "running": True,
                "kind": "filter",
                "processed": 0,
                "total": len(validated),
                "results": [],
                "error": None,
                "cancelled": False,
                "started_at": time.time(),
                "finished_at": 0.0,
            }

        def _on_prog(done: int, tot: int) -> None:
            with ctx._vlm_job_lock:
                ctx._vlm_job_status["processed"] = int(done)
                ctx._vlm_job_status["total"] = int(tot)

        def _on_item(entry: dict[str, Any]) -> None:
            with ctx._vlm_job_lock:
                cur = list(ctx._vlm_job_status.get("results") or [])
                cur.append(entry)
                ctx._vlm_job_status["results"] = cur

        def _run_filter() -> None:
            try:
                res = _vlm_mod.filter_photos_vlm(
                    validated,
                    condition=req.condition,
                    provider=eff_prov,
                    base_url=eff_url,
                    model=eff_model,
                    cancel_event=ctx._vlm_job_cancel,
                    progress_cb=_on_prog,
                    item_cb=_on_item,
                )
                with ctx._vlm_job_lock:
                    ctx._vlm_job_status["running"] = False
                    ctx._vlm_job_status["results"] = res
                    ctx._vlm_job_status["cancelled"] = ctx._vlm_job_cancel.is_set()
                    ctx._vlm_job_status["finished_at"] = time.time()
            except Exception as exc:
                with ctx._vlm_job_lock:
                    ctx._vlm_job_status["running"] = False
                    ctx._vlm_job_status["error"] = str(exc)[:240]
                    ctx._vlm_job_status["finished_at"] = time.time()

        t = threading.Thread(target=_run_filter, daemon=True, name="dupfinder-vlm-filter")
        with ctx._vlm_job_lock:
            ctx._vlm_job_thread = t
        t.start()
        return {"ok": True, "started": True, "kind": "filter", "total": len(validated)}

    @router.get("/api/vlm/job/status")
    def get_vlm_job_status() -> dict[str, Any]:
        with ctx._vlm_job_lock:
            snap = dict(ctx._vlm_job_status)
        return {"ok": True, **snap}

    @router.post("/api/vlm/job/cancel")
    def post_vlm_job_cancel() -> dict[str, Any]:
        ctx._vlm_job_cancel.set()
        with ctx._vlm_job_lock:
            if ctx._vlm_job_status.get("running"):
                ctx._vlm_job_status["cancelled"] = True
        return {"ok": True, "cancelling": True}

    return router
