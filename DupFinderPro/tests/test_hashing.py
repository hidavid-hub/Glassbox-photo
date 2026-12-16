import os
import pytest
from PIL import Image
import imagehash

import backend.hashing_utils as hashing_utils
from backend.hashing_utils import (
    HashCache,
    hamming_distance,
    hash_file_chunk,
    hash_full_file,
    imagehash_to_int,
    partial_hash_file,
    perceptual_hash_image,
    perceptual_hash_image_fast,
)


class TestFileHashing:
    def test_hash_file_chunk_xxhash_and_sha256(self, tmp_path):
        f1 = tmp_path / "a.bin"
        f2 = tmp_path / "b.bin"
        f3 = tmp_path / "c.bin"
        f1.write_bytes(b"test content" * 1000)
        f2.write_bytes(b"test content" * 1000)
        f3.write_bytes(b"different content" * 1000)

        for algo in ("xxHash", "SHA-256"):
            p1, h1 = hash_file_chunk(str(f1), algo)
            p2, h2 = hash_file_chunk(str(f2), algo)
            p3, h3 = hash_file_chunk(str(f3), algo)
            assert p1 == str(f1)
            assert isinstance(h1, str) and len(h1) > 0
            assert h1 == h2
            assert h1 != h3

    def test_hash_full_file_xxhash_and_sha256(self, tmp_path):
        f1 = tmp_path / "full1.bin"
        f2 = tmp_path / "full2.bin"
        # Same first 64KB chunk, different tail
        prefix = b"A" * 70000
        f1.write_bytes(prefix + b"tail_1")
        f2.write_bytes(prefix + b"tail_2")

        for algo in ("xxHash", "SHA-256"):
            _, partial1 = hash_file_chunk(str(f1), algo)
            _, partial2 = hash_file_chunk(str(f2), algo)
            assert partial1 == partial2

            _, full1 = hash_full_file(str(f1), algo)
            _, full2 = hash_full_file(str(f2), algo)
            assert full1 is not None and full2 is not None
            assert full1 != full2

    def test_hash_missing_and_empty_files(self, tmp_path):
        missing = str(tmp_path / "does_not_exist.bin")
        assert hash_file_chunk(missing, "xxHash") == (missing, None)
        assert hash_full_file(missing, "SHA-256") == (missing, None)

        empty = tmp_path / "empty.bin"
        empty.write_bytes(b"")
        _, chunk_hash = hash_file_chunk(str(empty), "xxHash")
        _, full_hash = hash_full_file(str(empty), "SHA-256")
        assert isinstance(chunk_hash, str) and len(chunk_hash) > 0
        assert isinstance(full_hash, str) and len(full_hash) > 0

    @pytest.mark.parametrize("algo", ["xxHash", "SHA-256"])
    def test_partial_hash_file_small_and_large_head_tail(self, tmp_path, algo):
        # Small files (<= 32 KB = 2 * 16384): hashed completely
        small_a = tmp_path / "small_a.bin"
        small_b = tmp_path / "small_b.bin"
        small_diff = tmp_path / "small_diff.bin"
        small_data = b"S" * 10000 + b"M" + b"S" * 10000  # 20,001 bytes <= 32 KB
        small_a.write_bytes(small_data)
        small_b.write_bytes(small_data)
        small_diff.write_bytes(b"S" * 10000 + b"X" + b"S" * 10000)

        _, hs_a = partial_hash_file(str(small_a), chunk_size=16384, algorithm=algo)
        _, hs_b = partial_hash_file(str(small_b), chunk_size=16384, algorithm=algo)
        _, hs_diff = partial_hash_file(str(small_diff), chunk_size=16384, algorithm=algo)
        assert hs_a is not None and hs_a == hs_b
        assert hs_a != hs_diff

        # Large files (> 32 KB): only first 16 KB + last 16 KB are hashed
        head = b"H" * 16384
        mid1 = b"1" * 32768
        mid2 = b"2" * 32768
        tail = b"T" * 16384

        large_base = tmp_path / "large_base.bin"
        large_diff_head = tmp_path / "large_diff_head.bin"
        large_diff_tail = tmp_path / "large_diff_tail.bin"
        large_diff_mid = tmp_path / "large_diff_mid.bin"

        large_base.write_bytes(head + mid1 + tail)
        large_diff_head.write_bytes(b"X" + head[1:] + mid1 + tail)
        large_diff_tail.write_bytes(head + mid1 + tail[:-1] + b"Y")
        large_diff_mid.write_bytes(head + mid2 + tail)

        _, hl_base = partial_hash_file(str(large_base), chunk_size=16384, algorithm=algo)
        _, hl_head = partial_hash_file(str(large_diff_head), chunk_size=16384, algorithm=algo)
        _, hl_tail = partial_hash_file(str(large_diff_tail), chunk_size=16384, algorithm=algo)
        _, hl_mid = partial_hash_file(str(large_diff_mid), chunk_size=16384, algorithm=algo)

        assert hl_base is not None
        assert hl_base != hl_head
        assert hl_base != hl_tail
        # Same head & tail -> same partial hash, but full hash must distinguish them
        assert hl_base == hl_mid
        _, full_base = hash_full_file(str(large_base), algo)
        _, full_mid = hash_full_file(str(large_diff_mid), algo)
        assert full_base != full_mid

        missing = str(tmp_path / "missing_partial.bin")
        assert partial_hash_file(missing, algorithm=algo) == (missing, None)


