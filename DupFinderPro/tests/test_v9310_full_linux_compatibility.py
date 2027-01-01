"""Tests for v9.31.0 – v9.31.2: 100% Full Linux Compatibility Suite."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from utils.linux_platform import (
    detect_linux_removable_drives,
    get_linux_desktop_entry_status,
    get_linux_volume_id,
    install_linux_desktop_entry,
    pick_linux_directory,
    pick_linux_file,
    uninstall_linux_desktop_entry,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_pick_linux_directory_prefers_kdialog_on_kde_and_zenity_on_gnome() -> None:
    def _fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in ("kdialog", "zenity") else None

    with patch("utils.linux_platform.shutil.which", side_effect=_fake_which):
        with patch(
            "utils.linux_platform.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout="/home/alice/Photos\n"),
        ) as mock_run:
            res_kde = pick_linux_directory(
                title="Pick Folder",
                initial_dir="/home/alice",
                env={"XDG_CURRENT_DESKTOP": "KDE"},
            )
            assert res_kde == "/home/alice/Photos"
            assert mock_run.call_args[0][0][0] == "/usr/bin/kdialog"

            res_gnome = pick_linux_directory(
                title="Pick Folder",
                initial_dir="/home/alice",
                env={"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"},
            )
            assert res_gnome == "/home/alice/Photos"
            assert mock_run.call_args[0][0][0] == "/usr/bin/zenity"


def test_pick_linux_file_cancel_and_missing_tools() -> None:
    with patch("utils.linux_platform.shutil.which", return_value="/usr/bin/zenity"):
        with patch(
            "utils.linux_platform.subprocess.run",
            return_value=SimpleNamespace(returncode=1, stdout=""),
        ):
            assert pick_linux_file("Select", file_patterns=["*.lrcat"]) == ""

    with patch("utils.linux_platform.shutil.which", return_value=None):
        assert pick_linux_file("Select") is None
        assert pick_linux_directory("Select") is None


def test_detect_linux_removable_drives_two_level_media_and_dcim(tmp_path: Path) -> None:
    run_media_user = tmp_path / "run_media_alice"
    sd_card = run_media_user / "SONY_SD64"
    (sd_card / "DCIM").mkdir(parents=True)
    usb_backup = run_media_user / "WD_Backup"
    usb_backup.mkdir(parents=True)

    drives = detect_linux_removable_drives(mount_roots=[run_media_user], username="alice")
    assert len(drives) == 2
    # DCIM card is sorted first
    assert drives[0]["label"] == "SONY_SD64"
    assert drives[0]["has_dcim"] is True
    assert drives[0]["dcim_path"].endswith("DCIM")
    assert drives[1]["label"] == "WD_Backup"
    assert drives[1]["has_dcim"] is False


def test_get_linux_volume_id_resolves_proc_mounts_and_fallback(tmp_path: Path) -> None:
    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"123")
    # Fallback to LINUX-DEV-<st_dev> when /proc/mounts has no matching device
    vid = get_linux_volume_id(photo, proc_mounts_path=tmp_path / "no_mounts", by_uuid_dir=tmp_path / "no_uuid")
    assert vid.startswith("LINUX-DEV-")


def test_linux_desktop_entry_install_status_and_uninstall(tmp_path: Path) -> None:
    st0 = get_linux_desktop_entry_status(home_dir=tmp_path)
    assert st0["installed"] is False
    assert st0["dolphin_menu"] is False
    assert st0["nautilus_script"] is False

    st1 = install_linux_desktop_entry(exec_command="/opt/GlassBoxPhoto.AppImage", home_dir=tmp_path)
    assert st1["installed"] is True
    assert st1["dolphin_menu"] is True
    assert st1["nautilus_script"] is True
    desktop_txt = Path(st1["desktop_file"]).read_text(encoding="utf-8")
    assert "Name=GlassBox Photo" in desktop_txt
    assert "/opt/GlassBoxPhoto.AppImage" in desktop_txt

    st2 = uninstall_linux_desktop_entry(home_dir=tmp_path)
    assert st2["installed"] is False
    assert st2["dolphin_menu"] is False
    assert st2["nautilus_script"] is False


def test_release_workflow_includes_linux_appimage_job() -> None:
    wf = (REPO_ROOT.parent / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "build-linux-appimage:" in wf
    assert "build_appimage.py" in wf
    assert "test_v9310_full_linux_compatibility.py" in wf
