"""Build script for standalone Windows GlassBoxPhoto.exe via PyInstaller."""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from config import APP_NAME, APP_SLUG, APP_VERSION

DIST_DIR = os.path.join(HERE, "dist")
BUILD_DIR = os.path.join(HERE, "build")
LITE_ONNX_MODEL = "mobilenetv2-12.onnx"
LITE_EXTRA_ASSETS = (
    "world_countries_110m.geojson",
    "clip-vit-b32-vocab.json",
    "clip-vit-b32-merges.txt",
)

EXPECTED_ONNX_MODELS = (
    "mobilenetv2-12.onnx",
    "dinov2-small-int8.onnx",
    "clip-vit-b32-vision-int8.onnx",
    "clip-vit-b32-text-int8.onnx",
    "face_detection_yunet_2023mar.onnx",
    "face_landmark_256.onnx",
    "face_recognition_sface_2021dec.onnx",
)

EXPECTED_TOKENIZER_ASSETS = (
    "clip-vit-b32-vocab.json",
    "clip-vit-b32-merges.txt",
)

EXPECTED_ALL_MODEL_FILES = (*EXPECTED_ONNX_MODELS, *EXPECTED_TOKENIZER_ASSETS)

DIST_DOC_FILES = (
    "README.md",
    "USER_MANUAL.md",
    "USER_MANUAL.html",
    "RELEASE_NOTES.txt",
    "THIRD_PARTY_LICENSES.txt",
)

TOKENIZER_ASSET_EXTENSIONS = (".json", ".txt", ".npz", ".geojson")

BACKEND_HIDDEN_IMPORTS = (
    "backend.af_points",
    "backend.ai_embeddings",
    "backend.audio_utils",
    "backend.auto_tagger",
    "backend.backup_auditor",
    "backend.batch_rename",
    "backend.bracket_detector",
    "backend.card_ingest",
    "backend.catalog_bridge",
    "backend.catalog_previews",
    "backend.commands",
    "backend.culling_rules",
    "backend.export_pipeline",
    "backend.face_culling",
    "backend.face_identity",
    "backend.folder_watcher",
    "backend.gallery_export",
    "backend.gear_analytics",
    "backend.geo_tagger",
    "backend.gpx_matcher",
    "backend.hashing_utils",
    "backend.highlight_picker",
    "backend.integrity_scrub",
    "backend.library_stacks",
    "backend.library_store",
    "backend.library_sync",
    "backend.lightroom_bridge",
    "backend.mih_matcher",
    "backend.mobile_companion",
    "backend.ocr_engine",
    "backend.optical_lab_v2",
    "backend.proofing_portal",
    "backend.qr_svg",
    "backend.quality_utils",
    "backend.local_hooks",
    "backend.raw_jpeg_pairing",
    "backend.rt_art_adapter",
    "backend.thumb_prewarmer",
    "backend.trip_chapters",
    "backend.upgrade_safety",
    "backend.scanner",
    "backend.tag_bank",
    "backend.text_search",
    "backend.aesthetic_scorer",
    "backend.personal_taste",
    "backend.photobook_sequencer",
    "backend.update_checker",
    "backend.video_search",
    "backend.video_utils",
    "backend.vlm_copilot",
    "backend.vptree",
    "backend.xmp_templates",
    "backend.xmp_writer",
    "utils.explorer_menu",
    "utils.helpers",
    "utils.linux_platform",
    "utils.image_io",
    "utils.linux_desktop",
    "utils.offline_thumb_cache",
    "utils.report_generator",
    "utils.thumbnail_cache",
    "web_api.ranking",
    "web_api.routers",
    "web_api.routers.vlm",
    "web_api.routers.integrity_backup",
    "web_api.routers.mobile_companion",
    "web_api.routers.proofing",
    "web_api.routers.creative_media",
    "web_api.routers.workflow_tools",
    "web_api.routers.catalog",
    "web_api.routers.library",
    "web_api.routers.people",
    "web_api.routers.survey",
    "web_api.routers.xmp",
    "web_api.routers.vault",
    "web_api.routers.autotag",
    "web_api.routers.maintenance",
    "web_api.schemas",
    "web_api.server",
)

