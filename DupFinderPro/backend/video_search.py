"""Multi-Scene Video Search & 1-Click Frame Grab for DupFinder Pro v9.3.0 (Phase 4).

Design invariants:
- Lazy imports ONLY: never eagerly imports `av` or `onnxruntime` at module load time.
- Strictly read-only on source video files; Frame Grab writes a collision-safe sibling JPEG
  preserving the original video's capture/modification timestamp (both EXIF + os.utime).
- Cancel-safe & RAM-disciplined: checks `cancel_event` per video/frame, always closes PyAV
  containers and releases ONNX sessions in `finally:`.
"""

from __future__ import annotations

from datetime import datetime
import logging
import math
import os
import threading
from typing import Any, Callable, Optional

import numpy as np

from utils.helpers import win_long_path

logger = logging.getLogger(__name__)


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).ravel()
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12 and math.isfinite(norm):
        return (arr / norm).astype(np.float32)
    return np.zeros_like(arr, dtype=np.float32)


def _decode_frame_at_ts(container: Any, stream: Any, target_sec: float) -> Any:
    """Seeks and decodes a single RGB PIL.Image near `target_sec` from an open PyAV container."""
    try:
        if target_sec > 0.0 and stream.time_base is not None:
            pts = int(target_sec / float(stream.time_base))
            container.seek(max(0, pts), stream=stream, any_frame=False, backward=True)
    except Exception:
        try:
            container.seek(0)
        except Exception:
            pass

    chosen = None
    for frame in container.decode(video=0):
        chosen = frame
        f_ts = float(frame.pts * stream.time_base) if (frame.pts is not None and stream.time_base) else target_sec
        if f_ts >= target_sec - 0.25 or target_sec <= 0.0:
            break
    if chosen is None:
        return None
    return chosen.to_image().convert("RGB")


