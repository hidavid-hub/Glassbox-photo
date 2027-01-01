"""Tests for v9.22.1 — Linux .desktop Launcher & File Manager Integration."""

from __future__ import annotations

from pathlib import Path
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

from utils.linux_desktop import (
    THUNAR_ACTION_UID,
    get_linux_desktop_status,
    install_linux_desktop_integration,
    resolve_launch_command,
    uninstall_linux_desktop_integration,
)
from web_api import server as srv


def test_linux_desktop_install_idempotent_and_uninstall(tmp_path: Path) -> None:
    fake_home = tmp_path / "home_user"
    fake_home.mkdir()

    # Pre-seed an existing Thunar custom action to verify non-destructive merge
    thunar_uca = fake_home / ".config" / "Thunar" / "uca.xml"
    thunar_uca.parent.mkdir(parents=True)
    thunar_uca.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<actions><action><unique-id>custom-terminal</unique-id><name>Open Terminal</name></action></actions>\n",
        encoding="utf-8",
    )

    st0 = get_linux_desktop_status(home_dir=str(fake_home))
    assert st0["enabled"] is False
    assert st0["dolphin_installed"] is False
    assert st0["nautilus_installed"] is False
    assert st0["thunar_installed"] is False

    res = install_linux_desktop_integration(
        home_dir=str(fake_home),
        exec_cmd="/opt/GlassBoxPhoto.AppImage",
    )
    assert res["ok"] is True
    assert res["desktop_installed"] is True
    assert res["dolphin_installed"] is True
    assert res["nautilus_installed"] is True
    assert res["thunar_installed"] is True

    # Verify contents & preserved existing Thunar action
    desktop_txt = Path(res["paths"]["desktop"]).read_text(encoding="utf-8")
    assert "Exec=/opt/GlassBoxPhoto.AppImage %F" in desktop_txt
    dolphin_txt = Path(res["paths"]["dolphin"]).read_text(encoding="utf-8")
    assert "[Desktop Action openInGlassBox]" in dolphin_txt
    nautilus_txt = Path(res["paths"]["nautilus"]).read_text(encoding="utf-8")
    assert "NAUTILUS_SCRIPT_SELECTED_FILE_PATHS" in nautilus_txt

    # Re-installing must stay idempotent (still exactly 2 actions in Thunar uca.xml)
    install_linux_desktop_integration(
        home_dir=str(fake_home),
        exec_cmd="/opt/GlassBoxPhoto.AppImage",
    )
    root = ET.parse(str(thunar_uca)).getroot()
    uids = [a.findtext("unique-id") for a in root.findall("action")]
    assert uids.count("custom-terminal") == 1
    assert uids.count(THUNAR_ACTION_UID) == 1

    # Uninstall removes GlassBox files & Thunar entry while preserving user's custom action
    unres = uninstall_linux_desktop_integration(home_dir=str(fake_home))
    assert unres["ok"] is True
    assert unres["desktop_installed"] is False
    assert unres["dolphin_installed"] is False
    assert unres["nautilus_installed"] is False
    assert unres["thunar_installed"] is False
    root_after = ET.parse(str(thunar_uca)).getroot()
    assert [a.findtext("unique-id") for a in root_after.findall("action")] == ["custom-terminal"]


def test_resolve_launch_command_prefers_appimage_env(monkeypatch, tmp_path: Path) -> None:
    fake_ai = tmp_path / "GlassBoxPhoto.AppImage"
    fake_ai.write_bytes(b"ELF")
    monkeypatch.setenv("APPIMAGE", str(fake_ai))
    cmd = resolve_launch_command()
    assert "GlassBoxPhoto.AppImage" in cmd


def test_api_linux_desktop_status_endpoint() -> None:
    app = srv.create_app()
    client = TestClient(app)
    resp = client.get("/api/settings/linux-desktop")
    assert resp.status_code == 200
    body = resp.json()
    assert "supported" in body
    assert "desktop_installed" in body
    assert "dolphin_installed" in body
    assert "nautilus_installed" in body
    assert "thunar_installed" in body
    app.state.ctx.shutdown()
