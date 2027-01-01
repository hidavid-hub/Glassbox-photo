"""Tests for v9.22.0 — Official Linux AppImage Build Script & Release Pipeline."""

from __future__ import annotations

from pathlib import Path
import xml.etree.ElementTree as ET

import build_appimage as ba
from config import APP_NAME, APP_SLUG, APP_VERSION

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_desktop_entry_apprun_and_appdata_xml_valid() -> None:
    desktop = ba.generate_desktop_entry()
    assert "[Desktop Entry]" in desktop
    assert f"Name={APP_NAME}" in desktop
    assert f"X-AppImage-Version={APP_VERSION}" in desktop
    assert "Categories=Graphics;Photography;Viewer;" in desktop
    assert "MimeType=inode/directory;" in desktop

    apprun = ba.generate_apprun_script()
    assert apprun.startswith("#!/bin/sh\n")
    assert 'export GLASSBOX_APPIMAGE="1"' in apprun
    assert f"usr/bin/{APP_SLUG}/{APP_SLUG}" in apprun

    appdata = ba.generate_appdata_xml()
    root = ET.fromstring(appdata)
    assert root.tag == "component"
    assert root.findtext("id") == ba.APP_ID
    assert root.findtext("project_license") == "MIT"
    rel = root.find("releases/release")
    assert rel is not None and rel.attrib.get("version") == APP_VERSION


def test_stage_appdir_and_sha256sums(tmp_path: Path) -> None:
    fake_dist = tmp_path / "dist_in" / APP_SLUG
    fake_dist.mkdir(parents=True)
    (fake_dist / APP_SLUG).write_bytes(b"#!/bin/sh\necho ok\n")
    (fake_dist / "web_ui").mkdir()
    (fake_dist / "web_ui" / "index.html").write_text("<html></html>", encoding="utf-8")

    appdir = tmp_path / f"{APP_SLUG}.AppDir"
    staged = ba.stage_appdir(str(fake_dist), str(appdir))

    assert Path(staged["apprun"]).is_file()
    assert Path(staged["desktop"]).is_file()
    assert Path(staged["appdata"]).is_file()
    assert Path(staged["icon"]).is_file()
    assert (appdir / "usr" / "bin" / APP_SLUG / APP_SLUG).is_file()
    assert (appdir / "usr" / "share" / "applications" / f"{ba.ICON_NAME}.desktop").is_file()
    assert "README.md" in staged["docs"]

    # Checksums helper
    fake_appimage = tmp_path / f"{APP_SLUG}-v{APP_VERSION}-Lite-x86_64.AppImage"
    fake_appimage.write_bytes(b"APPIMAGE_PAYLOAD_TEST")
    sums_file = tmp_path / "SHA256SUMS-linux.txt"
    text = ba.write_sha256sums([str(fake_appimage)], str(sums_file))
    assert fake_appimage.name in text
    assert len(text.split()[0]) == 64


def test_linux_pyinstaller_cmd_and_release_workflow_present() -> None:
    cmd = ba.build_pyinstaller_linux_cmd(models_mode="lite")
    assert "--onedir" in cmd
    assert "backend.thumb_prewarmer" in cmd
    assert "backend.rt_art_adapter" in cmd
    assert "utils.explorer_menu" not in cmd

    release_yml = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "build-linux-appimage:" in release_yml
    assert "build_appimage.py" in release_yml
    assert "GlassBoxPhoto-Linux-AppImage" in release_yml
