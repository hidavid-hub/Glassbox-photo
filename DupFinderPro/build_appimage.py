"""Official Linux AppImage build & AppDir staging script for GlassBox Photo (v9.22.0).

Reuses the canonical packaging manifest from `build_exe.py` (`BACKEND_HIDDEN_IMPORTS`,
`DIST_DOC_FILES`, Lite/Full ONNX model definitions) so Windows `.exe` and Linux
`.AppImage` bundles stay 100% synchronized.

Usage (on Linux x86_64):
    python build_appimage.py --models lite
    python build_appimage.py --models all --appimagetool /usr/local/bin/appimagetool
    python build_appimage.py --stage-only   # Builds AppDir without invoking appimagetool
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import stat
import subprocess  # nosec B404
import sys
from typing import Any, Optional, Sequence

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from build_exe import (
    BACKEND_HIDDEN_IMPORTS,
    DIST_DOC_FILES,
    LITE_EXTRA_ASSETS,
    LITE_ONNX_MODEL,
)
from config import APP_NAME, APP_SLUG, APP_VERSION

APP_ID = "io.github.hidavid_hub.GlassBoxPhoto"
ICON_NAME = "glassbox-photo"
DIST_DIR = os.path.join(HERE, "dist")
BUILD_DIR = os.path.join(HERE, "build")

# Windows-only hidden imports excluded on Linux builds
_LINUX_EXCLUDED_IMPORTS: frozenset[str] = frozenset({"utils.explorer_menu"})


def generate_desktop_entry(
    app_name: str = APP_NAME,
    app_version: str = APP_VERSION,
    *,
    exec_name: str = "AppRun",
    icon_name: str = ICON_NAME,
) -> str:
    """Generates a Freedesktop-compliant `.desktop` entry for GlassBox Photo."""
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={app_name}\n"
        f"Comment=100% Local Read-Only Photo Archive, AI Culling & Integrity Suite (v{app_version})\n"
        f"Exec={exec_name} %F\n"
        f"Icon={icon_name}\n"
        "Terminal=false\n"
        "Categories=Graphics;Photography;Viewer;\n"
        "Keywords=photo;raw;culling;duplicate;darktable;digikam;xmp;archive;\n"
        "MimeType=inode/directory;image/jpeg;image/png;image/webp;image/x-adobe-dng;\n"
        f"StartupWMClass={APP_SLUG}\n"
        f"X-AppImage-Version={app_version}\n"
    )


def generate_apprun_script(
    binary_rel_path: str = f"usr/bin/{APP_SLUG}/{APP_SLUG}",
) -> str:
    """Generates the POSIX `AppRun` entrypoint executed inside the AppImage."""
    clean_rel = binary_rel_path.lstrip("/")
    return (
        "#!/bin/sh\n"
        "set -e\n"
        'HERE="$(dirname "$(readlink -f "${0}")")"\n'
        'export GLASSBOX_APPIMAGE="1"\n'
        'export GLASSBOX_APPDIR="${HERE}"\n'
        'export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-2}"\n'
        'export OMP_NUM_THREADS="${OMP_NUM_THREADS:-2}"\n'
        f'exec "${{HERE}}/{clean_rel}" "$@"\n'
    )


def generate_appdata_xml(
    app_name: str = APP_NAME,
    app_version: str = APP_VERSION,
) -> str:
    """Generates Freedesktop AppStream MetaInfo XML for AppImage & software centers."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<component type="desktop-application">\n'
        f"  <id>{APP_ID}</id>\n"
        f"  <name>{app_name}</name>\n"
        "  <summary>100% Local, Read-Only Photo Archive, AI Culling &amp; Integrity Suite</summary>\n"
        "  <metadata_license>MIT</metadata_license>\n"
        "  <project_license>MIT</project_license>\n"
        "  <description>\n"
        "    <p>GlassBox Photo is a privacy-first local photo culling, duplicate detection, "
        "XMP sidecar, and archive integrity suite working read-only alongside darktable, "
        "digiKam, RawTherapee, ART, and Lightroom Classic.</p>\n"
        "  </description>\n"
        f'  <launchable type="desktop-id">{ICON_NAME}.desktop</launchable>\n'
        '  <url type="homepage">https://github.com/hidavid-hub/Glassbox-photo</url>\n'
        "  <releases>\n"
        f'    <release version="{app_version}" />\n'
        "  </releases>\n"
        "</component>\n"
    )


