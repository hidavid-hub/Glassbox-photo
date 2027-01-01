"""GlassBox Photo — Full Linux Platform Helpers (v9.31.0+).

Provides native, zero-external-dependency Linux integrations with strict
`shell=False` security:
1. Native Wayland/X11 folder & file pickers via `kdialog` (KDE) / `zenity` (GNOME/XFCE)
2. Removable USB / SD-card mount discovery (`/run/media`, `/media`, `/mnt`)
3. Persistent filesystem Volume UUID resolution (`/proc/mounts` + `/dev/disk/by-uuid`
   with `os.stat(path).st_dev` fallback) for 3-2-1 Backup Auditor & Offline Drive Tracking
4. User-level Desktop Integration (`~/.local/share/applications/glassbox-photo.desktop`,
   Dolphin ServiceMenu, and Nautilus context script)
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
import subprocess  # nosec B404 - strictly shell=False native Linux desktop tools
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

logger = logging.getLogger(__name__)

_DIALOG_TIMEOUT_SEC = 300.0


def _prefers_kde(env: Optional[dict[str, str]] = None) -> bool:
    e = env if env is not None else os.environ
    desktop = str(e.get("XDG_CURRENT_DESKTOP") or e.get("DESKTOP_SESSION") or "").lower()
    return "kde" in desktop or "plasma" in desktop


def pick_linux_directory(
    title: str = "Select Folder",
    initial_dir: Optional[str] = None,
    *,
    env: Optional[dict[str, str]] = None,
) -> Optional[str]:
    """Open a native Linux folder picker (`kdialog` or `zenity`).

    Returns:
        - Selected folder path string if user picked a folder
        - `""` (empty string) if user cancelled
        - `None` if neither `kdialog` nor `zenity` is installed (caller may fall back to tkinter)
    """
    kdialog = shutil.which("kdialog")
    zenity = shutil.which("zenity")
    order = (
        [("kdialog", kdialog), ("zenity", zenity)]
        if _prefers_kde(env)
        else [("zenity", zenity), ("kdialog", kdialog)]
    )
    start = str(initial_dir or os.path.expanduser("~"))
    for tool_name, tool_path in order:
        if not tool_path:
            continue
        if tool_name == "kdialog":
            cmd = [tool_path, "--getexistingdirectory", start, "--title", str(title)]
        else:
            cmd = [
                tool_path,
                "--file-selection",
                "--directory",
                f"--title={title}",
                f"--filename={start.rstrip('/')}/",
            ]
        try:
            proc = subprocess.run(  # nosec B603 - allowlisted system dialog binary, shell=False
                cmd,
                capture_output=True,
                text=True,
                timeout=_DIALOG_TIMEOUT_SEC,
                shell=False,
                check=False,
            )
            if proc.returncode == 0:
                chosen = (proc.stdout or "").strip()
                return chosen
            return ""
        except Exception as exc:
            logger.debug("Linux folder dialog (%s) failed: %s", tool_name, exc)
            continue
    return None


def pick_linux_file(
    title: str = "Select File",
    initial_dir: Optional[str] = None,
    file_patterns: Sequence[str] = (),
    *,
    env: Optional[dict[str, str]] = None,
) -> Optional[str]:
    """Open a native Linux file picker (`kdialog` or `zenity`)."""
    kdialog = shutil.which("kdialog")
    zenity = shutil.which("zenity")
    order = (
        [("kdialog", kdialog), ("zenity", zenity)]
        if _prefers_kde(env)
        else [("zenity", zenity), ("kdialog", kdialog)]
    )
    start = str(initial_dir or os.path.expanduser("~"))
    patterns = [str(p).strip() for p in file_patterns if str(p).strip()]
    for tool_name, tool_path in order:
        if not tool_path:
            continue
        if tool_name == "kdialog":
            cmd = [tool_path, "--getopenfilename", start]
            if patterns:
                cmd.append(" ".join(patterns))
            cmd.extend(["--title", str(title)])
        else:
            cmd = [
                tool_path,
                "--file-selection",
                f"--title={title}",
                f"--filename={start.rstrip('/')}/",
            ]
            if patterns:
                cmd.append(f"--file-filter=Supported | {' '.join(patterns)}")
        try:
            proc = subprocess.run(  # nosec B603 - allowlisted system dialog binary, shell=False
                cmd,
                capture_output=True,
                text=True,
                timeout=_DIALOG_TIMEOUT_SEC,
                shell=False,
                check=False,
            )
            if proc.returncode == 0:
                return (proc.stdout or "").strip()
            return ""
        except Exception as exc:
            logger.debug("Linux file dialog (%s) failed: %s", tool_name, exc)
            continue
    return None


def detect_linux_removable_drives(
    *,
    mount_roots: Optional[Sequence[str | Path]] = None,
    username: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Detect mounted USB drives and SD cards on Linux (`/run/media`, `/media`, `/mnt`)."""
    user = str(username or os.environ.get("USER") or os.environ.get("LOGNAME") or "").strip()
    if mount_roots is None:
        candidates: list[Path] = []
        if user:
            candidates.append(Path("/run/media") / user)
            candidates.append(Path("/media") / user)
        candidates.extend([Path("/media"), Path("/mnt")])
    else:
        candidates = [Path(r) for r in mount_roots]

    seen_real: set[str] = set()
    drives: list[dict[str, Any]] = []
    for base in candidates:
        if not base.is_dir():
            continue
        try:
            entries = sorted(base.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir():
                continue
            # Skip user-container directory itself when scanning /media
            if user and base == Path("/media") and entry.name == user:
                continue
            try:
                real = str(entry.resolve())
            except OSError:
                continue
            if real in seen_real:
                continue
            seen_real.add(real)

            dcim_path = ""
            for dcim_name in ("DCIM", "dcim", "PRIVATE"):
                cand = entry / dcim_name
                if cand.is_dir():
                    dcim_path = str(cand)
                    break

            free_bytes = 0
            total_bytes = 0
            try:
                usage = shutil.disk_usage(real)
                free_bytes = int(usage.free)
                total_bytes = int(usage.total)
            except OSError:
                pass

            drives.append(
                {
                    "drive": real,
                    "label": entry.name,
                    "dcim_path": dcim_path or real,
                    "has_dcim": bool(dcim_path),
                    "free_bytes": free_bytes,
                    "total_bytes": total_bytes,
                    "platform": "linux",
                }
            )
    drives.sort(key=lambda d: (not d["has_dcim"], str(d["label"]).lower()))
    return drives


def get_linux_volume_id(
    path: str | Path,
    *,
    proc_mounts_path: str | Path = "/proc/mounts",
    by_uuid_dir: str | Path = "/dev/disk/by-uuid",
) -> str:
    """Resolve a stable volume identifier for a Linux path (UUID when available, else st_dev)."""
    try:
        target = str(Path(path).resolve())
    except OSError:
        target = os.path.abspath(str(path))

    # 1. Match longest mountpoint in /proc/mounts to find backing block device
    best_dev = ""
    best_mp_len = -1
    mounts_file = Path(proc_mounts_path)
    if mounts_file.is_file():
        try:
            for line in mounts_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split()
                if len(parts) < 2:
                    continue
                dev = parts[0]
                mp = parts[1].replace("\\040", " ")
                if target == mp or target.startswith(mp.rstrip("/") + "/") or mp == "/":
                    if len(mp) > best_mp_len:
                        best_mp_len = len(mp)
                        best_dev = dev
        except OSError:
            pass

    # 2. Resolve backing device -> /dev/disk/by-uuid/<UUID>
    uuid_dir = Path(by_uuid_dir)
    if best_dev and uuid_dir.is_dir():
        try:
            dev_real = os.path.realpath(best_dev)
            for item in uuid_dir.iterdir():
                try:
                    if os.path.realpath(str(item)) == dev_real:
                        return f"LINUX-UUID-{item.name}"
                except OSError:
                    continue
        except OSError:
            pass

    # 3. Fallback: kernel device number st_dev
    try:
        st = os.stat(target)
        return f"LINUX-DEV-{st.st_dev:x}"
    except OSError:
        return ""


def get_linux_desktop_entry_status(home_dir: Optional[str | Path] = None) -> dict[str, Any]:
    """Check whether Linux .desktop launcher, Dolphin ServiceMenu, and Nautilus script are installed."""
    home = Path(home_dir) if home_dir is not None else Path.home()
    desktop_file = home / ".local" / "share" / "applications" / "glassbox-photo.desktop"
    dolphin_file = home / ".local" / "share" / "kio" / "servicemenus" / "glassbox-photo.desktop"
    nautilus_file = home / ".local" / "share" / "nautilus" / "scripts" / "Scan with GlassBox Photo"
    return {
        "installed": desktop_file.is_file(),
        "desktop_file": str(desktop_file),
        "dolphin_menu": dolphin_file.is_file(),
        "nautilus_script": nautilus_file.is_file(),
    }


def install_linux_desktop_entry(
    exec_command: Optional[str] = None,
    *,
    icon_path: Optional[str] = None,
    home_dir: Optional[str | Path] = None,
) -> dict[str, Any]:
    """Install user-level Linux .desktop launcher + Dolphin/Nautilus folder context menu."""
    home = Path(home_dir) if home_dir is not None else Path.home()
    if not exec_command:
        if getattr(sys, "frozen", False):
            exec_command = f'"{sys.executable}"'
        else:
            main_py = Path(__file__).resolve().parents[1] / "main.py"
            exec_command = f'"{sys.executable}" "{main_py}"'

    icon_val = str(icon_path or "glassbox-photo")
    apps_dir = home / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    desktop_file = apps_dir / "glassbox-photo.desktop"
    desktop_file.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=GlassBox Photo\n"
        "Comment=100% Local Privacy-First Photo Archive, AI Culling & Backup Integrity Suite\n"
        f"Exec={exec_command}\n"
        f"Icon={icon_val}\n"
        "Terminal=false\n"
        "Categories=Graphics;Photography;Utility;\n"
        "StartupWMClass=GlassBoxPhoto\n",
        encoding="utf-8",
    )

    # KDE Dolphin ServiceMenu
    dolphin_dir = home / ".local" / "share" / "kio" / "servicemenus"
    dolphin_dir.mkdir(parents=True, exist_ok=True)
    dolphin_file = dolphin_dir / "glassbox-photo.desktop"
    dolphin_file.write_text(
        "[Desktop Entry]\n"
        "Type=Service\n"
        "MimeType=inode/directory;\n"
        "Actions=ScanWithGlassBox;\n\n"
        "[Desktop Action ScanWithGlassBox]\n"
        "Name=Scan with GlassBox Photo\n"
        f"Icon={icon_val}\n"
        f"Exec={exec_command} --folder %f\n",
        encoding="utf-8",
    )

    # GNOME Nautilus script
    nautilus_dir = home / ".local" / "share" / "nautilus" / "scripts"
    nautilus_dir.mkdir(parents=True, exist_ok=True)
    nautilus_file = nautilus_dir / "Scan with GlassBox Photo"
    nautilus_file.write_text(
        "#!/bin/sh\n"
        "args=\"\"\n"
        "for p in \"$@\"; do\n"
        f"  exec {exec_command} --folder \"$p\"\n"
        "done\n",
        encoding="utf-8",
    )
    try:
        nautilus_file.chmod(nautilus_file.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass

    return get_linux_desktop_entry_status(home_dir=home)


def uninstall_linux_desktop_entry(home_dir: Optional[str | Path] = None) -> dict[str, Any]:
    """Remove user-level Linux .desktop launcher, Dolphin ServiceMenu, and Nautilus script."""
    home = Path(home_dir) if home_dir is not None else Path.home()
    for p in (
        home / ".local" / "share" / "applications" / "glassbox-photo.desktop",
        home / ".local" / "share" / "kio" / "servicemenus" / "glassbox-photo.desktop",
        home / ".local" / "share" / "nautilus" / "scripts" / "Scan with GlassBox Photo",
    ):
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass
    return get_linux_desktop_entry_status(home_dir=home)
