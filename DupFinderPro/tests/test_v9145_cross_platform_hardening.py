"""Tests for GlassBox Photo v9.14.5 — Cross-Platform Path & OS Action Hardening."""

from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient
import pytest

from backend import backup_auditor
from config import APP_VERSION
import web_api.server as web_server


def test_backup_auditor_posix_mount_keys_and_device_ids(monkeypatch: pytest.MonkeyPatch):
    """POSIX external mount points produce distinct drive keys even when offline/unmounted."""
    assert backup_auditor.resolve_drive_key("/media/david/USB_A/2026/a.arw") == "mount:/media/david/USB_A"
    assert backup_auditor.resolve_drive_key("/media/david/USB_B/2026/a.arw") == "mount:/media/david/USB_B"
    assert backup_auditor.resolve_drive_key("/run/media/david/SSD1/photos/x.jpg") == "mount:/run/media/david/SSD1"
    assert backup_auditor.resolve_drive_key("/mnt/nas_backup/photos/x.jpg") == "mount:/mnt/nas_backup"
    assert backup_auditor.resolve_drive_key("/Volumes/T7_Shield/photos/x.jpg") == "mount:/Volumes/T7_Shield"
    assert backup_auditor.resolve_drive_key("/home/david/Pictures/a.jpg") == "/"
    assert backup_auditor.resolve_drive_key(r"\\NAS01\Photos\2026\a.arw") == r"\\NAS01\Photos"
    assert backup_auditor.resolve_drive_key(r"\\?\UNC\NAS01\Photos\a.arw") == r"\\NAS01\Photos"

    # Offline POSIX mounts resolve to distinct physical drive IDs
    monkeypatch.setattr(backup_auditor.os, "name", "posix")
    monkeypatch.setattr(backup_auditor, "get_posix_device_id", lambda _p: "")
    id_a = backup_auditor.resolve_physical_drive_id("/media/david/USB_A/2026/a.arw")
    id_b = backup_auditor.resolve_physical_drive_id("/media/david/USB_B/2026/a.arw")
    assert id_a != id_b
    assert id_a == "mount:/media/david/usb_a"
    assert id_b == "mount:/media/david/usb_b"

    # Online POSIX mount prefers st_dev device ID
    monkeypatch.setattr(backup_auditor, "get_posix_device_id", lambda p: "2a" if "USB_A" in p else "2b")
    assert backup_auditor.resolve_physical_drive_id("/media/david/USB_A/2026/a.arw") == "dev:2a"
    assert backup_auditor.resolve_physical_drive_id("/media/david/USB_B/2026/a.arw") == "dev:2b"


def test_api_actions_open_uses_unified_os_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """POST /api/actions/open dispatches through utils.helpers open_path_in_os / reveal_path_in_file_manager."""
    photo_dir = tmp_path / "shoot"
    photo_dir.mkdir()
    photo = photo_dir / "shot & test.jpg"
    photo.write_bytes(b"jpg")

    from backend.library_store import LibraryStore

    store = LibraryStore(db_path=tmp_path / "library.db")
    store.add_root(str(photo_dir))
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    monkeypatch.setattr(web_server.AppContext, "get_library_store", lambda self: store)
    monkeypatch.setattr(web_server, "open_path_in_os", lambda p: (calls.append(("open", p)), True)[1])
    monkeypatch.setattr(web_server, "reveal_path_in_file_manager", lambda p: (calls.append(("reveal", p)), True)[1])

    app = web_server.create_app(initial_folders=[str(photo_dir)])
    with TestClient(app) as client:
        r_file = client.post("/api/actions/open", json={"path": str(photo), "target": "file"})
        assert r_file.status_code == 200
        assert calls[-1][0] == "open"

        r_folder = client.post("/api/actions/open", json={"path": str(photo), "target": "folder"})
        assert r_folder.status_code == 200
        assert calls[-1][0] == "reveal"


def test_v9145_version_and_ci_contracts():
    assert tuple(int(p) for p in APP_VERSION.split(".")[:3]) >= (9, 14, 5)
    ci_txt = (Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "test_v9145_cross_platform_hardening.py" in ci_txt
