import os
import queue
import threading
import wave
from pathlib import Path
from typing import Any

import numpy as np

import backend.audio_utils as audio_utils
from backend.audio_utils import (
    audio_hamming_distance,
    extract_audio_signature,
    get_audio_backend_info,
)
from backend.hashing_utils import HashCache, make_set_key
from backend.scanner import DuplicateFinderBackend


def _synthesize_melody_pcm(variant: str = "melody_a", sample_rate: int = 44100, duration_sec: float = 2.0) -> np.ndarray:
    """Generates a deterministic 16-bit mono PCM waveform with distinct time/frequency energy."""
    total_samples = int(sample_rate * duration_sec)
    t = np.arange(total_samples, dtype=np.float64) / float(sample_rate)

    if variant == "melody_a":
        # Ascending stepped tones with harmonics
        freqs = [220.0, 330.0, 440.0, 660.0, 880.0, 1320.0, 1760.0, 2200.0]
    else:
        # Descending stepped tones with contrasting spectrum
        freqs = [3100.0, 2400.0, 1600.0, 1100.0, 700.0, 420.0, 250.0, 150.0]

    seg_len = max(1, total_samples // len(freqs))
    signal = np.zeros(total_samples, dtype=np.float64)
    for idx, freq in enumerate(freqs):
        start = idx * seg_len
        end = total_samples if idx == len(freqs) - 1 else (idx + 1) * seg_len
        seg_t = t[start:end]
        envelope = 0.5 + 0.5 * ((idx % 2) * 0.6)
        signal[start:end] = envelope * (
            0.7 * np.sin(2.0 * np.pi * freq * seg_t)
            + 0.3 * np.sin(2.0 * np.pi * min(freq * 1.5, 3500.0) * seg_t)
        )

    signal = np.clip(signal, -0.95, 0.95)
    return (signal * 32767.0).astype(np.int16)


def _write_wav(path: Path, pcm: np.ndarray, sample_rate: int = 44100) -> Path:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return path


def _write_encoded_audio(
    path: Path,
    pcm: np.ndarray,
    codec: str = "flac",
    sample_rate: int = 44100,
    bit_rate: int | None = None,
) -> Path:
    import av  # type: ignore

    with av.open(str(path), mode="w") as container:
        stream: Any = container.add_stream(codec, rate=sample_rate)
        stream.layout = "mono"
        if bit_rate is not None:
            stream.bit_rate = bit_rate

        frame_size = getattr(stream.codec_context, "frame_size", 0) or 1024
        for start in range(0, pcm.size, frame_size):
            chunk = pcm[start : start + frame_size]
            if chunk.size == 0:
                continue
            frame = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
            frame.sample_rate = sample_rate
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    return path


class TestAudioUtilsAndScanner:
    def test_audio_backend_info(self):
        info = get_audio_backend_info()
        assert info["supported"] is True
        assert info["backend"] == "pyav"

    def test_audio_hamming_distance(self):
        mask64 = (1 << 64) - 1
        assert audio_hamming_distance((0, 0), (0, 0)) == 0
        assert audio_hamming_distance((0x1234, 0x5678), (0x1234, 0x5678)) == 0
        assert audio_hamming_distance((0, 0), (mask64, mask64)) == 128
        assert audio_hamming_distance((0b1010, 0b0011), (0b1000, 0b0111)) == 2

    def test_extract_audio_signature_and_cache_hit(self, tmp_path, monkeypatch):
        pcm = _synthesize_melody_pcm("melody_a")
        wav_path = _write_wav(tmp_path / "track1.wav", pcm, sample_rate=44100)

        sig1 = extract_audio_signature(str(wav_path))
        assert sig1 is not None
        assert isinstance(sig1["hashes"], tuple) and len(sig1["hashes"]) == 2
        assert sig1["sample_rate"] == 44100
        assert sig1["duration"] >= 1.5
        assert sig1["bitrate"] > 0
        assert sig1["lossless"] is True
        assert sig1["codec"].startswith("pcm_")

        # Second call must hit HashCache without invoking PyAV decoder again
        def _fail_pyav(*_args, **_kwargs):
            raise AssertionError("_extract_signature_pyav should not be called on cache hit")

        monkeypatch.setattr(audio_utils, "_extract_signature_pyav", _fail_pyav)
        sig2 = extract_audio_signature(str(wav_path))
        assert sig2 == sig1

    def test_scanner_audio_mode_end_to_end(self, tmp_path):
        audio_dir = tmp_path / "music"
        audio_dir.mkdir()

        pcm_a = _synthesize_melody_pcm("melody_a")
        pcm_b = _synthesize_melody_pcm("melody_b")

        track1 = _write_wav(audio_dir / "track1.wav", pcm_a, sample_rate=44100)
        track2 = _write_encoded_audio(audio_dir / "track2.flac", pcm_a, codec="flac", sample_rate=44100)
        other = _write_wav(audio_dir / "other.wav", pcm_b, sample_rate=44100)

        q: queue.Queue = queue.Queue()
        cancel = threading.Event()
        scanner = DuplicateFinderBackend(
            q,
            cancel,
            scan_mode="audio",
            similarity_threshold=8,
        )
        scanner.run_scan([str(audio_dir)])

        events = []
        while True:
            try:
                events.append(q.get_nowait())
            except queue.Empty:
                break

        terminal = [ev for ev in events if ev[0] == "complete_duplicates"]
        assert len(terminal) == 1
        duplicates, total_wasted, _stats = terminal[0][1]
        assert len(duplicates) == 1
        assert total_wasted > 0

        dup_set = duplicates[0]
        found_paths = {m["path"] for m in dup_set["metas"]}
        assert found_paths == {str(track1), str(track2)}
        assert str(other) not in found_paths
        assert len(dup_set["similarity_scores"]) == 2
        assert all(s >= 80.0 for s in dup_set["similarity_scores"])

        for meta in dup_set["metas"]:
            assert meta["codec"]
            assert meta["bitrate"] > 0
            assert meta["sample_rate"] == 44100
            assert meta["duration"] >= 1.5
            assert isinstance(meta["lossless"], bool)


class TestIgnoredSetsWhitelist:
    def test_make_set_key_and_hash_cache_ignored_sets(self, tmp_path):
        p1 = str(tmp_path / "Folder" / "a.jpg")
        p2 = str(tmp_path / "Folder" / "b.jpg")

        # Deterministic regardless of path order
        key_ab = make_set_key([p1, p2])
        key_ba = make_set_key([p2, p1])
        assert key_ab == key_ba
        assert len(key_ab) == 64

        cache = HashCache(str(tmp_path / "ignored.db"))
        try:
            assert cache.get_ignored_count() == 0
            assert cache.is_set_ignored([p1, p2]) is False

            assert cache.add_ignored_set([p1, p2]) is True
            assert cache.get_ignored_count() == 1
            assert cache.is_set_ignored([p1, p2]) is True
            assert cache.is_set_ignored([p2, p1]) is True

            removed = cache.clear_ignored_sets()
            assert removed == 1
            assert cache.get_ignored_count() == 0
            assert cache.is_set_ignored([p1, p2]) is False
        finally:
            cache.close()
