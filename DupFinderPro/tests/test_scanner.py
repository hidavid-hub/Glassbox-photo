import os
import queue
import threading
from unittest.mock import MagicMock, patch

import pytest

import backend.scanner as scanner_mod
from backend.scanner import DuplicateFinderBackend


def _drain_queue(q: queue.Queue) -> list[tuple]:
    items = []
    while True:
        try:
            items.append(q.get_nowait())
        except queue.Empty:
            break
    return items


class TestDuplicateFinderBackendUnit:
    def test_initialization_defaults(self):
        q = queue.Queue()
        cancel = threading.Event()
        scanner = DuplicateFinderBackend(q, cancel)

        assert scanner.scan_mode == "exact"
        assert scanner.allowed_extensions is None
        assert scanner.similarity_threshold == 5

    def test_parse_file_types(self):
        scanner = DuplicateFinderBackend(queue.Queue(), threading.Event())
        assert scanner._parse_file_types("jpg, png, PDF") == (".jpg", ".png", ".pdf")
        assert scanner._parse_file_types(".txt, .log") == (".txt", ".log")
        assert scanner._parse_file_types("*") is None
        assert scanner._parse_file_types("jpg, *") is None
        assert scanner._parse_file_types("") is None

    def test_update_progress(self):
        q = queue.Queue()
        scanner = DuplicateFinderBackend(q, threading.Event())
        scanner._update_progress("Test message", 0.5, force=True)

        assert q.get_nowait() == ("status", "Test message...")
        assert q.get_nowait() == ("progress", 0.5)

    def test_advanced_filters_initialization(self):
        scanner = DuplicateFinderBackend(
            queue.Queue(),
            threading.Event(),
            min_size=1024,
            max_size=2048,
            date_after=1000.0,
        )
        assert scanner.min_size == 1024
        assert scanner.max_size == 2048
        assert scanner.date_after == 1000.0

    @patch("os.scandir")
    def test_scan_single_directory_filters(self, mock_scandir):
        def _make_entry(name, size, mtime):
            entry = MagicMock()
            entry.is_file.return_value = True
            entry.is_dir.return_value = False
            entry.name = name
            entry.path = f"/path/{name}"
            entry.stat.return_value.st_size = size
            entry.stat.return_value.st_mtime = mtime
            entry.stat.return_value.st_mtime_ns = int(mtime * 1_000_000_000)
            return entry

        entries = [
            _make_entry("small.txt", 100, 2000),
            _make_entry("large.txt", 10000, 2000),
            _make_entry("old.txt", 500, 500),
            _make_entry("valid.txt", 500, 2000),
            _make_entry("zero.txt", 0, 2000),
        ]
        mock_scandir.return_value.__enter__.return_value = entries

        q, cancel = queue.Queue(), threading.Event()

        s_min = DuplicateFinderBackend(q, cancel, min_size=200)
        paths_min = {f["path"] for f in s_min._scan_single_directory("/path")}
        assert paths_min == {"/path/large.txt", "/path/old.txt", "/path/valid.txt"}

        s_max = DuplicateFinderBackend(q, cancel, max_size=1000)
        paths_max = {f["path"] for f in s_max._scan_single_directory("/path")}
        assert paths_max == {"/path/small.txt", "/path/old.txt", "/path/valid.txt"}

        s_date = DuplicateFinderBackend(q, cancel, date_after=1000)
        paths_date = {f["path"] for f in s_date._scan_single_directory("/path")}
        assert paths_date == {"/path/small.txt", "/path/large.txt", "/path/valid.txt"}

    @patch("os.scandir")
    def test_scan_permission_error(self, mock_scandir):
        mock_scandir.side_effect = OSError("Permission denied")
        scanner = DuplicateFinderBackend(queue.Queue(), threading.Event())
        assert scanner._scan_single_directory("/restricted/path") == []


