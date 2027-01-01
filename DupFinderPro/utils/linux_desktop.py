"""Linux Desktop Launcher (.desktop) & File Manager Integration (v9.22.1).

Installs and uninstalls user-local (rootless) integration for:
- Freedesktop Application Launcher (`~/.local/share/applications/glassbox-photo.desktop`)
- KDE Dolphin Service Menu (`~/.local/share/kio/servicemenus/glassbox-photo.desktop`)
- GNOME Nautilus Script (`~/.local/share/nautilus/scripts/Open in GlassBox Photo`)
- XFCE Thunar Custom Action (`~/.config/Thunar/uca.xml`, idempotent XML merge)

Invariants:
- Strictly user-scoped (never touches `/usr/share` or requires `sudo`).
- 100% pure Python stdlib; fully unit-testable on Windows & Linux via `home_dir`.
"""

from __future__ import annotations

import os
import shlex
import stat
import sys
from typing import Any, Optional
import xml.etree.ElementTree as ET

from config import APP_NAME, APP_SLUG, APP_VERSION

DESKTOP_FILENAME = "glassbox-photo.desktop"
NAUTILUS_SCRIPT_NAME = "Open in GlassBox Photo"
THUNAR_ACTION_UID = "glassbox-photo-open"
ICON_NAME = "glassbox-photo"


def is_linux_desktop_supported() -> bool:
    return sys.platform.startswith("linux")


def resolve_launch_command() -> str:
    """Resolves the shell-safe command to launch GlassBox Photo on Linux."""
    appimage = str(os.environ.get("APPIMAGE") or "").strip()
    if appimage and os.path.isfile(appimage):
        return shlex.quote(os.path.abspath(appimage))
    main_py = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main.py"))
    return f"{shlex.quote(sys.executable)} {shlex.quote(main_py)}"


def _paths_for_home(home_dir: Optional[str] = None) -> dict[str, str]:
    home = os.path.abspath(os.path.expanduser(home_dir or "~"))
    xdg_data = os.path.join(home, ".local", "share")
    xdg_config = os.path.join(home, ".config")
    return {
        "desktop": os.path.join(xdg_data, "applications", DESKTOP_FILENAME),
        "dolphin": os.path.join(xdg_data, "kio", "servicemenus", DESKTOP_FILENAME),
        "nautilus": os.path.join(xdg_data, "nautilus", "scripts", NAUTILUS_SCRIPT_NAME),
        "thunar_uca": os.path.join(xdg_config, "Thunar", "uca.xml"),
    }


def build_desktop_launcher_text(exec_cmd: str) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        f"Comment=100% Local Read-Only Photo Archive, AI Culling & Integrity Suite (v{APP_VERSION})\n"
        f"Exec={exec_cmd} %F\n"
        f"Icon={ICON_NAME}\n"
        "Terminal=false\n"
        "Categories=Graphics;Photography;Viewer;\n"
        "MimeType=inode/directory;image/jpeg;image/png;image/webp;image/x-adobe-dng;\n"
        f"StartupWMClass={APP_SLUG}\n"
    )


def build_dolphin_servicemenu_text(exec_cmd: str) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Service\n"
        "MimeType=inode/directory;image/*;\n"
        "Actions=openInGlassBox;\n"
        "X-KDE-Priority=TopLevel\n"
        "\n"
        "[Desktop Action openInGlassBox]\n"
        f"Name=Open in {APP_NAME}\n"
        f"Icon={ICON_NAME}\n"
        f"Exec={exec_cmd} %F\n"
    )


def build_nautilus_script_text(exec_cmd: str) -> str:
    return (
        "#!/bin/sh\n"
        "set -e\n"
        'if [ -n "${NAUTILUS_SCRIPT_SELECTED_FILE_PATHS:-}" ]; then\n'
        '  IFS="\n"\n'
        '  set -- ${NAUTILUS_SCRIPT_SELECTED_FILE_PATHS}\n'
        "fi\n"
        f'exec {exec_cmd} "$@"\n'
    )


