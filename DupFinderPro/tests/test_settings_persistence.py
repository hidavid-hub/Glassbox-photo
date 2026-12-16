"""Tests for persistent UI & workflow settings across FastAPI app restarts."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.library_store import LibraryStore
from web_api import server as web_server


def _isolate_app_env(tmp_path: Path, monkeypatch) -> LibraryStore:
    store = LibraryStore(db_path=tmp_path / "library.db")
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    monkeypatch.setattr(web_server.AppContext, "get_library_store", lambda self: store)
    return store


def test_ui_and_workflow_settings_persist_across_restart(tmp_path: Path, monkeypatch) -> None:
    _isolate_app_env(tmp_path, monkeypatch)

    desired = {
        "library_ai_search": True,
        "library_auto_watch": True,
        "library_include_offline": False,
        "library_show_all": True,
        "library_show_edited": True,
        "library_sort": "quality_desc",
        "library_inspector_collapsed": True,
        "session_show_all": True,
        "last_workspace": "library",
    }

    app1 = web_server.create_app()
    with TestClient(app1) as client1:
        r_init = client1.get("/api/settings")
        assert r_init.status_code == 200

        r_patch = client1.patch("/api/settings", json=desired)
        assert r_patch.status_code == 200, r_patch.text
        patched = r_patch.json()
        for key, expected_val in desired.items():
            assert patched.get(key) == expected_val, f"PATCH response mismatch for {key}: {patched.get(key)!r}"

    # Create a brand new FastAPI app instance backed by the same settings.json
    app2 = web_server.create_app()
    with TestClient(app2) as client2:
        r_after = client2.get("/api/settings")
        assert r_after.status_code == 200
        persisted = r_after.json()
        for key, expected_val in desired.items():
            assert persisted.get(key) == expected_val, f"Persisted setting mismatch for {key}: {persisted.get(key)!r}"

        # Flip values back and confirm those updates persist too
        flipped = {
            "library_ai_search": False,
            "library_auto_watch": False,
            "library_include_offline": True,
            "library_show_all": False,
            "library_show_edited": False,
            "library_sort": "date_desc",
            "library_inspector_collapsed": False,
            "session_show_all": False,
            "last_workspace": "session",
        }
        r_patch2 = client2.patch("/api/settings", json=flipped)
        assert r_patch2.status_code == 200, r_patch2.text

    app3 = web_server.create_app()
    with TestClient(app3) as client3:
        persisted2 = client3.get("/api/settings").json()
        for key, expected_val in flipped.items():
            assert persisted2.get(key) == expected_val, f"Re-persisted mismatch for {key}: {persisted2.get(key)!r}"


def test_library_watch_endpoint_updates_library_auto_watch_setting(tmp_path: Path, monkeypatch) -> None:
    _isolate_app_env(tmp_path, monkeypatch)

    app1 = web_server.create_app()
    with TestClient(app1) as client1:
        r_on = client1.post("/api/library/watcher/toggle", json={"enabled": True})
        assert r_on.status_code == 200, r_on.text
        s_on = client1.get("/api/settings").json()
        assert s_on.get("library_auto_watch") is True

    # Confirm library_auto_watch=True persisted across restart
    app2 = web_server.create_app()
    with TestClient(app2) as client2:
        assert client2.get("/api/settings").json().get("library_auto_watch") is True

        r_off = client2.post("/api/library/watcher/toggle", json={"enabled": False})
        assert r_off.status_code == 200, r_off.text
        assert client2.get("/api/settings").json().get("library_auto_watch") is False

    # Confirm library_auto_watch=False persisted across restart
    app3 = web_server.create_app()
    with TestClient(app3) as client3:
        assert client3.get("/api/settings").json().get("library_auto_watch") is False
