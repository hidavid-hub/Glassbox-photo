"""Offline OCR Engine & Document Deduplication for DupFinder Pro v9.2.0 (Phase 3).

Dual-backend plugin architecture:
1. Prefers `rapidocr_onnxruntime` automatically when installed (detected lazily via
   `importlib.util.find_spec`, never eagerly imported).
2. Falls back cleanly to built-in offline Windows 10/11 `Windows.Media.Ocr` via a
   single batched PowerShell script reading image paths from a temp JSON file (never
   interpolating file paths into shell command strings — zero command injection).
3. Supports dependency-injected `ocr_fn` for fast deterministic unit testing.
"""

from __future__ import annotations

import gc
import importlib
import importlib.util
import json
import logging
import os
import re
import subprocess  # nosec B404
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Optional

from backend.hashing_utils import get_hash_cache
from config import APP_DIR
from utils.helpers import win_long_path

logger = logging.getLogger(__name__)

OCR_CACHE_ALGO = "ocr:v1"
OCR_MIN_CONFIDENCE = 0.55
OCR_MIN_WORD_LEN = 2
OCR_MAX_EDGE = 1600
OCR_PACKAGES_DIR = os.path.join(APP_DIR, "ocr_packages")


def ensure_ocr_packages_on_path() -> str:
    """Adds `~/.DupFinderPro/ocr_packages` to `sys.path` if present so 1-click RapidOCR loads cleanly."""
    if os.path.isdir(OCR_PACKAGES_DIR) and OCR_PACKAGES_DIR not in sys.path:
        sys.path.append(OCR_PACKAGES_DIR)
    return OCR_PACKAGES_DIR

_RAPIDOCR_LOCK = threading.Lock()
_RAPIDOCR_INSTANCE: Any = None
_OCR_PREF_LOCK = threading.Lock()
_OCR_PREFERRED_ENGINE: str = "auto"  # "auto" | "windows_ocr" | "rapidocr"
_OCR_INFO_CACHE_LOCK = threading.Lock()
_OCR_INFO_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_OCR_INFO_TTL_SEC = 30.0

_TOKEN_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ]{2,}", re.UNICODE)
_STOPWORDS = frozenset({
    # English
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "you", "your", "all", "can", "will",
    "one", "our", "out", "use", "per", "inc", "ltd",
    # German
    "der", "die", "das", "und", "für", "mit", "von", "den", "dem", "des",
    "ein", "eine", "einer", "einem", "einen", "ist", "sind", "war", "auf",
    "aus", "bei", "nach", "über", "unter", "auch", "nicht", "oder", "zur", "zum",
})