def sample_video_scene_frames(
    video_path: str,
    interval_sec: float = 8.0,
    max_frames: int = 30,
    cancel_event: Optional[threading.Event] = None,
) -> list[tuple[float, Any]]:
    """Samples representative RGB PIL frames across a video via lazy-imported PyAV."""
    if not video_path or not isinstance(video_path, str):
        return []
    long_p = win_long_path(video_path)
    if not os.path.isfile(long_p):
        return []
    try:
        import av  # type: ignore[import-untyped]
    except Exception:
        return []

    eff_interval = max(1.0, float(interval_sec or 8.0))
    eff_max = max(1, min(120, int(max_frames or 30)))

    container = None
    frames_out: list[tuple[float, Any]] = []
    try:
        container = av.open(long_p)
        if not container.streams.video:
            return []
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"

        duration_sec = 0.0
        if container.duration is not None and container.duration > 0:
            duration_sec = float(container.duration) / float(av.time_base)
        elif stream.duration is not None and stream.time_base is not None:
            duration_sec = float(stream.duration * stream.time_base)

        if duration_sec <= 0.0:
            targets = [0.0]
        else:
            est_count = int(duration_sec // eff_interval) + 1
            if est_count <= eff_max:
                targets = [round(i * eff_interval, 2) for i in range(est_count) if i * eff_interval <= duration_sec]
            else:
                step = duration_sec / float(eff_max)
                targets = [round(i * step, 2) for i in range(eff_max)]
            if not targets:
                targets = [0.0]

        for ts in targets:
            if cancel_event is not None and cancel_event.is_set():
                break
            im = _decode_frame_at_ts(container, stream, ts)
            if im is not None:
                frames_out.append((float(ts), im))
    except Exception as e:
        logger.debug("Video scene sampling failed for %s: %s", video_path, e)
    finally:
        if container is not None:
            try:
                container.close()
            except Exception:
                pass
    return frames_out


def index_video_scenes_batch(
    store: Any,
    video_items: list[tuple[int, str]],
    interval_sec: float = 8.0,
    max_frames: int = 30,
    model_id: str = "clip-vit-b32",
    models_dir: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    embed_fn: Optional[Callable[[Any], np.ndarray]] = None,
    frame_sampler: Optional[Callable[[str, float, int, Optional[threading.Event]], list[tuple[float, Any]]]] = None,
) -> dict[str, Any]:
    """Extracts and indexes CLIP / SigLIP 2 scene embeddings for a batch of `(media_id, video_path)` items."""
    total = len(video_items or [])
    if total == 0:
        return {"processed": 0, "total": 0, "frames_indexed": 0, "cancelled": False}

    sampler = frame_sampler or sample_video_scene_frames
    engine = None
    active_embed_fn = embed_fn

    if active_embed_fn is None:
        from backend.ai_embeddings import AIEmbeddingEngine
        from backend.library_sync import resolve_library_vision_model
        from config import MODELS_DIR

        vision_model = resolve_library_vision_model(model_id)
        eff_models_dir = models_dir or MODELS_DIR
        engine = AIEmbeddingEngine(
            model_name=vision_model,
            models_dir=eff_models_dir,
            compute_device="auto",
        )
        engine._ensure_onnx_session()

        def _clip_embed(pil_img: Any) -> np.ndarray:
            if engine._session is not None and engine._input_name is not None:
                return engine._embed_onnx(pil_img)
            return engine._embed_numpy_visual(pil_img)

        active_embed_fn = _clip_embed

    processed = 0
    frames_indexed = 0
    cancelled = False
    try:
        for media_id, vpath in video_items:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            sampled = sampler(vpath, interval_sec, max_frames, cancel_event)
            encoded: list[tuple[float, np.ndarray]] = []
            try:
                for ts, im in sampled:
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        break
                    try:
                        raw_vec = active_embed_fn(im)
                        vec = _l2_normalize(raw_vec)
                        if vec.size > 0 and float(np.linalg.norm(vec)) > 1e-6:
                            encoded.append((float(ts), vec))
                    except Exception as e:
                        logger.debug("Video frame embedding failed for %s @ %.1fs: %s", vpath, ts, e)
            finally:
                for _, im in sampled:
                    try:
                        im.close()
                    except Exception:
                        pass

            if encoded and not cancelled:
                frames_indexed += int(store.upsert_video_frames(int(media_id), encoded, model_id=model_id))
            processed += 1
            if progress_cb is not None:
                try:
                    progress_cb(processed, total)
                except Exception:
                    pass
    finally:
        if engine is not None:
            close_fn = getattr(engine, "release_onnx_session", None) or getattr(engine, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

    return {
        "processed": processed,
        "total": total,
        "frames_indexed": frames_indexed,
        "cancelled": cancelled,
    }


def _decode_single_frame_pyav(video_path: str, timestamp_sec: float) -> Any:
    import av  # type: ignore[import-untyped]

    container = av.open(win_long_path(video_path))
    try:
        if not container.streams.video:
            raise RuntimeError("No video stream found")
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        im = _decode_frame_at_ts(container, stream, max(0.0, float(timestamp_sec)))
        if im is None:
            raise RuntimeError("Could not decode frame at requested timestamp")
        return im
    finally:
        try:
            container.close()
        except Exception:
            pass


def grab_video_frame_as_jpg(
    video_path: str,
    timestamp_sec: float = 0.0,
    output_dir: Optional[str] = None,
    frame_decoder: Optional[Callable[[str, float], Any]] = None,
) -> dict[str, Any]:
    """Decodes a single high-quality frame from `video_path` and saves a collision-safe JPEG.

    - Strictly read-only on `video_path`.
    - Saves `<stem>_frame_<MMmSSs>.jpg` (with `_2`, `_3`, ... collision suffix) at `quality=95`,
      `subsampling=0`.
    - Preserves original video capture/modification timestamp in EXIF (36867 & 306) and `os.utime`.
    """
    if not video_path or not isinstance(video_path, str):
        raise ValueError("video_path is required")
    long_src = win_long_path(video_path)
    if not os.path.isfile(long_src):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    eff_ts = max(0.0, float(timestamp_sec or 0.0))
    decoder = frame_decoder or _decode_single_frame_pyav
    im = decoder(video_path, eff_ts)
    if im is None:
        raise RuntimeError("Failed to decode video frame")

    try:
        rgb_im = im.convert("RGB")
        w, h = int(rgb_im.width), int(rgb_im.height)

        target_dir = output_dir if (output_dir and os.path.isdir(win_long_path(output_dir))) else os.path.dirname(video_path)
        stem = os.path.splitext(os.path.basename(video_path))[0]
        total_sec = int(round(eff_ts))
        mm = total_sec // 60
        ss = total_sec % 60
        base_name = f"{stem}_frame_{mm:02d}m{ss:02d}s"

        out_path = os.path.join(target_dir, f"{base_name}.jpg")
        suffix = 2
        while os.path.exists(win_long_path(out_path)):
            out_path = os.path.join(target_dir, f"{base_name}_{suffix}.jpg")
            suffix += 1

        st = os.stat(long_src)
        orig_atime = float(st.st_atime)
        orig_mtime = float(st.st_mtime)
        exif_bytes = b""
        try:
            exif = rgb_im.getexif()
            dt_str = datetime.fromtimestamp(orig_mtime).strftime("%Y:%m:%d %H:%M:%S")
            exif[36867] = dt_str  # DateTimeOriginal
            exif[306] = dt_str    # DateTime
            exif_bytes = exif.tobytes()
        except Exception:
            exif_bytes = b""

        save_kwargs: dict[str, Any] = {"format": "JPEG", "quality": 95, "subsampling": 0}
        if exif_bytes:
            save_kwargs["exif"] = exif_bytes
        rgb_im.save(win_long_path(out_path), **save_kwargs)

        try:
            os.utime(win_long_path(out_path), (orig_atime, orig_mtime))
        except OSError:
            pass

        return {
            "saved_path": out_path,
            "filename": os.path.basename(out_path),
            "timestamp_sec": round(eff_ts, 2),
            "width": w,
            "height": h,
        }
    finally:
        try:
            im.close()
        except Exception:
            pass


__all__ = [
    "grab_video_frame_as_jpg",
    "index_video_scenes_batch",
    "sample_video_scene_frames",
]
