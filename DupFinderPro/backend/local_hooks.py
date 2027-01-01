"""GlassBox Photo — Local Automation Hook / Plugin Engine (v9.30.1+).

Allows power users and NAS workflows to trigger strictly local, opt-in
post-event hooks (loopback webhooks on 127.0.0.1/localhost or verified local
executable scripts with shell=False) on allowlisted GlassBox Photo lifecycle
events — zero remote SSRF, zero shell injection, zero telemetry.
"""

from __future__ import annotations

import json
import logging
import math
import os
import subprocess  # nosec B404 - strictly shell=False local executable hooks
import threading
import time
import urllib.parse
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

HOOK_EVENTS: tuple[str, ...] = (
    "library.sync.completed",
    "export.completed",
    "proofing.synced",
    "scrub.completed",
    "trip.exported",
)

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_MAX_HOOKS = 32
_MAX_HISTORY = 50
_MAX_TIMEOUT_SEC = 15.0


@dataclass
class LocalHook:
    id: str
    event: str
    kind: str  # "webhook_loopback" | "script"
    target: str  # http://127.0.0.1:... or absolute path to local executable/script
    enabled: bool = True
    timeout_sec: float = 5.0
    label: str = ""


def validate_hook_spec(
    *,
    event: str,
    kind: str,
    target: str,
    timeout_sec: float = 5.0,
) -> tuple[str, str, str, float]:
    clean_event = str(event or "").strip()
    if clean_event not in HOOK_EVENTS:
        raise ValueError(f"Unsupported hook event '{clean_event}'. Allowed: {', '.join(HOOK_EVENTS)}.")

    clean_kind = str(kind or "").strip().lower()
    if clean_kind not in ("webhook_loopback", "script"):
        raise ValueError("Hook kind must be 'webhook_loopback' or 'script'.")

    clean_target = str(target or "").strip()
    if not clean_target:
        raise ValueError("Hook target is required.")
    if any(ch in clean_target for ch in ("\x00", "\n", "\r")):
        raise ValueError("Security policy: invalid control characters in hook target.")

    if clean_kind == "webhook_loopback":
        parsed = urllib.parse.urlparse(clean_target)
        if parsed.scheme not in ("http", "https"):
            raise ValueError("Loopback webhook target must use http:// or https://.")
        if parsed.username or parsed.password:
            raise ValueError("Security policy: credentials are not permitted in webhook URLs.")
        host = (parsed.hostname or "").strip().lower()
        if host not in _LOOPBACK_HOSTS:
            raise ValueError("Security policy: webhook hooks are strictly restricted to localhost / 127.0.0.1.")
    else:
        # Local script: must be an existing regular file, no shell metacharacters
        if any(ch in clean_target for ch in (";", "|", "&", "`", "$", "\n", "\r", "\x00")):
            raise ValueError("Security policy: invalid characters in script path.")
        p = Path(clean_target).resolve()
        if not p.is_file():
            raise ValueError(f"Hook script file not found: {clean_target}")
        clean_target = str(p)

    try:
        raw_tmo = float(timeout_sec if timeout_sec is not None else 5.0)
    except (TypeError, ValueError) as exc:
        raise ValueError("timeout_sec must be a finite number.") from exc
    if not math.isfinite(raw_tmo):
        raise ValueError("timeout_sec must be a finite number.")
    bounded_timeout = max(0.5, min(_MAX_TIMEOUT_SEC, raw_tmo))
    return clean_event, clean_kind, clean_target, bounded_timeout


