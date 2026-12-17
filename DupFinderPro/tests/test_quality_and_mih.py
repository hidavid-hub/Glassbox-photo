import os
import queue
import random
import threading
from collections import defaultdict
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from backend.ai_embeddings import (
    AIEmbeddingEngine,
    find_similar_by_embeddings,
    list_available_models,
    resolve_model_path,
)
from backend.hashing_utils import hamming_distance
from backend.mih_matcher import find_similar_pairs_numpy
from backend.quality_utils import (
    QUALITY_CACHE_ALGO,
    compute_image_quality,
    extract_exif_summary,
)
from backend.scanner import DuplicateFinderBackend
from backend.vptree import VPTree
from utils.image_io import (
    HEIC_SUPPORTED,
    RAW_SUPPORTED,
    is_heic_path,
    is_raw_path,
    open_image_safe,
)


def _vptree_connected_components(hashes: list[int], threshold: int) -> list[list[int]]:
    """Reference connected components via VPTree.get_all_in_range."""
    n = len(hashes)
    if n < 2:
        return []
    # Map unique hashes to indices so duplicate values are handled identically
    hash_to_indices: dict[int, list[int]] = defaultdict(list)
    for idx, h in enumerate(hashes):
        hash_to_indices[h].append(idx)

    unique_hashes = list(hash_to_indices.keys())
    tree = VPTree(unique_hashes, hamming_distance)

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

    for h, idxs in hash_to_indices.items():
        for k in range(1, len(idxs)):
            _union(idxs[0], idxs[k])
        for match_h, _dist in tree.get_all_in_range(h, threshold):
            for other_idx in hash_to_indices[match_h]:
                _union(idxs[0], other_idx)

    comps: dict[int, list[int]] = defaultdict(list)
    for idx in range(n):
        comps[_find(idx)].append(idx)
    return sorted(sorted(g) for g in comps.values() if len(g) > 1)


