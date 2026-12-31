"""v9.14.8: Memory bounds, idempotent FastAPI lifespan shutdown, and WAL checkpoint tests."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.library_store import LibraryStore
from web_api.server import create_app


class _DummyStoppable:
    def __init__(self) -> None:
        self.stop_calls = 0

    def stop(self) -> None:
        self.stop_calls += 1


def test_lifespan_shutdown_is_idempotent_cancels_all_jobs_and_checkpoints_wal(
    tmp_path: Path,
) -> None:
    """Exiting FastAPI lifespan must cancel all jobs, stop services, clear RAM caches, and checkpoint WAL once."""
    app = create_app()
    ctx = app.state.ctx

    dummy_watcher = _DummyStoppable()
    dummy_mobile = _DummyStoppable()
    ctx._folder_watcher = dummy_watcher
    ctx._mobile_companion = dummy_mobile

    store = LibraryStore(tmp_path / "library.db")
    wal_modes: list[str] = []
    orig_ckpt = store.checkpoint_wal

    def _spy_ckpt(mode: str = "PASSIVE") -> tuple[int, int, int]:
        wal_modes.append(mode)
        return orig_ckpt(mode)

    store.checkpoint_wal = _spy_ckpt  # type: ignore[method-assign]
    ctx._library_store = store

    # Populate RAM caches before shutdown
    ctx.put_thumb_bytes(("demo", 1, 2, 160), b"x" * 2048)
    ctx.put_preview_bytes(("demo", 1, 2, 1200, "jpg"), b"y" * 4096)
    ctx.put_survey_tile_cached(("demo", 1, 2, 480), b"z" * 1024)
    assert ctx._thumb_bytes_total > 0
    assert ctx._preview_bytes_total > 0
    assert ctx._survey_tile_cache_bytes > 0

    with TestClient(app) as client:
        res = client.get("/api/settings")
        assert res.status_code == 200

    # Lifespan exit triggered ctx.shutdown(); calling again must be a no-op
    ctx.shutdown()

    assert ctx.is_closing() is True
    assert dummy_watcher.stop_calls == 1
    assert dummy_mobile.stop_calls == 1
    assert wal_modes == ["PASSIVE"]

    # All background cancel events must be set
    assert ctx.cancel_event.is_set()
    assert ctx._library_sync_cancel.is_set()
    assert ctx._ocr_cancel.is_set()
    assert ctx._video_index_cancel.is_set()
    assert ctx._integrity_cancel.is_set()
    assert ctx._vlm_job_cancel.is_set()
    assert ctx._backup_sync_cancel.is_set()
    assert ctx._ingest_cancel.is_set()

    # All RAM caches must be flushed to 0 bytes
    assert ctx._thumb_bytes_total == 0
    assert ctx._preview_bytes_total == 0
    assert ctx._survey_tile_cache_bytes == 0
    assert ctx._avatar_cache_bytes == 0


def test_ram_preview_and_tile_caches_enforce_strict_byte_ceilings() -> None:
    """Thumb, preview, and survey tile RAM caches must never exceed their configured byte ceilings."""
    app = create_app()
    ctx = app.state.ctx
    try:
        ctx._thumb_bytes_max_bytes = 10_000
        ctx._preview_bytes_max_bytes = 12_000
        ctx._survey_tile_cache_max_bytes = 8_000

        for i in range(40):
            ctx.put_thumb_bytes((f"p{i}", 1, 1, 160), b"a" * 1500)
            ctx.put_preview_bytes((f"p{i}", 1, 1, 1200, "jpg"), b"b" * 2500)
            ctx.put_survey_tile_cached((f"p{i}", 1, 1, 480), b"c" * 2000)

            assert ctx._thumb_bytes_total <= ctx._thumb_bytes_max_bytes
            assert ctx._preview_bytes_total <= ctx._preview_bytes_max_bytes
            assert ctx._survey_tile_cache_bytes <= ctx._survey_tile_cache_max_bytes
    finally:
        ctx.shutdown()
