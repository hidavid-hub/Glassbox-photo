import importlib

import pytest


CORE_MODULES = [
    "config",
    "main_v7",
    "backend.hashing_utils",
    "backend.vptree",
    "backend.mih_matcher",
    "backend.quality_utils",
    "backend.ai_embeddings",
    "backend.video_utils",
    "backend.audio_utils",
    "backend.scanner",
    "backend.commands",
    "utils.helpers",
    "utils.image_io",
    "utils.thumbnail_cache",
    "utils.report_generator",
    "utils.explorer_menu",
    "web_api.server",
]


@pytest.mark.parametrize("module_name", CORE_MODULES)
def test_module_imports_cleanly(module_name):
    """Ensure all v7.4 core backend, utils, API, and launcher modules import cleanly."""
    mod = importlib.import_module(module_name)
    assert mod is not None
