import os
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

import backend.hashing_utils as hashing_utils
from backend.hashing_utils import HashCache


@pytest.fixture(autouse=True)
def isolated_hash_cache(tmp_path, monkeypatch):
    """Ensure every test uses an isolated SQLite HashCache inside tmp_path."""
    cache = HashCache(str(tmp_path / "test_hash_cache.db"))
    monkeypatch.setattr(hashing_utils, "_default_cache", cache)
    yield cache
    cache.close()
    monkeypatch.setattr(hashing_utils, "_default_cache", None)


@pytest.fixture(autouse=True)
def isolated_catalog_export_files(tmp_path, monkeypatch):
    """Redirect all catalog export files to tmp_path so tests never touch ~/.DupFinderPro/."""
    import backend.catalog_bridge as catalog_mod
    import backend.lightroom_bridge as lr_mod
    import config as config_mod
    import web_api.server as server_mod

    lr_rejects = str(tmp_path / "autouse_lightroom_rejects.json")
    dt_rejects = str(tmp_path / "autouse_darktable_rejects.json")
    cat_actions = str(tmp_path / "autouse_catalog_actions.json")

    for mod in (config_mod, lr_mod, catalog_mod, server_mod):
        if hasattr(mod, "LIGHTROOM_REJECTS_FILE"):
            monkeypatch.setattr(mod, "LIGHTROOM_REJECTS_FILE", lr_rejects)
    for mod in (config_mod, catalog_mod, server_mod):
        if hasattr(mod, "DARKTABLE_REJECTS_FILE"):
            monkeypatch.setattr(mod, "DARKTABLE_REJECTS_FILE", dt_rejects)
        if hasattr(mod, "CATALOG_ACTIONS_FILE"):
            monkeypatch.setattr(mod, "CATALOG_ACTIONS_FILE", cat_actions)


@pytest.fixture(autouse=True)
def isolated_library_store_dir(tmp_path, monkeypatch):
    """Redirect LibraryStore's default APP_DIR to tmp_path so tests never touch ~/.DupFinderPro/library.db."""
    import backend.library_store as lib_store_mod

    monkeypatch.setattr(lib_store_mod, "APP_DIR", str(tmp_path / "autouse_library"))


@pytest.fixture(autouse=True)
def isolated_app_state_files(tmp_path, monkeypatch):
    """Redirect SETTINGS_FILE, PEOPLE_DB, and LAST_SESSION_FILE to tmp_path so tests never collide with a live desktop app."""
    import config as config_mod
    import web_api.server as server_mod

    settings_file = str(tmp_path / "autouse_settings.json")
    people_db = str(tmp_path / "autouse_people.db")
    last_session_file = str(tmp_path / "autouse_last_session.json")

    for mod in (config_mod, server_mod):
        if hasattr(mod, "SETTINGS_FILE"):
            monkeypatch.setattr(mod, "SETTINGS_FILE", settings_file)
        if hasattr(mod, "PEOPLE_DB"):
            monkeypatch.setattr(mod, "PEOPLE_DB", people_db)
        if hasattr(mod, "LAST_SESSION_FILE"):
            monkeypatch.setattr(mod, "LAST_SESSION_FILE", last_session_file)


