"""v9.8.1+ — Server-side persistence of Knockout Survey / VLM Compare winner markers.

Background: the desktop app starts its local server on a random free port each launch,
so the WebView origin changes and browser localStorage does not survive restarts.
Markers are therefore stored in library.db (`survey_marks`) and served via /api/survey/marks.
"""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.library_store import LibraryStore


def _client(tmp_path: Path, monkeypatch, store: LibraryStore) -> TestClient:
    import web_api.server as srv

    monkeypatch.setattr(srv, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(srv, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(srv, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    return TestClient(app)


def test_store_replace_get_clear_roundtrip(tmp_path: Path):
    store = LibraryStore(db_path=tmp_path / "lib.db")
    assert store.get_survey_marks() == {"winners": [], "losers": []}

    counts = store.replace_survey_marks(
        [r"C:\Photos\a.jpg", r"C:\Photos\b.jpg", r"C:\Photos\a.jpg", "", None],
        [r"C:\Photos\c.jpg", r"C:\Photos\b.jpg"],  # b is also a winner -> winner wins
    )
    assert counts == {"winners": 2, "losers": 1}
    marks = store.get_survey_marks()
    assert marks["winners"] == [r"C:\Photos\a.jpg", r"C:\Photos\b.jpg"]
    assert marks["losers"] == [r"C:\Photos\c.jpg"]

    # Replace is a full overwrite (unmarking works)
    store.replace_survey_marks([r"C:\Photos\c.jpg"], [])
    assert store.get_survey_marks() == {"winners": [r"C:\Photos\c.jpg"], "losers": []}

    assert store.clear_survey_marks() == 1
    assert store.get_survey_marks() == {"winners": [], "losers": []}


def test_marks_survive_new_store_instance(tmp_path: Path):
    """Simulates an app restart: a fresh LibraryStore on the same db file sees the marks."""
    db = tmp_path / "lib.db"
    LibraryStore(db_path=db).replace_survey_marks([r"D:\Shoot\winner.ARW"], [r"D:\Shoot\loser.ARW"])
    reopened = LibraryStore(db_path=db).get_survey_marks()
    assert reopened == {"winners": [r"D:\Shoot\winner.ARW"], "losers": [r"D:\Shoot\loser.ARW"]}


def test_api_put_get_delete(tmp_path: Path, monkeypatch):
    store = LibraryStore(db_path=tmp_path / "lib.db")
    client = _client(tmp_path, monkeypatch, store)

    r0 = client.get("/api/survey/marks")
    assert r0.status_code == 200
    assert r0.json() == {"ok": True, "winners": [], "losers": []}

    r_put = client.put(
        "/api/survey/marks",
        json={"winners": [r"C:\x\w1.jpg", r"C:\x\w2.jpg"], "losers": [r"C:\x\l1.jpg"]},
    )
    assert r_put.status_code == 200
    assert r_put.json() == {"ok": True, "winners": 2, "losers": 1}

    r_get = client.get("/api/survey/marks").json()
    assert r_get["winners"] == [r"C:\x\w1.jpg", r"C:\x\w2.jpg"]
    assert r_get["losers"] == [r"C:\x\l1.jpg"]

    r_del = client.delete("/api/survey/marks")
    assert r_del.status_code == 200
    assert r_del.json()["removed"] == 3
    assert client.get("/api/survey/marks").json()["winners"] == []


def test_api_rejects_cross_origin_writes(tmp_path: Path, monkeypatch):
    store = LibraryStore(db_path=tmp_path / "lib.db")
    client = _client(tmp_path, monkeypatch, store)
    r = client.put(
        "/api/survey/marks",
        json={"winners": [r"C:\evil.jpg"], "losers": []},
        headers={"Origin": "https://evil.example.com"},
    )
    assert r.status_code == 403
    assert store.get_survey_marks()["winners"] == []


def test_frontend_uses_server_marks():
    web_ui = Path(__file__).resolve().parent.parent / "web_ui"
    app_js = (web_ui / "app.js").read_text(encoding="utf-8")
    survey_js = (web_ui / "survey.js").read_text(encoding="utf-8")
    assert "hydrateSurveyOutcomesFromServer" in app_js
    assert '"/api/survey/marks", { method: "PUT"' in app_js
    assert '"/api/survey/marks", { method: "DELETE" }' in app_js
    assert '"/api/survey/marks", { method: "PUT"' in survey_js
