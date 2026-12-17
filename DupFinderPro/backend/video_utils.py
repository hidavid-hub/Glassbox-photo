"""Video duplicate signature extraction (3-keyframe 192-bit dHash) and thumbnail extraction.

Uses PyAV (`av`) when installed, with an automatic `ffmpeg`/`ffprobe` CLI fallback
(always `shell=False` and `CREATE_NO_WINDOW` on Windows).
"""

import importlib.util
from datetime import datetime, timezone
from io import BytesIO
import json
import logging
import os
import shutil
import subprocess
from typing import Any, Optional

import imagehash
from PIL import Image

from backend.hashing_utils import get_hash_cache

logger = logging.getLogger(__name__)

_VIDEO_CACHE_ALGO = "video:dhash192:v1"
_KEYFRAME_FRACTIONS = (0.15, 0.50, 0.85)
_SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def get_video_backend_info() -> dict[str, Any]:
    """Detects available video decoding backend: 'pyav', 'ffmpeg', or None."""
    try:
        if importlib.util.find_spec("av") is not None:
            return {"supported": True, "backend": "pyav"}
    except Exception:
        pass
    if shutil.which("ffmpeg"):
        return {"supported": True, "backend": "ffmpeg"}
    return {"supported": False, "backend": None}


def video_hamming_distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    """192-bit Hamming distance across three 64-bit keyframe dHashes (0..192)."""
    return (
        (int(a[0]) ^ int(b[0])).bit_count()
        + (int(a[1]) ^ int(b[1])).bit_count()
        + (int(a[2]) ^ int(b[2])).bit_count()
    )


def _decode_cached_signature(cached: str) -> Optional[dict[str, Any]]:
    try:
        hashes_part, dur_part, res_part = cached.split("|", 2)
        h_strs = hashes_part.split(":")
        if len(h_strs) != 3:
            return None
        hashes = (int(h_strs[0], 16), int(h_strs[1], 16), int(h_strs[2], 16))
        duration = float(dur_part)
        resolution = None
        if res_part and "x" in res_part:
            w_s, h_s = res_part.split("x", 1)
            w, h = int(w_s), int(h_s)
            if w > 0 and h > 0:
                resolution = (w, h)
        return {"hashes": hashes, "duration": duration, "resolution": resolution}
    except (ValueError, IndexError):
        return None


def _encode_cached_signature(sig: dict[str, Any]) -> str:
    h1, h2, h3 = sig["hashes"]
    duration = float(sig.get("duration") or 0.0)
    res = sig.get("resolution")
    res_part = f"{res[0]}x{res[1]}" if (res and len(res) == 2) else "0x0"
    return f"{h1:016x}:{h2:016x}:{h3:016x}|{duration:.2f}|{res_part}"


def _dhash_pil(img: Image.Image) -> int:
    return int(str(imagehash.dhash(img)), 16)


# ---------------------------------------------------------------------------
# PyAV backend
# ---------------------------------------------------------------------------

def _extract_signature_pyav(path: str) -> Optional[dict[str, Any]]:
    import av  # type: ignore

    with av.open(path) as container:
        video_streams = [s for s in container.streams if s.type == "video"]
        if not video_streams:
            return None
        stream: Any = video_streams[0]
        stream.thread_type = "AUTO"

        duration = 0.0
        if container.duration is not None and container.duration > 0:
            duration = float(container.duration) / float(av.time_base)
        elif stream.duration is not None and stream.time_base is not None:
            duration = float(stream.duration * stream.time_base)

        resolution: Optional[tuple[int, int]] = None
        cctx = getattr(stream, "cctx", None) or getattr(stream, "codec_context", stream)
        sw = getattr(cctx, "width", None)
        sh = getattr(cctx, "height", None)
        if sw and sh:
            resolution = (int(sw), int(sh))

        frames: list[Image.Image] = []
        fallback_frame: Optional[Image.Image] = None

        if duration > 0.5:
            for frac in _KEYFRAME_FRACTIONS:
                target_pts = int(duration * frac * av.time_base)
                img_found: Optional[Image.Image] = None
                try:
                    container.seek(target_pts, any_frame=False, backward=True)
                    for frame in container.decode(stream):
                        if not isinstance(frame, av.VideoFrame):
                            continue
                        pil_img = frame.to_image()
                        img_found = pil_img
                        if resolution is None and pil_img is not None:
                            resolution = (int(pil_img.width), int(pil_img.height))
                        break
                except Exception:
                    img_found = None
                if img_found is not None:
                    frames.append(img_found)
                    if fallback_frame is None:
                        fallback_frame = img_found

        if len(frames) < 3:
            try:
                container.seek(0)
                for frame in container.decode(stream):
                    if not isinstance(frame, av.VideoFrame):
                        continue
                    img = frame.to_image()
                    if resolution is None:
                        resolution = (int(img.width), int(img.height))
                    if fallback_frame is None:
                        fallback_frame = img
                    frames.append(img)
                    if len(frames) >= 3:
                        break
            except Exception:
                pass

        if not frames:
            return None

        while len(frames) < 3:
            frames.append(frames[-1])

        hashes = (_dhash_pil(frames[0]), _dhash_pil(frames[1]), _dhash_pil(frames[2]))
        return {
            "hashes": hashes,
            "duration": round(max(0.0, duration), 2),
            "resolution": resolution,
        }


