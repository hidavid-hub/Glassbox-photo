"""Local Vision-LLM Co-Pilot & Windows 1-Click Opt-In Ollama Manager (v9.7.0 Step 2).

Hard Security & Privacy Invariants:
- Strict Loopback-Only Lock: `validate_loopback_base_url()` permits ONLY loopback
  hosts (`127.0.0.1`, `localhost`, `::1`) with `http`/`https` scheme and no userinfo (`@`).
  Photos NEVER leave the user's machine.
- Zero new heavy dependencies: Python stdlib + Pillow (`open_image_safe` + `win_long_path`).
- Strictly read-only on original media files.
- Cancellable streaming model pull (`VlmModelPullManager`) and cancellable batch jobs.
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import logging
import os
import re
import shutil
import subprocess  # nosec B404
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from PIL import Image, ImageOps

from utils.helpers import win_long_path
from utils.image_io import open_image_safe

logger = logging.getLogger(__name__)

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_VLM_MODEL = "qwen2.5vl:3b"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_MODEL_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,95}$")

CURATED_VLM_MODELS: tuple[dict[str, Any], ...] = (
    {
        "id": "qwen3.5:0.8b",
        "name": "Qwen 3.5 0.8B (Mini · Laptop CPU)",
        "size_gb": 1.0,
        "min_ram_gb": 4,
        "tags": ["Mini", "CPU-Fast", "DE/EN"],
        "license": "Apache-2.0",
        "desc": "Ultra-compact 0.8B native Vision-LLM (~1 GB) — fastest laptop option for quick captions, filters & German/English tests.",
    },
    {
        "id": "lfm3-vl:2b",
        "name": "Liquid LFM3-VL 2B (Mini · Edge CPU)",
        "size_gb": 1.5,
        "min_ram_gb": 4,
        "tags": ["Mini", "CPU-Fast", "Edge"],
        "license": "LFM Open License (non-OSI)",
        "desc": "Liquid AI hybrid edge Vision-LLM (~1.5 GB) — very low latency on CPU laptops for fast scene & detail checks.",
    },
    {
        "id": "qwen3-vl:2b",
        "name": "Qwen 3 VL 2B (CPU-Fast · Recommended)",
        "size_gb": 1.9,
        "min_ram_gb": 4,
        "tags": ["CPU-Fast", "Recommended", "DE/EN"],
        "license": "Apache-2.0",
        "desc": "Best lightweight Vision-LLM for CPU & laptops — fast photo filtering, captions & OCR in German/English.",
    },
    {
        "id": "moondream:1.8b",
        "name": "Moondream 1.8B (Light · English)",
        "size_gb": 1.7,
        "min_ram_gb": 4,
        "tags": ["CPU-Fast", "Lightest"],
        "license": "Apache-2.0",
        "desc": "Tiny edge vision model for short English scene descriptions on low-RAM PCs.",
    },
    {
        "id": "granite3.2-vision:2b",
        "name": "Granite 3.2 Vision 2B (Captions & Docs)",
        "size_gb": 2.4,
        "min_ram_gb": 6,
        "tags": ["CPU-Fast", "Docs & Captions"],
        "license": "Apache-2.0",
        "desc": "Compact IBM 2B vision model tuned for structured captions, signs, charts & documents.",
    },
    {
        "id": "qwen2.5vl:3b",
        "name": "Qwen 2.5 VL 3B (Balanced · Mid)",
        "size_gb": 3.2,
        "min_ram_gb": 8,
        "tags": ["Mid", "Fast", "DE/EN"],
        "license": "Apache-2.0",
        "desc": "Strong all-round photo comparison, captions & logical search on 8–16 GB RAM.",
    },
    {
        "id": "gemma3:4b",
        "name": "Gemma 3 4B Vision (Mid · DE/EN)",
        "size_gb": 3.3,
        "min_ram_gb": 8,
        "tags": ["Mid", "Multilingual", "Fast"],
        "license": "Gemma Terms of Use (non-OSI)",
        "desc": "Strong German & English captions and scene reasoning.",
    },
    {
        "id": "qwen2.5vl:7b",
        "name": "Qwen 2.5 VL 7B (Heavy · High Accuracy)",
        "size_gb": 6.0,
        "min_ram_gb": 16,
        "tags": ["Heavy", "Best Quality", "OCR & Detail"],
        "license": "Apache-2.0",
        "desc": "Highest visual detail for subtle facial expressions & complex filters (16+ GB RAM).",
    },
    {
        "id": "minicpm-v:8b",
        "name": "MiniCPM-V 2.6 8B (Heavy · Detailed)",
        "size_gb": 5.5,
        "min_ram_gb": 16,
        "tags": ["Heavy", "High Detail"],
        "license": "Apache-2.0",
        "desc": "Strong multi-image comparison and fine-grained scene inspection.",
    },
    {
        "id": "llava:7b",
        "name": "LLaVA 7B (Heavy · Classic)",
        "size_gb": 4.7,
        "min_ram_gb": 12,
        "tags": ["Heavy", "Classic"],
        "license": "Apache-2.0 code / Llama-2 Community weights",
        "desc": "Widely tested classic vision-language model.",
    },
)


def validate_loopback_base_url(url: str) -> str:
    """Strictly validates that `url` targets a local loopback host only (SSRF & privacy guard)."""
    raw = str(url or "").strip()
    if not raw or "\x00" in raw or any(ch.isspace() for ch in raw):
        raise ValueError(
            "Only local loopback URLs (127.0.0.1 / localhost / ::1) are allowed for Local VLM privacy."
        )
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if (
        scheme not in ("http", "https")
        or host not in _LOOPBACK_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or "@" in (parsed.netloc or "")
    ):
        raise ValueError(
            "Only local loopback URLs (127.0.0.1 / localhost / ::1) are allowed for Local VLM privacy."
        )
    # Validate port if present
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid port in local VLM URL.") from exc
    return raw.rstrip("/")


def validate_vlm_model_name(model_name: str) -> str:
    """Validates an Ollama/local VLM model identifier against the strict allowlist regex."""
    clean = str(model_name or "").strip()
    if not clean or not _MODEL_NAME_RE.fullmatch(clean):
        raise ValueError(
            "Invalid model name: must match ^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,95}$"
        )
    return clean


def find_ollama_executable() -> Optional[str]:
    """Locates the local `ollama` CLI binary on PATH or standard Windows install paths."""
    found = shutil.which("ollama")
    if found and os.path.isfile(found):
        return os.path.normpath(found)
    if os.name == "nt":
        candidates = [
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe"),
            os.path.join(os.environ.get("ProgramFiles", ""), "Ollama", "ollama.exe"),
        ]
        for cand in candidates:
            if cand and os.path.isfile(cand):
                return os.path.normpath(cand)
    return None


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Blocks all 3xx HTTP redirects so loopback requests can never be bounced off-host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"HTTP redirects are blocked for loopback VLM requests (HTTP {code})",
            headers,
            fp,
        )

    def http_error_302(self, req, fp, code, msg, headers):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"HTTP redirects are blocked for loopback VLM requests (HTTP {code})",
            headers,
            fp,
        )

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


_LOOPBACK_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    _NoRedirectHandler(),
)

_VLM_PROBE_CACHE_LOCK = threading.Lock()
_VLM_PROBE_CACHE: dict[tuple[str, str], tuple[float, float, dict[str, Any]]] = {}
_VLM_PROBE_TTL_OK_SEC = 8.0
_VLM_PROBE_TTL_ERR_SEC = 2.5


def _clone_probe_result(res: dict[str, Any]) -> dict[str, Any]:
    """Returns a deep-enough copy of a probe result so callers cannot mutate cached state."""
    cloned = dict(res)
    if isinstance(res.get("installed_models"), list):
        cloned["installed_models"] = [dict(m) for m in res["installed_models"] if isinstance(m, dict)]
    if isinstance(res.get("catalog"), list):
        cloned["catalog"] = [
            {**entry, "tags": list(entry["tags"])} if isinstance(entry.get("tags"), list) else dict(entry)
            for entry in res["catalog"]
            if isinstance(entry, dict)
        ]
    return cloned


def invalidate_vlm_probe_cache() -> None:
    """Clears cached local VLM probe responses so the next probe queries live."""
    with _VLM_PROBE_CACHE_LOCK:
        _VLM_PROBE_CACHE.clear()


def _http_json_request(
    url: str,
    *,
    method: str = "GET",
    payload: Optional[dict[str, Any]] = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Executes a loopback-validated JSON HTTP request via stdlib `urllib.request` (no proxy)."""
    validate_loopback_base_url(url)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with _LOOPBACK_OPENER.open(req, timeout=timeout) as resp:  # nosec B310
        body = resp.read().decode("utf-8", errors="replace").strip()
        if not body:
            return {}
        parsed = json.loads(body)
        return parsed if isinstance(parsed, dict) else {"data": parsed}