EXPECTED_WEB_UI_FILES = (
    "index.html",
    "survey.html",
    "inspector.html",
    "mobile.html",
    "glassbox_icon.png",
    "boot_guard.js",
    "app.js",
    "inspector_page.js",
    "mobile.js",
    "mobile_companion_ui.js",
    "survey.js",
    "survey_page.js",
    "library.js",
    "library_inspector.js",
    "library_stacks_ui.js",
    "map.js",
    "compare.js",
    "review.js",
    "people.js",
    "dashboard.js",
    "autotag.js",
    "photobook.js",
    "vlm.js",
    "xmp_editor.js",
    "geo_assign_modal.js",
    "albums_modal.js",
    "reverse_face.js",
    "command_palette.js",
    "model_manager.js",
    "utils.js",
    "catalog_bridge_ui.js",
    "dashboard_controller.js",
    "settings_controller.js",
    "import_check_ui.js",
    "vault_and_ocr_ui.js",
    "batch_rename.js",
    "ingest_modal.js",
    "gallery_export_ui.js",
    "results_view.js",
    "styles_tokens.css",
    "styles.css",
    "styles_library.css",
    "styles_dashboard.css",
    "styles_modals.css",
    "mobile.css",
)


def _write_windows_version_file(target_path: str) -> str:
    """Writes a PyInstaller VSVersionInfo file so Windows Properties & AV heuristics see clean metadata."""
    parts = [int(p) for p in APP_VERSION.split(".")[:3]]
    while len(parts) < 3:
        parts.append(0)
    v_tuple = (parts[0], parts[1], parts[2], 0)
    v_str = f"{parts[0]}.{parts[1]}.{parts[2]}.0"
    content = (
        "VSVersionInfo(\n"
        "  ffi=FixedFileInfo(\n"
        f"    filevers={v_tuple},\n"
        f"    prodvers={v_tuple},\n"
        "    mask=0x3f,\n"
        "    flags=0x0,\n"
        "    OS=0x40004,\n"
        "    fileType=0x1,\n"
        "    subtype=0x0,\n"
        "    date=(0, 0)\n"
        "  ),\n"
        "  kids=[\n"
        "    StringFileInfo([\n"
        "      StringTable(\n"
        "        '040904B0',\n"
        "        [\n"
        f"          StringStruct('CompanyName', '{APP_NAME}'),\n"
        f"          StringStruct('FileDescription', '{APP_NAME} — Local Photo Archive, AI Culling & Integrity Suite'),\n"
        f"          StringStruct('FileVersion', '{v_str}'),\n"
        f"          StringStruct('InternalName', '{APP_SLUG}'),\n"
        f"          StringStruct('OriginalFilename', '{APP_SLUG}.exe'),\n"
        f"          StringStruct('ProductName', '{APP_NAME}'),\n"
        f"          StringStruct('ProductVersion', '{v_str}'),\n"
        "        ]\n"
        "      )\n"
        "    ]),\n"
        "    VarFileInfo([VarStruct('Translation', [1033, 1200])])\n"
        "  ]\n"
        ")\n"
    )
    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    with open(target_path, "w", encoding="utf-8") as fh:
        fh.write(content)
    return target_path


