import threading
from PIL import Image

from utils.thumbnail_cache import ThumbnailLoader


def _request_sync(loader: ThumbnailLoader, path: str, size=(48, 48), timeout: float = 5.0):
    done = threading.Event()
    result = {}

    def _cb(cb_path, cb_size, img):
        result["path"] = cb_path
        result["size"] = cb_size
        result["image"] = img
        done.set()

    loader.request(path, size, _cb)
    assert done.wait(timeout=timeout), f"Timed out waiting for thumbnail of {path}"
    return result


class TestThumbnailLoader:
    def test_cache_miss_then_hit(self, synthetic_images_dir, monkeypatch):
        loader = ThumbnailLoader(max_cache_items=10, max_workers=2)
        try:
            img_path = str(synthetic_images_dir["png_high"])
            assert loader.get_cached(img_path, (48, 48)) is None

            res1 = _request_sync(loader, img_path, (48, 48))
            assert res1["path"] == img_path
            assert res1["size"] == (48, 48)
            assert isinstance(res1["image"], Image.Image)
            assert res1["image"].width <= 48 and res1["image"].height <= 48

            cached = loader.get_cached(img_path, (48, 48))
            assert cached is res1["image"]

            # Second request must hit cache synchronously without invoking _load_thumbnail
            def _fail_load(*args, **kwargs):
                raise AssertionError("_load_thumbnail should not be called on cache hit")

            monkeypatch.setattr(loader, "_load_thumbnail", _fail_load)
            called_sync = []
            loader.request(img_path, (48, 48), lambda p, s, im: called_sync.append((p, s, im)))
            assert len(called_sync) == 1
            assert called_sync[0][2] is cached
        finally:
            loader.shutdown()

    def test_lru_eviction_at_max_cache_items(self, tmp_path):
        paths = []
        for idx, color in enumerate(((200, 10, 10), (10, 200, 10), (10, 10, 200))):
            p = tmp_path / f"img_{idx}.png"
            Image.new("RGB", (64, 64), color=color).save(p, format="PNG")
            paths.append(str(p))

        loader = ThumbnailLoader(max_cache_items=2, max_workers=2)
        try:
            _request_sync(loader, paths[0], (32, 32))
            _request_sync(loader, paths[1], (32, 32))

            # Touch paths[0] so paths[1] becomes least recently used
            assert loader.get_cached(paths[0], (32, 32)) is not None

            # Loading paths[2] must evict paths[1], keeping paths[0] and paths[2]
            _request_sync(loader, paths[2], (32, 32))
            assert loader.get_cached(paths[0], (32, 32)) is not None
            assert loader.get_cached(paths[2], (32, 32)) is not None
            assert loader.get_cached(paths[1], (32, 32)) is None
        finally:
            loader.shutdown()

    def test_request_deduplication_in_flight(self, synthetic_images_dir, monkeypatch):
        loader = ThumbnailLoader(max_cache_items=10, max_workers=4)
        try:
            img_path = str(synthetic_images_dir["png_high"])
            real_load = loader._load_thumbnail
            load_started = threading.Event()
            allow_finish = threading.Event()
            call_count = 0
            count_lock = threading.Lock()

            def _slow_load(path, size):
                nonlocal call_count
                with count_lock:
                    call_count += 1
                load_started.set()
                allow_finish.wait(timeout=5.0)
                return real_load(path, size)

            monkeypatch.setattr(loader, "_load_thumbnail", _slow_load)

            results = []
            all_done = threading.Event()
            expected_callbacks = 5

            def _cb(p, s, im):
                with count_lock:
                    results.append(im)
                    if len(results) == expected_callbacks:
                        all_done.set()

            loader.request(img_path, (48, 48), _cb)
            assert load_started.wait(timeout=5.0)

            for _ in range(expected_callbacks - 1):
                loader.request(img_path, (48, 48), _cb)

            allow_finish.set()
            assert all_done.wait(timeout=5.0)
            assert call_count == 1
            assert len(results) == expected_callbacks
            assert all(isinstance(im, Image.Image) for im in results)
        finally:
            loader.shutdown()

    def test_corrupt_and_non_image_negative_cache(self, synthetic_images_dir, tmp_path, monkeypatch):
        loader = ThumbnailLoader(max_cache_items=10, max_workers=2)
        try:
            # Non-image file returns None immediately and is negatively cached
            txt_file = tmp_path / "notes.txt"
            txt_file.write_text("hello", encoding="utf-8")
            sync_results = []
            loader.request(str(txt_file), (48, 48), lambda p, s, im: sync_results.append(im))
            assert sync_results == [None]
            assert (str(txt_file), (48, 48)) in loader._cache
            assert loader.get_cached(str(txt_file), (48, 48)) is None

            # Corrupt image loads asynchronously -> None, then negatively cached
            corrupt_path = str(synthetic_images_dir["corrupt_jpg"])
            res = _request_sync(loader, corrupt_path, (48, 48))
            assert res["image"] is None
            assert (corrupt_path, (48, 48)) in loader._cache

            def _fail_load(*args, **kwargs):
                raise AssertionError("_load_thumbnail should not be called for negative-cached corrupt image")

            monkeypatch.setattr(loader, "_load_thumbnail", _fail_load)
            second = []
            loader.request(corrupt_path, (48, 48), lambda p, s, im: second.append(im))
            assert second == [None]
        finally:
            loader.shutdown()

    def test_clear_and_shutdown(self, synthetic_images_dir):
        loader = ThumbnailLoader(max_cache_items=10, max_workers=2)
        img_path = str(synthetic_images_dir["png_high"])

        _request_sync(loader, img_path, (48, 48))
        assert loader.get_cached(img_path, (48, 48)) is not None

        loader.clear()
        assert loader.get_cached(img_path, (48, 48)) is None

        loader.shutdown()
        assert loader._shutdown is True
        assert len(loader._cache) == 0

        # Request after shutdown must be a safe no-op
        invoked = []
        loader.request(img_path, (48, 48), lambda p, s, im: invoked.append(im))
        assert invoked == []
