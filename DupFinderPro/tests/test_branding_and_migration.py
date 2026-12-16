"""Unit tests for GlassBox Photo rebranding and ~/.DupFinderPro -> ~/.GlassBoxPhoto migration."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from backend.xmp_writer import (
    merge_tags_into_xmp_bytes,
    parse_xmp_tags_from_bytes,
    read_xmp_metadata,
    write_xmp_metadata,
)
from utils import explorer_menu


def test_branding_constants_and_preserved_plugin_dir() -> None:
    assert config.APP_NAME == "GlassBox Photo"
    assert config.APP_SLUG == "GlassBoxPhoto"
    assert isinstance(config.APP_VERSION, str) and len(config.APP_VERSION.split(".")) == 3
    assert config.LIGHTROOM_PLUGIN_DIR.endswith(
        os.path.join("lightroom_plugin", "DupFinderPro.lrplugin")
    )
    assert config.LEGACY_APP_DIR.endswith(".DupFinderPro")


def test_resolve_app_dir_fresh_install(tmp_path: Path) -> None:
    resolved = config.resolve_app_dir(str(tmp_path))
    assert resolved == os.path.join(str(tmp_path), ".GlassBoxPhoto")


def test_resolve_app_dir_migrates_legacy_dir_and_preserves_settings(tmp_path: Path) -> None:
    legacy_dir = tmp_path / ".DupFinderPro"
    legacy_dir.mkdir()
    settings_payload = {"theme": "dark", "similarity_threshold": 7}
    (legacy_dir / "settings.json").write_text(json.dumps(settings_payload), encoding="utf-8")

    resolved = config.resolve_app_dir(str(tmp_path))
    expected_new = tmp_path / ".GlassBoxPhoto"

    assert resolved == str(expected_new)
    assert expected_new.is_dir()
    assert not legacy_dir.exists()
    preserved = json.loads((expected_new / "settings.json").read_text(encoding="utf-8"))
    assert preserved == settings_payload


def test_resolve_app_dir_falls_back_gracefully_on_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy_dir = tmp_path / ".DupFinderPro"
    legacy_dir.mkdir()
    (legacy_dir / "settings.json").write_text('{"theme": "light"}', encoding="utf-8")

    def _raise_perm(_src: str, _dst: str) -> None:
        raise PermissionError("File locked by another process")

    monkeypatch.setattr(config.os, "rename", _raise_perm)

    resolved = config.resolve_app_dir(str(tmp_path))
    assert resolved == str(legacy_dir)
    assert (legacy_dir / "settings.json").is_file()


def test_resolve_app_dir_prefers_new_dir_when_both_exist(tmp_path: Path) -> None:
    legacy_dir = tmp_path / ".DupFinderPro"
    new_dir = tmp_path / ".GlassBoxPhoto"
    legacy_dir.mkdir()
    new_dir.mkdir()
    (legacy_dir / "settings.json").write_text('{"origin": "legacy"}', encoding="utf-8")
    (new_dir / "settings.json").write_text('{"origin": "new"}', encoding="utf-8")

    resolved = config.resolve_app_dir(str(tmp_path))
    assert resolved == str(new_dir)
    assert json.loads((new_dir / "settings.json").read_text(encoding="utf-8")) == {"origin": "new"}
    assert legacy_dir.is_dir()


def test_explorer_menu_labels_and_legacy_keys() -> None:
    assert explorer_menu._MENU_LABEL == "Scan with GlassBox Photo"
    assert explorer_menu._REVERSE_MENU_LABEL == "Find Similar Images with GlassBox Photo"
    assert explorer_menu._DIR_SHELL_KEY.endswith(r"\GlassBoxPhoto")
    assert explorer_menu._BG_SHELL_KEY.endswith(r"\GlassBoxPhoto")
    assert explorer_menu._IMAGE_SHELL_KEY.endswith(r"\GlassBoxPhotoReverse")
    assert r"Software\Classes\Directory\shell\DupFinderPro" in explorer_menu._LEGACY_SHELL_KEYS


def test_xmp_writer_uses_glassbox_creator_and_reads_legacy_dupfinder_sidecars(tmp_path: Path) -> None:
    # Fresh XMP sidecar gets GlassBox Photo xmptk & CreatorTool
    fresh_bytes = merge_tags_into_xmp_bytes(None, ["dupfinder|ai|scene|mountain"])
    fresh_text = fresh_bytes.decode("utf-8")
    assert "GlassBox Photo" in fresh_text
    assert "CreatorTool" in fresh_text
    assert "dupfinder|ai|scene|mountain" in parse_xmp_tags_from_bytes(fresh_bytes)

    # Legacy DupFinder Pro sidecar remains 100% readable
    legacy_img = tmp_path / "legacy.jpg"
    legacy_img.write_bytes(b"\xff\xd8\xff\xd9")
    legacy_xmp = tmp_path / "legacy.jpg.xmp"
    legacy_xmp.write_text(
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="DupFinder Pro">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
        'xmp:Rating="4" xmp:Label="Green" xmp:CreatorTool="DupFinder Pro 9.11.0" />\n'
        ' </rdf:RDF>\n'
        '</x:xmpmeta>\n'
        '<?xpacket end="w"?>\n',
        encoding="utf-8",
    )
    meta = read_xmp_metadata(str(legacy_img))
    assert meta["rating"] == 4
    assert meta["label"] == "Green"

    # Updating legacy sidecar preserves existing metadata cleanly
    res = write_xmp_metadata(str(legacy_img), rating=5)
    assert res["rating"] == 5
    assert read_xmp_metadata(str(legacy_img))["rating"] == 5