def probe_local_vlm(
    provider: str = "ollama",
    base_url: str = DEFAULT_OLLAMA_BASE_URL,
    timeout: float = 2.5,
    force: bool = False,
) -> dict[str, Any]:
    """Probes a local loopback Ollama or OpenAI-compatible VLM server."""
    clean_provider = "openai_compat" if str(provider or "").strip().lower() == "openai_compat" else "ollama"
    clean_url = validate_loopback_base_url(base_url)
    cache_key = (clean_provider, clean_url)

    if not force:
        now = time.monotonic()
        with _VLM_PROBE_CACHE_LOCK:
            cached = _VLM_PROBE_CACHE.get(cache_key)
            if cached is not None and (now - cached[0]) < cached[1]:
                return _clone_probe_result(cached[2])

    ollama_exe = find_ollama_executable()

    installed_models: list[dict[str, Any]] = []
    installed_names: set[str] = set()
    reachable = False
    error_msg: Optional[str] = None

    try:
        if clean_provider == "ollama":
            data = _http_json_request(f"{clean_url}/api/tags", method="GET", timeout=timeout)
            raw_models = data.get("models") if isinstance(data, dict) else []
            if isinstance(raw_models, list):
                for m in raw_models:
                    if not isinstance(m, dict):
                        continue
                    name = str(m.get("name") or m.get("model") or "").strip()
                    if not name:
                        continue
                    size_bytes = int(m.get("size") or 0)
                    installed_models.append(
                        {
                            "name": name,
                            "size_gb": round(size_bytes / (1024 ** 3), 2) if size_bytes > 0 else 0.0,
                            "modified_at": str(m.get("modified_at") or ""),
                        }
                    )
                    installed_names.add(name.lower())
                    if name.lower().endswith(":latest"):
                        installed_names.add(name.lower()[:-7])
            reachable = True
        else:
            models_url = f"{clean_url}/models" if clean_url.endswith("/v1") else f"{clean_url}/v1/models"
            data = _http_json_request(models_url, method="GET", timeout=timeout)
            raw_models = data.get("data") if isinstance(data, dict) else []
            if isinstance(raw_models, list):
                for m in raw_models:
                    if not isinstance(m, dict):
                        continue
                    mid = str(m.get("id") or "").strip()
                    if not mid:
                        continue
                    installed_models.append({"name": mid, "size_gb": 0.0, "modified_at": ""})
                    installed_names.add(mid.lower())
            reachable = True
    except Exception as e:
        reachable = False
        error_msg = str(e)[:240]

    catalog: list[dict[str, Any]] = []
    for entry in CURATED_VLM_MODELS:
        eid = str(entry["id"]).lower()
        catalog.append(
            {
                **entry,
                "installed": (eid in installed_names) or (f"{eid}:latest" in installed_names),
            }
        )

    result = {
        "reachable": reachable,
        "provider": clean_provider,
        "base_url": clean_url,
        "installed_models": installed_models,
        "catalog": catalog,
        "ollama_binary_found": bool(ollama_exe),
        "error": error_msg,
    }
    ttl = _VLM_PROBE_TTL_OK_SEC if reachable else _VLM_PROBE_TTL_ERR_SEC
    with _VLM_PROBE_CACHE_LOCK:
        _VLM_PROBE_CACHE[cache_key] = (time.monotonic(), ttl, _clone_probe_result(result))
    return result


def start_local_ollama(base_url: str = DEFAULT_OLLAMA_BASE_URL) -> dict[str, Any]:
    """Opt-in helper that starts local `ollama serve` if installed and not already running."""
    clean_url = validate_loopback_base_url(base_url)
    invalidate_vlm_probe_cache()
    probe = probe_local_vlm("ollama", clean_url, timeout=1.2, force=True)
    exe = find_ollama_executable()
    if probe["reachable"]:
        return {
            "ok": True,
            "running": True,
            "message": "Local Ollama server is already running.",
            "exe_path": exe,
        }
    if not exe:
        return {
            "ok": False,
            "running": False,
            "message": "Ollama is not installed yet. Click 'Install Ollama' or download from ollama.com.",
            "exe_path": None,
        }

    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    try:
        subprocess.Popen(  # nosec B603
            [exe, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags,
            shell=False,
        )
    except OSError as e:
        return {
            "ok": False,
            "running": False,
            "message": f"Failed to launch Ollama: {e}",
            "exe_path": exe,
        }

    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline:
        time.sleep(0.35)
        if probe_local_vlm("ollama", clean_url, timeout=0.8, force=True)["reachable"]:
            return {
                "ok": True,
                "running": True,
                "message": "Local Ollama server started.",
                "exe_path": exe,
            }

    invalidate_vlm_probe_cache()
    return {
        "ok": True,
        "running": False,
        "message": "Ollama is starting in the background. Click Refresh in a few seconds.",
        "exe_path": exe,
    }


_WINGET_RATIO_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(KB|MB|GB)\s*/\s*(\d+(?:[.,]\d+)?)\s*(KB|MB|GB)",
    re.IGNORECASE,
)
_WINGET_PCT_RE = re.compile(r"\b(\d{1,3})\s*%")
_UNIT_MULT = {"kb": 1024.0, "mb": 1024.0 ** 2, "gb": 1024.0 ** 3}


