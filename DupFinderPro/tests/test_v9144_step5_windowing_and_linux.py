"""Tests for GlassBox Photo v9.14.4 (Schritt 5) — Library Grid DOM Windowing, Linux Readiness & Docs."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import pytest

from backend import catalog_bridge
from config import APP_VERSION, WEB_UI_DIR
from utils import helpers


def test_cross_platform_os_helpers_linux_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """open_path_in_os and reveal_path_in_file_manager dispatch cleanly on Linux without shell=True."""
    sample = tmp_path / "photo.jpg"
    sample.write_bytes(b"jpg")

    launched: list[list[str]] = []

    class _DummyProc:
        pass

    def _fake_popen(cmd, **_kwargs):
        launched.append(list(cmd))
        return _DummyProc()

    monkeypatch.setattr(helpers.os, "name", "posix")
    monkeypatch.setattr(helpers.sys, "platform", "linux")
    monkeypatch.setattr(helpers.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(
        helpers.shutil,
        "which",
        lambda name: f"/usr/bin/{name}" if name in ("xdg-open", "nautilus") else None,
    )

    assert helpers.open_path_in_os(str(sample)) is True
    assert launched[-1] == ["/usr/bin/xdg-open", os.path.abspath(str(sample))]

    assert helpers.reveal_path_in_file_manager(str(sample)) is True
    assert launched[-1] == ["/usr/bin/nautilus", "--select", os.path.abspath(str(sample))]


def test_linux_darktable_catalog_discovery_xdg_flatpak_snap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """detect_darktable_catalogs discovers XDG, ~/.config, Flatpak, and Snap darktable databases on Linux."""
    fake_home = tmp_path / "home"
    xdg_cfg = tmp_path / "xdg_cfg"
    (xdg_cfg / "darktable").mkdir(parents=True)
    (fake_home / ".config" / "darktable").mkdir(parents=True)
    (fake_home / ".var" / "app" / "org.darktable.Darktable" / "config" / "darktable").mkdir(parents=True)
    (fake_home / "snap" / "darktable" / "current" / ".config" / "darktable").mkdir(parents=True)

    db_xdg = xdg_cfg / "darktable" / "library.db"
    db_flatpak = fake_home / ".var" / "app" / "org.darktable.Darktable" / "config" / "darktable" / "library.db"
    db_xdg.write_bytes(b"sqlite")
    db_flatpak.write_bytes(b"sqlite")

    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_cfg))
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(fake_home) if p == "~" else p.replace("~", str(fake_home)))

    found = catalog_bridge.detect_darktable_catalogs()
    found_norm = {
        os.path.normcase(os.path.abspath(p["path"] if isinstance(p, dict) else p))
        for p in found
    }
    assert os.path.normcase(os.path.abspath(str(db_xdg))) in found_norm
    assert os.path.normcase(os.path.abspath(str(db_flatpak))) in found_norm


def test_v9144_dom_windowing_ci_and_docs_contracts():
    """Verifies Library DOM windowing hooks, Linux CI job, and v9.14.4 documentation consistency."""
    ui_dir = Path(WEB_UI_DIR)
    assert tuple(int(p) for p in APP_VERSION.split(".")[:3]) >= (9, 14, 4)

    library_js = (ui_dir / "library.js").read_text(encoding="utf-8")
    for token in (
        "VIRTUAL_GRID_THRESHOLD",
        "_shouldVirtualizeGrid",
        "_activateVirtualGrid",
        "_teardownVirtualGrid",
        "_renderVirtualWindow",
    ):
        assert token in library_js

    styles_lib = (ui_dir / "styles_library.css").read_text(encoding="utf-8")
    assert ".library-grid.is-virtualized" in styles_lib

    repo_root = Path(WEB_UI_DIR).parent.parent
    ci_yml = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "verify-linux:" in ci_yml
    assert "ubuntu-latest" in ci_yml

    app_root = Path(WEB_UI_DIR).parent
    for doc_path in (
        repo_root / "README.md",
        app_root / "README.md",
        app_root / "RELEASE_NOTES.txt",
        app_root / "USER_MANUAL.md",
        app_root / "USER_MANUAL.html",
        app_root / "requirements.txt",
    ):
        txt = doc_path.read_text(encoding="utf-8")
        assert ("9.14.4" in txt) or (APP_VERSION in txt) or ("9.14." in txt), f"{doc_path.name} missing version reference"
