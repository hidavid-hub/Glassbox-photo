"""Permanent frontend integrity & bootstrap smoke tests.

Prevents silent UI startup breakages caused by JS syntax mistakes, premature
class constructor closes, TDZ controller wiring, or broken static assets.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

import build_exe
from backend.library_store import LibraryStore
from tools.audit_contracts import (
    WEB_UI_DIR,
    _audit_es_module_imports,
    _audit_js_syntax,
    audit_contracts,
)


def test_contract_audit_passes_cleanly() -> None:
    errors = audit_contracts()
    assert errors == [], "Contract audit failed:\n" + "\n".join(errors)


def test_js_syntax_validator_catches_premature_constructor_close(tmp_path: Path) -> None:
    broken_class = tmp_path / "broken_compare.js"
    broken_class.write_text(
        """
export class DemoInspector {
  constructor() {
    this.a = 1;
  }

  helper() {
    return this.a;
  }

    this.el?.addEventListener("click", () => {});
  }
}
""",
        encoding="utf-8",
    )
    errs = _audit_js_syntax(broken_class)
    assert errs, "Validator must catch executable statements left outside a closed constructor inside a class body"

    broken_brace = tmp_path / "broken_brace.js"
    broken_brace.write_text("export function f() { return (1 + 2; }\n", encoding="utf-8")
    assert _audit_js_syntax(broken_brace)

    nested_export = tmp_path / "nested_export.js"
    nested_export.write_text("function f() { export const x = 1; }\n", encoding="utf-8")
    assert _audit_js_syntax(nested_export)


def test_duplicate_block_scoped_const_let_detector(tmp_path: Path) -> None:
    # 1. Duplicate in same top-level block must be caught
    dup_top = tmp_path / "dup_top.js"
    dup_top.write_text("const x = 1;\nconst x = 2;\n", encoding="utf-8")
    errs_top = _audit_js_syntax(dup_top)
    assert any("duplicate block-scoped declaration 'x'" in e for e in errs_top), errs_top

    # 2. Duplicate inside function body (const + let / destructuring) must be caught
    dup_fn = tmp_path / "dup_fn.js"
    dup_fn.write_text(
        "function render() {\n  const start = 0;\n  let start = 5;\n}\n",
        encoding="utf-8",
    )
    errs_fn = _audit_js_syntax(dup_fn)
    assert any("duplicate block-scoped declaration 'start'" in e for e in errs_fn), errs_fn

    dup_destr = tmp_path / "dup_destr.js"
    dup_destr.write_text(
        "function f(o) {\n  const { a, b: c } = o;\n  const c = 2;\n}\n",
        encoding="utf-8",
    )
    errs_destr = _audit_js_syntax(dup_destr)
    assert any("duplicate block-scoped declaration 'c'" in e for e in errs_destr), errs_destr

    # 3. Sibling blocks, nested shadowing, sibling for-loops, and comments/strings must be allowed
    valid_js = tmp_path / "valid_scopes.js"
    valid_js.write_text(
        """
// const x = 1;
/* let x = 2; */
const msg = "const x = 3; const x = 4;";
const tpl = `const x = ${1};`;
{
  const x = 1;
}
{
  const x = 2;
}
function loopTest(items) {
  const x = 10;
  {
    const x = 20;
  }
  for (let i = 0; i < items.length; i++) {
    const cur = items[i];
  }
  for (let i = 0; i < items.length; i++) {
    const cur = items[i];
  }
  return x;
}
""",
        encoding="utf-8",
    )
    assert _audit_js_syntax(valid_js) == []

    # 4. All real web_ui/*.js files must pass cleanly
    real_js_files = sorted(WEB_UI_DIR.glob("*.js"))
    assert real_js_files, "Expected web_ui/*.js files to exist"
    for jf in real_js_files:
        assert _audit_js_syntax(jf) == [], f"JS syntax/scope violations in {jf.name}"


def test_es_module_import_resolver(tmp_path: Path) -> None:
    mod_a = tmp_path / "mod_a.js"
    mod_a.write_text(
        """
const internal = 1;
export function alpha() {}
export async function beta() {}
export const gamma = 42;
export { internal as renamed };
""",
        encoding="utf-8",
    )
    good_consumer = tmp_path / "good.js"
    good_consumer.write_text(
        """
// import { nonexistent } from "./missing.js";
const s = 'import { nope } from "./missing.js"';
import { alpha, beta as b, gamma, renamed as r } from "./mod_a.js";
""",
        encoding="utf-8",
    )
    assert _audit_es_module_imports([mod_a, good_consumer]) == []

    bad_consumer = tmp_path / "bad.js"
    bad_consumer.write_text(
        """
import { alpha, doesNotExist } from "./mod_a.js";
import { foo } from "./ghost.js";
""",
        encoding="utf-8",
    )
    errs = _audit_es_module_imports([mod_a, bad_consumer])
    assert any("doesNotExist" in e and "mod_a.js" in e for e in errs), errs
    assert any("missing ghost.js" in e for e in errs), errs

    # All real web_ui/*.js files must resolve cleanly
    real_js_files = sorted(WEB_UI_DIR.glob("*.js"))
    assert _audit_es_module_imports(real_js_files) == []


def test_app_bootstrap_and_all_static_assets_return_200(tmp_path: Path, monkeypatch) -> None:
    import web_api.server as srv

    store = LibraryStore(db_path=tmp_path / "library.db")
    monkeypatch.setattr(srv, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(srv, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(srv, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    client = TestClient(app)

    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "/static/boot_guard.js" in r_root.text
    assert "/static/app.js" in r_root.text

    for fname in build_exe.EXPECTED_WEB_UI_FILES:
        if fname.endswith((".js", ".css")):
            r_static = client.get(f"/static/{fname}")
            assert r_static.status_code == 200, f"/static/{fname} failed with {r_static.status_code}"

    for endpoint in (
        "/api/bootstrap",
        "/api/settings",
        "/api/catalog/status",
        "/api/lightroom/status",
        "/api/jobs/status",
        "/api/library/roots",
        "/api/library/query",
    ):
        r_api = client.get(endpoint)
        assert r_api.status_code == 200, f"{endpoint} failed with {r_api.status_code}"


def test_library_show_all_and_boot_guard_hooks() -> None:
    root = Path(__file__).resolve().parent.parent
    lib_js = (root / "web_ui" / "library.js").read_text(encoding="utf-8")
    assert "setShowAllMode" in lib_js
    assert "loadMoreShowAll" in lib_js
    assert "btn-lib-show-all-toggle" in lib_js

    guard_js = (root / "web_ui" / "boot_guard.js").read_text(encoding="utf-8")
    assert "boot-guard-banner" in guard_js
    app_js = (root / "web_ui" / "app.js").read_text(encoding="utf-8")
    assert "__dupfinderBooted = true" in app_js