def _parse_winget_progress_line(line: str) -> dict[str, Any]:
    """Parses a single CR/LF chunk of `winget install` output into stage/pct/message."""
    clean = re.sub(r"[\x00-\x1f\x7f]+", " ", str(line or "")).strip()
    # Strip block progress bar characters (keep "/" intact for "355 MB / 710 MB")
    clean = re.sub(r"[█▓▒░■▀▄─━]+", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    low = clean.lower()
    out: dict[str, Any] = {}

    m_ratio = _WINGET_RATIO_RE.search(clean)
    if m_ratio:
        done_v = float(m_ratio.group(1).replace(",", ".")) * _UNIT_MULT[m_ratio.group(2).lower()]
        tot_v = float(m_ratio.group(3).replace(",", ".")) * _UNIT_MULT[m_ratio.group(4).lower()]
        if tot_v > 0:
            raw_pct = min(100.0, max(0.0, (done_v / tot_v) * 100.0))
            # Map download 0..100% into overall 5..85% so verify/install/start have headroom
            out["pct"] = round(5.0 + raw_pct * 0.80, 1)
            out["stage"] = "downloading"
            out["indeterminate"] = False
            out["message"] = (
                f"Downloading Ollama: {m_ratio.group(1)} {m_ratio.group(2).upper()} / "
                f"{m_ratio.group(3)} {m_ratio.group(4).upper()} ({raw_pct:.0f}%)"
            )
            return out

    m_pct = _WINGET_PCT_RE.search(clean)
    if m_pct:
        val = min(100, max(0, int(m_pct.group(1))))
        out["pct"] = round(5.0 + val * 0.80, 1)
        out["stage"] = "downloading"
        out["indeterminate"] = False
        out["message"] = f"Downloading Ollama ({val}%)…"
        return out

    if any(k in low for k in ("successfully installed", "erfolgreich installiert")):
        out["stage"] = "starting"
        out["pct"] = 96.0
        out["indeterminate"] = False
        out["message"] = "Ollama installed — starting local 127.0.0.1 service…"
    elif any(k in low for k in ("starting package install", "installing", "installieren")):
        out["stage"] = "installing"
        out["pct"] = 90.0
        out["indeterminate"] = True
        out["message"] = "Installing Ollama on Windows…"
    elif any(k in low for k in ("verifying", "hash", "überprüfen", "pruefen")):
        out["stage"] = "verifying"
        out["pct"] = 86.0
        out["indeterminate"] = False
        out["message"] = "Verifying installer SHA-256 hash…"
    elif any(k in low for k in ("downloading", "herunterladen")):
        out["stage"] = "downloading"
        out["pct"] = 8.0
        out["indeterminate"] = True
        out["message"] = "Downloading Ollama installer (~700 MB)…"
    elif any(k in low for k in ("found ollama", "gefunden")):
        out["stage"] = "preparing"
        out["pct"] = 4.0
        out["indeterminate"] = True
        out["message"] = "Found Ollama package via winget — preparing download…"
    return out


class OllamaInstallManager:
    """Tracks Windows 1-click Opt-In `winget install Ollama.Ollama` with live progress."""

    FALLBACK_URL = "https://ollama.com/download/windows"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._proc: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None
        self._state: dict[str, Any] = {
            "running": False,
            "stage": "",
            "message": "",
            "pct": 0.0,
            "indeterminate": False,
            "done": False,
            "cancelled": False,
            "error": None,
            "already_installed": False,
            "auto_started": False,
            "fallback_url": self.FALLBACK_URL,
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def cancel(self) -> dict[str, Any]:
        self._cancel_event.set()
        proc: Optional[subprocess.Popen] = None
        with self._lock:
            proc = self._proc
            if self._state.get("running"):
                self._state["stage"] = "cancelling"
                self._state["message"] = "Cancelling Ollama installation…"
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        return self.get_status()

    def start_install(self, base_url: str = DEFAULT_OLLAMA_BASE_URL) -> dict[str, Any]:
        if os.name != "nt":
            return {
                "ok": False,
                "fallback_url": self.FALLBACK_URL,
                "message": "1-click winget installation is only available on Windows.",
            }
        if find_ollama_executable():
            return {
                "ok": True,
                "already_installed": True,
                "fallback_url": self.FALLBACK_URL,
                "message": "Ollama is already installed on this PC.",
            }
        winget = shutil.which("winget")
        if not winget:
            return {
                "ok": False,
                "fallback_url": self.FALLBACK_URL,
                "message": "Windows Package Manager (winget) was not found. Download Ollama directly from ollama.com.",
            }

        with self._lock:
            if self._state.get("running"):
                return {
                    "ok": True,
                    "started": True,
                    **dict(self._state),
                }
            self._cancel_event.clear()
            self._state = {
                "running": True,
                "stage": "preparing",
                "message": "Starting Windows winget installer for Ollama (~700 MB)…",
                "pct": 2.0,
                "indeterminate": True,
                "done": False,
                "cancelled": False,
                "error": None,
                "already_installed": False,
                "auto_started": False,
                "fallback_url": self.FALLBACK_URL,
            }

        def _worker() -> None:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc: Optional[subprocess.Popen] = None
            try:
                proc = subprocess.Popen(  # nosec B603
                    [
                        winget,
                        "install",
                        "--id",
                        "Ollama.Ollama",
                        "-e",
                        "--accept-source-agreements",
                        "--accept-package-agreements",
                        "--silent",
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    creationflags=creationflags,
                    shell=False,
                )
                with self._lock:
                    self._proc = proc

                buf = bytearray()
                stdout = proc.stdout
                while stdout is not None:
                    if self._cancel_event.is_set():
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                        break
                    chunk = stdout.read(256)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    while True:
                        idx_r = buf.find(b"\r")
                        idx_n = buf.find(b"\n")
                        cuts = [i for i in (idx_r, idx_n) if i >= 0]
                        if not cuts:
                            break
                        cut = min(cuts)
                        raw_line = bytes(buf[:cut])
                        del buf[: cut + 1]
                        if not raw_line:
                            continue
                        text = raw_line.decode("utf-8", errors="replace")
                        parsed = _parse_winget_progress_line(text)
                        if parsed:
                            with self._lock:
                                if "stage" in parsed:
                                    self._state["stage"] = parsed["stage"]
                                if "message" in parsed:
                                    self._state["message"] = parsed["message"]
                                if "pct" in parsed:
                                    self._state["pct"] = max(float(self._state.get("pct") or 0.0), float(parsed["pct"]))
                                if "indeterminate" in parsed:
                                    self._state["indeterminate"] = bool(parsed["indeterminate"])

                rc = proc.wait(timeout=15) if not self._cancel_event.is_set() else -1
                if self._cancel_event.is_set():
                    with self._lock:
                        self._state["running"] = False
                        self._state["cancelled"] = True
                        self._state["stage"] = "cancelled"
                        self._state["indeterminate"] = False
                        self._state["message"] = "Ollama installation cancelled."
                    return

                installed_exe = find_ollama_executable()
                if rc == 0 or installed_exe:
                    with self._lock:
                        self._state["stage"] = "starting"
                        self._state["pct"] = 96.0
                        self._state["indeterminate"] = True
                        self._state["message"] = "Ollama installed — starting local 127.0.0.1 service…"
                    start_res = start_local_ollama(base_url=base_url)
                    auto_ok = bool(start_res.get("running"))
                    with self._lock:
                        self._state["running"] = False
                        self._state["done"] = True
                        self._state["pct"] = 100.0
                        self._state["indeterminate"] = False
                        self._state["stage"] = "ready"
                        self._state["auto_started"] = auto_ok
                        self._state["message"] = (
                            "Ollama installed and running on 127.0.0.1 — ready to download Vision-LLMs!"
                            if auto_ok
                            else "Ollama installed! Click 'Start Local Ollama' if it is still starting up."
                        )
                else:
                    with self._lock:
                        self._state["running"] = False
                        self._state["indeterminate"] = False
                        self._state["stage"] = "error"
                        self._state["error"] = f"winget exited with code {rc}. Use the direct ollama.com installer link."
                        self._state["message"] = self._state["error"]
            except Exception as exc:
                with self._lock:
                    self._state["running"] = False
                    self._state["indeterminate"] = False
                    self._state["stage"] = "error"
                    self._state["error"] = f"Could not complete Ollama install: {exc}"
                    self._state["message"] = self._state["error"]
            finally:
                with self._lock:
                    self._proc = None

        t = threading.Thread(target=_worker, name="vlm-ollama-install", daemon=True)
        with self._lock:
            self._thread = t
        t.start()
        return {"ok": True, "started": True, **self.get_status()}


_DEFAULT_OLLAMA_INSTALLER = OllamaInstallManager()


def install_ollama_windows_winget(base_url: str = DEFAULT_OLLAMA_BASE_URL) -> dict[str, Any]:
    """Opt-in Windows 1-click Ollama installer via `winget` (never runs automatically)."""
    return _DEFAULT_OLLAMA_INSTALLER.start_install(base_url=base_url)


def delete_local_ollama_model(
    model_name: str,
    base_url: str = DEFAULT_OLLAMA_BASE_URL,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Deletes a local Ollama model via `DELETE {base_url}/api/delete`."""
    clean_model = validate_vlm_model_name(model_name)
    clean_url = validate_loopback_base_url(base_url)
    _http_json_request(
        f"{clean_url}/api/delete",
        method="DELETE",
        payload={"name": clean_model},
        timeout=timeout,
    )
    invalidate_vlm_probe_cache()
    return {"ok": True, "deleted": True, "model": clean_model}


class VlmModelPullManager:
    """Thread-safe background NDJSON streaming puller for local Ollama vision models."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._active_conn: Optional[http.client.HTTPConnection] = None
        self._thread: Optional[threading.Thread] = None
        self._status: dict[str, Any] = {
            "running": False,
            "model": "",
            "status": "idle",
            "completed_bytes": 0,
            "total_bytes": 0,
            "pct": 0.0,
            "error": None,
            "done": False,
            "cancelled": False,
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def cancel(self) -> dict[str, Any]:
        self._cancel_event.set()
        with self._lock:
            conn = self._active_conn
            if self._status.get("running"):
                self._status["cancelled"] = True
                self._status["status"] = "cancelling"
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        return self.get_status()

    def start_pull(
        self,
        model_name: str,
        base_url: str = DEFAULT_OLLAMA_BASE_URL,
    ) -> dict[str, Any]:
        clean_model = validate_vlm_model_name(model_name)
        clean_url = validate_loopback_base_url(base_url)

        with self._lock:
            if self._status.get("running"):
                raise RuntimeError("A VLM model download is already running.")
            self._cancel_event.clear()
            self._status = {
                "running": True,
                "model": clean_model,
                "status": "starting",
                "completed_bytes": 0,
                "total_bytes": 0,
                "pct": 0.0,
                "error": None,
                "done": False,
                "cancelled": False,
            }

        def _worker() -> None:
            parsed = urlparse(clean_url)
            host = parsed.hostname or "127.0.0.1"
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            path_prefix = parsed.path.rstrip("/")
            conn_cls = (
                http.client.HTTPSConnection
                if parsed.scheme == "https"
                else http.client.HTTPConnection
            )
            conn = conn_cls(host, port, timeout=60.0)
            with self._lock:
                self._active_conn = conn

            try:
                body = json.dumps({"name": clean_model, "stream": True}).encode("utf-8")
                conn.request(
                    "POST",
                    f"{path_prefix}/api/pull",
                    body=body,
                    headers={"Content-Type": "application/json"},
                )
                resp = conn.getresponse()
                if resp.status >= 400:
                    err_txt = resp.read().decode("utf-8", errors="replace")[:240]
                    raise RuntimeError(f"Ollama pull failed (HTTP {resp.status}): {err_txt}")

                while True:
                    if self._cancel_event.is_set():
                        with self._lock:
                            self._status["running"] = False
                            self._status["cancelled"] = True
                            self._status["status"] = "cancelled"
                        return
                    line = resp.readline()
                    if not line:
                        break
                    text = line.decode("utf-8", errors="replace").strip()
                    if not text:
                        continue
                    try:
                        chunk = json.loads(text)
                    except ValueError:
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get("error"):
                        raise RuntimeError(str(chunk["error"])[:240])
                    st_str = str(chunk.get("status") or "downloading")
                    completed = int(chunk.get("completed") or 0)
                    total = int(chunk.get("total") or 0)
                    pct = round((completed / float(total)) * 100.0, 1) if total > 0 else (100.0 if st_str == "success" else 0.0)
                    with self._lock:
                        self._status["status"] = st_str
                        if total > 0:
                            self._status["completed_bytes"] = completed
                            self._status["total_bytes"] = total
                            self._status["pct"] = min(100.0, pct)
                        elif st_str == "success":
                            self._status["pct"] = 100.0

                with self._lock:
                    was_cancelled = self._cancel_event.is_set()
                    self._status["running"] = False
                    self._status["cancelled"] = was_cancelled
                    self._status["done"] = not was_cancelled
                    if not was_cancelled:
                        self._status["status"] = "success"
                        self._status["pct"] = 100.0
            except Exception as exc:
                with self._lock:
                    was_cancelled = self._cancel_event.is_set()
                    self._status["running"] = False
                    self._status["cancelled"] = was_cancelled
                    self._status["done"] = False
                    if was_cancelled:
                        self._status["status"] = "cancelled"
                    else:
                        self._status["status"] = "error"
                        self._status["error"] = str(exc)[:240]
            finally:
                with self._lock:
                    self._active_conn = None
                try:
                    conn.close()
                except Exception:
                    pass
                invalidate_vlm_probe_cache()

        t = threading.Thread(target=_worker, daemon=True, name="dupfinder-vlm-pull")
        with self._lock:
            self._thread = t
        t.start()
        return self.get_status()


def encode_image_for_vlm(
    path: str,
    max_edge: int = 640,
    quality: int = 82,
) -> str:
    """Safely reads & downscales a photo purely in RAM into a base64 JPEG string."""
    lp = win_long_path(path)
    edge = max(128, min(1280, int(max_edge)))
    with open_image_safe(lp, max_dim=edge) as opened:
        if getattr(opened, "format", None) == "JPEG":
            try:
                opened.draft("RGB", (edge, edge))
            except Exception:
                pass
        rgb = ImageOps.exif_transpose(opened)
        if rgb.mode != "RGB":
            rgb = rgb.convert("RGB")
        rgb.thumbnail((edge, edge), Image.Resampling.BICUBIC)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=max(50, min(95, int(quality))), optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def _call_vlm_vision_with_metrics(
    prompt: str,
    image_b64_list: list[str],
    *,
    provider: str = "ollama",
    base_url: str = DEFAULT_OLLAMA_BASE_URL,
    model: str = DEFAULT_VLM_MODEL,
    timeout: float = 120.0,
    num_predict: Optional[int] = None,
) -> tuple[str, dict[str, Any]]:
    """Sends a multimodal prompt + base64 images strictly to a local loopback VLM server.

    Returns `(reply_text, metrics_dict)` where `metrics_dict` carries native Ollama
    timings (`load_sec`, `prompt_eval_sec`, `eval_tokens`, `tokens_per_sec`) when available.
    """
    clean_url = validate_loopback_base_url(base_url)
    clean_model = validate_vlm_model_name(model)
    clean_provider = "openai_compat" if str(provider or "").strip().lower() == "openai_compat" else "ollama"
    metrics: dict[str, Any] = {
        "load_sec": None,
        "prompt_eval_sec": None,
        "eval_tokens": None,
        "tokens_per_sec": None,
    }

    if clean_provider == "ollama":
        opts: dict[str, Any] = {"temperature": 0.2, "repeat_penalty": 1.15}
        if isinstance(num_predict, int) and num_predict > 0:
            opts["num_predict"] = num_predict
        payload: dict[str, Any] = {
            "model": clean_model,
            "stream": False,
            "keep_alive": "10m",
            "options": opts,
            "messages": [
                {
                    "role": "user",
                    "content": str(prompt),
                    "images": list(image_b64_list),
                }
            ],
        }
        # Always disable hidden reasoning chains. Thinking-capable models (Qwen 3/3.5, LFM3, ...)
        # otherwise spend the whole token budget on `message.thinking` and return empty content;
        # non-thinking models simply ignore the flag. Older Ollama builds that reject the field
        # get one automatic retry without it.
        payload["think"] = False
        try:
            data = _http_json_request(f"{clean_url}/api/chat", method="POST", payload=payload, timeout=timeout)
        except urllib.error.HTTPError as http_err:
            if http_err.code != 400:
                raise
            payload.pop("think", None)
            data = _http_json_request(f"{clean_url}/api/chat", method="POST", payload=payload, timeout=timeout)
        if isinstance(data, dict):
            load_ns = data.get("load_duration")
            if isinstance(load_ns, (int, float)) and load_ns > 0:
                metrics["load_sec"] = round(float(load_ns) / 1e9, 2)
            pe_ns = data.get("prompt_eval_duration")
            if isinstance(pe_ns, (int, float)) and pe_ns > 0:
                metrics["prompt_eval_sec"] = round(float(pe_ns) / 1e9, 2)
            ev_cnt = data.get("eval_count")
            ev_ns = data.get("eval_duration")
            if isinstance(ev_cnt, (int, float)) and ev_cnt > 0:
                metrics["eval_tokens"] = int(ev_cnt)
                if isinstance(ev_ns, (int, float)) and ev_ns > 0:
                    metrics["tokens_per_sec"] = round(float(ev_cnt) / (float(ev_ns) / 1e9), 1)
        msg = data.get("message") if isinstance(data, dict) else None
        if isinstance(msg, dict):
            content_txt = str(msg.get("content") or "").strip()
            if content_txt:
                return content_txt, metrics
            thinking_txt = str(msg.get("thinking") or "").strip()
            if thinking_txt:
                return thinking_txt, metrics
        return str(data.get("response") or "").strip(), metrics

    # OpenAI-compatible (LM Studio / llama.cpp server)
    content_blocks: list[dict[str, Any]] = [{"type": "text", "text": str(prompt)}]
    for b64 in image_b64_list:
        content_blocks.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
            }
        )
    chat_url = (
        f"{clean_url}/chat/completions"
        if clean_url.endswith("/v1")
        else f"{clean_url}/v1/chat/completions"
    )
    payload = {
        "model": clean_model,
        "temperature": 0.2,
        "messages": [{"role": "user", "content": content_blocks}],
    }
    if isinstance(num_predict, int) and num_predict > 0:
        payload["max_tokens"] = num_predict
    data = _http_json_request(chat_url, method="POST", payload=payload, timeout=timeout)
    if isinstance(data, dict) and isinstance(data.get("usage"), dict):
        comp_tok = data["usage"].get("completion_tokens")
        if isinstance(comp_tok, (int, float)) and comp_tok > 0:
            metrics["eval_tokens"] = int(comp_tok)
    choices = data.get("choices") if isinstance(data, dict) else None
    if isinstance(choices, list) and choices:
        first = choices[0]
        if isinstance(first, dict) and isinstance(first.get("message"), dict):
            return str(first["message"].get("content") or "").strip(), metrics
    return "", metrics


def call_vlm_vision(
    prompt: str,
    image_b64_list: list[str],
    *,
    provider: str = "ollama",
    base_url: str = DEFAULT_OLLAMA_BASE_URL,
    model: str = DEFAULT_VLM_MODEL,
    timeout: float = 120.0,
    num_predict: Optional[int] = None,
) -> str:
    """Sends a multimodal prompt + base64 images strictly to a local loopback VLM server."""
    reply, _metrics = _call_vlm_vision_with_metrics(
        prompt,
        image_b64_list,
        provider=provider,
        base_url=base_url,
        model=model,
        timeout=timeout,
        num_predict=num_predict,
    )
    return reply


def _make_benchmark_test_image_b64() -> str:
    """Generates a tiny 256x256 synthetic scene purely in RAM (zero disk I/O) for VLM benchmarking."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (256, 256), (92, 168, 240))  # Clear blue sky
    draw = ImageDraw.Draw(img)
    # Bright yellow sun
    draw.ellipse((184, 20, 236, 72), fill=(252, 211, 77))
    # Green meadow
    draw.rectangle((0, 168, 256, 256), fill=(68, 166, 86))
    # Red house body
    draw.rectangle((72, 118, 176, 206), fill=(210, 56, 56))
    # Dark brown roof triangle
    draw.polygon([(60, 118), (124, 66), (188, 118)], fill=(120, 68, 38))
    # Warm lit yellow window + door
    draw.rectangle((90, 138, 116, 164), fill=(254, 240, 138))
    draw.rectangle((132, 152, 158, 206), fill=(92, 52, 28))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def benchmark_local_vlm(
    model: str = DEFAULT_VLM_MODEL,
    *,
    provider: str = "ollama",
    base_url: str = DEFAULT_OLLAMA_BASE_URL,
    timeout: float = 90.0,
    call_fn: Optional[Callable[..., str]] = None,
) -> dict[str, Any]:
    """Runs a quick, 100% local vision speed & sanity test against a single VLM model."""
    clean_url = validate_loopback_base_url(base_url)
    clean_model = validate_vlm_model_name(model)
    clean_provider = "openai_compat" if str(provider or "").strip().lower() == "openai_compat" else "ollama"

    b64 = _make_benchmark_test_image_b64()
    prompt = "Describe what you see in this simple picture in one short sentence (max 18 words)."
    t0 = time.perf_counter()
    try:
        if call_fn is not None:
            reply = call_fn(
                prompt,
                [b64],
                provider=clean_provider,
                base_url=clean_url,
                model=clean_model,
                timeout=timeout,
            )
            metrics: dict[str, Any] = {
                "load_sec": None,
                "prompt_eval_sec": None,
                "eval_tokens": None,
                "tokens_per_sec": None,
            }
        else:
            reply, metrics = _call_vlm_vision_with_metrics(
                prompt,
                [b64],
                provider=clean_provider,
                base_url=clean_url,
                model=clean_model,
                timeout=timeout,
                num_predict=64,
            )
        elapsed = round(max(0.01, time.perf_counter() - t0), 2)
        load_sec = metrics.get("load_sec")
        if isinstance(load_sec, (int, float)) and load_sec > 0 and load_sec < elapsed:
            infer_sec = round(max(0.01, elapsed - float(load_sec)), 2)
        else:
            infer_sec = elapsed
        tok_s = metrics.get("tokens_per_sec")
        if infer_sec <= 6.0 or (isinstance(tok_s, (int, float)) and tok_s >= 12.0 and infer_sec <= 9.0):
            speed_tier = "fast"
        elif infer_sec <= 18.0:
            speed_tier = "medium"
        else:
            speed_tier = "slow"
        clean_reply = re.sub(r"\s+", " ", str(reply or "")).strip()[:200]
        return {
            "ok": True,
            "model": clean_model,
            "provider": clean_provider,
            "elapsed_sec": elapsed,
            "infer_sec": infer_sec,
            "load_sec": load_sec,
            "prompt_eval_sec": metrics.get("prompt_eval_sec"),
            "eval_tokens": metrics.get("eval_tokens"),
            "tokens_per_sec": tok_s,
            "speed_tier": speed_tier,
            "sample_reply": clean_reply,
            "error": "",
        }
    except Exception as exc:
        elapsed = round(max(0.01, time.perf_counter() - t0), 2)
        return {
            "ok": False,
            "model": clean_model,
            "provider": clean_provider,
            "elapsed_sec": elapsed,
            "infer_sec": elapsed,
            "load_sec": None,
            "prompt_eval_sec": None,
            "eval_tokens": None,
            "tokens_per_sec": None,
            "speed_tier": "error",
            "sample_reply": "",
            "error": str(exc)[:220],
        }


def _extract_json_object(raw_text: str) -> Optional[dict[str, Any]]:
    """Resiliently extracts a JSON object from plain text or markdown ```json ... ``` fences."""
    txt = str(raw_text or "").strip()
    if not txt:
        return None
    # Strip markdown code fences
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", txt, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        try:
            obj = json.loads(fence_match.group(1))
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    # Direct parse
    try:
        obj = json.loads(txt)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    # Fallback: first '{' to last '}'
    start = txt.find("{")
    end = txt.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(txt[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    return None


def compare_photos_vlm(
    paths: list[str],
    question: str,
    *,
    provider: str = "ollama",
    base_url: str = DEFAULT_OLLAMA_BASE_URL,
    model: str = DEFAULT_VLM_MODEL,
    language: str = "auto",
    call_fn: Optional[Callable[..., str]] = None,
) -> dict[str, Any]:
    """Compares 2..8 photos via local VLM and returns structured Glass-Box ranking & reasons."""
    clean_paths = [str(p).strip() for p in (paths or []) if isinstance(p, str) and p.strip()][:8]
    if len(clean_paths) < 2:
        raise ValueError("Compare requires at least 2 photos (max 8).")

    b64_list = [encode_image_for_vlm(p, max_edge=512, quality=80) for p in clean_paths]
    lang_hint = (
        "Respond in German."
        if str(language or "").strip().lower() == "de"
        else ("Respond in English." if str(language or "").strip().lower() == "en" else "Respond in the same language as the user's question.")
    )
    q_text = str(question or "").strip() or "Which photo is the strongest shot overall and why?"
    prompt = (
        f"You are a professional photo editor comparing {len(clean_paths)} photos numbered 1 to {len(clean_paths)} in order.\n"
        f"User question: {q_text}\n"
        f"{lang_hint}\n"
        "Return ONLY valid JSON with this exact schema:\n"
        '{"winner_index": 1, "ranking": [1, 2], "summary": "concise 1-2 sentence verdict", '
        '"reasons": [{"index": 1, "score": 92, "note": "short reason"}]}\n'
        "Indices MUST be 1-based integers from 1 to N."
    )

    invoker = call_fn or call_vlm_vision
    if call_fn is None:
        raw_reply = call_vlm_vision(
            prompt,
            b64_list,
            provider=provider,
            base_url=base_url,
            model=model,
            timeout=120.0,
            num_predict=360,
        )
    else:
        raw_reply = invoker(
            prompt,
            b64_list,
            provider=provider,
            base_url=base_url,
            model=model,
            timeout=120.0,
        )
    parsed = _extract_json_object(raw_reply)
    n = len(clean_paths)

    winner_idx = 1
    ranking_indices: list[int] = list(range(1, n + 1))
    summary = raw_reply[:400] if raw_reply else "Comparison complete."
    reasons_by_idx: dict[int, dict[str, Any]] = {}

    if isinstance(parsed, dict):
        try:
            wi = int(parsed.get("winner_index", 1))
            if 1 <= wi <= n:
                winner_idx = wi
        except (TypeError, ValueError):
            pass
        if isinstance(parsed.get("summary"), str) and parsed["summary"].strip():
            summary = parsed["summary"].strip()[:500]
        raw_rank = parsed.get("ranking")
        if isinstance(raw_rank, list):
            valid_rank: list[int] = []
            for item in raw_rank:
                try:
                    iv = int(item)
                    if 1 <= iv <= n and iv not in valid_rank:
                        valid_rank.append(iv)
                except (TypeError, ValueError):
                    continue
            for rest in range(1, n + 1):
                if rest not in valid_rank:
                    valid_rank.append(rest)
            if valid_rank:
                ranking_indices = valid_rank
                winner_idx = valid_rank[0]
        raw_reasons = parsed.get("reasons")
        if isinstance(raw_reasons, list):
            for r in raw_reasons:
                if not isinstance(r, dict):
                    continue
                try:
                    ri = int(r.get("index", 0))
                except (TypeError, ValueError):
                    continue
                if 1 <= ri <= n:
                    try:
                        sc = max(0, min(100, int(round(float(r.get("score", 70))))))
                    except (TypeError, ValueError):
                        sc = 70
                    reasons_by_idx[ri] = {
                        "score": sc,
                        "note": str(r.get("note") or "").strip()[:240],
                    }

    ranking_out: list[dict[str, Any]] = []
    for idx_1b in ranking_indices:
        p = clean_paths[idx_1b - 1]
        rinfo = reasons_by_idx.get(idx_1b) or {"score": 80 if idx_1b == winner_idx else 65, "note": ""}
        ranking_out.append(
            {
                "index": idx_1b,
                "path": p,
                "name": os.path.basename(p),
                "score": rinfo["score"],
                "note": rinfo["note"],
                "is_winner": idx_1b == winner_idx,
            }
        )

    winner_path = clean_paths[winner_idx - 1]
    return {
        "ok": True,
        "winner_index": winner_idx,
        "winner_path": winner_path,
        "winner_name": os.path.basename(winner_path),
        "summary": summary,
        "ranking": ranking_out,
        "raw_response": raw_reply[:1200],
    }


_VLM_TAG_PLACEHOLDERS = frozenset(
    {
        "...",
        "..",
        "…",
        "tag",
        "tag1",
        "tag2",
        "tag3",
        "tags",
        "none",
        "n/a",
        "na",
        "null",
        "example",
        "keyword",
        "keywords",
    }
)


def _sanitize_vlm_tags(raw_tags: Any) -> list[str]:
    """Normalizes, validates, deduplicates, and caps VLM-suggested XMP tags (max 8)."""
    if isinstance(raw_tags, str):
        candidates: list[Any] = [part for part in raw_tags.split(",")]
    elif isinstance(raw_tags, (list, tuple)):
        candidates = list(raw_tags)
    else:
        return []

    cleaned: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        if not isinstance(item, str):
            continue
        t = item.strip().lstrip("#").strip().lower()
        t = re.sub(r"\s+", " ", t)
        if len(t) < 2 or len(t) > 32:
            continue
        if t in _VLM_TAG_PLACEHOLDERS or re.fullmatch(r"tag\d+", t):
            continue
        if t in seen:
            continue
        seen.add(t)
        cleaned.append(t)
        if len(cleaned) >= 8:
            break
    return cleaned


def caption_photos_vlm(
    paths: list[str],
    *,
    provider: str = "ollama",
    base_url: str = DEFAULT_OLLAMA_BASE_URL,
    model: str = DEFAULT_VLM_MODEL,
    language: str = "en",
    style: str = "concise",
    include_tags: bool = True,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    item_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    call_fn: Optional[Callable[..., str]] = None,
) -> list[dict[str, Any]]:
    """Generates XMP-ready `title`, `description`, and optional `tags` suggestions for 1..20 photos."""
    clean_paths = [str(p).strip() for p in (paths or []) if isinstance(p, str) and p.strip()][:20]
    is_de = str(language or "").strip().lower() == "de"
    lang_label = "German" if is_de else "English"
    is_concise = str(style or "concise").strip().lower() == "concise"
    want_tags = bool(include_tags)
    style_hint = (
        "concise editorial (3-7 word title, 1-2 sentence description)"
        if is_concise
        else "descriptive archival (3-7 word title, 2-3 sentence description)"
    )
    if want_tags:
        example_json = (
            '{"title": "Abendstimmung am See", "description": "Ruhiger See im warmen Abendlicht mit Bergen im Hintergrund.", "tags": ["abendstimmung", "see", "berge", "spiegelung"]}'
            if is_de
            else '{"title": "Evening Light by the Lake", "description": "Calm lake in warm evening light with mountains in the background.", "tags": ["sunset", "lake", "mountains", "reflection"]}'
        )
        prompt = (
            f"Describe what is actually shown in THIS photo with a {style_hint} title, description, and up to 8 concise lowercase keyword tags in {lang_label} suitable for XMP dc:title, dc:description, and dc:subject.\n"
            f'Return ONLY valid JSON using keys "title", "description", and "tags" (format example only, describe THIS photo): {example_json}'
        )
        max_tokens = 200 if is_concise else 320
    else:
        example_json = (
            '{"title": "Abendstimmung am See", "description": "Ruhiger See im warmen Abendlicht mit Bergen im Hintergrund."}'
            if is_de
            else '{"title": "Evening Light by the Lake", "description": "Calm lake in warm evening light with mountains in the background."}'
        )
        prompt = (
            f"Describe what is actually shown in THIS photo with a {style_hint} title and description in {lang_label} suitable for XMP dc:title and dc:description.\n"
            f'Return ONLY valid JSON using keys "title" and "description" (format example only, describe THIS photo): {example_json}'
        )
        max_tokens = 160 if is_concise else 280
    invoker = call_fn or call_vlm_vision
    results: list[dict[str, Any]] = []
    total = len(clean_paths)

    def _clean_placeholder(val: str) -> str:
        s = str(val or "").strip()
        if s in ("...", "..", "…", '""', "title", "description"):
            return ""
        return s

    for idx, p in enumerate(clean_paths):
        if cancel_event is not None and cancel_event.is_set():
            break
        try:
            b64 = encode_image_for_vlm(p, max_edge=448, quality=80)
            if call_fn is None:
                raw = call_vlm_vision(
                    prompt,
                    [b64],
                    provider=provider,
                    base_url=base_url,
                    model=model,
                    timeout=120.0,
                    num_predict=max_tokens,
                )
            else:
                raw = invoker(prompt, [b64], provider=provider, base_url=base_url, model=model, timeout=120.0)
            parsed = _extract_json_object(raw)
            title = ""
            desc = ""
            tags: list[str] = []
            if isinstance(parsed, dict):
                title = _clean_placeholder(str(parsed.get("title") or ""))[:200]
                desc = _clean_placeholder(str(parsed.get("description") or ""))[:1000]
                if want_tags:
                    tags = _sanitize_vlm_tags(parsed.get("tags"))
            elif raw:
                fallback_raw = _clean_placeholder(raw)
                if fallback_raw:
                    desc = fallback_raw[:500]
            has_content = bool(title or desc or tags)
            entry = {
                "path": p,
                "name": os.path.basename(p),
                "title": title,
                "description": desc,
                "tags": tags,
                "ok": has_content,
                "error": "" if has_content else "Model returned empty/placeholder output (try qwen3-vl:2b or qwen2.5vl:3b).",
            }
            results.append(entry)
        except Exception as exc:
            entry = {
                "path": p,
                "name": os.path.basename(p),
                "title": "",
                "description": "",
                "tags": [],
                "ok": False,
                "error": str(exc)[:200],
            }
            results.append(entry)
        if item_cb is not None:
            item_cb(entry)
        if progress_cb is not None:
            progress_cb(idx + 1, total)

    return results


def filter_photos_vlm(
    paths: list[str],
    condition: str,
    *,
    provider: str = "ollama",
    base_url: str = DEFAULT_OLLAMA_BASE_URL,
    model: str = DEFAULT_VLM_MODEL,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    item_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    call_fn: Optional[Callable[..., str]] = None,
) -> list[dict[str, Any]]:
    """Evaluates a natural-language logical condition on 1..24 photos via local VLM."""
    clean_paths = [str(p).strip() for p in (paths or []) if isinstance(p, str) and p.strip()][:24]
    cond = str(condition or "").strip()
    if not cond:
        raise ValueError("Filter condition must not be empty.")
    prompt = (
        f"Does this photo satisfy the following condition?\nCondition: {cond}\n"
        'Return ONLY valid JSON: {"match": true, "confidence": 0.92, "reason": "short 1-sentence reason"}'
    )
    invoker = call_fn or call_vlm_vision
    results: list[dict[str, Any]] = []
    total = len(clean_paths)

    for idx, p in enumerate(clean_paths):
        if cancel_event is not None and cancel_event.is_set():
            break
        try:
            b64 = encode_image_for_vlm(p, max_edge=448, quality=80)
            if call_fn is None:
                raw = call_vlm_vision(
                    prompt,
                    [b64],
                    provider=provider,
                    base_url=base_url,
                    model=model,
                    timeout=90.0,
                    num_predict=140,
                )
            else:
                raw = invoker(prompt, [b64], provider=provider, base_url=base_url, model=model, timeout=90.0)
            parsed = _extract_json_object(raw)
            matched = False
            conf = 0.0
            reason = ""
            if isinstance(parsed, dict):
                raw_m = parsed.get("match")
                if isinstance(raw_m, bool):
                    matched = raw_m
                elif isinstance(raw_m, str):
                    matched = raw_m.strip().lower() in ("true", "yes", "1")
                else:
                    matched = bool(raw_m)
                try:
                    conf = round(max(0.0, min(1.0, float(parsed.get("confidence", 0.5)))), 3)
                except (TypeError, ValueError):
                    conf = 0.5
                reason = str(parsed.get("reason") or "").strip()[:240]
            else:
                low = raw.lower()
                matched = low.startswith("yes") or low.startswith("true")
                conf = 0.5
                reason = raw.strip()[:240]

            entry = {
                "path": p,
                "name": os.path.basename(p),
                "match": matched,
                "confidence": conf,
                "reason": reason,
                "ok": True,
                "error": "",
            }
            results.append(entry)
        except Exception as exc:
            entry = {
                "path": p,
                "name": os.path.basename(p),
                "match": False,
                "confidence": 0.0,
                "reason": "",
                "ok": False,
                "error": str(exc)[:200],
            }
            results.append(entry)
        if item_cb is not None:
            item_cb(entry)
        if progress_cb is not None:
            progress_cb(idx + 1, total)

    return results


__all__ = [
    "CURATED_VLM_MODELS",
    "DEFAULT_OLLAMA_BASE_URL",
    "DEFAULT_VLM_MODEL",
    "OllamaInstallManager",
    "VlmModelPullManager",
    "_parse_winget_progress_line",
    "_sanitize_vlm_tags",
    "benchmark_local_vlm",
    "call_vlm_vision",
    "caption_photos_vlm",
    "compare_photos_vlm",
    "delete_local_ollama_model",
    "encode_image_for_vlm",
    "filter_photos_vlm",
    "find_ollama_executable",
    "install_ollama_windows_winget",
    "invalidate_vlm_probe_cache",
    "probe_local_vlm",
    "start_local_ollama",
    "validate_loopback_base_url",
    "validate_vlm_model_name",
]
