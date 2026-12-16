"""Windows Explorer context menu integration using HKCU (no admin privileges required)."""

import logging
import os
import sys
from typing import Any, Optional

from config import APP_NAME, APP_SLUG, BASE_DIR, RESOURCE_DIR

if os.name == "nt":
    import winreg  # type: ignore
else:  # pragma: no cover - non-Windows platforms
    winreg = None  # type: ignore

logger = logging.getLogger(__name__)

_MENU_LABEL = f"Scan with {APP_NAME}"
_REVERSE_MENU_LABEL = f"Find Similar Images with {APP_NAME}"
_DIR_SHELL_KEY = rf"Software\Classes\Directory\shell\{APP_SLUG}"
_BG_SHELL_KEY = rf"Software\Classes\Directory\Background\shell\{APP_SLUG}"
_IMAGE_SHELL_KEY = rf"Software\Classes\SystemFileAssociations\image\shell\{APP_SLUG}Reverse"
_LEGACY_SHELL_KEYS = (
    r"Software\Classes\Directory\shell\DupFinderPro",
    r"Software\Classes\Directory\Background\shell\DupFinderPro",
    r"Software\Classes\SystemFileAssociations\image\shell\DupFinderProReverse",
)


def is_explorer_menu_supported() -> bool:
    """Returns True on Windows where HKCU registry integration is available."""
    return os.name == "nt" and winreg is not None


def _build_command(placeholder: str = "%1") -> str:
    """Builds the Explorer shell command string for frozen or script execution."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --folder "{placeholder}"'
    main_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "main.py",
    )
    return f'"{sys.executable}" "{main_path}" --folder "{placeholder}"'


def _build_reverse_command(placeholder: str = "%1") -> str:
    """Builds the Explorer shell command string for single-image reverse search."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --reverse-image "{placeholder}"'
    main_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "main.py",
    )
    return f'"{sys.executable}" "{main_path}" --reverse-image "{placeholder}"'


def _find_icon_path() -> Optional[str]:
    """Returns the absolute path to glassbox_photo.ico (or legacy Pic.ico) if available."""
    for base in (RESOURCE_DIR, BASE_DIR):
        for fname in ("glassbox_photo.ico", "Pic.ico"):
            candidate = os.path.join(base, fname)
            if os.path.isfile(candidate):
                return candidate
    return None


def _delete_key_if_exists(subkey: str) -> None:
    if winreg is None:
        return
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
    except FileNotFoundError:
        pass


def is_explorer_menu_enabled() -> bool:
    """Returns True if the GlassBox Photo HKCU Explorer context menu entry is registered."""
    if not is_explorer_menu_supported():
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            f"{_DIR_SHELL_KEY}\\command",
            0,
            winreg.KEY_READ,
        ) as key:
            val, _ = winreg.QueryValueEx(key, "")
            return bool(val)
    except OSError:
        return False


def set_explorer_menu_enabled(enabled: bool) -> dict[str, Any]:
    """Enables or disables the HKCU Windows Explorer context menu entries."""
    if not is_explorer_menu_supported():
        return {"supported": False, "enabled": False, "command": None}

    if enabled:
        dir_command = _build_command("%1")
        bg_command = _build_command("%V")
        reverse_command = _build_reverse_command("%1")
        icon_path = _find_icon_path()
        try:
            entries = (
                (_DIR_SHELL_KEY, _MENU_LABEL, dir_command),
                (_BG_SHELL_KEY, _MENU_LABEL, bg_command),
                (_IMAGE_SHELL_KEY, _REVERSE_MENU_LABEL, reverse_command),
            )
            for base_key, label, cmd in entries:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base_key) as key:
                    winreg.SetValueEx(key, "", 0, winreg.REG_SZ, label)
                    if icon_path:
                        winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, icon_path)
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, f"{base_key}\\command") as cmd_key:
                    winreg.SetValueEx(cmd_key, "", 0, winreg.REG_SZ, cmd)
            # Remove any stale legacy DupFinderPro context menu entries
            for legacy_key in _LEGACY_SHELL_KEYS:
                _delete_key_if_exists(f"{legacy_key}\\command")
                _delete_key_if_exists(legacy_key)
            return {
                "supported": True,
                "enabled": True,
                "command": dir_command,
                "reverse_command": reverse_command,
            }
        except OSError as e:
            logger.error("Failed to enable Explorer context menu: %s", e)
            return {
                "supported": True,
                "enabled": is_explorer_menu_enabled(),
                "command": None,
            }

    try:
        for base_key in (_DIR_SHELL_KEY, _BG_SHELL_KEY, _IMAGE_SHELL_KEY, *_LEGACY_SHELL_KEYS):
            _delete_key_if_exists(f"{base_key}\\command")
            _delete_key_if_exists(base_key)
    except OSError as e:
        logger.error("Failed to disable Explorer context menu: %s", e)
    return {
        "supported": True,
        "enabled": is_explorer_menu_enabled(),
        "command": None,
    }