class TestDuplicateFinderBackendIntegration:
    @pytest.mark.parametrize("algo", ["xxHash", "SHA-256"])
    def test_find_exact_duplicates(self, tmp_path, algo):
        sub = tmp_path / "sub"
        sub.mkdir()

        payload = b"duplicate payload " * 500
        f1 = tmp_path / "dup1.txt"
        f2 = sub / "dup2.txt"
        f3 = tmp_path / "unique.txt"
        f_empty1 = tmp_path / "empty1.txt"
        f_empty2 = tmp_path / "empty2.txt"

        f1.write_bytes(payload)
        f2.write_bytes(payload)
        f3.write_bytes(b"completely different content")
        f_empty1.write_bytes(b"")
        f_empty2.write_bytes(b"")

        q = queue.Queue()
        cancel = threading.Event()
        scanner = DuplicateFinderBackend(q, cancel, scan_mode="exact", exact_hash_algo=algo)
        scanner.find_exact_duplicates([str(tmp_path)])

        events = _drain_queue(q)
        terminal = [ev for ev in events if ev[0] == "complete_duplicates"]
        assert len(terminal) == 1

        duplicates, total_wasted, dashboard_stats = terminal[0][1]
        assert len(duplicates) == 1
        dup_set = duplicates[0]
        found_paths = {m["path"] for m in dup_set["metas"]}
        assert found_paths == {str(f1), str(f2)}
        assert dup_set["similarity_scores"] == [100.0, 100.0]
        assert total_wasted == len(payload)
        assert dashboard_stats["space_by_type"][".txt"] == len(payload)
        assert sum(dashboard_stats["space_by_folder"].values()) == len(payload)

    @pytest.mark.parametrize("algo", ["dHash", "pHash"])
    def test_find_similar_images_metadata_and_stats(self, synthetic_images_dir, algo):
        q = queue.Queue()
        cancel = threading.Event()
        scanner = DuplicateFinderBackend(
            q,
            cancel,
            scan_mode="similar",
            similarity_threshold=8,
            similar_hash_algo=algo,
        )
        scanner.find_similar_images([str(synthetic_images_dir["root"])])

        events = _drain_queue(q)
        terminal = [ev for ev in events if ev[0] == "complete_duplicates"]
        assert len(terminal) == 1

        duplicates, total_wasted, dashboard_stats = terminal[0][1]
        assert len(duplicates) >= 1

        # Find the set containing pattern_high.png
        target_path = str(synthetic_images_dir["png_high"])
        matching_sets = [
            ds for ds in duplicates if any(m["path"] == target_path for m in ds["metas"])
        ]
        assert len(matching_sets) == 1
        dup_set = matching_sets[0]

        found_paths = {m["path"] for m in dup_set["metas"]}
        assert str(synthetic_images_dir["png_exact_copy"]) in found_paths
        assert str(synthetic_images_dir["bmp_high"]) in found_paths
        assert str(synthetic_images_dir["jpg_high"]) in found_paths
        assert str(synthetic_images_dir["png_low"]) in found_paths
        assert str(synthetic_images_dir["distinct_png"]) not in found_paths
        assert str(synthetic_images_dir["corrupt_jpg"]) not in found_paths
        assert str(synthetic_images_dir["empty_png"]) not in found_paths

        # Verify similarity_scores and resolutions
        scores = dup_set["similarity_scores"]
        assert len(scores) == len(dup_set["metas"])
        assert scores[0] == 100.0
        assert all(0.0 <= s <= 100.0 for s in scores)

        for meta in dup_set["metas"]:
            res = meta["resolution"]
            assert isinstance(res, tuple) and len(res) == 2
            assert res[0] > 0 and res[1] > 0

        expected_wasted = sum(m["size"] for m in dup_set["metas"][1:])
        assert total_wasted >= expected_wasted
        assert total_wasted > 0
        assert "space_by_folder" in dashboard_stats
        assert "space_by_type" in dashboard_stats
        assert sum(dashboard_stats["space_by_type"].values()) == total_wasted

    def test_find_empty_folders_real_fs(self, tmp_path):
        empty_dir = tmp_path / "empty_dir"
        full_dir = tmp_path / "full_dir"
        empty_dir.mkdir()
        full_dir.mkdir()
        (full_dir / "file.txt").write_text("data", encoding="utf-8")

        q = queue.Queue()
        scanner = DuplicateFinderBackend(q, threading.Event(), scan_mode="empty")
        scanner.find_empty_folders([str(tmp_path)])

        events = _drain_queue(q)
        terminal = [ev for ev in events if ev[0] == "complete_empty"]
        assert len(terminal) == 1
        assert str(empty_dir) in terminal[0][1]
        assert str(full_dir) not in terminal[0][1]

    def test_mid_scan_cancel_exact_emits_cancelled(self, tmp_path, monkeypatch):
        payload = b"x" * 2048
        for i in range(6):
            (tmp_path / f"f{i}.bin").write_bytes(payload)

        q = queue.Queue()
        cancel = threading.Event()
        scanner = DuplicateFinderBackend(q, cancel, scan_mode="exact")

        real_partial_hash = scanner_mod.partial_hash_file
        call_count = 0

        def _cancelling_partial(filepath, chunk_size=16384, algorithm="xxHash", use_cache=True, file_stat=None):
            nonlocal call_count
            call_count += 1
            if call_count >= 1:
                cancel.set()
            return real_partial_hash(
                filepath,
                chunk_size=chunk_size,
                algorithm=algorithm,
                use_cache=use_cache,
                file_stat=file_stat,
            )

        monkeypatch.setattr(scanner_mod, "partial_hash_file", _cancelling_partial)
        scanner.find_exact_duplicates([str(tmp_path)])

        events = _drain_queue(q)
        assert ("cancelled", None) in events
        assert not any(ev[0] == "complete_duplicates" for ev in events)

    def test_mid_scan_cancel_similar_emits_cancelled(self, synthetic_images_dir, monkeypatch):
        q = queue.Queue()
        cancel = threading.Event()
        scanner = DuplicateFinderBackend(q, cancel, scan_mode="similar")

        def _cancelling_perceptual_run(uncached_images, hashes_by_phash, new_cache_entries, algo_key):
            cancel.set()
            return False

        monkeypatch.setattr(scanner, "_run_perceptual_hashing", _cancelling_perceptual_run)
        scanner.find_similar_images([str(synthetic_images_dir["root"])])

        events = _drain_queue(q)
        assert ("cancelled", None) in events
        assert not any(ev[0] == "complete_duplicates" for ev in events)

    def test_mid_scan_cancel_empty_folders_emits_cancelled(self, tmp_path):
        (tmp_path / "a").mkdir()
        q = queue.Queue()
        cancel = threading.Event()
        cancel.set()

        scanner = DuplicateFinderBackend(q, cancel, scan_mode="empty")
        scanner.find_empty_folders([str(tmp_path)])

        events = _drain_queue(q)
        assert ("cancelled", None) in events
        assert not any(ev[0] == "complete_empty" for ev in events)

    def test_readonly_test_images_smoke(self, test_images_dir):
        """Read-only smoke test against DupFinderPro/Test_Images."""
        q = queue.Queue()
        cancel = threading.Event()
        scanner = DuplicateFinderBackend(
            q,
            cancel,
            scan_mode="similar",
            similarity_threshold=5,
            similar_hash_algo="dHash",
        )
        scanner.find_similar_images([str(test_images_dir)])

        events = _drain_queue(q)
        terminal = [ev for ev in events if ev[0] == "complete_duplicates"]
        assert len(terminal) == 1
        duplicates, total_wasted, dashboard_stats = terminal[0][1]
        assert isinstance(duplicates, list)
        assert isinstance(total_wasted, int) and total_wasted >= 0
        assert "space_by_folder" in dashboard_stats and "space_by_type" in dashboard_stats

    def test_find_similar_images_burst_mode(self, tmp_path):
        from PIL import Image, ImageDraw

        def _make_burst_frame(shift_x: int) -> Image.Image:
            img = Image.new("RGB", (256, 256), (230, 235, 240))
            draw = ImageDraw.Draw(img)
            draw.rectangle([20, 20, 120, 120], fill=(30, 70, 180))
            draw.ellipse([100 + shift_x, 80, 210 + shift_x, 190], fill=(200, 50, 40))
            draw.line([0, 240, 255, 20], fill=(20, 20, 20), width=6)
            return img

        burst_dir = tmp_path / "burst_shoot"
        burst_dir.mkdir()
        img1 = burst_dir / "IMG_0001.jpg"
        img2 = burst_dir / "IMG_0002.jpg"
        _make_burst_frame(0).save(img1, format="JPEG", quality=92)
        _make_burst_frame(10).save(img2, format="JPEG", quality=92)

        # Set mtime within <= 3 seconds (1.5s apart)
        base_ts = 1_750_000_000.0
        os.utime(img1, (base_ts, base_ts))
        os.utime(img2, (base_ts + 1.5, base_ts + 1.5))

        q = queue.Queue()
        cancel = threading.Event()
        scanner = DuplicateFinderBackend(
            q,
            cancel,
            scan_mode="similar",
            similarity_threshold=0,
            similar_hash_algo="dHash",
            burst_mode=True,
        )
        scanner.find_similar_images([str(burst_dir)])

        events = _drain_queue(q)
        terminal = [ev for ev in events if ev[0] == "complete_duplicates"]
        assert len(terminal) == 1
        duplicates, _wasted, _stats = terminal[0][1]
        assert len(duplicates) == 1
        assert duplicates[0]["is_burst"] is True
        found_paths = {m["path"] for m in duplicates[0]["metas"]}
        assert found_paths == {str(img1), str(img2)}
