"""AI visual embedding engine (Batch ONNX Runtime with DirectML/CPU + deterministic NumPy cosine fallback)."""

import base64
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
import os
import sys
import threading
from typing import Any, Callable, Optional

import numpy as np
from PIL import Image, ImageOps

from backend.hashing_utils import get_hash_cache
from config import MAX_IO_WORKERS, MODELS_DIR
from utils.helpers import win_long_path
from utils.image_io import get_native_image_size, open_image_safe

logger = logging.getLogger(__name__)

_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
_CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
_CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
_SIGLIP2_MEAN = np.array([0.5, 0.5, 0.5], dtype=np.float32)
_SIGLIP2_STD = np.array([0.5, 0.5, 0.5], dtype=np.float32)
_DEFAULT_PREFERRED_MODEL = "mobilenetv2-12.onnx"

_ORT_PROVIDERS_LOCK = threading.Lock()
_ORT_PROVIDERS_CACHE: Optional[list[str]] = None
_GPU_EXECUTION_PROVIDERS = (
    "DmlExecutionProvider",
    "CUDAExecutionProvider",
    "CoreMLExecutionProvider",
    "ROCMExecutionProvider",
)


def _get_available_ort_providers() -> Optional[list[str]]:
    """Probes `onnxruntime.get_available_providers()` once per process under a lock."""
    global _ORT_PROVIDERS_CACHE
    with _ORT_PROVIDERS_LOCK:
        if _ORT_PROVIDERS_CACHE is not None:
            return list(_ORT_PROVIDERS_CACHE)
    try:
        import onnxruntime as ort  # type: ignore

        providers = list(ort.get_available_providers())
    except Exception:
        return None
    with _ORT_PROVIDERS_LOCK:
        if _ORT_PROVIDERS_CACHE is None:
            _ORT_PROVIDERS_CACHE = list(providers)
        return list(_ORT_PROVIDERS_CACHE)


def get_gpu_acceleration_info() -> dict[str, Any]:
    """Returns ONNX Runtime GPU provider availability and an actionable acceleration hint."""
    available = _get_available_ort_providers()
    providers = list(available) if available is not None else []
    has_gpu_provider = any(p in _GPU_EXECUTION_PROVIDERS for p in providers)
    directml_available = "DmlExecutionProvider" in providers
    plat = sys.platform
    gpu_hint = ""
    if not has_gpu_provider and plat == "win32":
        gpu_hint = (
            "CPU-only mode. On Windows with AMD/Intel/NVIDIA GPUs, install "
            "'onnxruntime-directml' for hardware-accelerated AI embeddings."
        )
    return {
        "providers": providers,
        "has_gpu_provider": has_gpu_provider,
        "directml_available": directml_available,
        "platform": plat,
        "gpu_hint": gpu_hint,
    }


def is_valid_model_name(model_name: object) -> bool:
    """Strictly validates that `model_name` is a pure `.onnx` filename with no path traversal."""
    if not isinstance(model_name, str) or not model_name:
        return False
    if "\x00" in model_name or "/" in model_name or "\\" in model_name or ".." in model_name:
        return False
    if os.path.basename(model_name) != model_name:
        return False
    if not model_name.lower().endswith(".onnx") or len(model_name) <= 5:
        return False
    return True


def _normalize_compute_device(device: Optional[str]) -> str:
    if isinstance(device, str) and device.strip().lower() == "cpu":
        return "cpu"
    return "auto"


def _model_preset(fname: str) -> str:
    lower = fname.lower()
    if "siglip2" in lower or "siglip" in lower:
        return "siglip2"
    if "dinov2" in lower:
        return "dinov2"
    if "clip" in lower:
        return "clip"
    return "imagenet"


def _model_label(fname: str) -> str:
    lower = fname.lower()
    if "siglip2" in lower:
        return "SigLIP 2 Base Multilingual (768-D)"
    if "dinov2" in lower:
        return "DINOv2-Small (Visual / Crops)"
    if "clip" in lower:
        return "CLIP ViT-B/32 Vision (Semantic)"
    if "mobilenetv2" in lower:
        return "MobileNetV2 (Fast)"
    return fname


def _is_text_encoder_model(fname: str) -> bool:
    """Returns True for standalone text-encoder ONNX files (excluded from vision model lists)."""
    lower = fname.lower()
    return "-text-" in lower or "text_model" in lower