def _extract_thumbnail_pyav(path: str, size: tuple[int, int]) -> Optional[Image.Image]:
    import av  # type: ignore

    with av.open(path) as container:
        video_streams = [s for s in container.streams if s.type == "video"]
        if not video_streams:
            return None
        stream: Any = video_streams[0]
        stream.thread_type = "AUTO"

        duration = 0.0
        if container.duration is not None and container.duration > 0:
            duration = float(container.duration) / float(av.time_base)

        img: Optional[Image.Image] = None
        if duration > 1.0:
            try:
                container.seek(int(duration * 0.50 * av.time_base), any_frame=False, backward=True)
                for frame in container.decode(stream):
                    if not isinstance(frame, av.VideoFrame):
                        continue
                    img = frame.to_image()
                    break
            except Exception:
                img = None

        if img is None:
            try:
                container.seek(0)
            except Exception:
                pass
            for frame in container.decode(stream):
                if not isinstance(frame, av.VideoFrame):
                    continue
                img = frame.to_image()
                break

        if img is None:
            return None

        rgb = img.convert("RGB")
        rgb.thumbnail(size, Image.Resampling.LANCZOS)
        return rgb


# ---------------------------------------------------------------------------
# FFmpeg / FFprobe CLI fallback (strictly shell=False)
# ---------------------------------------------------------------------------

def _probe_video_ffprobe(path: str) -> tuple[float, Optional[tuple[int, int]]]:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return 0.0, None
    try:
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height:format=duration",
                "-of", "json",
                path,
            ],
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
            creationflags=_SUBPROCESS_FLAGS,
        )
        if proc.returncode != 0 or not proc.stdout:
            return 0.0, None
        info = json.loads(proc.stdout)
        duration = float(info.get("format", {}).get("duration") or 0.0)
        streams = info.get("streams") or []
        resolution = None
        if streams:
            w = int(streams[0].get("width") or 0)
            h = int(streams[0].get("height") or 0)
            if w > 0 and h > 0:
                resolution = (w, h)
        return max(0.0, duration), resolution
    except Exception:
        return 0.0, None


def _extract_frame_ffmpeg(path: str, timestamp_sec: float) -> Optional[Image.Image]:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return None
    cmd = [ffmpeg_bin, "-v", "error"]
    if timestamp_sec > 0:
        cmd.extend(["-ss", f"{timestamp_sec:.2f}"])
    cmd.extend([
        "-i", path,
        "-frames:v", "1",
        "-f", "image2pipe",
        "-vcodec", "png",
        "-",
    ])
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=15,
            shell=False,
            creationflags=_SUBPROCESS_FLAGS,
        )
        if proc.returncode != 0 or not proc.stdout:
            return None
        with Image.open(BytesIO(proc.stdout)) as img:
            return img.convert("RGB").copy()
    except Exception:
        return None


def _extract_signature_ffmpeg(path: str) -> Optional[dict[str, Any]]:
    duration, resolution = _probe_video_ffprobe(path)
    timestamps = [duration * f for f in _KEYFRAME_FRACTIONS] if duration > 0.5 else [0.0]

    frames: list[Image.Image] = []
    for ts in timestamps:
        img = _extract_frame_ffmpeg(path, ts)
        if img is not None:
            if resolution is None:
                resolution = (int(img.width), int(img.height))
            frames.append(img)

    if not frames:
        first = _extract_frame_ffmpeg(path, 0.0)
        if first is None:
            return None
        if resolution is None:
            resolution = (int(first.width), int(first.height))
        frames.append(first)

    while len(frames) < 3:
        frames.append(frames[-1])

    hashes = (_dhash_pil(frames[0]), _dhash_pil(frames[1]), _dhash_pil(frames[2]))
    return {
        "hashes": hashes,
        "duration": round(max(0.0, duration), 2),
        "resolution": resolution,
    }