class TestImageQualityAndExif:
    def test_compute_image_quality_sharp_beats_blurred_and_flat(self, tmp_path):
        # Sharp high-frequency checkerboard texture
        sharp_img = Image.new("RGB", (256, 256), (255, 255, 255))
        draw = ImageDraw.Draw(sharp_img)
        for y in range(0, 256, 8):
            for x in range(0, 256, 8):
                if ((x // 8) + (y // 8)) % 2 == 0:
                    draw.rectangle([x, y, x + 7, y + 7], fill=(10, 10, 10))

        blurred_img = sharp_img.filter(ImageFilter.GaussianBlur(radius=6))
        flat_img = Image.new("RGB", (256, 256), (128, 128, 128))

        p_sharp = tmp_path / "sharp.png"
        p_blur = tmp_path / "blurred.png"
        p_flat = tmp_path / "flat.png"
        sharp_img.save(p_sharp, format="PNG")
        blurred_img.save(p_blur, format="PNG")
        flat_img.save(p_flat, format="PNG")

        q_sharp = compute_image_quality(str(p_sharp))
        q_blur = compute_image_quality(str(p_blur))
        q_flat = compute_image_quality(str(p_flat))

        assert q_sharp["sharpness"] > q_blur["sharpness"] > q_flat["sharpness"]
        assert q_sharp["quality_score"] > q_blur["quality_score"]
        assert q_sharp["quality_score"] > q_flat["quality_score"]
        assert 0.0 <= q_sharp["quality_score"] <= 100.0

    def test_quality_cache_algo_is_v5(self):
        assert QUALITY_CACHE_ALGO == "quality:v5"

    def test_bokeh_portrait_subject_beats_uniformly_soft_scene(self, tmp_path):
        # Sharp subject in central third + smooth creamy bokeh background
        bokeh_img = Image.new("RGB", (512, 512), (110, 110, 110))
        draw_b = ImageDraw.Draw(bokeh_img)
        for y in range(160, 352, 8):
            for x in range(160, 352, 8):
                if ((x // 8) + (y // 8)) % 2 == 0:
                    draw_b.rectangle([x, y, x + 7, y + 7], fill=(220, 220, 220))
                else:
                    draw_b.rectangle([x, y, x + 7, y + 7], fill=(30, 30, 30))

        # Full-frame busy scene that is uniformly out-of-focus
        busy_img = Image.new("RGB", (512, 512), (200, 200, 200))
        draw_busy = ImageDraw.Draw(busy_img)
        for y in range(0, 512, 8):
            for x in range(0, 512, 8):
                if ((x // 8) + (y // 8)) % 2 == 0:
                    draw_busy.rectangle([x, y, x + 7, y + 7], fill=(40, 40, 40))
        soft_busy = busy_img.filter(ImageFilter.GaussianBlur(radius=4.5))

        p_bokeh = tmp_path / "bokeh_sharp.png"
        p_soft = tmp_path / "uniformly_soft.png"
        bokeh_img.save(p_bokeh, format="PNG")
        soft_busy.save(p_soft, format="PNG")

        q_bokeh = compute_image_quality(str(p_bokeh), size=100_000)
        q_soft = compute_image_quality(str(p_soft), size=100_000)
        assert q_bokeh["sharpness"] > q_soft["sharpness"]
        assert q_bokeh["quality_score"] > q_soft["quality_score"]

    def test_crushed_shadow_underexposure_penalty(self, tmp_path):
        # Well-exposed image (mid-gray background + sharp subject)
        good_img = Image.new("RGB", (256, 256), (120, 120, 120))
        draw_g = ImageDraw.Draw(good_img)
        for y in range(80, 176, 8):
            for x in range(80, 176, 8):
                if ((x // 8) + (y // 8)) % 2 == 0:
                    draw_g.rectangle([x, y, x + 7, y + 7], fill=(210, 210, 210))

        # Severely underexposed (>75% pure black <= 4, same subject contrast delta = 90)
        dark_img = Image.new("RGB", (256, 256), (0, 0, 0))
        draw_d = ImageDraw.Draw(dark_img)
        for y in range(80, 176, 8):
            for x in range(80, 176, 8):
                if ((x // 8) + (y // 8)) % 2 == 0:
                    draw_d.rectangle([x, y, x + 7, y + 7], fill=(90, 90, 90))

        p_good = tmp_path / "well_exposed.png"
        p_dark = tmp_path / "crushed_shadows.png"
        good_img.save(p_good, format="PNG")
        dark_img.save(p_dark, format="PNG")

        q_good = compute_image_quality(str(p_good), size=50_000)
        q_dark = compute_image_quality(str(p_dark), size=50_000)
        assert q_dark["quality_score"] < q_good["quality_score"]

    def test_denoised_sharpness_and_clipped_highlight_penalty(self, tmp_path):
        # Clean, well-exposed sharp edge image (0% clipped pixels, contrast = 140)
        clean_img = Image.new("RGB", (256, 256), (200, 200, 200))
        draw_clean = ImageDraw.Draw(clean_img)
        for y in range(0, 256, 16):
            for x in range(0, 256, 16):
                if ((x // 16) + (y // 16)) % 2 == 0:
                    draw_clean.rectangle([x, y, x + 15, y + 15], fill=(60, 60, 60))

        # Blurred version of the same scene
        blurred_img = clean_img.filter(ImageFilter.GaussianBlur(radius=5))

        # Overexposed / blown-out version (> 40% pixels clipped at 255, same edge contrast = 140)
        blown_img = Image.new("RGB", (256, 256), (255, 255, 255))
        draw_blown = ImageDraw.Draw(blown_img)
        for y in range(0, 256, 16):
            for x in range(0, 256, 16):
                if ((x // 16) + (y // 16)) % 2 == 0:
                    draw_blown.rectangle([x, y, x + 15, y + 15], fill=(115, 115, 115))

        p_clean = tmp_path / "clean_exposed.png"
        p_blur = tmp_path / "clean_blurred.png"
        p_blown = tmp_path / "blown_highlights.png"
        clean_img.save(p_clean, format="PNG")
        blurred_img.save(p_blur, format="PNG")
        blown_img.save(p_blown, format="PNG")

        # Pass identical size so file-size differences do not confound the highlight penalty
        q_clean = compute_image_quality(str(p_clean), size=50_000)
        q_blur = compute_image_quality(str(p_blur), size=50_000)
        q_blown = compute_image_quality(str(p_blown), size=50_000)

        # Denoised sharpness: clean sharp edges beat blurred version
        assert q_clean["sharpness"] > q_blur["sharpness"]
        assert q_clean["quality_score"] > q_blur["quality_score"]
        # Clipped highlight penalty (>40% at 255): blown-out image gets penalized
        assert q_blown["quality_score"] < q_clean["quality_score"]

    def test_compute_image_quality_corrupt_and_missing(self, synthetic_images_dir, tmp_path):
        corrupt_res = compute_image_quality(str(synthetic_images_dir["corrupt_jpg"]))
        missing_res = compute_image_quality(str(tmp_path / "missing.jpg"))

        expected_default = {
            "quality_score": 0.0,
            "sharpness": 0.0,
            "has_exif": False,
            "exposure_status": "balanced",
            "horizon_tilt_deg": 0.0,
            "is_tilted_horizon": False,
        }
        assert corrupt_res == expected_default
        assert missing_res == expected_default

    def test_extract_exif_summary_with_and_without_exif(self, synthetic_images_dir, tmp_path):
        # Image WITH synthetic EXIF tags
        exif_jpg = tmp_path / "with_exif.jpg"
        img = Image.new("RGB", (320, 240), (40, 80, 120))
        exif = img.getexif()
        exif[271] = "TestCam"          # Make
        exif[272] = "Model X1"         # Model
        exif[306] = "2026:05:10 12:34:56"  # DateTime
        img.save(exif_jpg, format="JPEG", exif=exif.tobytes())

        summary = extract_exif_summary(str(exif_jpg))
        expected_keys = {
            "path", "camera", "datetime", "exposure", "fnumber",
            "iso", "focal_length", "dimensions", "has_exif",
        }
        assert expected_keys.issubset(summary.keys())
        assert summary["has_exif"] is True
        assert summary["camera"] == "TestCam Model X1"
        assert summary["datetime"] == "2026:05:10 12:34:56"
        assert summary["dimensions"] == [320, 240]

        # Image WITHOUT EXIF
        no_exif = extract_exif_summary(str(synthetic_images_dir["png_high"]))
        assert no_exif["has_exif"] is False
        assert no_exif["camera"] is None
        assert no_exif["dimensions"] == [256, 256]

        # Corrupt & missing files do not crash
        corrupt = extract_exif_summary(str(synthetic_images_dir["corrupt_jpg"]))
        missing = extract_exif_summary(str(tmp_path / "missing.jpg"))
        assert corrupt["has_exif"] is False
        assert missing["has_exif"] is False
        assert missing["dimensions"] is None


class TestMihNumpyMatcher:
    def test_find_similar_pairs_numpy_matches_vptree_100_percent(self):
        rng = random.Random(20260710)
        hashes: list[int] = []
        # Create 5 clusters with small bit perturbations + 80 random hashes
        for _ in range(5):
            base = rng.getrandbits(64)
            hashes.append(base)
            for flips in (0, 2, 4, 7):
                mask = 0
                for bit in rng.sample(range(64), flips):
                    mask |= 1 << bit
                hashes.append(base ^ mask)
        hashes.extend(rng.getrandbits(64) for _ in range(80))

        for threshold in (0, 5, 10):
            got = sorted(find_similar_pairs_numpy(hashes, threshold, chunk_size=17))
            expected = _vptree_connected_components(hashes, threshold)
            assert got == expected

    def test_find_similar_pairs_numpy_cancel_event(self):
        cancel = threading.Event()
        cancel.set()
        hashes = [0x1111, 0x1111, 0x2222, 0x2222]
        assert find_similar_pairs_numpy(hashes, 5, cancel_event=cancel) == []


class TestAIEmbeddingEngineAndScanner:
    def test_ai_embedding_engine_and_grouping(self, synthetic_images_dir, tmp_path):
        engine = AIEmbeddingEngine(models_dir=str(tmp_path / "no_models"))
        _, v_high, res_high = engine.compute_embedding(str(synthetic_images_dir["png_high"]))
        _, v_low, res_low = engine.compute_embedding(str(synthetic_images_dir["png_low"]))
        _, v_dist, _ = engine.compute_embedding(str(synthetic_images_dir["distinct_png"]))
        _, v_corrupt, res_corrupt = engine.compute_embedding(str(synthetic_images_dir["corrupt_jpg"]))

        assert v_high is not None and v_low is not None and v_dist is not None
        assert res_high == (256, 256)
        assert res_low == (128, 128)
        assert v_corrupt is None and res_corrupt is None

        # L2-normalized vectors
        assert abs(float(np.linalg.norm(v_high)) - 1.0) < 1e-4
        sim_same = float(np.dot(v_high, v_low))
        sim_diff = float(np.dot(v_high, v_dist))
        assert sim_same > sim_diff

        groups = find_similar_by_embeddings(np.stack([v_high, v_low, v_dist]), threshold=10)
        assert any({idx for idx, _ in g} == {0, 1} for g in groups)

    def test_scanner_find_similar_images_ai_embedding_mode(self, synthetic_images_dir):
        q: queue.Queue = queue.Queue()
        cancel = threading.Event()
        scanner = DuplicateFinderBackend(
            q,
            cancel,
            scan_mode="similar",
            similarity_threshold=10,
            similar_hash_algo="AI-Embedding",
            compute_device="cpu",
        )
        scanner.find_similar_images([str(synthetic_images_dir["root"])])

        events = []
        while True:
            try:
                events.append(q.get_nowait())
            except queue.Empty:
                break

        terminal = [ev for ev in events if ev[0] == "complete_duplicates"]
        assert len(terminal) == 1
        duplicates, total_wasted, _stats = terminal[0][1]
        assert len(duplicates) >= 1
        assert total_wasted > 0

        target_path = str(synthetic_images_dir["png_high"])
        matching = [ds for ds in duplicates if any(m["path"] == target_path for m in ds["metas"])]
        assert len(matching) == 1
        dup_set = matching[0]

        found_paths = {m["path"] for m in dup_set["metas"]}
        assert str(synthetic_images_dir["png_exact_copy"]) in found_paths
        assert str(synthetic_images_dir["png_low"]) in found_paths
        assert str(synthetic_images_dir["distinct_png"]) not in found_paths

        assert len(dup_set["similarity_scores"]) == len(dup_set["metas"])
        assert all(0.0 <= s <= 100.0 for s in dup_set["similarity_scores"])
        assert all("quality_score" in m and m["quality_score"] > 0.0 for m in dup_set["metas"])

    def test_compute_embeddings_batch_onnx_caching_and_cancel(self, synthetic_images_dir, tmp_path):
        engine = AIEmbeddingEngine(models_dir=str(tmp_path / "no_models"))

        # Inject a mock batched ONNX session to verify batch (B, 3, H, W) inference & HashCache reuse
        batch_shapes: list[tuple[int, ...]] = []

        def _fake_onnx_run(_outputs, feed_dict):
            arr = next(iter(feed_dict.values()))
            batch_shapes.append(tuple(arr.shape))
            # Deterministic 16-dim vector per item derived from mean channel intensity
            b = arr.shape[0]
            out = np.zeros((b, 16), dtype=np.float32)
            for idx in range(b):
                out[idx, 0] = float(np.mean(arr[idx, 0])) + 1.0
                out[idx, 1] = float(np.mean(arr[idx, 1])) + 1.0
                out[idx, 2] = float(np.mean(arr[idx, 2])) + 1.0
            return [out]

        mock_sess = MagicMock()
        mock_sess.run.side_effect = _fake_onnx_run
        engine._session = mock_sess
        engine._input_name = "input"
        engine._input_hw = (64, 64)
        engine._supports_dynamic_batch = True
        engine.backend_name = "onnx:mock_test.onnx"

        paths = [
            synthetic_images_dir["png_high"],
            synthetic_images_dir["png_low"],
            synthetic_images_dir["distinct_png"],
        ]
        items = []
        for p in paths:
            st = os.stat(p)
            items.append({"path": str(p), "size": st.st_size, "mtime_ns": st.st_mtime_ns})

        metas1, vecs1 = engine.compute_embeddings_batch(items, batch_size=8)
        assert len(metas1) == 3
        assert len(vecs1) == 3
        assert batch_shapes == [(3, 3, 64, 64)]
        assert all(abs(float(np.linalg.norm(v)) - 1.0) < 1e-4 for v in vecs1)
        assert all(m.get("resolution") is not None for m in metas1)

        # Second call must hit HashCache and never invoke ONNX session again
        mock_sess.run.reset_mock()
        items_copy = [{"path": it["path"], "size": it["size"], "mtime_ns": it["mtime_ns"]} for it in items]
        metas2, vecs2 = engine.compute_embeddings_batch(items_copy, batch_size=8)
        assert len(metas2) == 3
        assert len(vecs2) == 3
        assert mock_sess.run.call_count == 0

        # Pre-set cancel_event returns empty immediately
        cancel = threading.Event()
        cancel.set()
        assert engine.compute_embeddings_batch(items_copy, cancel_event=cancel) == ([], [])

    def test_list_available_models_resolve_and_onnx_clip_and_mobilenet(self, synthetic_images_dir):
        if not (
            resolve_model_path("mobilenetv2-12.onnx")
            and resolve_model_path("clip-vit-b32-vision-int8.onnx")
        ):
            pytest.skip("Core vision ONNX models (MobileNetV2 / CLIP) not installed")
        models = list_available_models()
        by_name = {m["name"]: m for m in models}
        assert "mobilenetv2-12.onnx" in by_name
        assert "clip-vit-b32-vision-int8.onnx" in by_name

        assert by_name["mobilenetv2-12.onnx"]["preset"] == "imagenet"
        assert by_name["mobilenetv2-12.onnx"]["size_mb"] > 0
        assert isinstance(by_name["mobilenetv2-12.onnx"]["label"], str) and by_name["mobilenetv2-12.onnx"]["label"]

        assert by_name["clip-vit-b32-vision-int8.onnx"]["preset"] == "clip"
        assert by_name["clip-vit-b32-vision-int8.onnx"]["size_mb"] > 0
        assert isinstance(by_name["clip-vit-b32-vision-int8.onnx"]["label"], str) and by_name["clip-vit-b32-vision-int8.onnx"]["label"]

        # resolve_model_path resolves valid models and rejects traversal / invalid names
        mobilenet_path = resolve_model_path("mobilenetv2-12.onnx")
        clip_path = resolve_model_path("clip-vit-b32-vision-int8.onnx")
        assert mobilenet_path is not None and os.path.isfile(mobilenet_path)
        assert clip_path is not None and os.path.isfile(clip_path)
        for bad in ("../evil.onnx", "..\\evil.onnx", "sub/model.onnx", "bad.txt", "missing_model.onnx"):
            assert resolve_model_path(bad) is None

        img_path = str(synthetic_images_dir["png_high"])

        # CLIP ViT-B/32 Vision -> 512-dim L2-normalized vector
        clip_engine = AIEmbeddingEngine(
            model_name="clip-vit-b32-vision-int8.onnx", compute_device="cpu"
        )
        assert clip_engine._preset == "clip"
        assert clip_engine.backend_name == "onnx:clip-vit-b32-vision-int8.onnx"
        _, clip_vec, clip_res = clip_engine.compute_embedding(img_path)
        clip_engine.close()
        assert clip_vec is not None
        assert clip_res == (256, 256)
        assert clip_vec.shape == (512,)
        assert abs(float(np.linalg.norm(clip_vec)) - 1.0) < 1e-4

        # MobileNetV2 -> 1000-dim L2-normalized vector
        mobilenet_engine = AIEmbeddingEngine(
            model_name="mobilenetv2-12.onnx", compute_device="cpu"
        )
        assert mobilenet_engine._preset == "imagenet"
        assert mobilenet_engine.backend_name == "onnx:mobilenetv2-12.onnx"
        _, mobilenet_vec, mobilenet_res = mobilenet_engine.compute_embedding(img_path)
        mobilenet_engine.close()
        assert mobilenet_vec is not None
        assert mobilenet_res == (256, 256)
        assert mobilenet_vec.shape == (1000,)
        assert abs(float(np.linalg.norm(mobilenet_vec)) - 1.0) < 1e-4

    def test_dinov2_single_batch_and_close(self, synthetic_images_dir):
        if not resolve_model_path("dinov2-small-int8.onnx"):
            pytest.skip("DINOv2 ONNX model not installed")
        engine = AIEmbeddingEngine(
            model_name="dinov2-small-int8.onnx", compute_device="cpu"
        )
        try:
            assert engine._preset == "dinov2"
            assert engine.backend_name == "onnx:dinov2-small-int8.onnx"
            assert engine.active_provider == "CPUExecutionProvider"

            # Single embedding -> 384-dim L2-normalized
            img_high = str(synthetic_images_dir["png_high"])
            _, vec, res = engine.compute_embedding(img_high)
            assert vec is not None
            assert res == (256, 256)
            assert vec.shape == (384,)
            assert np.isclose(np.linalg.norm(vec), 1.0, atol=1e-4)

            # Batch embedding on >= 2 images -> 384-dim L2-normalized vectors
            batch_paths = [
                synthetic_images_dir["png_low"],
                synthetic_images_dir["distinct_png"],
            ]
            items = []
            for p in batch_paths:
                st = os.stat(p)
                items.append({"path": str(p), "size": st.st_size, "mtime_ns": st.st_mtime_ns})

            metas, vecs = engine.compute_embeddings_batch(items, batch_size=8)
            assert len(metas) == 2
            assert len(vecs) == 2
            for v in vecs:
                assert v.shape == (384,)
                assert np.isclose(np.linalg.norm(v), 1.0, atol=1e-4)
        finally:
            engine.close()

        assert engine._session is None


class TestImageIOAndExcludePatterns:
    def test_image_io_flags_and_open_image_safe(self, synthetic_images_dir, tmp_path):
        assert isinstance(HEIC_SUPPORTED, bool)
        assert isinstance(RAW_SUPPORTED, bool)
        assert is_heic_path("photo.HEIC") is True
        assert is_heic_path("photo.jpg") is False
        assert is_raw_path("shot.CR2") is True
        assert is_raw_path("shot.dng") is True
        assert is_raw_path("shot.png") is False

        with open_image_safe(str(synthetic_images_dir["png_high"])) as img:
            assert img.size == (256, 256)

        with pytest.raises(Exception):
            with open_image_safe(str(synthetic_images_dir["corrupt_jpg"])):
                pass

        with pytest.raises(OSError):
            with open_image_safe(str(tmp_path / "does_not_exist.png")):
                pass

    def test_scanner_exclude_patterns_skips_folders_and_files(self, tmp_path):
        node_mod = tmp_path / "node_modules"
        backup_dir = tmp_path / "Backup_2025"
        ok_dir = tmp_path / "docs"
        node_mod.mkdir()
        backup_dir.mkdir()
        ok_dir.mkdir()

        payload = b"duplicate bytes for exclude pattern verification" * 40
        keep1 = tmp_path / "keep1.txt"
        keep2 = ok_dir / "keep2.txt"
        skip_nm = node_mod / "dep.txt"
        skip_bak = backup_dir / "old.txt"
        skip_thumbs1 = tmp_path / "Thumbs.db"
        skip_thumbs2 = ok_dir / "thumbs.db"

        for f in (keep1, keep2, skip_nm, skip_bak, skip_thumbs1, skip_thumbs2):
            f.write_bytes(payload)

        q: queue.Queue = queue.Queue()
        scanner = DuplicateFinderBackend(
            q,
            threading.Event(),
            scan_mode="exact",
            exclude_patterns="node_modules, Backup*, Thumbs.db",
        )
        scanner.find_exact_duplicates([str(tmp_path)])

        events = []
        while True:
            try:
                events.append(q.get_nowait())
            except queue.Empty:
                break

        terminal = [ev for ev in events if ev[0] == "complete_duplicates"]
        assert len(terminal) == 1
        duplicates, _wasted, _stats = terminal[0][1]
        assert len(duplicates) == 1
        found = {m["path"] for m in duplicates[0]["metas"]}
        assert found == {str(keep1), str(keep2)}
