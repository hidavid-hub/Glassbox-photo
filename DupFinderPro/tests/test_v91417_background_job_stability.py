"""v9.14.17: Background write-job coordination & race-condition guard tests."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from web_api.server import create_app


def test_background_write_jobs_prevent_conflicting_overlap(tmp_path: Path) -> None:
    """Library Sync, SD-Card Ingest, and Watcher Auto-Sync must reject overlapping conflicting write jobs with 409."""
    app = create_app()
    ctx = app.state.ctx
    client = TestClient(app)

    src_dir = tmp_path / "card"
    dst_dir = tmp_path / "dest"
    src_dir.mkdir()
    dst_dir.mkdir()

    # 1) When SD-Card Ingest is running:
    #    - Library Sync returns 409 Conflict
    #    - Folder Watcher auto-sync cleanly skips (returns False)
    with ctx._ingest_lock:
        ctx._ingest_state["running"] = True
    try:
        assert "SD-Card Ingest" in ctx.get_active_write_jobs()
        assert ctx.trigger_library_sync_if_idle() is False
        r_sync = client.post("/api/library/sync", json={})
        assert r_sync.status_code == 409
        assert "SD-Card Ingest" in r_sync.json()["detail"]
    finally:
        with ctx._ingest_lock:
            ctx._ingest_state["running"] = False

    # 2) When Library Sync is running:
    #    - SD-Card Ingest returns 409 Conflict
    with ctx._library_sync_lock:
        ctx._library_sync_status["running"] = True
    try:
        assert "Library Sync" in ctx.get_active_write_jobs()
        r_ing = client.post(
            "/api/ingest/run",
            json={
                "source_dir": str(src_dir),
                "dest_root": str(dst_dir),
                "sync": True,
            },
        )
        assert r_ing.status_code == 409
        assert "Library Sync" in r_ing.json()["detail"]
    finally:
        with ctx._library_sync_lock:
            ctx._library_sync_status["running"] = False

    # 3) When 3-2-1 Backup Sync is running:
    #    - Both Library Sync and SD-Card Ingest return 409 Conflict
    with ctx._backup_sync_lock:
        ctx._backup_sync_status["running"] = True
    try:
        assert "3-2-1 Backup Sync" in ctx.get_active_write_jobs()
        assert client.post("/api/library/sync", json={}).status_code == 409
        assert (
            client.post(
                "/api/ingest/run",
                json={"source_dir": str(src_dir), "dest_root": str(dst_dir), "sync": True},
            ).status_code
            == 409
        )
    finally:
        with ctx._backup_sync_lock:
            ctx._backup_sync_status["running"] = False

    assert ctx.get_active_write_jobs() == []