class TestPerceptualHashingAndAlgorithms:
    @pytest.mark.parametrize("algo", ["pHash", "dHash"])
    def test_perceptual_hash_image_identical_and_resized(self, synthetic_images_dir, algo):
        p_high = str(synthetic_images_dir["png_high"])
        p_copy = str(synthetic_images_dir["png_exact_copy"])
        p_low = str(synthetic_images_dir["png_low"])
        p_jpg = str(synthetic_images_dir["jpg_high"])
        p_bmp = str(synthetic_images_dir["bmp_high"])
        p_distinct = str(synthetic_images_dir["distinct_png"])

        path_h, h_high = perceptual_hash_image(p_high, algo)
        _, h_copy = perceptual_hash_image(p_copy, algo)
        _, h_low = perceptual_hash_image(p_low, algo)
        _, h_jpg = perceptual_hash_image(p_jpg, algo)
        _, h_bmp = perceptual_hash_image(p_bmp, algo)
        _, h_distinct = perceptual_hash_image(p_distinct, algo)

        assert path_h == p_high
        assert isinstance(h_high, imagehash.ImageHash)
        assert hamming_distance(h_high, h_copy) == 0
        assert hamming_distance(h_high, h_bmp) == 0
        assert hamming_distance(h_high, h_jpg) <= 4
        assert hamming_distance(h_high, h_low) <= 6
        assert hamming_distance(h_high, h_distinct) > 6

    @pytest.mark.parametrize("algo", ["pHash", "dHash"])
    def test_perceptual_hash_image_fast_returns_int_and_resolution(self, synthetic_images_dir, algo):
        p_high = str(synthetic_images_dir["png_high"])
        p_low = str(synthetic_images_dir["png_low"])

        path1, h1, res1 = perceptual_hash_image_fast(p_high, algo)
        path2, h2, res2 = perceptual_hash_image_fast(p_low, algo)

        assert path1 == p_high
        assert isinstance(h1, int)
        assert res1 == (256, 256)
        assert path2 == p_low
        assert isinstance(h2, int)
        assert res2 == (128, 128)
        assert hamming_distance(h1, h2) <= 6

    @pytest.mark.parametrize("algo", ["pHash", "dHash"])
    def test_perceptual_hash_image_fast_jpeg_draft_preserves_original_resolution(self, tmp_path, algo):
        """Verify JPEG img.draft('L', (64, 64)) keeps exact original resolution and similarity accuracy."""
        from PIL import ImageDraw

        def _make_scene(w: int, h: int, alt: bool = False) -> Image.Image:
            img = Image.new("RGB", (w, h), (235, 235, 235))
            draw = ImageDraw.Draw(img)
            if not alt:
                draw.rectangle([0, 0, w // 2, h // 2], fill=(20, 50, 190))
                draw.rectangle([w // 2, h // 2, w, h], fill=(210, 40, 30))
                draw.ellipse([w // 4, h // 6, w * 3 // 4, h * 5 // 6], fill=(30, 165, 70))
            else:
                for x in range(0, w, 40):
                    draw.rectangle([x, 0, x + 20, h], fill=(15, 15, 15))
            return img

        orig_img = _make_scene(640, 480, alt=False)
        small_img = orig_img.resize((320, 240), Image.Resampling.LANCZOS)
        diff_img = _make_scene(640, 480, alt=True)

        jpg_orig = tmp_path / "scene_640x480.jpg"
        jpg_copy = tmp_path / "scene_copy.jpg"
        jpg_small = tmp_path / "scene_320x240.jpg"
        jpg_diff = tmp_path / "scene_diff.jpg"

        orig_img.save(jpg_orig, format="JPEG", quality=92)
        jpg_copy.write_bytes(jpg_orig.read_bytes())
        small_img.save(jpg_small, format="JPEG", quality=92)
        diff_img.save(jpg_diff, format="JPEG", quality=92)

        _, h_orig, res_orig = perceptual_hash_image_fast(str(jpg_orig), algo)
        _, h_copy, res_copy = perceptual_hash_image_fast(str(jpg_copy), algo)
        _, h_small, res_small = perceptual_hash_image_fast(str(jpg_small), algo)
        _, h_diff, res_diff = perceptual_hash_image_fast(str(jpg_diff), algo)

        assert res_orig == (640, 480)
        assert res_copy == (640, 480)
        assert res_small == (320, 240)
        assert res_diff == (640, 480)
        assert hamming_distance(h_orig, h_copy) == 0
        assert hamming_distance(h_orig, h_small) <= 6
        assert hamming_distance(h_orig, h_diff) > 6

    @pytest.mark.parametrize(
        "hash_func",
        [
            pytest.param(imagehash.phash, id="pHash"),
            pytest.param(imagehash.dhash, id="dHash"),
            pytest.param(imagehash.average_hash, id="aHash"),
            pytest.param(imagehash.whash, id="wHash"),
        ],
    )
    def test_all_similarity_algorithms_edge_cases(self, synthetic_images_dir, hash_func):
        """Verify pHash, dHash, aHash, and wHash with hamming_distance & imagehash_to_int."""
        with Image.open(synthetic_images_dir["png_high"]) as img_high, \
             Image.open(synthetic_images_dir["png_exact_copy"]) as img_copy, \
             Image.open(synthetic_images_dir["png_low"]) as img_low, \
             Image.open(synthetic_images_dir["distinct_png"]) as img_distinct:
            h_high = hash_func(img_high)
            h_copy = hash_func(img_copy)
            h_low = hash_func(img_low)
            h_distinct = hash_func(img_distinct)

        assert hamming_distance(h_high, h_copy) == 0
        assert hamming_distance(imagehash_to_int(h_high), imagehash_to_int(h_copy)) == 0
        assert hamming_distance(str(h_high), h_copy) == 0
        assert hamming_distance(h_high, h_low) <= 8
        assert hamming_distance(h_high, h_distinct) > hamming_distance(h_high, h_low)

    def test_perceptual_hash_corrupt_empty_and_missing(self, synthetic_images_dir, tmp_path):
        corrupt = str(synthetic_images_dir["corrupt_jpg"])
        empty = str(synthetic_images_dir["empty_png"])
        missing = str(tmp_path / "missing.png")

        for target in (corrupt, empty, missing):
            assert perceptual_hash_image(target, "pHash") == (target, None)
            assert perceptual_hash_image(target, "dHash") == (target, None)
            assert perceptual_hash_image_fast(target, "pHash") == (target, None, None)
            assert perceptual_hash_image_fast(target, "dHash") == (target, None, None)

    def test_hamming_distance_input_types(self):
        assert hamming_distance(0b1010, 0b1010) == 0
        assert hamming_distance(0b1010, 0b0101) == 4
        assert hamming_distance("000000000000000f", "0000000000000000") == 4
        assert hamming_distance(0xF, "0000000000000000") == 4
        h1 = imagehash.hex_to_hash("ffffffffffffffff")
        h2 = imagehash.hex_to_hash("0000000000000000")
        assert hamming_distance(h1, h2) == 64


class TestHashCache:
    def test_hash_cache_get_set_and_set_many(self, tmp_path):
        cache = HashCache(str(tmp_path / "cache.db"))
        try:
            assert cache.enabled is True
            assert cache.get("a.txt", 10, 1000, "full:xxHash") is None

            cache.set("a.txt", 10, 1000, "full:xxHash", "deadbeef")
            assert cache.get("a.txt", 10, 1000, "full:xxHash") == "deadbeef"
            # Different size / mtime_ns / algo misses
            assert cache.get("a.txt", 11, 1000, "full:xxHash") is None
            assert cache.get("a.txt", 10, 1001, "full:xxHash") is None
            assert cache.get("a.txt", 10, 1000, "full:SHA-256") is None

            cache.set_many([
                ("b.txt", 20, 2000, "full:xxHash", "1111"),
                ("c.txt", 30, 3000, "full:xxHash", "2222"),
            ])
            assert cache.get("b.txt", 20, 2000, "full:xxHash") == "1111"
            assert cache.get("c.txt", 30, 3000, "full:xxHash") == "2222"
        finally:
            cache.close()

    def test_hash_cache_hit_avoids_recomputation(self, tmp_path, isolated_hash_cache, monkeypatch):
        sample = tmp_path / "cached.bin"
        sample.write_bytes(b"hello cached world")
        st = os.stat(sample)

        # Populate cache
        _, h1 = hash_full_file(str(sample), "xxHash", use_cache=True)
        assert h1 is not None
        assert isolated_hash_cache.get(str(sample), st.st_size, st.st_mtime_ns, "full:xxHash") == h1

        # Verify cache hit even if file open would fail
        def _fail_open(*args, **kwargs):
            raise AssertionError("open() should not be called on cache hit")

        monkeypatch.setattr("builtins.open", _fail_open)
        _, h2 = hash_full_file(str(sample), "xxHash", use_cache=True, file_stat=(st.st_size, st.st_mtime_ns))
        assert h2 == h1

    def test_hash_cache_unavailable_path_degrades_gracefully(self, tmp_path):
        # Point db_path to an existing directory so sqlite3.connect fails
        bad_path = tmp_path / "dir_as_db"
        bad_path.mkdir()
        cache = HashCache(str(bad_path))
        assert cache.enabled is False
        assert cache.get("x", 1, 1, "algo") is None
        cache.set("x", 1, 1, "algo", "val")
        cache.set_many([("x", 1, 1, "algo", "val")])
        cache.close()

    def test_hash_cache_stats_prune_missing_and_clear(self, tmp_path):
        cache = HashCache(str(tmp_path / "maintenance.db"))
        try:
            keep_file = tmp_path / "keep.bin"
            gone_file = tmp_path / "gone.bin"
            keep_file.write_bytes(b"keep-data")
            gone_file.write_bytes(b"gone-data")

            st_keep = os.stat(keep_file)
            st_gone = os.stat(gone_file)
            cache.set(str(keep_file), st_keep.st_size, st_keep.st_mtime_ns, "full:xxHash", "hash_keep")
            cache.set(str(gone_file), st_gone.st_size, st_gone.st_mtime_ns, "full:xxHash", "hash_gone")

            stats = cache.get_stats()
            assert stats["enabled"] is True
            assert stats["db_path"] == str(tmp_path / "maintenance.db")
            assert stats["entry_count"] == 2
            assert stats["size_bytes"] > 0

            # Remove one file and prune missing entries
            os.remove(gone_file)
            pruned = cache.prune_missing()
            assert pruned["removed"] == 1
            assert pruned["remaining"] == 1
            assert pruned["size_bytes"] >= 0
            assert cache.get(str(gone_file), st_gone.st_size, st_gone.st_mtime_ns, "full:xxHash") is None
            assert cache.get(str(keep_file), st_keep.st_size, st_keep.st_mtime_ns, "full:xxHash") == "hash_keep"

            # Clear all remaining entries
            cleared = cache.clear()
            assert cleared["removed"] == 1
            assert cleared["remaining"] == 0
            assert cleared["size_bytes"] >= 0
            assert cache.get_stats()["entry_count"] == 0
        finally:
            cache.close()


class TestExplorerMenuIntegration:
    def test_set_explorer_menu_enabled_and_disabled_with_mocked_winreg(self, monkeypatch):
        import utils.explorer_menu as explorer_menu

        registry_store: dict[str, dict[str, str]] = {}

        class _FakeKey:
            def __init__(self, subkey: str):
                self.subkey = subkey

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        class _FakeWinreg:
            HKEY_CURRENT_USER = object()
            KEY_READ = 1
            REG_SZ = 1

            @staticmethod
            def CreateKey(_root, subkey):
                registry_store.setdefault(subkey, {})
                return _FakeKey(subkey)

            @staticmethod
            def SetValueEx(key, name, _reserved, _reg_type, value):
                registry_store[key.subkey][name] = value

            @staticmethod
            def OpenKey(_root, subkey, _reserved=0, _access=0):
                if subkey not in registry_store:
                    raise FileNotFoundError(subkey)
                return _FakeKey(subkey)

            @staticmethod
            def QueryValueEx(key, name):
                if key.subkey not in registry_store or name not in registry_store[key.subkey]:
                    raise FileNotFoundError(name)
                return registry_store[key.subkey][name], _FakeWinreg.REG_SZ

            @staticmethod
            def DeleteKey(_root, subkey):
                if subkey not in registry_store:
                    raise FileNotFoundError(subkey)
                del registry_store[subkey]

        monkeypatch.setattr(explorer_menu, "winreg", _FakeWinreg)
        monkeypatch.setattr(explorer_menu.os, "name", "nt")

        assert explorer_menu.is_explorer_menu_supported() is True
        assert explorer_menu.is_explorer_menu_enabled() is False

        res_on = explorer_menu.set_explorer_menu_enabled(True)
        assert res_on["supported"] is True
        assert res_on["enabled"] is True
        assert "--folder" in (res_on["command"] or "")
        assert explorer_menu.is_explorer_menu_enabled() is True
        assert f"{explorer_menu._DIR_SHELL_KEY}\\command" in registry_store
        assert f"{explorer_menu._BG_SHELL_KEY}\\command" in registry_store

        res_off = explorer_menu.set_explorer_menu_enabled(False)
        assert res_off["supported"] is True
        assert res_off["enabled"] is False
        assert res_off["command"] is None
        assert explorer_menu.is_explorer_menu_enabled() is False
        assert registry_store == {}
