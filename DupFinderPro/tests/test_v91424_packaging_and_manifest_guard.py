"""v9.14.24: PyInstaller hidden-imports parity, web_ui manifest guard, and version info tests."""

from __future__ import annotations

from pathlib import Path

import build_exe
from config import APP_VERSION

APP_ROOT = Path(__file__).resolve().parent.parent


def test_every_backend_utils_and_router_module_is_in_hidden_imports() -> None:
    """Every .py module in backend/, utils/, and web_api/routers/ must be listed in BACKEND_HIDDEN_IMPORTS."""
    hidden = set(build_exe.BACKEND_HIDDEN_IMPORTS)
    missing: list[str] = []

    for pkg_dir, prefix in (
        (APP_ROOT / "backend", "backend"),
        (APP_ROOT / "utils", "utils"),
        (APP_ROOT / "web_api" / "routers", "web_api.routers"),
    ):
        for py_file in sorted(pkg_dir.glob("*.py")):
            if py_file.name == "__init__.py":
                continue
            mod_name = f"{prefix}.{py_file.stem}"
            if mod_name not in hidden:
                missing.append(mod_name)

    assert missing == [], f"Modules missing from build_exe.BACKEND_HIDDEN_IMPORTS: {missing}"


def test_expected_web_ui_files_and_dist_docs_match_disk() -> None:
    """EXPECTED_WEB_UI_FILES must match all shipped web_ui assets and DIST_DOC_FILES must exist."""
    web_ui_dir = APP_ROOT / "web_ui"
    expected = set(build_exe.EXPECTED_WEB_UI_FILES)
    on_disk = {
        p.name
        for p in web_ui_dir.iterdir()
        if p.is_file() and p.suffix.lower() in {".html", ".js", ".css", ".png"}
    }
    assert expected == on_disk, (
        f"EXPECTED_WEB_UI_FILES drift! Missing from manifest: {sorted(on_disk - expected)}; "
        f"Missing on disk: {sorted(expected - on_disk)}"
    )

    for doc_name in build_exe.DIST_DOC_FILES:
        doc_path = APP_ROOT / doc_name
        assert doc_path.is_file() and doc_path.stat().st_size > 0, f"Missing or empty doc: {doc_name}"


def test_windows_version_file_generation_matches_app_version(tmp_path: Path) -> None:
    """_write_windows_version_file must generate a valid VSVersionInfo matching APP_VERSION."""
    out_file = tmp_path / "version_info.txt"
    written = build_exe._write_windows_version_file(str(out_file))
    assert Path(written).is_file()
    txt = out_file.read_text(encoding="utf-8")
    parts = [int(p) for p in APP_VERSION.split(".")[:3]]
    expected_v = f"{parts[0]}.{parts[1]}.{parts[2]}.0"
    assert f"StringStruct('FileVersion', '{expected_v}')" in txt
    assert f"StringStruct('ProductVersion', '{expected_v}')" in txt