def write_sha256_sums(zip_paths: list[str], output_path: str) -> str:
    """Computes streaming SHA-256 checksums (1 MB chunks) and writes sha256sum format."""
    lines: list[str] = []
    for zip_path in zip_paths:
        if not os.path.isfile(zip_path):
            continue
        digest = hashlib.sha256()
        with open(zip_path, "rb") as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        lines.append(f"{digest.hexdigest()}  {os.path.basename(zip_path)}\n")
    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(output_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.writelines(lines)
    return output_path


def build(
    models_mode: str = "all",
    create_zip: bool = False,
    keep_build: bool = False,
) -> int:
    if models_mode == "both":
        zip_paths: list[str] = []
        for sub_mode in ("lite", "all"):
            rc = build(models_mode=sub_mode, create_zip=create_zip, keep_build=keep_build)
            if rc != 0:
                return rc
            if create_zip:
                zip_paths.append(
                    os.path.join(DIST_DIR, f"{APP_SLUG}_v{APP_VERSION}_Win64_{sub_mode}.zip")
                )
        if create_zip:
            sums_path = write_sha256_sums(zip_paths, os.path.join(DIST_DIR, "SHA256SUMS.txt"))
            print(f"SHA256SUMS_OK: {sums_path}")
        return 0

    sep = ";" if os.name == "nt" else ":"
    icon_path = os.path.join(HERE, "glassbox_photo.ico")
    if not os.path.isfile(icon_path):
        icon_path = os.path.join(HERE, "Pic.ico")
    web_ui_dir = os.path.join(HERE, "web_ui")
    models_dir = os.path.join(HERE, "models")
    lightroom_plugin_dir = os.path.join(HERE, "lightroom_plugin")
    darktable_plugin_dir = os.path.join(HERE, "darktable_plugin")
    data_dir = os.path.join(HERE, "data")
    entry_script = os.path.join(HERE, "main.py")

    extra_data_args: list[str] = []
    if os.path.isdir(lightroom_plugin_dir):
        extra_data_args.extend(["--add-data", f"{lightroom_plugin_dir}{sep}lightroom_plugin"])
    else:
        print(f"WARNING: Lightroom plugin directory not found: {lightroom_plugin_dir}")
    if os.path.isdir(darktable_plugin_dir):
        extra_data_args.extend(["--add-data", f"{darktable_plugin_dir}{sep}darktable_plugin"])
    else:
        print(f"WARNING: darktable plugin directory not found: {darktable_plugin_dir}")
    if os.path.isdir(data_dir):
        extra_data_args.extend(["--add-data", f"{data_dir}{sep}data"])
    else:
        print(f"WARNING: Offline geo data directory not found: {data_dir}")

    model_add_data_args: list[str] = []
    if os.path.isdir(models_dir):
        dir_entries = sorted(os.listdir(models_dir))
        available_models = [f for f in dir_entries if f.lower().endswith(".onnx")]
        tokenizer_assets = [f for f in dir_entries if f.lower().endswith(TOKENIZER_ASSET_EXTENSIONS)]
        if models_mode == "lite":
            selected_models = [m for m in available_models if m.lower() == LITE_ONNX_MODEL]
            lite_asset_set = {a.lower() for a in LITE_EXTRA_ASSETS}
            selected_assets = [f for f in tokenizer_assets if f.lower() in lite_asset_set]
            if not selected_models:
                print(f"WARNING: Lite model '{LITE_ONNX_MODEL}' not found in models/.")
        else:
            selected_models = available_models
            selected_assets = tokenizer_assets
            missing_models = [m for m in EXPECTED_ONNX_MODELS if m not in available_models]
            missing_assets = [a for a in EXPECTED_TOKENIZER_ASSETS if a not in tokenizer_assets]
            if missing_models or missing_assets:
                missing_all = [*missing_models, *missing_assets]
                print(f"WARNING: Missing expected model assets in models/: {', '.join(missing_all)}")

        selected_files = [*selected_models, *selected_assets]
        print(
            f"Bundling models/ [mode={models_mode}] "
            f"({len(selected_models)} ONNX models, {len(selected_assets)} tokenizer assets, "
            f"{len(selected_files)} total): "
            f"{', '.join(selected_files) if selected_files else 'none'}"
        )
        for fname in selected_files:
            model_add_data_args.extend(["--add-data", f"{os.path.join(models_dir, fname)}{sep}models"])
    else:
        print(f"WARNING: Models directory not found: {models_dir}")

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name",
        APP_SLUG,
        "--distpath",
        DIST_DIR,
        "--workpath",
        BUILD_DIR,
        "--specpath",
        BUILD_DIR,
        "--paths",
        HERE,
        "--add-data",
        f"{web_ui_dir}{sep}web_ui",
        *extra_data_args,
        *model_add_data_args,
        "--add-data",
        f"{icon_path}{sep}.",
        # Uvicorn dynamic imports
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols",
        "--hidden-import",
        "uvicorn.protocols.http",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets",
        "--hidden-import",
        "uvicorn.protocols.websockets.auto",
        "--hidden-import",
        "uvicorn.lifespan",
        "--hidden-import",
        "uvicorn.lifespan.on",
        # Native binaries & data for AI / HEIC / RAW / Video / Audio / PyWebView
        "--collect-all",
        "onnxruntime",
        "--collect-all",
        "pillow_heif",
        "--collect-all",
        "rawpy",
        "--collect-all",
        "av",
        "--collect-all",
        "webview",
        "--collect-all",
        "clr_loader",
        "--collect-all",
        "pythonnet",
        # Exclude unused heavy legacy/test packages from the desktop bundle
        "--exclude-module",
        "pytest",
        "--exclude-module",
        "bandit",
        "--exclude-module",
        "pip_audit",
        "--exclude-module",
        "matplotlib",
        "--exclude-module",
        "customtkinter",
        "--exclude-module",
        "squarify",
        "--exclude-module",
        "sitecustomize",
        "--exclude-module",
        "usercustomize",
        "--noupx",
    ]
    for mod in BACKEND_HIDDEN_IMPORTS:
        cmd.extend(["--hidden-import", mod])
    if os.path.isfile(icon_path):
        cmd.extend(["--icon", icon_path])
    version_file_path = ""
    if os.name == "nt":
        version_file_path = _write_windows_version_file(os.path.join(BUILD_DIR, "version_info.txt"))
        cmd.extend(["--version-file", version_file_path])
    cmd.append(entry_script)

    clean_env = os.environ.copy()
    clean_env.pop("PYTHONPATH", None)
    clean_env["PYTHONNOUSERSITE"] = "1"

    print(f"Running PyInstaller for {APP_NAME} v{APP_VERSION}...")
    result = subprocess.run(cmd, cwd=HERE, env=clean_env)
    if result.returncode == 0:
        if not keep_build and os.path.isdir(BUILD_DIR):
            shutil.rmtree(BUILD_DIR, ignore_errors=True)
            print(f"CLEAN_BUILD_OK: Removed temporary workpath {BUILD_DIR}")
        dist_app_dir = os.path.join(DIST_DIR, APP_SLUG)
        exe_path = os.path.join(dist_app_dir, f"{APP_SLUG}.exe")
        for doc_name in DIST_DOC_FILES:
            for candidate in (
                os.path.join(HERE, doc_name),
                os.path.join(os.path.dirname(HERE), doc_name),
            ):
                if os.path.isfile(candidate):
                    shutil.copy2(candidate, os.path.join(dist_app_dir, doc_name))
                    break
            else:
                print(f"WARNING: Documentation file not found for bundle: {doc_name}")

        for license_candidate in (
            os.path.join(HERE, "LICENSE"),
            os.path.join(os.path.dirname(HERE), "LICENSE"),
        ):
            if os.path.isfile(license_candidate):
                shutil.copy2(license_candidate, os.path.join(dist_app_dir, "LICENSE"))
                break
        else:
            print("WARNING: Root LICENSE file not found for bundle")

        licenses_src = os.path.join(HERE, "licenses")
        if os.path.isdir(licenses_src):
            shutil.copytree(licenses_src, os.path.join(dist_app_dir, "licenses"), dirs_exist_ok=True)
        else:
            print(f"WARNING: Licenses directory not found for bundle: {licenses_src}")

        manual_imgs_src = os.path.join(HERE, "manual_images")
        if os.path.isdir(manual_imgs_src):
            manual_imgs_dst = os.path.join(dist_app_dir, "manual_images")
            os.makedirs(manual_imgs_dst, exist_ok=True)
            for fname in sorted(os.listdir(manual_imgs_src)):
                if fname.lower().endswith(".png"):
                    shutil.copy2(
                        os.path.join(manual_imgs_src, fname),
                        os.path.join(manual_imgs_dst, fname),
                    )

        missing_items = verify_bundle(dist_app_dir, models_mode=models_mode)
        if missing_items:
            print(f"VERIFY_WARNING: Missing bundled assets: {', '.join(missing_items)}")
        else:
            print(f"VERIFY_OK: All expected v{APP_VERSION} assets verified in {dist_app_dir}")

        print(f"BUILD_OK: {exe_path}")
        if create_zip and os.path.isdir(dist_app_dir):
            zip_path = os.path.join(
                DIST_DIR, f"{APP_SLUG}_v{APP_VERSION}_Win64_{models_mode}.zip"
            )
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for root, _dirs, files in os.walk(dist_app_dir):
                    for fname in sorted(files):
                        full_path = os.path.join(root, fname)
                        arcname = os.path.relpath(full_path, DIST_DIR)
                        zf.write(full_path, arcname)
            print(f"ZIP_OK: {zip_path}")
            sums_path = write_sha256_sums([zip_path], os.path.join(DIST_DIR, "SHA256SUMS.txt"))
            print(f"SHA256SUMS_OK: {sums_path}")
    return result.returncode


