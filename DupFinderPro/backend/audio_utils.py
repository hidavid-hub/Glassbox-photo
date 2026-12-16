"""Audio duplicate signature extraction (128-bit spectrogram fingerprint) using PyAV + NumPy.

Decodes up to 45 seconds of mono audio at 8000 Hz, computes a 17x9 energy spectrogram
via `numpy.fft.rfft`, and derives two 64-bit difference hashes `(h_time, h_freq)`.
Signatures and audio metadata are persisted in `HashCache` under `"audio:spec128:v1"`.
"""

import importlib.util
import json
import logging
import os
from typing import Any, Optional

import numpy as np

from backend.hashing_utils import get_hash_cache

logger = logging.getLogger(__name__)

_AUDIO_CACHE_ALGO = "audio:spec128:v1"
_TARGET_SAMPLE_RATE = 8000
_MAX_DURATION_SEC = 45
_MAX_SAMPLES = _TARGET_SAMPLE_RATE * _MAX_DURATION_SEC
_NUM_TIME_WINDOWS = 17
_NUM_FREQ_BANDS = 9
_LOSSLESS_CODECS = ("flac", "alac", "wavpack", "ape")


def get_audio_backend_info() -> dict[str, Any]:
    """Detects whether PyAV (`av`) is available for audio decoding."""
    try:
        if importlib.util.find_spec("av") is not None:
            return {"supported": True, "backend": "pyav"}
    except Exception as e:
        logger.debug("PyAV availability check failed: %s", e)
    return {"supported": False, "backend": None}


def audio_hamming_distance(a: tuple[int, int], b: tuple[int, int]) -> int:
    """128-bit Hamming distance across two 64-bit spectrogram hashes (0..128)."""
    return (int(a[0]) ^ int(b[0])).bit_count() + (int(a[1]) ^ int(b[1])).bit_count()


def _is_lossless_codec(codec: str) -> bool:
    c = (codec or "").strip().lower()
    return c in _LOSSLESS_CODECS or c.startswith("pcm_")


def _bits_to_uint64(bits: np.ndarray) -> int:
    """Packs a 64-element boolean array into a 64-bit Python integer."""
    flat = np.asarray(bits, dtype=np.uint8).ravel()[:64]
    val = 0
    for bit in flat:
        val = (val << 1) | int(bit)
    return val


def _compute_spectrogram_hashes(samples: np.ndarray) -> tuple[int, int]:
    """Computes a 17x9 energy spectrogram and two 64-bit difference hashes `(h_time, h_freq)`."""
    min_total = _NUM_TIME_WINDOWS * 32
    if samples.size < min_total:
        padded = np.zeros(min_total, dtype=np.float32)
        if samples.size > 0:
            padded[: samples.size] = samples
        samples = padded

    win_len = samples.size // _NUM_TIME_WINDOWS
    trimmed = samples[: _NUM_TIME_WINDOWS * win_len].reshape(_NUM_TIME_WINDOWS, win_len)
    window = np.hanning(win_len).astype(np.float32)
    spectrum = np.abs(np.fft.rfft(trimmed * window, axis=1))
    power = spectrum * spectrum

    freqs = np.fft.rfftfreq(win_len, d=1.0 / float(_TARGET_SAMPLE_RATE))
    band_edges = np.geomspace(100.0, 3800.0, _NUM_FREQ_BANDS + 1)

    spec = np.zeros((_NUM_TIME_WINDOWS, _NUM_FREQ_BANDS), dtype=np.float64)
    for b in range(_NUM_FREQ_BANDS):
        lo = band_edges[b]
        hi = band_edges[b + 1]
        if b == _NUM_FREQ_BANDS - 1:
            mask = (freqs >= lo) & (freqs <= hi)
        else:
            mask = (freqs >= lo) & (freqs < hi)
        if np.any(mask):
            spec[:, b] = np.log1p(np.mean(power[:, mask], axis=1))
        else:
            center = 0.5 * (lo + hi)
            nearest = int(np.argmin(np.abs(freqs - center)))
            spec[:, b] = np.log1p(power[:, nearest])

    # 8x8 = 64 bits across time transitions covering all 17 windows and first 8 bands
    time_diff = spec[1::2, :8] > spec[:-1:2, :8]
    # 8x8 = 64 bits across adjacent frequency bands at 8 evenly spaced time windows
    freq_diff = spec[:16:2, 1:] > spec[:16:2, :-1]

    return _bits_to_uint64(time_diff), _bits_to_uint64(freq_diff)


def _encode_cached_signature(sig: dict[str, Any]) -> str:
    h_time, h_freq = sig["hashes"]
    payload = {
        "h": [f"{int(h_time):016x}", f"{int(h_freq):016x}"],
        "c": str(sig.get("codec") or ""),
        "b": int(sig.get("bitrate") or 0),
        "sr": int(sig.get("sample_rate") or 0),
        "d": round(float(sig.get("duration") or 0.0), 2),
        "l": bool(sig.get("lossless", False)),
    }
    return json.dumps(payload, separators=(",", ":"))