def _upsert_thunar_action(uca_path: str, exec_cmd: str) -> bool:
    """Idempotently adds or updates GlassBox Photo custom action in Thunar `uca.xml`."""
    os.makedirs(os.path.dirname(uca_path), exist_ok=True)
    root: ET.Element
    if os.path.isfile(uca_path):
        try:
            tree = ET.parse(uca_path)  # nosec B314 - local user config file
            root = tree.getroot()
            if root.tag != "actions":
                root = ET.Element("actions")
        except ET.ParseError:
            root = ET.Element("actions")
    else:
        root = ET.Element("actions")

    existing = None
    for act in root.findall("action"):
        if (act.findtext("unique-id") or "").strip() == THUNAR_ACTION_UID:
            existing = act
            break

    if existing is None:
        existing = ET.SubElement(root, "action")
    else:
        existing.clear()

    def _add(tag: str, text: Optional[str] = None) -> None:
        el = ET.SubElement(existing, tag)
        if text is not None:
            el.text = text

    _add("icon", ICON_NAME)
    _add("name", f"Open in {APP_NAME}")
    _add("unique-id", THUNAR_ACTION_UID)
    _add("command", f"{exec_cmd} %F")
    _add("description", "Inspect & cull photos in GlassBox Photo (read-only)")
    _add("patterns", "*")
    _add("directories")
    _add("image-files")

    xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with open(uca_path, "wb") as fh:
        fh.write(xml_bytes + b"\n")
    return True


def _remove_thunar_action(uca_path: str) -> bool:
    if not os.path.isfile(uca_path):
        return False
    try:
        tree = ET.parse(uca_path)  # nosec B314 - local user config file
        root = tree.getroot()
    except ET.ParseError:
        return False
    removed = False
    for act in list(root.findall("action")):
        if (act.findtext("unique-id") or "").strip() == THUNAR_ACTION_UID:
            root.remove(act)
            removed = True
    if removed:
        xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        with open(uca_path, "wb") as fh:
            fh.write(xml_bytes + b"\n")
    return removed


def _has_thunar_action(uca_path: str) -> bool:
    if not os.path.isfile(uca_path):
        return False
    try:
        tree = ET.parse(uca_path)  # nosec B314 - local user config file
        root = tree.getroot()
    except ET.ParseError:
        return False
    return any(
        (act.findtext("unique-id") or "").strip() == THUNAR_ACTION_UID
        for act in root.findall("action")
    )


def get_linux_desktop_status(*, home_dir: Optional[str] = None) -> dict[str, Any]:
    paths = _paths_for_home(home_dir)
    desktop_ok = os.path.isfile(paths["desktop"])
    dolphin_ok = os.path.isfile(paths["dolphin"])
    nautilus_ok = os.path.isfile(paths["nautilus"])
    thunar_ok = _has_thunar_action(paths["thunar_uca"])
    return {
        "supported": is_linux_desktop_supported(),
        "enabled": desktop_ok,
        "desktop_installed": desktop_ok,
        "dolphin_installed": dolphin_ok,
        "nautilus_installed": nautilus_ok,
        "thunar_installed": thunar_ok,
        "paths": paths,
    }


def install_linux_desktop_integration(
    *,
    home_dir: Optional[str] = None,
    exec_cmd: Optional[str] = None,
    include_file_managers: bool = True,
) -> dict[str, Any]:
    cmd = str(exec_cmd or resolve_launch_command()).strip()
    paths = _paths_for_home(home_dir)

    # 1. Freedesktop .desktop launcher
    os.makedirs(os.path.dirname(paths["desktop"]), exist_ok=True)
    with open(paths["desktop"], "w", encoding="utf-8", newline="\n") as fh:
        fh.write(build_desktop_launcher_text(cmd))

    if include_file_managers:
        # 2. KDE Dolphin service menu
        os.makedirs(os.path.dirname(paths["dolphin"]), exist_ok=True)
        with open(paths["dolphin"], "w", encoding="utf-8", newline="\n") as fh:
            fh.write(build_dolphin_servicemenu_text(cmd))

        # 3. GNOME Nautilus script
        os.makedirs(os.path.dirname(paths["nautilus"]), exist_ok=True)
        with open(paths["nautilus"], "w", encoding="utf-8", newline="\n") as fh:
            fh.write(build_nautilus_script_text(cmd))
        try:
            os.chmod(
                paths["nautilus"],
                os.stat(paths["nautilus"]).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH,
            )
        except OSError:
            pass

        # 4. XFCE Thunar custom action
        _upsert_thunar_action(paths["thunar_uca"], cmd)

    return {"ok": True, **get_linux_desktop_status(home_dir=home_dir)}


def uninstall_linux_desktop_integration(*, home_dir: Optional[str] = None) -> dict[str, Any]:
    paths = _paths_for_home(home_dir)
    for key in ("desktop", "dolphin", "nautilus"):
        p = paths[key]
        if os.path.isfile(p):
            try:
                os.remove(p)
            except OSError:
                pass
    _remove_thunar_action(paths["thunar_uca"])
    return {"ok": True, **get_linux_desktop_status(home_dir=home_dir)}
