"""Tests for DupFinder Pro Phase 1 — Opt-In Library Auto-Sync Folder Watcher."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from backend.folder_watcher import LibraryFolderWatcher
from web_api import server as web_server


def test_library_folder_watcher_detects_new_jpg_skips_offline_and_stops(tmp_path):
    online_dir = tmp_path / "online_photos"
    online_dir.mkdir()
    offline_dir = tmp_path / "offline_drive"
    offline_dir.mkdir()

    # Pre-existing files before watcher starts
    (online_dir / "IMG_001.jpg").write_bytes(b"\xff\xd8\xff\xe0initial")
    (offline_dir / "OFF_001.jpg").write_bytes(b"\xff\xd8\xff\xe0offline")

    roots = [
        {"id": 1, "path": str(online_dir), "is_offline": 0},
        {"id": 2, "path": str(offline_dir), "is_offline": 1},
    ]

    triggered = threading.Event()
    call_count = 0

    def _on_change() -> None:
        nonlocal call_count
        call_count += 1
        triggered.set()

    watcher = LibraryFolderWatcher(
        get_roots=lambda: list(roots),
        on_change_callback=_on_change,
        interval_sec=1,
    )

    # Off by default before start()
    st0 = watcher.get_status()
    assert st0["enabled"] is False
    assert st0["running"] is False

    try:
        st_started = watcher.start(interval_sec=1)
        assert st_started["enabled"] is True
        assert st_started["running"] is True
        assert st_started["interval_sec"] == 1

        # Creating a file inside an is_offline=1 root must NOT trigger callback
        (offline_dir / "OFF_NEW.jpg").write_bytes(b"\xff\xd8\xff\xe0ignored")
        assert watcher.check_once() is False
        assert call_count == 0
        assert not triggered.is_set()

        # Creating a new .jpg inside an online watched root MUST trigger callback
        (online_dir / "IMG_002.jpg").write_bytes(b"\xff\xd8\xff\xe0new_photo")
        assert triggered.wait(timeout=3.0), "Watcher did not detect newly created .jpg file"
        assert call_count >= 1

        st_after = watcher.get_status()
        assert st_after["changes_detected"] >= 1
        assert st_after["last_triggered_at"] > 0.0
    finally:
        st_stopped = watcher.stop()

    assert st_stopped["enabled"] is False
    assert st_stopped["running"] is False
    # Give background thread a brief moment and confirm it stays stopped
    time.sleep(0.05)
    assert watcher.get_status()["running"] is False


def test_library_watcher_api_status_and_toggle(tmp_path, monkeypatch):
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

    app = web_server.create_app()
    with TestClient(app) as client:
        # Capabilities report folder_watcher: True
        r_caps = client.get("/api/capabilities")
        assert r_caps.status_code == 200
        assert r_caps.json().get("folder_watcher") is True

        # Default status: off by default
        r_st0 = client.get("/api/library/watcher/status")
        assert r_st0.status_code == 200
        st0 = r_st0.json()
        assert st0["enabled"] is False
        assert st0["running"] is False

        # Enable watcher
        r_on = client.post(
            "/api/library/watcher/toggle",
            json={"enabled": True, "interval_sec": 5},
        )
        assert r_on.status_code == 200
        st_on = r_on.json()
        assert st_on["enabled"] is True
        assert st_on["running"] is True
        assert st_on["interval_sec"] == 5

        # Disable watcher
        r_off = client.post(
            "/api/library/watcher/toggle",
            json={"enabled": False},
        )
        assert r_off.status_code == 200
        st_off = r_off.json()
        assert st_off["enabled"] is False
        assert st_off["running"] is False