def _decode_cached_signature(cached: str) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(cached)
        if not isinstance(data, dict):
            return None
        h_list = data.get("h")
        if not isinstance(h_list, list) or len(h_list) != 2:
            return None
        hashes = (int(h_list[0], 16), int(h_list[1], 16))
        codec = str(data.get("c") or "")
        return {
            "hashes": hashes,
            "codec": codec,
            "bitrate": int(data.get("b") or 0),
            "sample_rate": int(data.get("sr") or 0),
            "duration": round(max(0.0, float(data.get("d") or 0.0)), 2),
            "lossless": bool(data.get("l", _is_lossless_codec(codec))),
        }
    except (ValueError, TypeError, KeyError):
        return None


def _extract_signature_pyav(path: str, file_size: int) -> Optional[dict[str, Any]]:
    import av  # type: ignore

    with av.open(path) as container:
        audio_streams = [s for s in container.streams if s.type == "audio"]
        if not audio_streams:
            return None
        stream = audio_streams[0]
        codec_ctx = stream.codec_context

        codec = str(getattr(codec_ctx, "name", "") or "").strip().lower()
        sample_rate = int(
            getattr(stream, "rate", 0)
            or getattr(codec_ctx, "sample_rate", 0)
            or 0
        )

        duration = 0.0
        if container.duration is not None and container.duration > 0:
            duration = float(container.duration) / float(av.time_base)
        elif stream.duration is not None and stream.time_base is not None and stream.duration > 0:
            duration = float(stream.duration * stream.time_base)

        resampler = av.AudioResampler(
            format="flt",
            layout="mono",
            rate=_TARGET_SAMPLE_RATE,
        )

        chunks: list[np.ndarray] = []
        total_samples = 0

        for frame in container.decode(stream):
            if not isinstance(frame, av.AudioFrame):
                continue
            resampled = resampler.resample(frame)
            if resampled is None:
                continue
            rf_list = resampled if isinstance(resampled, list) else [resampled]
            for rf in rf_list:
                arr = np.asarray(rf.to_ndarray(), dtype=np.float32).ravel()
                if arr.size == 0:
                    continue
                remaining = _MAX_SAMPLES - total_samples
                if arr.size > remaining:
                    chunks.append(arr[:remaining])
                    total_samples += remaining
                    break
                chunks.append(arr)
                total_samples += arr.size
            if total_samples >= _MAX_SAMPLES:
                break

        if total_samples < _MAX_SAMPLES:
            try:
                flushed = resampler.resample(None)
                if flushed is not None:
                    rf_list = flushed if isinstance(flushed, list) else [flushed]
                    for rf in rf_list:
                        arr = np.asarray(rf.to_ndarray(), dtype=np.float32).ravel()
                        if arr.size == 0:
                            continue
                        remaining = _MAX_SAMPLES - total_samples
                        if remaining <= 0:
                            break
                        chunks.append(arr[:remaining])
                        total_samples += min(arr.size, remaining)
            except Exception as e:
                logger.debug("Audio resampler flush skipped for %s: %s", path, e)

        if not chunks or total_samples == 0:
            return None

        samples = np.concatenate(chunks)[:_MAX_SAMPLES]
        if duration <= 0.0:
            duration = float(samples.size) / float(_TARGET_SAMPLE_RATE)

        raw_bitrate = (
            getattr(stream, "bit_rate", None)
            or getattr(codec_ctx, "bit_rate", None)
            or getattr(container, "bit_rate", None)
            or 0
        )
        if raw_bitrate and int(raw_bitrate) > 0:
            bitrate = max(1, int(round(int(raw_bitrate) / 1000.0)))
        elif duration > 0.0 and file_size > 0:
            bitrate = max(1, int(round((file_size * 8.0) / (duration * 1000.0))))
        else:
            bitrate = 0

        hashes = _compute_spectrogram_hashes(samples)
        return {
            "hashes": hashes,
            "codec": codec,
            "bitrate": bitrate,
            "sample_rate": sample_rate,
            "duration": round(max(0.0, duration), 2),
            "lossless": _is_lossless_codec(codec),
        }


def extract_audio_signature(
    path: str,
    size: Optional[int] = None,
    mtime_ns: Optional[int] = None,
) -> Optional[dict[str, Any]]:
    """Extracts a 128-bit spectrogram fingerprint and audio metadata via PyAV + NumPy.

    Results are cached in `HashCache` under `"audio:spec128:v1"`.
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
        cached = cache.get(path, file_size, file_mtime_ns, _AUDIO_CACHE_ALGO)
        if cached is not None:
            parsed = _decode_cached_signature(cached)
            if parsed is not None:
                return parsed

    info = get_audio_backend_info()
    if not info.get("supported"):
        return None

    sig: Optional[dict[str, Any]] = None
    try:
        sig = _extract_signature_pyav(path, int(file_size or 0))
    except Exception as e:
        logger.debug("Audio signature extraction failed for %s: %s", path, e)
        sig = None

    if sig is not None and file_size and file_mtime_ns:
        try:
            cache.set(path, file_size, file_mtime_ns, _AUDIO_CACHE_ALGO, _encode_cached_signature(sig))
        except Exception as e:
            logger.debug("Audio signature cache write skipped for %s: %s", path, e)

    return sig