def _extract_thumbnail_ffmpeg(path: str, size: tuple[int, int]) -> Optional[Image.Image]:
    duration, _ = _probe_video_ffprobe(path)
    ts = duration * 0.50 if duration > 1.0 else 0.0
    img = _extract_frame_ffmpeg(path, ts)
    if img is None and ts > 0.0:
        img = _extract_frame_ffmpeg(path, 0.0)
    if img is None:
        return None
    img.thumbnail(size, Image.Resampling.LANCZOS)
    return img


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def extract_video_signature(
    path: str,
    size: Optional[int] = None,
    mtime_ns: Optional[int] = None,
) -> Optional[dict[str, Any]]:
    """
    Extracts a 192-bit 3-keyframe dHash signature for a video file, using HashCache
    for persistence across scans.
    """
    if not path or not os.path.isfile(path):
        return None

    file_size = size
    file_mtime_ns = mtime_ns
    if file_size is None or file_mtime_ns is None:
        try:
            st = os.stat(path)
            file_size = st.st_size
            file_mtime_ns = st.st_mtime_ns
        except OSError:
            return None

    cache = get_hash_cache()
    if file_size and file_mtime_ns:
        cached = cache.get(path, file_size, file_mtime_ns, _VIDEO_CACHE_ALGO)
        if cached is not None:
            parsed = _decode_cached_signature(cached)
            if parsed is not None:
                return parsed

    info = get_video_backend_info()
    backend = info.get("backend")
    sig: Optional[dict[str, Any]] = None

    try:
        if backend == "pyav":
            sig = _extract_signature_pyav(path)
        elif backend == "ffmpeg":
            sig = _extract_signature_ffmpeg(path)
    except Exception as e:
        logger.debug("Video signature extraction failed for %s (%s): %s", path, backend, e)
        if backend == "pyav" and shutil.which("ffmpeg"):
            try:
                sig = _extract_signature_ffmpeg(path)
            except Exception:
                sig = None

    if sig is not None and file_size and file_mtime_ns:
        try:
            cache.set(path, file_size, file_mtime_ns, _VIDEO_CACHE_ALGO, _encode_cached_signature(sig))
        except Exception:
            pass

    return sig


def extract_video_thumbnail(
    path: str, size: tuple[int, int] = (96, 96)
) -> Optional[Image.Image]:
    """Extracts a middle-frame RGB thumbnail for a video file scaled to `size`."""
    if not path or not os.path.isfile(path):
        return None
    norm_size = (max(1, int(size[0])), max(1, int(size[1])))
    info = get_video_backend_info()
    backend = info.get("backend")
    try:
        if backend == "pyav":
            return _extract_thumbnail_pyav(path, norm_size)
        if backend == "ffmpeg":
            return _extract_thumbnail_ffmpeg(path, norm_size)
    except Exception as e:
        logger.debug("Video thumbnail extraction failed for %s (%s): %s", path, backend, e)
        if backend == "pyav" and shutil.which("ffmpeg"):
            try:
                return _extract_thumbnail_ffmpeg(path, norm_size)
            except Exception:
                return None
    return None


def _parse_iso_creation_time(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    text = (
        raw.decode("utf-8", errors="ignore").strip()
        if isinstance(raw, bytes)
        else str(raw).strip()
    )
    if not text:
        return None
    try:
        iso_text = text.replace("Z", "+00:00").replace("z", "+00:00")
        dt = datetime.fromisoformat(iso_text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if not (1970 <= dt.year <= 2200):
            return None
        ts = dt.timestamp()
        return float(ts) if ts >= 0.0 else None
    except (ValueError, OverflowError, OSError):
        return None


def extract_video_creation_timestamp(path: str) -> Optional[float]:
    """Extracts the container/stream `creation_time` metadata from a video file as a Unix timestamp.

    Opens the container read-only via PyAV without decoding any frames.
    Returns `None` if unavailable, unparseable, or if PyAV cannot open the file.
    """
    if not path or not os.path.isfile(path):
        return None
    try:
        import av  # type: ignore

        with av.open(path) as container:
            raw_ct: Any = None
            meta = getattr(container, "metadata", None) or {}
            raw_ct = meta.get("creation_time")
            if not raw_ct:
                for k, v in meta.items():
                    if isinstance(k, str) and k.lower() == "creation_time" and v:
                        raw_ct = v
                        break
            if not raw_ct:
                for stream in container.streams:
                    if getattr(stream, "type", None) != "video":
                        continue
                    smeta = getattr(stream, "metadata", None) or {}
                    raw_ct = smeta.get("creation_time")
                    if not raw_ct:
                        for k, v in smeta.items():
                            if isinstance(k, str) and k.lower() == "creation_time" and v:
                                raw_ct = v
                                break
                    if raw_ct:
                        break
            return _parse_iso_creation_time(raw_ct)
    except Exception as e:
        logger.debug("Video creation_time extraction failed for %s: %s", path, e)
        return None
