import os
import queue
import shutil
import threading
from pathlib import Path

import av
import numpy as np
from PIL import Image, ImageDraw

import backend.video_utils as video_utils
from backend.commands import ReplaceWithHardlinkCommand
from backend.scanner import DuplicateFinderBackend
from backend.video_utils import (
    extract_video_signature,
    extract_video_thumbnail,
    get_video_backend_info,
    video_hamming_distance,
)
from web_api.server import WebStateManager as StateManager


def _make_synthetic_video(
    out_path: Path,
    variant: str = "pattern_a",
    frames: int = 20,
    fps: int = 10,
    width: int = 128,
    height: int = 96,
    bit_rate: int = 400_000,
) -> Path:
    """Creates a tiny deterministic MP4 video (< 0.1s) using PyAV."""
    with av.open(str(out_path), mode="w") as container:
        stream = container.add_stream("mpeg4", rate=fps)
        cctx = getattr(stream, "cctx", None) or getattr(stream, "codec_context", stream)
        cctx.width = width
        cctx.height = height
        cctx.pix_fmt = "yuv420p"
        cctx.bit_rate = bit_rate

        for i in range(frames):
            img = Image.new("RGB", (width, height), (235, 235, 235))
            draw = ImageDraw.Draw(img)
            if variant == "pattern_a":
                draw.rectangle([0, 0, width // 2, height // 2], fill=(20, 40, 190))
                draw.rectangle([width // 2, height // 2, width, height], fill=(200, 30, 30))
                shift = (i * 2) % 24
                draw.ellipse([20 + shift, 16, 70 + shift, 66], fill=(30, 175, 60))
            else:
                # High-contrast vertical stripes + diagonal bar (completely different dHash)
                for x in range(0, width, 16):
                    draw.rectangle([x, 0, x + 7, height], fill=(15, 15, 15))
                draw.polygon(
                    [(0, height), (width // 2, 0), (width, height)],
                    fill=(240, 200, 20),
                )

            frame = av.VideoFrame.from_ndarray(np.asarray(img, dtype=np.uint8), format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)

        for packet in stream.encode():
            container.mux(packet)

    return out_path


class TestVideoUtilsAndScanner:
    def test_video_backend_info(self):
        info = get_video_backend_info()
        assert info["supported"] is True
        assert info["backend"] == "pyav"

    def test_video_hamming_distance(self):
        a = (0x123456789ABCDEF0, 0x0F0F0F0F0F0F0F0F, 0xAAAAAAAAAAAAAAAA)
        assert video_hamming_distance(a, a) == 0

        zeros = (0, 0, 0)
        ones = (0xFFFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFF)
        assert video_hamming_distance(zeros, ones) == 192

        assert video_hamming_distance((0b1010, 0b0001, 0b1111), (0b1000, 0b0011, 0b0000)) == 6

    def test_extract_video_signature_cache_and_thumbnail(self, tmp_path, monkeypatch):
        v1 = _make_synthetic_video(tmp_path / "v1.mp4", variant="pattern_a", bit_rate=400_000)
        v2 = _make_synthetic_video(tmp_path / "v2.mp4", variant="pattern_a", bit_rate=250_000)
        v3 = _make_synthetic_video(tmp_path / "v3.mp4", variant="pattern_b", bit_rate=400_000)

        sig1 = extract_video_signature(str(v1))
        sig2 = extract_video_signature(str(v2))
        sig3 = extract_video_signature(str(v3))

        assert sig1 is not None and sig2 is not None and sig3 is not None
        assert len(sig1["hashes"]) == 3
        assert sig1["duration"] > 0.5
        assert sig1["resolution"] == (128, 96)

        dist_similar = video_hamming_distance(sig1["hashes"], sig2["hashes"])
        dist_distinct = video_hamming_distance(sig1["hashes"], sig3["hashes"])
        assert dist_similar <= 12
        assert dist_distinct > dist_similar

        # Second call must hit HashCache without invoking PyAV again
        def _fail_pyav(*args, **kwargs):
            raise AssertionError("_extract_signature_pyav should not be called on cache hit")

        monkeypatch.setattr(video_utils, "_extract_signature_pyav", _fail_pyav)
        sig1_cached = extract_video_signature(str(v1))
        assert sig1_cached == sig1

        # Thumbnail extraction returns RGB PIL.Image scaled within target size
        thumb = extract_video_thumbnail(str(v1), size=(64, 64))
        assert isinstance(thumb, Image.Image)
        assert thumb.mode == "RGB"
        assert thumb.width <= 64 and thumb.height <= 64

        # Corrupt / missing files return None gracefully
        corrupt = tmp_path / "corrupt.mp4"
        corrupt.write_bytes(b"not-a-valid-mp4-stream")
        assert extract_video_signature(str(corrupt)) is None
        assert extract_video_thumbnail(str(corrupt)) is None
        assert extract_video_signature(str(tmp_path / "missing.mp4")) is None

    def test_scanner_find_similar_videos_end_to_end(self, tmp_path):
        v1 = _make_synthetic_video(tmp_path / "clip1.mp4", variant="pattern_a", bit_rate=400_000)
        v2 = _make_synthetic_video(tmp_path / "clip2.mp4", variant="pattern_a", bit_rate=220_000)
        v3 = _make_synthetic_video(tmp_path / "other.mp4", variant="pattern_b", bit_rate=400_000)

        q: queue.Queue = queue.Queue()
        cancel = threading.Event()
        scanner = DuplicateFinderBackend(q, cancel, scan_mode="videos", similarity_threshold=10)
        scanner.run_scan([str(tmp_path)])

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
        assert found_paths == {str(v1), str(v2)}
        assert str(v3) not in found_paths
        assert len(dup_set["similarity_scores"]) == 2
        assert all(0.0 <= s <= 100.0 for s in dup_set["similarity_scores"])
        for meta in dup_set["metas"]:
            assert meta["duration"] > 0.5
            assert meta["resolution"] == (128, 96)


class TestReplaceWithHardlinkCommand:
    def test_hardlink_guards_missing_same_path_and_different_size(self, tmp_path):
        keep = tmp_path / "keep.bin"
        diff = tmp_path / "diff.bin"
        keep.write_bytes(b"A" * 100)
        diff.write_bytes(b"B" * 200)
        missing = tmp_path / "missing.bin"

        state = StateManager()

        # Missing file
        cmd_missing = ReplaceWithHardlinkCommand(state, {str(missing): str(keep)})
        assert cmd_missing.execute() is False
        assert cmd_missing.skipped == 1

        # Identical path
        cmd_same = ReplaceWithHardlinkCommand(state, {str(keep): str(keep)})
        assert cmd_same.execute() is False
        assert cmd_same.skipped == 1

        # Different sizes
        cmd_diff = ReplaceWithHardlinkCommand(state, {str(diff): str(keep)})
        assert cmd_diff.execute() is False
        assert cmd_diff.skipped == 1
        assert diff.read_bytes() == b"B" * 200

    def test_hardlink_execute_and_undo(self, tmp_path, monkeypatch):
        real_os_link = os.link

        def _safe_link(src, dst):
            try:
                real_os_link(src, dst)
            except PermissionError:
                # Windows sandbox fallback when hardlink syscall is restricted
                shutil.copy2(src, dst)

        monkeypatch.setattr(os, "link", _safe_link)

        payload = b"identical duplicate content " * 100
        keep = tmp_path / "keep.bin"
        dup = tmp_path / "dup.bin"
        keep.write_bytes(payload)
        dup.write_bytes(payload)

        state = StateManager()
        state.selection = {str(dup)}

        cmd = ReplaceWithHardlinkCommand(state, {str(dup): str(keep)})
        assert cmd.execute() is True
        assert cmd.bytes_saved == len(payload)
        assert cmd.skipped == 0
        assert str(dup) in state.processed_paths
        assert str(dup) not in state.selection
        assert dup.read_bytes() == payload

        # Undo restores independent copy and removes from processed_paths
        assert cmd.undo() is True
        assert str(dup) not in state.processed_paths
        assert dup.read_bytes() == payload
        assert os.stat(dup).st_ino != os.stat(keep).st_ino
