"""v9.14.23: Mobile/Tablet Couch-Culling stability (infinite scroll, preload ring, overscroll, wake reconnect)."""

from __future__ import annotations

from pathlib import Path

WEB_UI_DIR = Path(__file__).resolve().parent.parent / "web_ui"


def test_mobile_couch_culling_infinite_scroll_preload_and_wake_reconnect() -> None:
    """mobile.js and mobile.css must support infinite scroll, 3-slot preload ring, scroll-sync, and wake reconnect."""
    js = (WEB_UI_DIR / "mobile.js").read_text(encoding="utf-8")
    css = (WEB_UI_DIR / "mobile.css").read_text(encoding="utf-8")

    # 1) Infinite scroll via IntersectionObserver + Loupe end-of-page auto-fetch
    assert "new IntersectionObserver(" in js
    assert 'rootMargin: "320px 0px"' in js
    assert "state.loupeIndex >= state.items.length - 4" in js

    # 2) Bounded 3-slot preload ring (n+1, n+2, n-1)
    assert "for (const offset of [1, 2, -1])" in js
    assert "state._preloadedUrls" in js

    # 3) Grid scroll-sync on Loupe close
    assert 'tile.scrollIntoView({ block: "nearest", behavior: "auto" })' in js

    # 4) Standby / Wi-Fi reconnect hooks
    assert "function checkConnectionOnWake()" in js
    assert 'document.addEventListener("visibilitychange", checkConnectionOnWake)' in js
    assert 'window.addEventListener("online", checkConnectionOnWake)' in js

    # 5) Overscroll containment against accidental pull-to-refresh
    assert "overscroll-behavior-y: contain;" in css
    assert "overscroll-behavior: none;" in css
