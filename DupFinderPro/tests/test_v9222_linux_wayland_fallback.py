"""Tests for v9.22.2 — Wayland/X11 PyWebView & Browser-Fallback Hardening."""

from __future__ import annotations

import main as app_main


def test_detect_linux_display_env_wayland_x11_headless_and_appimage() -> None:
    wl = app_main.detect_linux_display_env(
        {"WAYLAND_DISPLAY": "wayland-0", "XDG_SESSION_TYPE": "wayland", "APPIMAGE": "/opt/gb.AppImage"}
    )
    assert wl["is_wayland"] is True
    assert wl["is_headless"] is False
    assert wl["is_appimage"] is True
    assert wl["session_type"] == "wayland"

    x11 = app_main.detect_linux_display_env({"DISPLAY": ":0"})
    assert x11["is_x11"] is True
    assert x11["is_wayland"] is False
    assert x11["is_headless"] is False
    assert x11["session_type"] == "x11"

    headless = app_main.detect_linux_display_env({})
    assert headless["is_headless"] is True
    assert headless["session_type"] == "headless"

    flatpak = app_main.detect_linux_display_env({"DISPLAY": ":0", "FLATPAK_ID": "io.github.GlassBoxPhoto"})
    assert flatpak["is_flatpak"] is True


def test_configure_linux_webview_env_sets_dmabuf_guard_without_overwriting_user_choice() -> None:
    env_wl = {"WAYLAND_DISPLAY": "wayland-0"}
    applied = app_main.configure_linux_webview_env(env_wl)
    assert applied == {"WEBKIT_DISABLE_DMABUF_RENDERER": "1"}
    assert env_wl["WEBKIT_DISABLE_DMABUF_RENDERER"] == "1"

    # Respect explicit user override
    env_custom = {"WAYLAND_DISPLAY": "wayland-0", "WEBKIT_DISABLE_DMABUF_RENDERER": "0"}
    applied2 = app_main.configure_linux_webview_env(env_custom)
    assert applied2 == {}
    assert env_custom["WEBKIT_DISABLE_DMABUF_RENDERER"] == "0"

    # Plain X11 without AppImage does not touch WebKit env
    env_x11 = {"DISPLAY": ":0"}
    assert app_main.configure_linux_webview_env(env_x11) == {}