def _find_default_icon() -> Optional[str]:
    candidates = (
        os.path.join(HERE, "web_ui", "favicon.png"),
        os.path.join(HERE, "web_ui", "icon.png"),
        os.path.join(HERE, "assets", "glassbox_icon_256.png"),
    )
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def _write_fallback_png_icon(dest_path: str) -> None:
    """Creates a crisp 256x256 fallback PNG icon if no static PNG asset exists."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (256, 256), (17, 24, 39, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((20, 20, 236, 236), radius=42, outline=(59, 130, 246, 255), width=14)
    draw.ellipse((74, 74, 182, 182), outline=(96, 165, 250, 255), width=12)
    draw.ellipse((110, 110, 146, 146), fill=(59, 130, 246, 255))
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    img.save(dest_path, format="PNG")


def stage_appdir(
    pyinstaller_dist_dir: str,
    appdir_path: str,
    *,
    icon_source: Optional[str] = None,
    docs_dir: str = HERE,
) -> dict[str, Any]:
    """Assembles a complete Freedesktop AppDir ready for `appimagetool`."""
    if not os.path.isdir(pyinstaller_dist_dir):
        raise FileNotFoundError(f"PyInstaller dist folder not found: {pyinstaller_dist_dir}")

    if os.path.exists(appdir_path):
        shutil.rmtree(appdir_path)

    bin_dest = os.path.join(appdir_path, "usr", "bin", APP_SLUG)
    apps_dir = os.path.join(appdir_path, "usr", "share", "applications")
    meta_dir = os.path.join(appdir_path, "usr", "share", "metainfo")
    icons_dir = os.path.join(appdir_path, "usr", "share", "icons", "hicolor", "256x256", "apps")
    docs_dest = os.path.join(appdir_path, "usr", "share", "doc", ICON_NAME)

    for d in (apps_dir, meta_dir, icons_dir, docs_dest):
        os.makedirs(d, exist_ok=True)

    shutil.copytree(pyinstaller_dist_dir, bin_dest)

    # Copy documentation files into usr/share/doc/glassbox-photo
    copied_docs: list[str] = []
    for doc_name in DIST_DOC_FILES:
        src = os.path.join(docs_dir, doc_name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(docs_dest, doc_name))
            copied_docs.append(doc_name)

    # Copy root MIT LICENSE (from docs_dir or parent repo root) into usr/share/doc/glassbox-photo
    for lic_candidate in (
        os.path.join(docs_dir, "LICENSE"),
        os.path.join(os.path.dirname(docs_dir), "LICENSE"),
    ):
        if os.path.isfile(lic_candidate):
            shutil.copy2(lic_candidate, os.path.join(docs_dest, "LICENSE"))
            copied_docs.append("LICENSE")
            break

    # Copy full third-party license texts directory into usr/share/doc/glassbox-photo/licenses
    for lic_dir_candidate in (
        os.path.join(docs_dir, "licenses"),
        os.path.join(HERE, "licenses"),
    ):
        if os.path.isdir(lic_dir_candidate):
            shutil.copytree(lic_dir_candidate, os.path.join(docs_dest, "licenses"), dirs_exist_ok=True)
            copied_docs.append("licenses/")
            break

    # Write AppRun (executable)
    apprun_path = os.path.join(appdir_path, "AppRun")
    with open(apprun_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(generate_apprun_script())
    try:
        os.chmod(apprun_path, os.stat(apprun_path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass

    # Write .desktop in both AppDir root and usr/share/applications
    desktop_text = generate_desktop_entry()
    desktop_root = os.path.join(appdir_path, f"{ICON_NAME}.desktop")
    desktop_share = os.path.join(apps_dir, f"{ICON_NAME}.desktop")
    for p in (desktop_root, desktop_share):
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(desktop_text)

    # Write AppStream MetaInfo XML
    appdata_path = os.path.join(meta_dir, f"{APP_ID}.appdata.xml")
    with open(appdata_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(generate_appdata_xml())

    # Copy or generate PNG icon in both AppDir root and hicolor icons dir
    icon_share = os.path.join(icons_dir, f"{ICON_NAME}.png")
    icon_root = os.path.join(appdir_path, f"{ICON_NAME}.png")
    src_icon = icon_source if (icon_source and os.path.isfile(icon_source)) else _find_default_icon()
    if src_icon:
        shutil.copy2(src_icon, icon_share)
        shutil.copy2(src_icon, icon_root)
    else:
        _write_fallback_png_icon(icon_share)
        shutil.copy2(icon_share, icon_root)

    return {
        "appdir": appdir_path,
        "apprun": apprun_path,
        "desktop": desktop_root,
        "appdata": appdata_path,
        "icon": icon_root,
        "docs": copied_docs,
    }


def build_pyinstaller_linux_cmd(
    *,
    models_mode: str = "lite",
    dist_dir: str = DIST_DIR,
    build_dir: str = BUILD_DIR,
) -> list[str]:
    """Constructs the PyInstaller CLI invocation for Linux x86_64 onedir builds."""
    sep = ":"
    cmd: list[str] = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        APP_SLUG,
        "--distpath",
        dist_dir,
        "--workpath",
        build_dir,
        "--add-data",
        f"{os.path.join(HERE, 'web_ui')}{sep}web_ui",
        "--add-data",
        f"{os.path.join(HERE, 'darktable_plugin')}{sep}darktable_plugin",
        "--add-data",
        f"{os.path.join(HERE, 'lightroom_plugin')}{sep}lightroom_plugin",
    ]

    models_dir = os.path.join(HERE, "models")
    if os.path.isdir(models_dir):
        if models_mode == "all":
            cmd.extend(["--add-data", f"{models_dir}{sep}models"])
        elif models_mode == "lite":
            for fname in (LITE_ONNX_MODEL, *LITE_EXTRA_ASSETS):
                fpath = os.path.join(models_dir, fname)
                if os.path.isfile(fpath):
                    cmd.extend(["--add-data", f"{fpath}{sep}models"])

    for mod in BACKEND_HIDDEN_IMPORTS:
        if mod in _LINUX_EXCLUDED_IMPORTS:
            continue
        cmd.extend(["--hidden-import", mod])

    cmd.append(os.path.join(HERE, "main.py"))
    return cmd


def write_sha256sums(artifact_paths: Sequence[str], out_path: str) -> str:
    """Computes SHA-256 checksums for built AppImage artifacts."""
    lines: list[str] = []
    for raw_p in artifact_paths:
        if not raw_p or not os.path.isfile(raw_p):
            continue
        h = hashlib.sha256()
        with open(raw_p, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        lines.append(f"{h.hexdigest()}  {os.path.basename(raw_p)}")
    content = "\n".join(lines) + ("\n" if lines else "")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
    return content


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build Linux AppImage for GlassBox Photo.")
    parser.add_argument("--models", choices=("lite", "all", "none"), default="lite")
    parser.add_argument("--appimagetool", default=shutil.which("appimagetool") or "")
    parser.add_argument("--stage-only", action="store_true", help="Stage AppDir without running appimagetool")
    parser.add_argument("--output-dir", default=DIST_DIR)
    args = parser.parse_args(argv)

    os.makedirs(args.output_dir, exist_ok=True)
    pyi_cmd = build_pyinstaller_linux_cmd(models_mode=args.models, dist_dir=args.output_dir)
    print("Running PyInstaller:", " ".join(pyi_cmd[:12]), "...")
    subprocess.run(pyi_cmd, check=True)  # nosec B603

    pyi_dist = os.path.join(args.output_dir, APP_SLUG)
    appdir = os.path.join(args.output_dir, f"{APP_SLUG}.AppDir")
    staged = stage_appdir(pyi_dist, appdir)
    print(f"Staged AppDir at: {staged['appdir']} ({len(staged['docs'])} docs bundled)")

    if args.stage_only:
        return 0

    tool = str(args.appimagetool or "").strip()
    if not tool or not os.path.isfile(tool):
        raise FileNotFoundError(
            "appimagetool not found. Install appimagetool or pass --appimagetool <path> (or use --stage-only)."
        )

    suffix = "Full" if args.models == "all" else "Lite"
    appimage_name = f"{APP_SLUG}-v{APP_VERSION}-{suffix}-x86_64.AppImage"
    appimage_out = os.path.join(args.output_dir, appimage_name)

    env = os.environ.copy()
    env.setdefault("ARCH", "x86_64")
    subprocess.run([tool, appdir, appimage_out], check=True, env=env)  # nosec B603
    sums_path = os.path.join(args.output_dir, "SHA256SUMS-linux.txt")
    write_sha256sums([appimage_out], sums_path)
    print(f"Built Linux AppImage: {appimage_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