def _is_auxiliary_model(fname: str) -> bool:
    """Returns True for non-embedding auxiliary ONNX models (text encoders, face/landmark models)."""
    lower = fname.lower()
    return (
        "-text-" in lower
        or "text_model" in lower
        or "face_detection_" in lower
        or "face_landmark_" in lower
        or "face_recognition_" in lower
    )


def list_available_models(models_dir: str = MODELS_DIR) -> list[dict]:
    """Lists all valid vision `.onnx` models in `models_dir` sorted alphabetically."""
    if not models_dir or not os.path.isdir(models_dir):
        return []
    models: list[dict] = []
    try:
        real_dir = os.path.realpath(models_dir)
        for fname in sorted(os.listdir(models_dir)):
            if not is_valid_model_name(fname) or _is_auxiliary_model(fname):
                continue
            full_path = os.path.join(models_dir, fname)
            real_path = os.path.realpath(full_path)
            try:
                if os.path.commonpath([real_dir, real_path]) != real_dir:
                    continue
            except ValueError:
                continue
            if not os.path.isfile(real_path):
                continue
            try:
                size = os.path.getsize(real_path)
            except OSError:
                size = 0
            models.append(
                {
                    "name": fname,
                    "size_mb": round(size / (1024 * 1024), 2),
                    "preset": _model_preset(fname),
                    "label": _model_label(fname),
                }
            )
    except OSError:
        return []
    return models


def resolve_model_path(
    model_name: Optional[str], models_dir: str = MODELS_DIR
) -> Optional[str]:
    """Safely resolves a `.onnx` model path strictly inside `models_dir`."""
    if not models_dir or not os.path.isdir(models_dir):
        return None
    real_dir = os.path.realpath(models_dir)

    if model_name is not None:
        if not is_valid_model_name(model_name):
            return None
        candidate = os.path.join(models_dir, model_name)
        real_path = os.path.realpath(candidate)
        try:
            if os.path.commonpath([real_dir, real_path]) != real_dir:
                return None
        except ValueError:
            return None
        return real_path if os.path.isfile(real_path) else None

    available = list_available_models(models_dir)
    if not available:
        return None
    for entry in available:
        if entry["name"].lower() == _DEFAULT_PREFERRED_MODEL:
            return resolve_model_path(entry["name"], models_dir)
    return resolve_model_path(available[0]["name"], models_dir)


def _discover_onnx_model(models_dir: str = MODELS_DIR) -> Optional[str]:
    return resolve_model_path(None, models_dir=models_dir)


def _is_quantized_int8_model(model_path: Optional[str]) -> bool:
    """INT8-quantized ONNX models use MatMulInteger/DynamicQuantizeLinear ops that are
    optimized for CPU SIMD and can natively crash DirectML on many Windows GPU drivers."""
    if not model_path:
        return False
    lower = os.path.basename(model_path).lower()
    return "int8" in lower or "quantized" in lower


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm > 1e-12:
        return (vec / norm).astype(np.float32)
    return vec.astype(np.float32)