def _create_patterned_image(width: int, height: int, variant: str = "checker") -> Image.Image:
    """Creates a high-contrast patterned RGB image suitable for perceptual hashing."""
    img = Image.new("RGB", (width, height), color=(240, 240, 240))
    draw = ImageDraw.Draw(img)

    if variant == "checker":
        # Asymmetric geometric pattern so dHash/pHash/aHash/wHash produce distinctive hashes
        draw.rectangle([0, 0, width // 2, height // 2], fill=(20, 40, 180))
        draw.rectangle([width // 2, height // 2, width, height], fill=(200, 30, 30))
        draw.ellipse([width // 4, height // 8, width * 3 // 4, height * 5 // 8], fill=(30, 170, 60))
        draw.line([0, height, width, 0], fill=(10, 10, 10), width=max(2, width // 25))
    elif variant == "stripes":
        for i in range(0, width, max(4, width // 8)):
            color = (15, 15, 15) if (i // max(4, width // 8)) % 2 == 0 else (245, 210, 40)
            draw.rectangle([i, 0, i + max(2, width // 16), height], fill=color)
        draw.polygon(
            [(width // 2, 0), (width, height // 2), (width // 2, height), (0, height // 2)],
            fill=(180, 20, 160),
        )
    else:
        for y in range(height):
            val = int(255 * y / max(1, height - 1))
            draw.line([(0, y), (width, y)], fill=(val, 255 - val, (val // 2) % 256))

    return img


@pytest.fixture
def synthetic_images_dir(tmp_path: Path) -> dict:
    """
    Creates a multi-format synthetic image dataset in tmp_path:
    - PNG, JPEG, BMP of the same visual pattern (and an exact PNG copy)
    - Lower-resolution variant of the same pattern
    - Distinct visual pattern image
    - Corrupt image file and 0-byte image file
    """
    img_dir = tmp_path / "synthetic_images"
    img_dir.mkdir()

    base_img = _create_patterned_image(256, 256, variant="checker")
    small_img = base_img.resize((128, 128), Image.Resampling.LANCZOS)
    distinct_img = _create_patterned_image(256, 256, variant="stripes")

    png_high = img_dir / "pattern_high.png"
    png_exact_copy = img_dir / "pattern_high_copy.png"
    jpg_high = img_dir / "pattern_high.jpg"
    bmp_high = img_dir / "pattern_high.bmp"
    png_low = img_dir / "pattern_low.png"
    distinct_png = img_dir / "distinct.png"
    corrupt_jpg = img_dir / "corrupt.jpg"
    empty_png = img_dir / "empty.png"

    base_img.save(png_high, format="PNG")
    png_exact_copy.write_bytes(png_high.read_bytes())
    base_img.save(jpg_high, format="JPEG", quality=95)
    base_img.save(bmp_high, format="BMP")
    small_img.save(png_low, format="PNG")
    distinct_img.save(distinct_png, format="PNG")
    corrupt_jpg.write_bytes(b"\xff\xd8\xffNOT_A_VALID_JPEG_STREAM_1234567890")
    empty_png.write_bytes(b"")

    return {
        "root": img_dir,
        "png_high": png_high,
        "png_exact_copy": png_exact_copy,
        "jpg_high": jpg_high,
        "bmp_high": bmp_high,
        "png_low": png_low,
        "distinct_png": distinct_png,
        "corrupt_jpg": corrupt_jpg,
        "empty_png": empty_png,
    }


@pytest.fixture(scope="session")
def test_images_dir() -> Path:
    """Read-only fixture pointing to DupFinderPro/Test_Images for smoke tests."""
    path = Path(__file__).resolve().parent.parent / "Test_Images"
    if not path.is_dir() or not any(path.iterdir()):
        pytest.skip("Read-only Test_Images fixture directory is unavailable or empty")
    return path


@pytest.fixture
def sample_duplicates() -> list[dict]:
    """Reusable duplicate sets with metadata, resolutions, and similarity scores."""
    return [
        {
            "size": 5000,
            "metas": [
                {
                    "path": os.path.join("C:", os.sep, "short.jpg"),
                    "size": 5000,
                    "mtime": 1000.0,
                    "resolution": (1920, 1080),
                },
                {
                    "path": os.path.join("C:", os.sep, "very", "long", "nested", "path", "copy.jpg"),
                    "size": 8000,
                    "mtime": 2000.0,
                    "resolution": (800, 600),
                },
                {
                    "path": os.path.join("C:", os.sep, "med", "mid.jpg"),
                    "size": 3000,
                    "mtime": 1500.0,
                    "resolution": (3840, 2160),
                },
            ],
            "similarity_scores": [100.0, 95.3, 89.1],
        }
    ]
