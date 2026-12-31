"""v9.14.19: SSE subscriber cap, overflow drop-oldest, and frontend sleep/wake reconnect tests."""

from __future__ import annotations

from pathlib import Path

from web_api.server import create_app

WEB_UI_DIR = Path(__file__).resolve().parent.parent / "web_ui"


def test_sse_subscriber_pool_enforces_cap_and_evicts_oldest_with_shutdown() -> None:
    """AppContext must cap SSE subscribers, signal shutdown to evicted queues, and survive full-queue bursts."""
    app = create_app()
    ctx = app.state.ctx
    try:
        cap = ctx._MAX_SSE_SUBSCRIBERS
        queues = [ctx.subscribe_sse() for _ in range(cap + 5)]
        assert len(ctx._sse_subscribers) == cap

        # First 5 oldest queues must have received a shutdown signal
        for old_q in queues[:5]:
            ev_type, _ = old_q.get_nowait()
            assert ev_type == "shutdown"

        # Flooding broadcast beyond queue maxsize (256) must drop oldest without raising
        active_q = queues[-1]
        for i in range(300):
            ctx.broadcast("progress", {"i": i})
        assert active_q.qsize() == 256

        # Unsubscribe cleans up cleanly
        ctx.unsubscribe_sse(active_q)
        assert active_q not in ctx._sse_subscribers
    finally:
        ctx.shutdown()


def test_app_js_sse_reconnect_handles_closed_state_and_wake_events() -> None:
    """app.js must recover closed EventSource connections with backoff and on visibilitychange/online."""
    src = (WEB_UI_DIR / "app.js").read_text(encoding="utf-8")
    assert "function scheduleSSEReconnect()" in src
    assert "function bindSSELifecycleListeners()" in src
    assert "eventSource.readyState === EventSource.CLOSED" in src
    assert 'document.addEventListener("visibilitychange", recover)' in src
    assert 'window.addEventListener("online", recover)' in src