def verify_bundle(dist_app_dir: str, models_mode: str = "all") -> list[str]:
    """Verifies that the built onedir bundle contains the exe, docs, plugins, and expected models."""
    missing: list[str] = []
    internal_dir = os.path.join(dist_app_dir, "_internal")
    resource_root = internal_dir if os.path.isdir(internal_dir) else dist_app_dir

    exe_name = f"{APP_SLUG}.exe"
    if not os.path.isfile(os.path.join(dist_app_dir, exe_name)):
        missing.append(exe_name)

    if os.name == "nt":
        py_dll_name = f"python{sys.version_info.major}{sys.version_info.minor}.dll"
        if not os.path.isfile(os.path.join(resource_root, py_dll_name)):
            missing.append(f"_internal/{py_dll_name}")

    for doc_name in DIST_DOC_FILES:
        if not os.path.isfile(os.path.join(dist_app_dir, doc_name)):
            missing.append(doc_name)

    if not os.path.isfile(os.path.join(dist_app_dir, "LICENSE")):
        missing.append("LICENSE")

    bundled_licenses_dir = os.path.join(dist_app_dir, "licenses")
    if os.path.isdir(os.path.join(HERE, "licenses")):
        has_lic = os.path.isdir(bundled_licenses_dir) and any(
            f.lower().endswith(".txt") for f in os.listdir(bundled_licenses_dir)
        )
        if not has_lic:
            missing.append("licenses/*.txt")

    if os.path.isfile(os.path.join(dist_app_dir, "USER_MANUAL.html")) and os.path.isdir(
        os.path.join(HERE, "manual_images")
    ):
        bundled_manual_imgs = os.path.join(dist_app_dir, "manual_images")
        has_png = os.path.isdir(bundled_manual_imgs) and any(
            f.lower().endswith(".png") for f in os.listdir(bundled_manual_imgs)
        )
        if not has_png:
            missing.append("manual_images/*.png")

    if not os.path.isdir(os.path.join(resource_root, "lightroom_plugin", "DupFinderPro.lrplugin")):
        missing.append("lightroom_plugin/DupFinderPro.lrplugin")

    if not os.path.isfile(os.path.join(resource_root, "darktable_plugin", "dupfinder_bridge.lua")):
        missing.append("darktable_plugin/dupfinder_bridge.lua")

    if not os.path.isfile(os.path.join(resource_root, "data", "cities_offline.json.gz")):
        missing.append("data/cities_offline.json.gz")

    bundled_web_ui_dir = os.path.join(resource_root, "web_ui")
    for ui_fname in EXPECTED_WEB_UI_FILES:
        if not os.path.isfile(os.path.join(bundled_web_ui_dir, ui_fname)):
            missing.append(f"web_ui/{ui_fname}")

    expected_models = (
        (LITE_ONNX_MODEL, *LITE_EXTRA_ASSETS) if models_mode == "lite" else EXPECTED_ALL_MODEL_FILES
    )
    bundled_models_dir = os.path.join(resource_root, "models")
    for fname in expected_models:
        if not os.path.isfile(os.path.join(bundled_models_dir, fname)):
            missing.append(f"models/{fname}")

    return missing


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=f"Build standalone Windows {APP_SLUG}.exe (v{APP_VERSION}) via PyInstaller."
    )
    parser.add_argument(
        "--models",
        choices=("all", "lite", "both"),
        default="all",
        help=(
            "Model bundle mode: 'all' (default, bundle all ONNX models), "
            "'lite' (bundle mobilenetv2-12.onnx + offline map/tokenizer assets), "
            "or 'both' (build 'lite' then 'all', writing unified dist/SHA256SUMS.txt with --zip)."
        ),
    )
    parser.add_argument(
        "--zip",
        action="store_true",
        default=False,
        help="Create a portable Win64 ZIP archive in dist/ after building.",
    )
    parser.add_argument(
        "--keep-build",
        action="store_true",
        default=False,
        help="Keep intermediate PyInstaller build/ directory for TOC debugging.",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    raise SystemExit(
        build(
            models_mode=args.models,
            create_zip=args.zip,
            keep_build=args.keep_build,
        )
    )