class AIEmbeddingEngine:
    """
    Computes L2-normalized visual embeddings for images.

    Uses `onnxruntime` if installed and a `.onnx` model is present in `MODELS_DIR`;
    otherwise falls back seamlessly to a deterministic NumPy 16x16 RGB + gradient
    orientation histogram embedding so the mode works 100% offline.
    """

    def __init__(
        self,
        models_dir: str = MODELS_DIR,
        model_name: Optional[str] = None,
        compute_device: str = "auto",
    ) -> None:
        self.models_dir = models_dir
        self.model_name = model_name
        self.compute_device: str = _normalize_compute_device(compute_device)
        self._session: Any = None
        self._input_name: Optional[str] = None
        self._input_hw: tuple[int, int] = (224, 224)
        self._output_index: int = 0
        self._mean: np.ndarray = _IMAGENET_MEAN
        self._std: np.ndarray = _IMAGENET_STD
        self._preset: str = "imagenet"
        self._supports_dynamic_batch: bool = True
        self.backend_name: str = "numpy-fallback"
        self.providers: list[str] = ["numpy"]
        self.active_provider: str = "CPUExecutionProvider"
        self._onnx_model_path: Optional[str] = None
        self._onnx_init_attempted: bool = False
        self._probe_onnx_lazy()

    def close(self) -> None:
        """Releases the underlying ONNX InferenceSession immediately."""
        self._session: Any = None

    def _probe_onnx_lazy(self) -> None:
        """Determines backend_name & cache key without eagerly creating an ONNX session.

        If all requested embeddings are already in HashCache, ONNX Runtime never needs to
        load the model weights from disk (~0.7s saved per cached query/clutter/autotag pass).
        """
        import importlib.util

        model_path = resolve_model_path(self.model_name, self.models_dir)
        if not model_path:
            self._onnx_init_attempted = True
            return
        if importlib.util.find_spec("onnxruntime") is None:
            self._onnx_init_attempted = True
            return
        fname = os.path.basename(model_path)
        self._onnx_model_path = model_path
        self.model_name = fname
        self.backend_name = f"onnx:{fname}"
        low = fname.lower()
        if "siglip2" in low or "siglip" in low:
            self._preset = "siglip2"
            self._mean = _SIGLIP2_MEAN
            self._std = _SIGLIP2_STD
        elif "dinov2" in low:
            self._preset = "dinov2"
            self._mean = _IMAGENET_MEAN
            self._std = _IMAGENET_STD
        elif "clip" in low:
            self._preset = "clip"
            self._mean = _CLIP_MEAN
            self._std = _CLIP_STD
        else:
            self._preset = "imagenet"
            self._mean = _IMAGENET_MEAN
            self._std = _IMAGENET_STD

    def _ensure_onnx_session(self) -> None:
        if self._session is not None or self._onnx_init_attempted:
            return
        self._onnx_init_attempted = True
        self._try_init_onnx()

    def _try_init_onnx(self) -> None:
        model_path = self._onnx_model_path or resolve_model_path(self.model_name, self.models_dir)
        if not model_path:
            return
        try:
            import onnxruntime as ort  # type: ignore

            available = _get_available_ort_providers()
            if available is None:
                available = list(ort.get_available_providers())
            is_int8 = _is_quantized_int8_model(model_path)
            if self.compute_device == "cpu" or is_int8:
                providers = ["CPUExecutionProvider"]
                if is_int8 and self.compute_device != "cpu":
                    logger.info(
                        "Model %s is INT8-quantized; using CPUExecutionProvider for stability.",
                        os.path.basename(model_path),
                    )
            elif "DmlExecutionProvider" in available:
                providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
            else:
                providers = ["CPUExecutionProvider"]

            sess_options = ort.SessionOptions()
            if "DmlExecutionProvider" in providers:
                # Required by ONNX Runtime DirectML for dynamic batching & memory stability
                sess_options.enable_mem_pattern = False
                sess_options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL

            try:
                sess = ort.InferenceSession(model_path, sess_options=sess_options, providers=providers)
            except Exception as dml_err:
                if "DmlExecutionProvider" in providers:
                    logger.info(
                        "DirectML session init failed for %s (%s); falling back to CPUExecutionProvider.",
                        model_path,
                        dml_err,
                    )
                    sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
                else:
                    raise

            inp = sess.get_inputs()[0]
            shape = inp.shape
            if len(shape) == 4:
                dim0 = shape[0]
                if isinstance(dim0, int) and dim0 == 1:
                    self._supports_dynamic_batch = False
                elif isinstance(dim0, str) or dim0 is None or (isinstance(dim0, int) and dim0 > 1):
                    self._supports_dynamic_batch = True
                if isinstance(shape[2], int) and isinstance(shape[3], int):
                    self._input_hw = (shape[2], shape[3])

            outputs = sess.get_outputs()
            output_names = [o.name for o in outputs]
            output_index = 0
            for preferred in ("image_embeds", "pooler_output"):
                matched_idx = next(
                    (
                        idx
                        for idx, name in enumerate(output_names)
                        if name == preferred or preferred in name.lower()
                    ),
                    None,
                )
                if matched_idx is not None:
                    output_index = matched_idx
                    break

            fname = os.path.basename(model_path)
            is_siglip2 = "siglip2" in fname.lower() or "siglip" in fname.lower()
            is_dinov2 = (not is_siglip2) and ("dinov2" in fname.lower())
            is_clip = (not is_siglip2) and (not is_dinov2) and (
                "clip" in fname.lower()
                or any(
                    "image_embeds" in name.lower() or "pooler_output" in name.lower()
                    for name in output_names
                )
            )
            if is_siglip2:
                self._preset = "siglip2"
                self._mean = _SIGLIP2_MEAN
                self._std = _SIGLIP2_STD
                self._input_hw = (224, 224)
            elif is_dinov2:
                self._preset = "dinov2"
                self._mean = _IMAGENET_MEAN
                self._std = _IMAGENET_STD
            elif is_clip:
                self._preset = "clip"
                self._mean = _CLIP_MEAN
                self._std = _CLIP_STD
            else:
                self._preset = "imagenet"
                self._mean = _IMAGENET_MEAN
                self._std = _IMAGENET_STD

            self._session = sess
            self._input_name = inp.name
            self._output_index = output_index
            self.model_name = fname
            self.backend_name = f"onnx:{fname}"
            self.providers = list(sess.get_providers())
            self.active_provider = self.providers[0] if self.providers else "CPUExecutionProvider"
            logger.info(
                "Loaded ONNX embedding model %s (preset=%s, output=%s, device=%s) with providers %s",
                model_path,
                self._preset,
                output_names[output_index] if output_names else "0",
                self.compute_device,
                self.providers,
            )
        except Exception as e:
            logger.info("ONNX Runtime unavailable or model load failed (%s); using NumPy visual fallback.", e)
            self._session: Any = None
            self.providers = ["numpy"]
            self.active_provider = "CPUExecutionProvider"

    @staticmethod
    def _extract_single_embedding(raw_output: object) -> np.ndarray:
        """Extracts a 1D L2-normalized embedding from ONNX output (handles 3D ViT/DINOv2 CLS token)."""
        arr = np.asarray(raw_output, dtype=np.float32)
        if arr.ndim == 3:
            vec = arr[0, 0, :]
        else:
            vec = arr.reshape(-1)
        return _l2_normalize(vec)

    @staticmethod
    def _extract_batch_embeddings(raw_output: object, batch_len: int) -> list[np.ndarray]:
        """Extracts a list of 1D L2-normalized embeddings from batched ONNX output (handles 3D CLS token)."""
        arr = np.asarray(raw_output, dtype=np.float32)
        if arr.ndim == 3:
            mat = arr[:, 0, :]
        else:
            mat = arr.reshape(batch_len, -1)
        return [_l2_normalize(mat[k]) for k in range(batch_len)]

    def _preprocess_onnx_tensor(self, img: Image.Image) -> np.ndarray:
        rgb = img.convert("RGB").resize((self._input_hw[1], self._input_hw[0]), Image.Resampling.BILINEAR)
        arr = np.asarray(rgb, dtype=np.float32) / 255.0
        arr = (arr - self._mean) / self._std
        return np.transpose(arr, (2, 0, 1))  # (3, H, W)

    def _embed_onnx(self, img: Image.Image) -> np.ndarray:
        self._ensure_onnx_session()
        if self._session is None or self._input_name is None:
            raise RuntimeError("ONNX session is not initialized.")
        tensor = self._preprocess_onnx_tensor(img)[None, :, :, :]  # (1, 3, H, W)
        outputs = self._session.run(None, {self._input_name: tensor})
        return self._extract_single_embedding(outputs[self._output_index])

    def _load_onnx_tensor_from_path(
        self, path: str
    ) -> tuple[str, Optional[np.ndarray], Optional[tuple[int, int]]]:
        try:
            req_dim = max(512, int(max(self._input_hw)) * 2)
            with open_image_safe(win_long_path(path), max_dim=req_dim) as img:
                resolution = get_native_image_size(img)
                if getattr(img, "format", None) == "JPEG":
                    try:
                        img.draft("RGB", (self._input_hw[0] * 2, self._input_hw[1] * 2))
                    except Exception:
                        pass
                exif = img.getexif()
                if exif and exif.get(274, 1) != 1:
                    img = ImageOps.exif_transpose(img)
                return path, self._preprocess_onnx_tensor(img), resolution
        except Exception as e:
            logger.debug("ONNX preprocess failed for %s: %s", path, e)
            return path, None, None

    @staticmethod
    def _embed_numpy_visual(img: Image.Image) -> np.ndarray:
        """
        Deterministic offline visual embedding:
        - Normalized 16x16 RGB descriptor (768 dims)
        - 16-bin gradient orientation histogram on 32x32 grayscale (16 dims)
        Combined and L2-normalized.
        """
        rgb_small = img.convert("RGB").resize((16, 16), Image.Resampling.BILINEAR)
        rgb_arr = np.asarray(rgb_small, dtype=np.float32) / 255.0
        rgb_flat = rgb_arr.reshape(-1)
        rgb_mean = float(np.mean(rgb_flat))
        rgb_std = float(np.std(rgb_flat)) + 1e-5
        rgb_norm = _l2_normalize((rgb_flat - rgb_mean) / rgb_std) * 0.75

        gray = img.convert("L").resize((32, 32), Image.Resampling.BILINEAR)
        g = np.asarray(gray, dtype=np.float32) / 255.0
        gx = g[1:-1, 2:] - g[1:-1, :-2]
        gy = g[2:, 1:-1] - g[:-2, 1:-1]
        mag = np.hypot(gx, gy).reshape(-1)
        ang = (np.arctan2(gy, gx).reshape(-1) + np.pi) % (2.0 * np.pi)
        hist, _ = np.histogram(ang, bins=16, range=(0.0, 2.0 * np.pi), weights=mag)
        hist_norm = _l2_normalize(hist.astype(np.float32)) * 0.25

        return _l2_normalize(np.concatenate([rgb_norm, hist_norm]))

    def compute_embedding(
        self,
        path: str,
        size: Optional[int] = None,
        mtime_ns: Optional[int] = None,
    ) -> tuple[str, Optional[np.ndarray], Optional[tuple[int, int]]]:
        """Returns (path, L2-normalized float32 embedding vector, (width, height)) with HashCache persistence."""
        cache = get_hash_cache()
        algo_key = f"embed:{self.backend_name}"
        file_size = size
        file_mtime_ns = mtime_ns
        if file_size is None or file_mtime_ns is None:
            try:
                st = os.stat(path)
                file_size = st.st_size
                file_mtime_ns = st.st_mtime_ns
            except OSError:
                file_size = 0
                file_mtime_ns = 0

        if file_size and file_mtime_ns:
            cached = cache.get(path, file_size, file_mtime_ns, algo_key)
            if cached is not None:
                try:
                    res_part, b64_part = cached.split("|", 1)
                    w_s, h_s = res_part.split("x", 1)
                    resolution = (int(w_s), int(h_s))
                    raw = base64.b64decode(b64_part.encode("ascii"))
                    vec = np.frombuffer(raw, dtype=np.float16).astype(np.float32)
                    if vec.size > 0:
                        return path, _l2_normalize(vec), resolution
                except Exception:
                    pass

        try:
            req_dim = max(512, int(max(self._input_hw)) * 2)
            with open_image_safe(win_long_path(path), max_dim=req_dim) as img:
                resolution = get_native_image_size(img)
                if getattr(img, "format", None) == "JPEG":
                    try:
                        img.draft("RGB", (self._input_hw[0] * 2, self._input_hw[1] * 2))
                    except Exception:
                        pass
                exif = img.getexif()
                if exif and exif.get(274, 1) != 1:
                    img = ImageOps.exif_transpose(img)
                self._ensure_onnx_session()
                if self._session is not None and self._input_name is not None:
                    vec = self._embed_onnx(img)
                else:
                    vec = self._embed_numpy_visual(img)

                if file_size and file_mtime_ns and vec is not None:
                    try:
                        encoded = base64.b64encode(vec.astype(np.float16).tobytes()).decode("ascii")
                        cache.set(
                            path,
                            file_size,
                            file_mtime_ns,
                            algo_key,
                            f"{resolution[0]}x{resolution[1]}|{encoded}",
                        )
                    except Exception:
                        pass
                return path, vec, resolution
        except Exception as e:
            logger.debug("Embedding failed for %s: %s", path, e)
            return path, None, None

    def compute_embeddings_batch(
        self,
        items: list[dict],
        batch_size: int = 24,
        cancel_event=None,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> tuple[list[dict], list[np.ndarray]]:
        """
        Computes embeddings for `items` with HashCache lookup, parallel preprocessing,
        and batched ONNX inference (B, 3, H, W) with static batch=1 fallback.
        """
        total = len(items)
        if total == 0:
            return [], []

        cache = get_hash_cache()
        algo_key = f"embed:{self.backend_name}"
        valid_metas: list[dict] = []
        valid_vecs: list[np.ndarray] = []
        uncached: list[dict] = []
        done_count = 0

        # Batch-read HashCache in 1-2 SQLite queries instead of N individual lookups
        lookup_keys: list[tuple[str, int, int]] = []
        for meta in items:
            sz = meta.get("size")
            mt = meta.get("mtime_ns")
            if sz and mt:
                lookup_keys.append((meta["path"], int(sz), int(mt)))
        cached_map = cache.get_many(algo_key, lookup_keys) if lookup_keys else {}

        for meta in items:
            if cancel_event is not None and cancel_event.is_set():
                return [], []
            size = meta.get("size")
            mtime_ns = meta.get("mtime_ns")
            if size and mtime_ns:
                cached = cached_map.get((meta["path"], int(size), int(mtime_ns)))
                if cached is not None:
                    try:
                        res_part, b64_part = cached.split("|", 1)
                        w_s, h_s = res_part.split("x", 1)
                        resolution = (int(w_s), int(h_s))
                        raw = base64.b64decode(b64_part.encode("ascii"))
                        vec = np.frombuffer(raw, dtype=np.float16).astype(np.float32)
                        if vec.size > 0:
                            meta["resolution"] = resolution
                            valid_metas.append(meta)
                            valid_vecs.append(_l2_normalize(vec))
                            done_count += 1
                            continue
                    except Exception:
                        pass
            uncached.append(meta)

        if progress_cb and done_count > 0:
            progress_cb(done_count, total)

        if not uncached:
            return valid_metas, valid_vecs

        # Only load the ONNX InferenceSession when we actually have cache misses to embed
        self._ensure_onnx_session()

        new_cache_entries: list[tuple[str, int, int, str, str]] = []
        max_workers = max(1, min(MAX_IO_WORKERS, len(uncached)))
        step = max(1, int(batch_size))

        try:
            if self._session is not None and self._input_name is not None:
                preprocessed: list[tuple[dict, np.ndarray]] = []
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    futures = {
                        executor.submit(self._load_onnx_tensor_from_path, meta["path"]): meta
                        for meta in uncached
                    }
                    for future in as_completed(futures):
                        if cancel_event is not None and cancel_event.is_set():
                            for f in futures:
                                f.cancel()
                            executor.shutdown(wait=False, cancel_futures=True)
                            return [], []
                        meta = futures[future]
                        try:
                            _, tensor, resolution = future.result()
                            if tensor is not None:
                                meta["resolution"] = resolution
                                preprocessed.append((meta, tensor))
                            else:
                                done_count += 1
                        except Exception as e:
                            logger.debug("Preprocess error for %s: %s", meta["path"], e)
                            done_count += 1

                for start in range(0, len(preprocessed), step):
                    if cancel_event is not None and cancel_event.is_set():
                        return [], []
                    chunk = preprocessed[start : start + step]
                    chunk_metas = [m for m, _ in chunk]
                    chunk_tensors = [t for _, t in chunk]

                    outputs_list: list[np.ndarray] = []
                    if self._supports_dynamic_batch and len(chunk_tensors) > 1:
                        try:
                            batch_arr = np.stack(chunk_tensors, axis=0)
                            raw_out = self._session.run(None, {self._input_name: batch_arr})[self._output_index]
                            outputs_list = self._extract_batch_embeddings(raw_out, len(chunk_tensors))
                        except Exception as e:
                            logger.info("Batched ONNX run failed (%s); switching to single-item inference.", e)
                            self._supports_dynamic_batch = False

                    if not outputs_list:
                        for t in chunk_tensors:
                            if cancel_event is not None and cancel_event.is_set():
                                return [], []
                            raw_single = self._session.run(
                                None, {self._input_name: t[None, :, :, :]}
                            )[self._output_index]
                            outputs_list.append(self._extract_single_embedding(raw_single))

                    for meta, vec in zip(chunk_metas, outputs_list):
                        valid_metas.append(meta)
                        valid_vecs.append(vec)
                        size = meta.get("size")
                        mtime_ns = meta.get("mtime_ns")
                        res = meta.get("resolution")
                        if size and mtime_ns and res:
                            encoded = base64.b64encode(vec.astype(np.float16).tobytes()).decode("ascii")
                            new_cache_entries.append((
                                meta["path"],
                                size,
                                mtime_ns,
                                algo_key,
                                f"{res[0]}x{res[1]}|{encoded}",
                            ))

                    done_count += len(chunk_metas)
                    if progress_cb:
                        progress_cb(min(done_count, total), total)
            else:
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    futures = {
                        executor.submit(
                            self.compute_embedding,
                            meta["path"],
                            meta.get("size"),
                            meta.get("mtime_ns"),
                        ): meta
                        for meta in uncached
                    }
                    for future in as_completed(futures):
                        if cancel_event is not None and cancel_event.is_set():
                            for f in futures:
                                f.cancel()
                            executor.shutdown(wait=False, cancel_futures=True)
                            return [], []
                        meta = futures[future]
                        try:
                            _, vec, resolution = future.result()
                            if vec is not None:
                                meta["resolution"] = resolution
                                valid_metas.append(meta)
                                valid_vecs.append(vec)
                        except Exception as e:
                            logger.debug("Fallback embedding error for %s: %s", meta["path"], e)
                        done_count += 1
                        if progress_cb:
                            progress_cb(min(done_count, total), total)
        finally:
            if new_cache_entries:
                cache.set_many(new_cache_entries)

        return valid_metas, valid_vecs


def get_ai_engine_info(
    models_dir: str = MODELS_DIR,
    model_name: Optional[str] = None,
    compute_device: str = "auto",
) -> dict[str, object]:
    """Returns metadata about the active AI embedding backend without keeping a session open."""
    device = _normalize_compute_device(compute_device)
    available_models = list_available_models(models_dir)
    model_path = resolve_model_path(model_name, models_dir)
    available = _get_available_ort_providers()
    ort_loaded = available is not None
    gpu_available = bool(available and "DmlExecutionProvider" in available)

    if model_path and ort_loaded:
        if device == "cpu" or _is_quantized_int8_model(model_path):
            providers = ["CPUExecutionProvider"]
        elif gpu_available:
            providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
        else:
            providers = ["CPUExecutionProvider"]
        return {
            "backend": f"onnx:{os.path.basename(model_path)}",
            "onnx_active": True,
            "model_file": os.path.basename(model_path),
            "providers": providers,
            "available_models": available_models,
            "compute_device": device,
            "gpu_available": gpu_available,
            "active_provider": providers[0],
        }

    return {
        "backend": "numpy-fallback",
        "onnx_active": False,
        "model_file": None,
        "providers": ["numpy"],
        "available_models": available_models,
        "compute_device": device,
        "gpu_available": gpu_available,
        "active_provider": "CPUExecutionProvider",
    }


def threshold_to_min_cosine(threshold: int) -> float:
    """Maps similarity threshold (0..20) to minimum cosine similarity (1.0 - threshold * 0.015)."""
    clamped = max(0, min(20, int(threshold)))
    return max(0.5, min(1.0, 1.0 - clamped * 0.015))


def find_similar_by_embeddings(
    embeddings: np.ndarray,
    threshold: int,
    cancel_event=None,
    chunk_size: int = 512,
) -> list[list[tuple[int, float]]]:
    """
    Groups L2-normalized embeddings whose cosine similarity >= (1.0 - threshold * 0.015).

    Returns:
        List of groups, each a list of (index, similarity_percent_0_to_100) sorted by index.
    """
    n = int(embeddings.shape[0]) if embeddings.ndim == 2 else 0
    if n < 2:
        return []

    min_cos = threshold_to_min_cosine(threshold)
    parent = list(range(n))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    step = max(1, int(chunk_size))
    mat = np.asarray(embeddings, dtype=np.float32)

    for start in range(0, n, step):
        if cancel_event is not None and cancel_event.is_set():
            return []
        end = min(start + step, n)
        sims = mat[start:end] @ mat[start:].T
        rows, cols = np.nonzero(sims >= min_cos)
        for r, c in zip(rows.tolist(), cols.tolist()):
            i = start + r
            j = start + c
            if j > i:
                _union(i, j)

    if cancel_event is not None and cancel_event.is_set():
        return []

    components: dict[int, list[int]] = defaultdict(list)
    for idx in range(n):
        components[_find(idx)].append(idx)

    groups: list[list[tuple[int, float]]] = []
    for members in components.values():
        if len(members) > 1:
            members.sort()
            ref = mat[members[0]]
            group_with_scores = []
            for idx in members:
                cos_sim = float(np.dot(ref, mat[idx]))
                pct = round(max(0.0, min(100.0, cos_sim * 100.0)), 1)
                group_with_scores.append((idx, pct))
            groups.append(group_with_scores)

    return groups