# Static PowerShell script: reads JSON array of image paths from $env:DUPFINDER_OCR_INPUT
_WINDOWS_OCR_PS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Runtime.WindowsRuntime | Out-Null
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await-WinRT($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    $langs = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages
    if ($langs -and $langs.Count -gt 0) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langs[0])
    }
}
$out = @{}
$inputPath = $env:DUPFINDER_OCR_INPUT
if ($engine -ne $null -and $inputPath -and (Test-Path -LiteralPath $inputPath)) {
    $paths = Get-Content -LiteralPath $inputPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($paths -is [string]) { $paths = @($paths) }
    foreach ($p in $paths) {
        $boxes = @()
        try {
            if ($p -and (Test-Path -LiteralPath $p)) {
                $file = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($p)) ([Windows.Storage.StorageFile])
                $stream = Await-WinRT ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
                $decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
                $bmp = Await-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
                $w = [double]$bmp.PixelWidth
                $h = [double]$bmp.PixelHeight
                if ($w -gt 0 -and $h -gt 0) {
                    $ocrRes = Await-WinRT ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
                    foreach ($line in $ocrRes.Lines) {
                        foreach ($word in $line.Words) {
                            $r = $word.BoundingRect
                            $boxes += @{
                                text = [string]$word.Text
                                conf = 0.90
                                bbox = @(
                                    [math]::Round($r.X / $w, 5),
                                    [math]::Round($r.Y / $h, 5),
                                    [math]::Round($r.Width / $w, 5),
                                    [math]::Round($r.Height / $h, 5)
                                )
                            }
                        }
                    }
                }
                if ($bmp -ne $null) { $bmp.Dispose() }
                if ($stream -ne $null) { $stream.Dispose() }
            }
        } catch {}
        $out[$p] = $boxes
    }
}
$out | ConvertTo-Json -Depth 5 -Compress
"""


def get_preferred_ocr_engine() -> str:
    """Returns the user-selected OCR preference: 'auto', 'windows_ocr', or 'rapidocr'."""
    with _OCR_PREF_LOCK:
        return _OCR_PREFERRED_ENGINE


def invalidate_ocr_backend_cache() -> None:
    """Clears the cached OCR backend probe so the next call re-checks installed packages."""
    with _OCR_INFO_CACHE_LOCK:
        _OCR_INFO_CACHE.clear()


def set_preferred_ocr_engine(engine: str) -> dict[str, Any]:
    """Sets preferred OCR engine ('auto' | 'windows_ocr' | 'rapidocr') and returns updated status."""
    global _OCR_PREFERRED_ENGINE
    norm = str(engine or "auto").strip().lower()
    if norm not in ("auto", "windows_ocr", "rapidocr"):
        raise ValueError("Invalid OCR engine: must be 'auto', 'windows_ocr', or 'rapidocr'.")
    with _OCR_PREF_LOCK:
        prev = _OCR_PREFERRED_ENGINE
        _OCR_PREFERRED_ENGINE = norm
    invalidate_ocr_backend_cache()
    if prev == "rapidocr" and norm != "rapidocr":
        release_ocr_sessions()
    return get_ocr_backend_info()


def get_ocr_backend_info(preferred_engine: Optional[str] = None) -> dict[str, Any]:
    """Detects available offline OCR engine lazily without importing heavy libraries.

    Cached for 30 seconds (keyed by preferred engine) to avoid repeated package/spec
    probing during `/api/models`, `/api/models/catalog`, and `/api/diagnostics`.
    """
    if preferred_engine is not None:
        pref = str(preferred_engine or "auto").strip().lower()
        if pref not in ("auto", "windows_ocr", "rapidocr"):
            pref = "auto"
    else:
        pref = get_preferred_ocr_engine()

    now = time.monotonic()
    with _OCR_INFO_CACHE_LOCK:
        cached = _OCR_INFO_CACHE.get(pref)
        if cached is not None and (now - cached[0]) < _OCR_INFO_TTL_SEC:
            return dict(cached[1])

    ensure_ocr_packages_on_path()
    with _OCR_PREF_LOCK:
        try:
            importlib.invalidate_caches()
        except Exception:
            pass
        try:
            rapid_spec = importlib.util.find_spec("rapidocr_onnxruntime")
        except Exception:
            rapid_spec = None
    rapid_installed = rapid_spec is not None
    win_avail = os.name == "nt"
    is_frozen = bool(getattr(sys, "frozen", False))

    if pref == "windows_ocr":
        engine = "windows_ocr" if win_avail else "none"
    elif pref == "rapidocr":
        engine = "rapidocr" if rapid_installed else "none"
    else:
        if rapid_installed:
            engine = "rapidocr"
        elif win_avail:
            engine = "windows_ocr"
        else:
            engine = "none"

    result = {
        "available": engine != "none",
        "engine": engine,
        "preferred": pref,
        "rapidocr_installed": rapid_installed,
        "can_install_rapidocr": (not rapid_installed) and (not is_frozen),
        "windows_ocr_available": win_avail,
    }
    with _OCR_INFO_CACHE_LOCK:
        _OCR_INFO_CACHE[pref] = (time.monotonic(), dict(result))
    return dict(result)


def _clamp01(v: Any) -> float:
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return 0.0
    if fv < 0.0:
        return 0.0
    if fv > 1.0:
        return 1.0
    return round(fv, 5)


def filter_ocr_boxes(
    raw_boxes: list[dict[str, Any]],
    min_conf: float = OCR_MIN_CONFIDENCE,
    min_word_len: int = OCR_MIN_WORD_LEN,
) -> tuple[str, list[dict[str, Any]]]:
    """Filters low-confidence / symbol-only OCR boxes and clamps normalized bboxes into [0, 1]."""
    cleaned: list[dict[str, Any]] = []
    words: list[str] = []
    eff_min_conf = float(min_conf)
    eff_min_len = max(1, int(min_word_len))

    for item in raw_boxes or []:
        if not isinstance(item, dict):
            continue
        text = " ".join(str(item.get("text") or "").strip().split())
        if len(text) < eff_min_len:
            continue
        if not any(ch.isalnum() for ch in text):
            continue
        try:
            conf = float(item.get("conf", 0.0))
        except (TypeError, ValueError):
            conf = 0.0
        if conf < eff_min_conf:
            continue

        raw_bbox = item.get("bbox")
        if isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4:
            bx = _clamp01(raw_bbox[0])
            by = _clamp01(raw_bbox[1])
            bw = _clamp01(raw_bbox[2])
            bh = _clamp01(raw_bbox[3])
            if bx + bw > 1.0:
                bw = round(max(0.0, 1.0 - bx), 5)
            if by + bh > 1.0:
                bh = round(max(0.0, 1.0 - by), 5)
            bbox = [bx, by, bw, bh]
        else:
            bbox = [0.0, 0.0, 0.0, 0.0]

        cleaned.append(
            {
                "text": text,
                "conf": round(max(0.0, min(1.0, conf)), 4),
                "bbox": bbox,
            }
        )
        words.append(text)

    return " ".join(words), cleaned


def _get_rapidocr_engine() -> Any:
    global _RAPIDOCR_INSTANCE
    with _RAPIDOCR_LOCK:
        if _RAPIDOCR_INSTANCE is not None:
            return _RAPIDOCR_INSTANCE
        from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-untyped]

        _RAPIDOCR_INSTANCE = RapidOCR()
        return _RAPIDOCR_INSTANCE


def release_ocr_sessions() -> None:
    """Releases any cached RapidOCR singleton and triggers GC."""
    global _RAPIDOCR_INSTANCE
    with _RAPIDOCR_LOCK:
        _RAPIDOCR_INSTANCE = None
    gc.collect()


def _prepare_ocr_pil_image(filepath: str, max_edge: int = OCR_MAX_EDGE) -> Any:
    """Opens an image (including HEIC/RAW), applies EXIF transpose, and caps long edge to `max_edge`."""
    from PIL import Image, ImageOps
    from utils.image_io import open_image_safe

    long_p = win_long_path(filepath)
    with open_image_safe(long_p, max_dim=max_edge) as im:
        if getattr(im, "format", None) == "JPEG":
            try:
                im.draft("RGB", (int(max_edge), int(max_edge)))
            except Exception:
                pass
        oriented = ImageOps.exif_transpose(im)
        rgb = oriented.convert("RGB") if oriented.mode != "RGB" else oriented.copy()
    if max(rgb.size) > max_edge:
        rgb.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    return rgb


def _needs_ocr_pre_render(filepath: str, max_edge: int = OCR_MAX_EDGE) -> bool:
    """Returns True if image is RAW/HEIC, EXIF-rotated, or exceeds `max_edge` px."""
    from PIL import Image
    from utils.image_io import is_heic_path, is_raw_path

    if is_raw_path(filepath) or is_heic_path(filepath):
        return True
    try:
        with Image.open(win_long_path(filepath)) as im:
            if max(im.size) > max_edge:
                return True
            exif = im.getexif()
            if exif and int(exif.get(274, 1) or 1) != 1:
                return True
    except Exception:
        return True
    return False


def _run_rapidocr_single(filepath: str) -> list[dict[str, Any]]:
    import numpy as np

    engine = _get_rapidocr_engine()
    im = _prepare_ocr_pil_image(filepath, max_edge=OCR_MAX_EDGE)
    try:
        iw, ih = im.size
        if iw <= 0 or ih <= 0:
            return []
        arr = np.asarray(im)
    finally:
        im.close()
    result, _ = engine(arr)
    if not result:
        return []
    boxes: list[dict[str, Any]] = []
    for entry in result:
        if not isinstance(entry, (list, tuple)) or len(entry) < 3:
            continue
        quad, text, conf = entry[0], entry[1], entry[2]
        xs = [float(pt[0]) for pt in quad]
        ys = [float(pt[1]) for pt in quad]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        boxes.append(
            {
                "text": str(text or ""),
                "conf": float(conf or 0.0),
                "bbox": [
                    x0 / float(iw),
                    y0 / float(ih),
                    (x1 - x0) / float(iw),
                    (y1 - y0) / float(ih),
                ],
            }
        )
    return boxes


def _run_windows_ocr_batch(paths: list[str], timeout_sec: float = 120.0) -> dict[str, list[dict[str, Any]]]:
    """Runs offline Windows.Media.Ocr on a batch of paths via a temp JSON input file.

    EXIF-rotated, oversized (>1600px), and RAW/HEIC images are pre-normalized to
    EXIF-transposed temp JPEGs (<= 1600px) so bounding boxes always align with the
    Inspector and 40+ MP photos stay within tight RAM bounds.
    """
    if os.name != "nt" or not paths:
        return {}

    tmp_path = ""
    tmp_img_dir: Optional[tempfile.TemporaryDirectory[str]] = None
    try:
        effective_paths: list[str] = []
        eff_to_orig: dict[str, str] = {}
        for idx, orig_p in enumerate(paths):
            eff_p = orig_p
            if _needs_ocr_pre_render(orig_p, max_edge=OCR_MAX_EDGE):
                try:
                    if tmp_img_dir is None:
                        tmp_img_dir = tempfile.TemporaryDirectory(prefix="dupfinder_ocr_img_")
                    im = _prepare_ocr_pil_image(orig_p, max_edge=OCR_MAX_EDGE)
                    try:
                        rendered = os.path.join(tmp_img_dir.name, f"ocr_{idx}.jpg")
                        im.save(rendered, format="JPEG", quality=90)
                        eff_p = rendered
                    finally:
                        im.close()
                except Exception as e:
                    logger.debug("OCR pre-render fallback for %s: %s", orig_p, e)
                    eff_p = orig_p
            effective_paths.append(eff_p)
            eff_to_orig[eff_p] = orig_p

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix=".json",
            prefix="dupfinder_ocr_",
            delete=False,
        ) as tf:
            json.dump(effective_paths, tf, ensure_ascii=False)
            tmp_path = tf.name

        env = dict(os.environ)
        env["DUPFINDER_OCR_INPUT"] = tmp_path

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(  # nosec B603 B607
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                _WINDOWS_OCR_PS_SCRIPT,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            env=env,
            creationflags=creationflags,
            check=False,
        )
        stdout = (proc.stdout or "").strip()
        if not stdout:
            return {}
        parsed = json.loads(stdout)
        if not isinstance(parsed, dict):
            return {}
        out: dict[str, list[dict[str, Any]]] = {}
        for k, v in parsed.items():
            orig_key = eff_to_orig.get(str(k), str(k))
            if isinstance(v, list):
                out[orig_key] = [b for b in v if isinstance(b, dict)]
            elif isinstance(v, dict):
                out[orig_key] = [v]
        return out
    except Exception as e:
        logger.debug("Windows OCR batch failed: %s", e)
        return {}
    finally:
        if tmp_path and os.path.isfile(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        if tmp_img_dir is not None:
            try:
                tmp_img_dir.cleanup()
            except OSError:
                pass


def _parse_cached_ocr(raw_val: str) -> Optional[dict[str, Any]]:
    if not isinstance(raw_val, str) or not raw_val.startswith("{"):
        return None
    try:
        obj = json.loads(raw_val)
        if isinstance(obj, dict) and "text" in obj:
            text = str(obj.get("text") or "")
            boxes = obj.get("boxes") if isinstance(obj.get("boxes"), list) else []
            return {
                "text": text,
                "boxes": boxes,
                "word_count": int(obj.get("word_count", len(text.split()) if text else 0)),
                "engine": str(obj.get("engine") or "cache"),
            }
    except ValueError:
        return None
    return None


def extract_text_for_photo(
    path: str,
    use_cache: bool = True,
    min_conf: float = OCR_MIN_CONFIDENCE,
    min_word_len: int = OCR_MIN_WORD_LEN,
    ocr_fn: Optional[Callable[[str], list[dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """Extracts offline OCR text & normalized word boxes for a single photo with HashCache."""
    if not path or not isinstance(path, str):
        return {"path": str(path or ""), "text": "", "boxes": [], "word_count": 0, "engine": "none", "cached": False}

    long_p = win_long_path(path)
    if not os.path.isfile(long_p):
        return {"path": path, "text": "", "boxes": [], "word_count": 0, "engine": "none", "cached": False}

    try:
        st = os.stat(long_p)
        fsize, fmtime_ns = int(st.st_size), int(st.st_mtime_ns)
    except OSError:
        return {"path": path, "text": "", "boxes": [], "word_count": 0, "engine": "none", "cached": False}

    cache = get_hash_cache() if use_cache else None
    if cache is not None and fsize > 0 and fmtime_ns > 0:
        cached_raw = cache.get(path, fsize, fmtime_ns, OCR_CACHE_ALGO)
        parsed = _parse_cached_ocr(cached_raw) if cached_raw else None
        if parsed is not None:
            return {"path": path, **parsed, "cached": True}

    raw_boxes: list[dict[str, Any]] = []
    engine_name = "none"
    if ocr_fn is not None:
        engine_name = "custom"
        try:
            raw_boxes = list(ocr_fn(path) or [])
        except Exception as e:
            logger.debug("Custom ocr_fn failed for %s: %s", path, e)
    else:
        info = get_ocr_backend_info()
        engine_name = str(info["engine"])
        if engine_name == "rapidocr":
            try:
                raw_boxes = _run_rapidocr_single(path)
            except Exception as e:
                logger.debug("RapidOCR failed for %s: %s", path, e)
        elif engine_name == "windows_ocr":
            batch_res = _run_windows_ocr_batch([path])
            raw_boxes = batch_res.get(path, [])

    joined_text, cleaned_boxes = filter_ocr_boxes(
        raw_boxes,
        min_conf=min_conf,
        min_word_len=min_word_len,
    )
    word_count = len(joined_text.split()) if joined_text else 0
    payload = {
        "text": joined_text,
        "boxes": cleaned_boxes,
        "engine": engine_name,
        "word_count": word_count,
    }
    if cache is not None and fsize > 0 and fmtime_ns > 0:
        try:
            cache.set(
                path,
                fsize,
                fmtime_ns,
                OCR_CACHE_ALGO,
                json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
            )
        except Exception as e:
            logger.debug("OCR cache write skipped for %s: %s", path, e)

    return {"path": path, **payload, "cached": False}


def extract_text_batch(
    paths: list[str],
    use_cache: bool = True,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    min_conf: float = OCR_MIN_CONFIDENCE,
    min_word_len: int = OCR_MIN_WORD_LEN,
    ocr_fn: Optional[Callable[[str], list[dict[str, Any]]]] = None,
) -> dict[str, dict[str, Any]]:
    """Batch-extracts offline OCR text across `paths` with HashCache batching & chunked execution."""
    results: dict[str, dict[str, Any]] = {}
    if not paths:
        return results

    unique_paths = list(dict.fromkeys(p for p in paths if isinstance(p, str) and p.strip()))
    total = len(unique_paths)
    if total == 0:
        return results

    stat_entries: list[tuple[str, int, int]] = []
    completed = 0
    for p in unique_paths:
        if cancel_event is not None and cancel_event.is_set():
            return results
        try:
            st = os.stat(win_long_path(p))
            stat_entries.append((p, int(st.st_size), int(st.st_mtime_ns)))
        except OSError:
            results[p] = {"path": p, "text": "", "boxes": [], "word_count": 0, "engine": "none", "cached": False}
            completed += 1

    cache = get_hash_cache() if use_cache else None
    cached_map: dict[tuple[str, int, int], str] = {}
    if cache is not None and stat_entries:
        cached_map = cache.get_many(OCR_CACHE_ALGO, stat_entries)

    misses: list[tuple[str, int, int]] = []
    for p, fsize, fmtime_ns in stat_entries:
        raw_val = cached_map.get((p, fsize, fmtime_ns))
        parsed = _parse_cached_ocr(raw_val) if raw_val else None
        if parsed is not None:
            results[p] = {"path": p, **parsed, "cached": True}
            completed += 1
        else:
            misses.append((p, fsize, fmtime_ns))

    if progress_cb is not None and completed > 0:
        progress_cb(completed, total)

    if not misses:
        return results

    info = get_ocr_backend_info() if ocr_fn is None else {"engine": "custom"}
    engine_name = str(info["engine"])
    chunk_size = 16

    try:
        for start in range(0, len(misses), chunk_size):
            if cancel_event is not None and cancel_event.is_set():
                break
            chunk = misses[start : start + chunk_size]
            chunk_paths = [p for p, _, _ in chunk]

            raw_map: dict[str, list[dict[str, Any]]] = {}
            if ocr_fn is not None:
                for p in chunk_paths:
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    try:
                        raw_map[p] = list(ocr_fn(p) or [])
                    except Exception as e:
                        logger.debug("Custom ocr_fn failed for %s: %s", p, e)
                        raw_map[p] = []
            elif engine_name == "rapidocr":
                for p in chunk_paths:
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    try:
                        raw_map[p] = _run_rapidocr_single(p)
                    except Exception as e:
                        logger.debug("RapidOCR failed for %s: %s", p, e)
                        raw_map[p] = []
            elif engine_name == "windows_ocr":
                raw_map = _run_windows_ocr_batch(chunk_paths)

            cache_entries: list[tuple[str, int, int, str, str]] = []
            for p, fsize, fmtime_ns in chunk:
                joined_text, cleaned_boxes = filter_ocr_boxes(
                    raw_map.get(p, []),
                    min_conf=min_conf,
                    min_word_len=min_word_len,
                )
                word_count = len(joined_text.split()) if joined_text else 0
                payload = {
                    "text": joined_text,
                    "boxes": cleaned_boxes,
                    "engine": engine_name,
                    "word_count": word_count,
                }
                results[p] = {"path": p, **payload, "cached": False}
                if cache is not None and fsize > 0 and fmtime_ns > 0:
                    cache_entries.append(
                        (
                            p,
                            fsize,
                            fmtime_ns,
                            OCR_CACHE_ALGO,
                            json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
                        )
                    )
                completed += 1

            if cache is not None and cache_entries:
                try:
                    cache.set_many(cache_entries)
                except Exception as e:
                    logger.debug("OCR batch cache write skipped: %s", e)

            if progress_cb is not None:
                progress_cb(completed, total)
    finally:
        if engine_name == "rapidocr":
            release_ocr_sessions()

    return results


# ---------------------------------------------------------------------------
# Document Deduplication (Token Jaccard Connected Components)
# ---------------------------------------------------------------------------

def tokenize_ocr_text(text: str) -> set[str]:
    """Extracts lowercased alphanumeric tokens (`len >= 2`), filtering trivial stopwords."""
    if not text or not isinstance(text, str):
        return set()
    return {
        tok.lower()
        for tok in _TOKEN_RE.findall(text)
        if len(tok) >= 2 and tok.lower() not in _STOPWORDS
    }


def compute_text_jaccard(tokens_a: set[str], tokens_b: set[str]) -> float:
    """Computes Jaccard similarity `|A ∩ B| / |A ∪ B|` in `[0.0, 1.0]`."""
    if not tokens_a or not tokens_b:
        return 0.0
    inter = len(tokens_a & tokens_b)
    if inter == 0:
        return 0.0
    union = len(tokens_a | tokens_b)
    return round(inter / float(union), 4) if union > 0 else 0.0


def group_similar_documents(
    path_to_text: dict[str, str],
    min_jaccard: float = 0.55,
    min_tokens: int = 4,
) -> list[dict[str, Any]]:
    """Groups near-duplicate photographed/scanned documents via token Jaccard connected components."""
    eff_min_jac = max(0.05, min(1.0, float(min_jaccard)))
    eff_min_tok = max(1, int(min_tokens))

    docs: list[tuple[str, set[str]]] = []
    for p, txt in (path_to_text or {}).items():
        toks = tokenize_ocr_text(txt)
        if len(toks) >= eff_min_tok:
            docs.append((str(p), toks))

    n = len(docs)
    if n < 2:
        return []

    parent = list(range(n))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    pair_sims: dict[tuple[int, int], float] = {}
    for i in range(n):
        ti = docs[i][1]
        for j in range(i + 1, n):
            sim = compute_text_jaccard(ti, docs[j][1])
            if sim >= eff_min_jac:
                _union(i, j)
                pair_sims[(i, j)] = sim
                pair_sims[(j, i)] = sim

    comps: dict[int, list[int]] = {}
    for idx in range(n):
        comps.setdefault(_find(idx), []).append(idx)

    sets: list[dict[str, Any]] = []
    for members in comps.values():
        if len(members) < 2:
            continue
        # Order anchor first (most tokens, then lexicographical path)
        members.sort(key=lambda idx: (-len(docs[idx][1]), docs[idx][0]))
        anchor = members[0]
        anchor_toks = docs[anchor][1]

        out_paths: list[str] = []
        sim_scores: list[float] = []
        common_toks: Optional[set[str]] = None
        for idx in members:
            out_paths.append(docs[idx][0])
            if idx == anchor:
                sim_scores.append(100.0)
            else:
                s = pair_sims.get((anchor, idx), compute_text_jaccard(anchor_toks, docs[idx][1]))
                sim_scores.append(round(s * 100.0, 1))
            if common_toks is None:
                common_toks = set(docs[idx][1])
            else:
                common_toks &= docs[idx][1]

        shared_terms = sorted(common_toks or set())[:12]
        sets.append(
            {
                "paths": out_paths,
                "similarity_scores": sim_scores,
                "shared_terms": shared_terms,
                "doc_count": len(out_paths),
            }
        )

    sets.sort(key=lambda s: (-int(s["doc_count"]), s["paths"][0]))
    return sets


__all__ = [
    "OCR_CACHE_ALGO",
    "OCR_MIN_CONFIDENCE",
    "OCR_MIN_WORD_LEN",
    "compute_text_jaccard",
    "extract_text_batch",
    "extract_text_for_photo",
    "filter_ocr_boxes",
    "get_ocr_backend_info",
    "group_similar_documents",
    "invalidate_ocr_backend_cache",
    "release_ocr_sessions",
    "tokenize_ocr_text",
]