class LocalHookManager:
    """Thread-safe persistent manager for opt-in local GlassBox hooks."""

    def __init__(self, config_path: Optional[Path] = None) -> None:
        if config_path is None:
            from config import SETTINGS_FILE

            config_path = Path(SETTINGS_FILE).resolve().parent / "hooks.json"
        self.config_path = Path(config_path)
        self._lock = threading.RLock()
        self._hooks: list[LocalHook] = []
        self._history: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        with self._lock:
            self._hooks = []
            if not self.config_path.is_file():
                return
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                for item in raw if isinstance(raw, list) else []:
                    if not isinstance(item, dict):
                        continue
                    try:
                        ev, kd, tgt, tmo = validate_hook_spec(
                            event=str(item.get("event") or ""),
                            kind=str(item.get("kind") or ""),
                            target=str(item.get("target") or ""),
                            timeout_sec=float(item.get("timeout_sec") or 5.0),
                        )
                        self._hooks.append(
                            LocalHook(
                                id=str(item.get("id") or uuid.uuid4().hex[:12]),
                                event=ev,
                                kind=kd,
                                target=tgt,
                                enabled=bool(item.get("enabled", True)),
                                timeout_sec=tmo,
                                label=str(item.get("label") or "")[:80],
                            )
                        )
                    except ValueError:
                        continue
            except Exception as exc:
                logger.debug("Could not load hooks.json: %s", exc)

    def _save(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.config_path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps([asdict(h) for h in self._hooks], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, self.config_path)

    def list_hooks(self) -> list[dict[str, Any]]:
        with self._lock:
            return [asdict(h) for h in self._hooks]

    def list_history(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._history[-_MAX_HISTORY:])

    def register_hook(
        self,
        *,
        event: str,
        kind: str,
        target: str,
        enabled: bool = True,
        timeout_sec: float = 5.0,
        label: str = "",
    ) -> dict[str, Any]:
        ev, kd, tgt, tmo = validate_hook_spec(
            event=event,
            kind=kind,
            target=target,
            timeout_sec=timeout_sec,
        )
        with self._lock:
            if len(self._hooks) >= _MAX_HOOKS:
                raise ValueError(f"Maximum of {_MAX_HOOKS} local hooks reached.")
            hook = LocalHook(
                id=uuid.uuid4().hex[:12],
                event=ev,
                kind=kd,
                target=tgt,
                enabled=bool(enabled),
                timeout_sec=tmo,
                label=str(label or "").strip()[:80],
            )
            self._hooks.append(hook)
            self._save()
            return asdict(hook)

    def remove_hook(self, hook_id: str) -> bool:
        hid = str(hook_id or "").strip()
        with self._lock:
            before = len(self._hooks)
            self._hooks = [h for h in self._hooks if h.id != hid]
            if len(self._hooks) < before:
                self._save()
                return True
            return False

    def _run_one(self, hook: LocalHook, event: str, payload: dict[str, Any]) -> dict[str, Any]:
        t0 = time.perf_counter()
        envelope = {
            "event": event,
            "timestamp": int(time.time()),
            "payload": payload,
        }
        status = "ok"
        detail = ""
        try:
            if hook.kind == "webhook_loopback":
                import httpx

                with httpx.Client(
                    trust_env=False,
                    follow_redirects=False,
                    timeout=hook.timeout_sec,
                ) as client:
                    resp = client.post(hook.target, json=envelope)
                if resp.status_code >= 400:
                    status = "error"
                    detail = f"HTTP {resp.status_code}"
                else:
                    detail = f"HTTP {resp.status_code}"
            else:
                import sys as _sys

                cmd = [_sys.executable, hook.target] if hook.target.lower().endswith(".py") else [hook.target]
                proc = subprocess.run(  # nosec B603 - validated local file, shell=False
                    cmd,
                    input=json.dumps(envelope, ensure_ascii=False).encode("utf-8"),
                    capture_output=True,
                    timeout=hook.timeout_sec,
                    shell=False,
                    check=False,
                )
                if proc.returncode != 0:
                    status = "error"
                    detail = f"exit={proc.returncode}"
                else:
                    detail = "exit=0"
        except Exception as exc:
            status = "error"
            detail = str(exc)[:160]

        rec = {
            "hook_id": hook.id,
            "event": event,
            "kind": hook.kind,
            "status": status,
            "detail": detail,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "ts": int(time.time()),
        }
        with self._lock:
            self._history.append(rec)
            if len(self._history) > _MAX_HISTORY:
                self._history = self._history[-_MAX_HISTORY:]
        return rec

    def dispatch_sync(self, event: str, payload: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
        if event not in HOOK_EVENTS:
            raise ValueError(f"Unknown hook event: {event}")
        with self._lock:
            matching = [h for h in self._hooks if h.enabled and h.event == event]
        data = dict(payload or {})
        return [self._run_one(h, event, data) for h in matching]

    def dispatch_async(self, event: str, payload: Optional[dict[str, Any]] = None) -> None:
        if event not in HOOK_EVENTS:
            return
        with self._lock:
            has_any = any(h.enabled and h.event == event for h in self._hooks)
        if not has_any:
            return
        threading.Thread(
            target=self.dispatch_sync,
            args=(event, dict(payload or {})),
            daemon=True,
            name=f"glassbox-hook-{event}",
        ).start()


_DEFAULT_MANAGER: Optional[LocalHookManager] = None
_DEFAULT_MANAGER_LOCK = threading.Lock()


def get_hook_manager(config_path: Optional[Path] = None) -> LocalHookManager:
    global _DEFAULT_MANAGER
    if config_path is not None:
        return LocalHookManager(config_path=config_path)
    with _DEFAULT_MANAGER_LOCK:
        if _DEFAULT_MANAGER is None:
            _DEFAULT_MANAGER = LocalHookManager()
        return _DEFAULT_MANAGER
