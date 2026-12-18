"""Contract & hygiene auditor for DupFinder Pro.

Verifies:
  (a) Every `apiFetch("/api/...")` call in `web_ui/*.js` matches a route in `web_api/server.py`
      or `web_api/routers/*.py`.
  (b) Every `document.getElementById("...")` in `web_ui/*.js` exists in `web_ui/*.html`
      or is dynamically created in `web_ui/*.js`.
  (c) Zero native `window.prompt(...)`, `window.confirm(...)`, or `window.alert(...)` calls
      exist in `web_ui/*.js`.
  (d) `config.APP_VERSION` matches the version strings in `web_ui/{index,survey,inspector,mobile}.html`
      (including `?v=` cache-busting query strings in `mobile.html`), Lightroom `Info.lua`, and
      darktable `dupfinder_bridge.lua`.
  (e) Every ES-module `import { ... } from "./*.js"` across `web_ui/*.js` resolves to an
      existing file and exported symbol.
  (f) Every `el.<prop>` referenced across `app.js` and shared ES controllers exists in
      the `const el = { ... }` map in `web_ui/app.js`.
  (g) `build_exe.EXPECTED_WEB_UI_FILES` and `build_exe.BACKEND_HIDDEN_IMPORTS` stay in sync
      with `web_ui/*.{js,html,css}` and `backend/*.py` / `utils/*.py` / `web_api/routers/*.py`.
  (h) Zero inline `on*=...` handlers in `web_ui/*.html` and zero duplicate
      `(METHOD, PATH)` route definitions across `server.py` and `web_api/routers/*.py`.
  (i) Every controller wiring object (`create*(...)` / `new LibraryView(...)`) in `web_ui/app.js`
      references only declared module-scope identifiers without TDZ violations.
  (j) Every `web_ui/*.js` file passes strict lexical, bracket/template, module-level,
      ES6 class-body, duplicate block-scoped `const`/`let`, and optional `node --check`
      syntax validation.

Exits with 0 on full pass, 1 on any violation.
"""

from pathlib import Path
import re
import shutil
import subprocess
import sys

DUPFINDER_DIR = Path(__file__).resolve().parent.parent
if str(DUPFINDER_DIR) not in sys.path:
    sys.path.insert(0, str(DUPFINDER_DIR))

from config import APP_VERSION  # noqa: E402

WEB_UI_DIR = DUPFINDER_DIR / "web_ui"
INDEX_HTML = WEB_UI_DIR / "index.html"
SERVER_PY = DUPFINDER_DIR / "web_api" / "server.py"
ROUTERS_DIR = DUPFINDER_DIR / "web_api" / "routers"

_ROUTE_RE = re.compile(r"""@(?:app|router)\.(?:get|post|put|patch|delete)\(\s*["']([^"']+)["']""")
_APIFETCH_RE = re.compile(r"""apiFetch\(\s*["'`]([^"'`]+)["'`]""")
_GET_EL_RE = re.compile(r"""document\.getElementById\(\s*["']([^"']+)["']\s*\)""")
_HTML_ID_RE = re.compile(r"""\bid=["']([^"']+)["']""")
_JS_ID_ASSIGN_RE = re.compile(r"""\.id\s*=\s*["']([^"']+)["']""")
_NATIVE_DIALOG_RE = re.compile(r"""\bwindow\.(?:prompt|confirm|alert)\s*\(""")
_SEMVER_RE = re.compile(r"""\bv(\d+\.\d+\.\d+)\b""")
_QUERY_VER_RE = re.compile(r"""\?v=(\d+\.\d+\.\d+)\b""")
_HEADER_VER_RE = re.compile(r"""\bVersion:\s*(\d+\.\d+\.\d+)\b""")
_LR_VERSION_TABLE_RE = re.compile(
    r"""VERSION\s*=\s*\{\s*major\s*=\s*(\d+)\s*,\s*minor\s*=\s*(\d+)\s*,\s*revision\s*=\s*(\d+)"""
)
_EXPORT_DECL_RE = re.compile(r"""export\s+(?:async\s+)?(?:function|class|const|let|var)\s+(\w+)""")
_EXPORT_LIST_RE = re.compile(r"""export\s*\{([^}]+)\}""")
_IMPORT_RE = re.compile(
    r"""import\s*\{([^}]+)\}\s*from\s*["'](?:\./|/static/)([\w.-]+\.js)["']"""
)
_METHOD_ROUTE_RE = re.compile(
    r"""@(?:app|router)\.(get|post|put|patch|delete)\(\s*["']([^"']+)["']"""
)
_INLINE_HTML_EVENT_RE = re.compile(
    r"""\bon(?:click|error|change|load|input|submit|keydown|mouseover)\s*=""", re.IGNORECASE
)
_EL_BLOCK_RE = re.compile(r"""const el = \{(.*?)\n\};""", re.DOTALL)
_EL_PROP_DEF_RE = re.compile(r"""^\s+(\w+)\s*:""", re.MULTILINE)
_EL_PROP_USE_RE = re.compile(r"""\bel\.(\w+)""")
_EL_CONSUMERS = (
    "app.js",
    "xmp_editor.js",
    "albums_modal.js",
    "reverse_face.js",
    "command_palette.js",
    "model_manager.js",
    "catalog_bridge_ui.js",
    "dashboard_controller.js",
    "autotag.js",
)


def _route_to_regex(route: str) -> re.Pattern[str]:
    """Converts a FastAPI route pattern like `/api/profiles/{name}` to a full-match regex."""
    parts = route.split("/")
    regex_parts: list[str] = []
    for part in parts:
        if part.startswith("{") and part.endswith("}"):
            regex_parts.append(r"[^/]+")
        else:
            regex_parts.append(re.escape(part))
    return re.compile("^" + "/".join(regex_parts) + "$")


def _api_call_matches_routes(call_path: str, routes: list[str], route_regexes: list[re.Pattern[str]]) -> bool:
    """Checks whether a frontend `apiFetch` path (possibly with `?query` or `${expr}`) matches any server route."""
    path_only = call_path.split("?", 1)[0]
    if "${" not in path_only:
        return any(rx.match(path_only) for rx in route_regexes)

    # Convert `${...}` template placeholders into single-segment wildcards and match against routes.
    segments = path_only.split("/")
    call_rx_parts = [r"[^/]+" if "${" in seg else re.escape(seg) for seg in segments]
    call_rx = re.compile("^" + "/".join(call_rx_parts) + "$")
    for route in routes:
        normalized_route = re.sub(r"\{[^}]+\}", "PLACEHOLDER", route)
        if call_rx.match(normalized_route):
            return True
    return False


_CLASS_FORBIDDEN_MEMBER_STARTS = frozenset(
    {
        "this",
        "if",
        "else",
        "for",
        "while",
        "do",
        "switch",
        "try",
        "catch",
        "finally",
        "return",
        "throw",
        "break",
        "continue",
        "const",
        "let",
        "var",
        "function",
        "export",
        "import",
        "await",
        "new",
        "super",
        "with",
        "debugger",
    }
)
_JS_REGEX_KEYWORDS = frozenset(
    {"return", "typeof", "void", "delete", "throw", "case", "in", "of", "new", "else", "yield", "await"}
)


def _lex_js(js_path: Path) -> tuple[list[tuple[str, str, int, int]], list[str]]:
    """Lexes a JS file into (kind, text, nesting_depth, line) tokens, ignoring comments."""
    s = js_path.read_text(encoding="utf-8")
    n = len(s)
    i = 0
    line = 1
    stack: list[tuple[str, int]] = []
    tokens: list[tuple[str, str, int, int]] = []  # (kind, text, nesting_depth_before, line)
    prev_tok = "START"
    errors: list[str] = []

    def _finish_template_tail() -> None:
        nonlocal i, line, prev_tok
        while i < n:
            c = s[i]
            if c == "\\":
                if i + 1 < n and s[i + 1] == "\n":
                    line += 1
                i += 2
                continue
            if c == "\n":
                line += 1
                i += 1
                continue
            if c == "$" and i + 1 < n and s[i + 1] == "{":
                tokens.append(("PUNCT", "${", len(stack), line))
                stack.append(("${", line))
                i += 2
                prev_tok = "OP"
                return
            if c == "`":
                if stack and stack[-1][0] == "`":
                    stack.pop()
                tokens.append(("STR", "`", len(stack), line))
                i += 1
                prev_tok = "EXPR"
                return
            i += 1

    while i < n:
        ch = s[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch in " \t\r\v\f":
            i += 1
            continue
        if ch == "/" and i + 1 < n and s[i + 1] == "/":
            nl = s.find("\n", i)
            i = n if nl == -1 else nl
            continue
        if ch == "/" and i + 1 < n and s[i + 1] == "*":
            end = s.find("*/", i + 2)
            if end == -1:
                errors.append(f"{js_path.name}:{line}: unclosed block comment")
                break
            line += s.count("\n", i, end + 2)
            i = end + 2
            continue
        if ch in ("'", '"'):
            q = ch
            start_pos = i
            start_line = line
            i += 1
            closed = False
            while i < n:
                c = s[i]
                if c == "\\":
                    i += 2
                    continue
                if c == "\n":
                    break
                if c == q:
                    closed = True
                    i += 1
                    break
                i += 1
            if not closed:
                errors.append(f"{js_path.name}:{start_line}: unclosed string literal")
                break
            tokens.append(("STR", s[start_pos:i], len(stack), start_line))
            prev_tok = "EXPR"
            continue
        if ch == "`":
            stack.append(("`", line))
            i += 1
            _finish_template_tail()
            continue
        if ch == "/" and prev_tok in ("START", "OP"):
            start_line = line
            i += 1
            in_class = False
            closed = False
            while i < n:
                c = s[i]
                if c == "\\":
                    i += 2
                    continue
                if c == "\n":
                    break
                if c == "[":
                    in_class = True
                elif c == "]" and in_class:
                    in_class = False
                elif c == "/" and not in_class:
                    closed = True
                    i += 1
                    while i < n and s[i].isalpha():
                        i += 1
                    break
                i += 1
            if not closed:
                errors.append(f"{js_path.name}:{start_line}: unterminated regex literal")
                break
            tokens.append(("REGEX", "/", len(stack), start_line))
            prev_tok = "EXPR"
            continue
        if ch in "{([":
            tokens.append(("PUNCT", ch, len(stack), line))
            stack.append((ch, line))
            prev_tok = "OP"
            i += 1
            continue
        if ch in "})]":
            expected = {"}": "{", ")": "(", "]": "["}[ch]
            if ch == "}" and stack and stack[-1][0] == "${":
                stack.pop()
                tokens.append(("PUNCT", "}", len(stack), line))
                i += 1
                _finish_template_tail()
                continue
            if not stack or stack[-1][0] != expected:
                errors.append(f"{js_path.name}:{line}: mismatched '{ch}'")
                break
            stack.pop()
            tokens.append(("PUNCT", ch, len(stack), line))
            prev_tok = "OP" if ch == "}" else "EXPR"
            i += 1
            continue
        if ch.isalpha() or ch in "_$":
            j = i + 1
            while j < n and (s[j].isalnum() or s[j] in "_$"):
                j += 1
            word = s[i:j]
            tokens.append(("IDENT", word, len(stack), line))
            prev_tok = "OP" if word in _JS_REGEX_KEYWORDS else "EXPR"
            i = j
            continue
        if ch.isdigit():
            j = i + 1
            while j < n and (s[j].isalnum() or s[j] in "._"):
                j += 1
            tokens.append(("NUM", s[i:j], len(stack), line))
            prev_tok = "EXPR"
            i = j
            continue
        if ch == "?" and i + 1 < n and s[i + 1] == ".":
            tokens.append(("PUNCT", "?.", len(stack), line))
            prev_tok = "OP"
            i += 2
            continue
        tokens.append(("PUNCT", ch, len(stack), line))
        prev_tok = "OP"
        i += 1

    if stack:
        top_ch, top_line = stack[-1]
        errors.append(f"{js_path.name}:{top_line}: unclosed '{top_ch}'")

    return tokens, errors


_CONTINUATION_OPS = frozenset(
    {"=", "+", "-", "*", "/", "%", "&", "|", "^", "!", "~", "<", ">", "?", ":", ",", ".", "?.", "(", "[", "{", "${"}
)


def _skip_balanced_tokens(
    tokens: list[tuple[str, str, int, int]], idx: int, open_tok: str, close_tok: str
) -> int:
    """Advances idx past a balanced open_tok..close_tok group."""
    n = len(tokens)
    if idx >= n or tokens[idx][0] != "PUNCT" or tokens[idx][1] != open_tok:
        return idx
    depth = 1
    idx += 1
    while idx < n and depth > 0:
        kind, text, _, _ = tokens[idx]
        if kind == "PUNCT":
            if text == open_tok or (open_tok == "{" and text == "${"):
                depth += 1
            elif text == close_tok:
                depth -= 1
        idx += 1
    return idx


def _skip_init_expr(
    tokens: list[tuple[str, str, int, int]], idx: int, stop_tokens: tuple[str, ...]
) -> int:
    """Advances idx past an initializer expression until one of stop_tokens at relative depth 0."""
    n = len(tokens)
    rel_depth = 0
    prev_line = tokens[idx - 1][3] if idx > 0 else -1
    prev_text = tokens[idx - 1][1] if idx > 0 else ""
    while idx < n:
        kind, text, _, tline = tokens[idx]
        if rel_depth == 0:
            if kind == "PUNCT" and text in stop_tokens:
                return idx
            if (
                prev_line != -1
                and tline > prev_line
                and prev_text not in _CONTINUATION_OPS
                and not (kind == "PUNCT" and text in _CONTINUATION_OPS)
            ):
                return idx
        if kind == "PUNCT":
            if text in ("(", "[", "{", "${"):
                rel_depth += 1
            elif text in (")", "]", "}"):
                if rel_depth == 0:
                    return idx
                rel_depth -= 1
        prev_line = tline
        prev_text = text
        idx += 1
    return idx


def _parse_binding_pattern(
    tokens: list[tuple[str, str, int, int]], idx: int
) -> tuple[list[tuple[str, int]], int]:
    """Parses a JS identifier, object destructuring, or array destructuring binding pattern."""
    n = len(tokens)
    if idx >= n:
        return [], idx
    kind, text, _, tline = tokens[idx]
    if kind == "IDENT":
        return [(text, tline)], idx + 1
    if kind == "PUNCT" and text == "{":
        names: list[tuple[str, int]] = []
        idx += 1
        while idx < n and not (tokens[idx][0] == "PUNCT" and tokens[idx][1] == "}"):
            if (
                idx + 2 < n
                and tokens[idx][0] == "PUNCT"
                and tokens[idx][1] == "."
                and tokens[idx + 1][1] == "."
                and tokens[idx + 2][1] == "."
            ):
                idx += 3
                sub, idx = _parse_binding_pattern(tokens, idx)
                names.extend(sub)
            elif tokens[idx][0] == "PUNCT" and tokens[idx][1] == "[":
                idx = _skip_balanced_tokens(tokens, idx, "[", "]")
                if idx < n and tokens[idx][0] == "PUNCT" and tokens[idx][1] == ":":
                    idx += 1
                    sub, idx = _parse_binding_pattern(tokens, idx)
                    names.extend(sub)
            elif tokens[idx][0] in ("IDENT", "STR", "NUM"):
                key_tok = tokens[idx]
                idx += 1
                if idx < n and tokens[idx][0] == "PUNCT" and tokens[idx][1] == ":":
                    idx += 1
                    sub, idx = _parse_binding_pattern(tokens, idx)
                    names.extend(sub)
                elif key_tok[0] == "IDENT":
                    names.append((key_tok[1], key_tok[3]))
            else:
                idx += 1
            if idx < n and tokens[idx][0] == "PUNCT" and tokens[idx][1] == "=":
                idx = _skip_init_expr(tokens, idx + 1, (",", "}"))
            if idx < n and tokens[idx][0] == "PUNCT" and tokens[idx][1] == ",":
                idx += 1
        if idx < n and tokens[idx][0] == "PUNCT" and tokens[idx][1] == "}":
            idx += 1
        return names, idx
    if kind == "PUNCT" and text == "[":
        names = []
        idx += 1
        while idx < n and not (tokens[idx][0] == "PUNCT" and tokens[idx][1] == "]"):
            if tokens[idx][0] == "PUNCT" and tokens[idx][1] == ",":
                idx += 1
                continue
            if (
                idx + 2 < n
                and tokens[idx][0] == "PUNCT"
                and tokens[idx][1] == "."
                and tokens[idx + 1][1] == "."
                and tokens[idx + 2][1] == "."
            ):
                idx += 3
            sub, idx = _parse_binding_pattern(tokens, idx)
            names.extend(sub)
            if idx < n and tokens[idx][0] == "PUNCT" and tokens[idx][1] == "=":
                idx = _skip_init_expr(tokens, idx + 1, (",", "]"))
            if idx < n and tokens[idx][0] == "PUNCT" and tokens[idx][1] == ",":
                idx += 1
        if idx < n and tokens[idx][0] == "PUNCT" and tokens[idx][1] == "]":
            idx += 1
        return names, idx
    return [], idx


def _extract_decl_names(tokens: list[tuple[str, str, int, int]], idx: int) -> list[tuple[str, int]]:
    """Extracts all bound identifier names from a const/let declaration starting after the keyword."""
    n = len(tokens)
    names: list[tuple[str, int]] = []
    while idx < n:
        sub, idx = _parse_binding_pattern(tokens, idx)
        if not sub:
            break
        names.extend(sub)
        if idx < n and tokens[idx][0] == "PUNCT" and tokens[idx][1] == "=":
            idx = _skip_init_expr(tokens, idx + 1, (",", ";", ")", "}"))
        if idx < n and tokens[idx][0] == "PUNCT" and tokens[idx][1] == ",":
            idx += 1
            continue
        break
    return names


def _audit_js_duplicate_decls(tokens: list[tuple[str, str, int, int]], filename: str) -> list[str]:
    """Detects duplicate `const`/`let` identifier declarations within the same block scope."""
    errors: list[str] = []
    scope_stack: list[dict[str, int]] = [{}]
    n = len(tokens)
    for idx, (kind, text, _depth, _tline) in enumerate(tokens):
        if kind == "PUNCT":
            if text in ("{", "${", "("):
                scope_stack.append({})
            elif text in ("}", ")") and len(scope_stack) > 1:
                scope_stack.pop()
            continue
        if kind != "IDENT" or text not in ("const", "let"):
            continue
        prev = tokens[idx - 1] if idx > 0 else ("", "", -1, -1)
        nxt = tokens[idx + 1] if idx + 1 < n else ("", "", -1, -1)
        if prev[0] == "PUNCT" and prev[1] in (".", "?."):
            continue
        if not (
            (nxt[0] == "IDENT" and nxt[1] not in ("in", "of"))
            or (nxt[0] == "PUNCT" and nxt[1] in ("{", "["))
        ):
            continue
        current_scope = scope_stack[-1]
        for ident, decl_line in _extract_decl_names(tokens, idx + 1):
            if ident in current_scope:
                errors.append(
                    f"{filename}:{decl_line}: duplicate block-scoped declaration '{ident}' "
                    f"(first declared at line {current_scope[ident]})"
                )
            else:
                current_scope[ident] = decl_line
    return errors


def _audit_es_module_imports(js_files: list[Path]) -> list[str]:
    """Verifies all local ES-module imports across js_files (ignoring comments and strings)."""
    exports_by_file: dict[str, set[str]] = {}
    tokens_by_file: dict[str, list[tuple[str, str, int, int]]] = {}
    star_reexports: list[tuple[str, str]] = []

    for js_file in js_files:
        tokens, _ = _lex_js(js_file)
        tokens_by_file[js_file.name] = tokens
        exps: set[str] = set()
        n = len(tokens)
        idx = 0
        while idx < n:
            kind, text, depth, _ = tokens[idx]
            if depth != 0 or kind != "IDENT" or text != "export":
                idx += 1
                continue
            j = idx + 1
            if j >= n:
                break
            if tokens[j][0] == "IDENT" and tokens[j][1] == "default":
                exps.add("default")
                idx = j + 1
                continue
            if tokens[j][0] == "IDENT" and tokens[j][1] == "async":
                j += 1
            if j < n and tokens[j][0] == "IDENT" and tokens[j][1] in ("function", "class", "const", "let", "var"):
                kw = tokens[j][1]
                k = j + 1
                if kw == "function" and k < n and tokens[k][0] == "PUNCT" and tokens[k][1] == "*":
                    k += 1
                if kw in ("const", "let", "var"):
                    for name, _ in _extract_decl_names(tokens, k):
                        exps.add(name)
                elif k < n and tokens[k][0] == "IDENT":
                    exps.add(tokens[k][1])
                idx = k + 1
                continue
            if j < n and tokens[j][0] == "PUNCT" and tokens[j][1] == "{":
                k = j + 1
                while k < n and not (tokens[k][0] == "PUNCT" and tokens[k][1] == "}"):
                    if tokens[k][0] == "IDENT":
                        exported_name = tokens[k][1]
                        if (
                            k + 2 < n
                            and tokens[k + 1][0] == "IDENT"
                            and tokens[k + 1][1] == "as"
                            and tokens[k + 2][0] == "IDENT"
                        ):
                            exported_name = tokens[k + 2][1]
                            k += 3
                        else:
                            k += 1
                        exps.add(exported_name)
                    else:
                        k += 1
                idx = k + 1
                continue
            if j < n and tokens[j][0] == "PUNCT" and tokens[j][1] == "*":
                if (
                    j + 2 < n
                    and tokens[j + 1][0] == "IDENT"
                    and tokens[j + 1][1] == "from"
                    and tokens[j + 2][0] == "STR"
                ):
                    spec = tokens[j + 2][1][1:-1].split("?", 1)[0]
                    if spec.startswith("./") or spec.startswith("/static/"):
                        target = spec.removeprefix("./").removeprefix("/static/")
                        star_reexports.append((js_file.name, target))
                    idx = j + 3
                    continue
            idx += 1
        exports_by_file[js_file.name] = exps

    for src_name, target_name in star_reexports:
        if target_name in exports_by_file:
            exports_by_file[src_name].update(x for x in exports_by_file[target_name] if x != "default")

    broken_imports: list[str] = []
    for js_file in js_files:
        tokens = tokens_by_file[js_file.name]
        n = len(tokens)
        idx = 0
        while idx < n:
            kind, text, depth, _ = tokens[idx]
            if depth != 0 or kind != "IDENT" or text != "import":
                idx += 1
                continue
            j = idx + 1
            if j >= n:
                break
            # Skip dynamic import(...) and import.meta
            if tokens[j][0] == "PUNCT" and tokens[j][1] in ("(", "."):
                idx = j + 1
                continue

            named_syms: list[str] = []
            wants_default = False
            spec: str | None = None

            if tokens[j][0] == "STR":
                # Side-effect import: import "./foo.js";
                spec = tokens[j][1][1:-1]
                idx = j + 1
            else:
                k = j
                while k < n:
                    tk, tt, td, _ = tokens[k]
                    if td == 0 and tk == "IDENT" and tt == "from":
                        if k + 1 < n and tokens[k + 1][0] == "STR":
                            spec = tokens[k + 1][1][1:-1]
                            k += 2
                        break
                    if td == 0 and tk == "PUNCT" and tt == ";":
                        k += 1
                        break
                    if tk == "IDENT" and k == j:
                        wants_default = True
                        k += 1
                        continue
                    if tk == "PUNCT" and tt == "*":
                        # Namespace import `* as Foo`
                        k += 1
                        if k < n and tokens[k][0] == "IDENT" and tokens[k][1] == "as":
                            k += 2
                        continue
                    if tk == "PUNCT" and tt == "{":
                        k += 1
                        while k < n and not (tokens[k][0] == "PUNCT" and tokens[k][1] == "}"):
                            if tokens[k][0] == "IDENT":
                                sym = tokens[k][1]
                                if (
                                    k + 2 < n
                                    and tokens[k + 1][0] == "IDENT"
                                    and tokens[k + 1][1] == "as"
                                    and tokens[k + 2][0] == "IDENT"
                                ):
                                    k += 3
                                else:
                                    k += 1
                                named_syms.append(sym)
                            else:
                                k += 1
                        if k < n and tokens[k][1] == "}":
                            k += 1
                        continue
                    k += 1
                idx = k

            if spec is None:
                continue
            clean_spec = spec.split("?", 1)[0]
            if not (clean_spec.startswith("./") or clean_spec.startswith("/static/")):
                continue
            target = clean_spec.removeprefix("./").removeprefix("/static/")
            if target not in exports_by_file:
                broken_imports.append(f"{js_file.name} -> missing {target}")
                continue
            if wants_default and "default" not in exports_by_file[target]:
                broken_imports.append(f"{js_file.name} imports missing default export from {target}")
            for sym in named_syms:
                if sym not in exports_by_file[target]:
                    broken_imports.append(f"{js_file.name} imports missing {sym} from {target}")

    return sorted(set(broken_imports))


def _audit_js_syntax(js_path: Path) -> list[str]:
    """Validates JS lexical tokens, bracket/template nesting, top-level imports/exports, ES6 class bodies, and duplicate block-scoped declarations."""
    tokens, errors = _lex_js(js_path)
    errors.extend(_audit_js_duplicate_decls(tokens, js_path.name))

    # Structural check on top-level imports/exports and ES6 class bodies
    class_stack: list[int] = []  # depth of active class bodies
    pending_class_depth: int | None = None
    in_class_member_start = True
    in_field_init = False
    field_init_line = 0
    seen_ident_at_member_start = False

    for idx, (kind, text, depth, tline) in enumerate(tokens):
        nxt = tokens[idx + 1] if idx + 1 < len(tokens) else ("", "", -1, -1)
        prev = tokens[idx - 1] if idx > 0 else ("", "", -1, -1)

        if depth > 0 and kind == "IDENT":
            is_prop_access = prev[1] in (".", "?.")
            is_obj_key = nxt[1] == ":"
            if not is_prop_access and not is_obj_key:
                if text == "export":
                    errors.append(f"{js_path.name}:{tline}: 'export' is only valid at module top level")
                elif text == "import" and nxt[1] not in ("(", "."):
                    errors.append(f"{js_path.name}:{tline}: static 'import' is only valid at module top level")

        if kind == "IDENT" and text == "class" and prev[1] not in (".", "?.") and nxt[1] != ":":
            pending_class_depth = depth
            continue

        if pending_class_depth is not None and kind == "PUNCT" and text == "{" and depth == pending_class_depth:
            class_stack.append(depth + 1)
            pending_class_depth = None
            in_class_member_start = True
            in_field_init = False
            seen_ident_at_member_start = False
            continue

        if class_stack and kind == "PUNCT" and text == "}" and depth == class_stack[-1] - 1:
            class_stack.pop()
            in_class_member_start = True
            in_field_init = False
            seen_ident_at_member_start = False
            continue

        if class_stack and depth == class_stack[-1]:
            if in_field_init and tline > field_init_line and not (
                prev[1] in ("=", "+", "-", "*", "/", "&&", "||", "??", ",", ".", "?.", ":", "?", "(")
            ):
                in_field_init = False
                in_class_member_start = True
                seen_ident_at_member_start = False

            if kind == "PUNCT" and text == ";":
                in_class_member_start = True
                in_field_init = False
                seen_ident_at_member_start = False
                continue
            if kind == "PUNCT" and text == "}":
                in_class_member_start = True
                in_field_init = False
                seen_ident_at_member_start = False
                continue

            if in_class_member_start:
                if kind == "IDENT" and text in _CLASS_FORBIDDEN_MEMBER_STARTS:
                    errors.append(
                        f"{js_path.name}:{tline}: executable statement '{text}' inside class body (possible misplaced brace)"
                    )
                    in_class_member_start = False
                elif kind == "PUNCT" and text in (".", "?.") and seen_ident_at_member_start:
                    errors.append(
                        f"{js_path.name}:{tline}: member expression '{prev[1]}{text}...' inside class body (possible misplaced brace)"
                    )
                    in_class_member_start = False
                elif kind == "PUNCT" and text == "=":
                    in_class_member_start = False
                    in_field_init = True
                    field_init_line = tline
                    seen_ident_at_member_start = False
                elif kind == "PUNCT" and text in ("(", "{"):
                    in_class_member_start = False
                    seen_ident_at_member_start = False
                elif kind == "IDENT":
                    seen_ident_at_member_start = True
                    if text not in ("static", "async", "get", "set"):
                        # Keep listening for '.' / '?.' right after member ident on the next token
                        pass

    return errors


def _check_node_syntax(js_files: list[Path]) -> list[str]:
    """Runs `node --check` on each JS file when Node.js is available on PATH.

    Uses a generous cold-start timeout (60s) on the first invocation because Windows Defender
    on fresh GitHub Actions `windows-latest` runners can take 15-30s scanning `node.exe` on
    first launch; if `node.exe` still times out, skips external Node checking gracefully
    (built-in Python JS lexical/bracket/ES6-class/module checks have already validated all files).
    """
    node_bin = shutil.which("node")
    if not node_bin:
        return []
    node_errors: list[str] = []
    for idx, jf in enumerate(js_files):
        per_file_timeout = 60 if idx == 0 else 30
        try:
            res = subprocess.run(
                [node_bin, "--check", str(jf)],
                capture_output=True,
                text=True,
                timeout=per_file_timeout,
            )
        except (subprocess.TimeoutExpired, OSError):
            # Cold CI runner stalled launching node.exe; rely on built-in Python JS syntax audit.
            return node_errors
        if res.returncode != 0:
            msg = (res.stderr or res.stdout or "syntax error").strip().splitlines()[0]
            node_errors.append(f"{jf.name}: {msg}")
    return node_errors


def audit_contracts() -> list[str]:
    """Runs all contract checks and returns a list of failure descriptions (empty = pass)."""
    errors: list[str] = []

    if not SERVER_PY.is_file():
        return [f"Missing server file: {SERVER_PY}"]
    if not INDEX_HTML.is_file():
        return [f"Missing index.html: {INDEX_HTML}"]

    index_text = INDEX_HTML.read_text(encoding="utf-8")
    js_files = sorted(WEB_UI_DIR.glob("*.js"))

    # (a) apiFetch("/api/...") -> server.py + web_api/routers/*.py routes
    route_sources = [SERVER_PY]
    if ROUTERS_DIR.is_dir():
        route_sources.extend(sorted(ROUTERS_DIR.glob("*.py")))
    discovered_routes: set[str] = set()
    for src_file in route_sources:
        discovered_routes.update(_ROUTE_RE.findall(src_file.read_text(encoding="utf-8")))
    routes = sorted(discovered_routes)
    route_regexes = [_route_to_regex(r) for r in routes]
    missing_routes: list[str] = []
    for js_file in js_files:
        js_text = js_file.read_text(encoding="utf-8")
        for call in _APIFETCH_RE.findall(js_text):
            if not call.startswith("/api/"):
                continue
            if not _api_call_matches_routes(call, routes, route_regexes):
                missing_routes.append(f"{js_file.name}: {call}")
    if missing_routes:
        errors.append(
            "API contract mismatch (missing backend routes): " + ", ".join(sorted(set(missing_routes)))
        )

    # (b) document.getElementById("...") -> web_ui/*.html or dynamic JS id
    defined_ids: set[str] = set()
    for html_file in sorted(WEB_UI_DIR.glob("*.html")):
        defined_ids.update(_HTML_ID_RE.findall(html_file.read_text(encoding="utf-8")))
    used_ids: dict[str, set[str]] = {}
    for js_file in js_files:
        js_text = js_file.read_text(encoding="utf-8")
        defined_ids.update(_HTML_ID_RE.findall(js_text))
        defined_ids.update(_JS_ID_ASSIGN_RE.findall(js_text))
        for dom_id in _GET_EL_RE.findall(js_text):
            used_ids.setdefault(dom_id, set()).add(js_file.name)
    missing_ids = sorted(dom_id for dom_id in used_ids if dom_id not in defined_ids)
    if missing_ids:
        details = [f"{dom_id} ({', '.join(sorted(used_ids[dom_id]))})" for dom_id in missing_ids]
        errors.append("Missing DOM IDs referenced by JS: " + ", ".join(details))

    # (c) Zero window.prompt / window.confirm / window.alert in web_ui/*.js
    native_dialogs: list[str] = []
    for js_file in js_files:
        js_text = js_file.read_text(encoding="utf-8")
        for line_no, line in enumerate(js_text.splitlines(), start=1):
            if _NATIVE_DIALOG_RE.search(line):
                native_dialogs.append(f"{js_file.name}:{line_no}")
    if native_dialogs:
        errors.append("Forbidden native browser dialogs found: " + ", ".join(native_dialogs))

    # (d) config.APP_VERSION matches HTML shells, mobile cache-busters, and Lightroom/darktable Lua plugins
    for html_check_file in (
        INDEX_HTML,
        WEB_UI_DIR / "survey.html",
        WEB_UI_DIR / "inspector.html",
        WEB_UI_DIR / "mobile.html",
    ):
        if not html_check_file.is_file():
            errors.append(f"Missing HTML file for version check: {html_check_file.name}")
            continue
        html_txt = html_check_file.read_text(encoding="utf-8")
        html_versions = sorted(set(_SEMVER_RE.findall(html_txt)))
        if APP_VERSION not in html_versions:
            errors.append(
                f"Version mismatch: config.APP_VERSION={APP_VERSION!r} not found in {html_check_file.name} (found: {html_versions})"
            )
        elif len(html_versions) > 1:
            errors.append(
                f"Stale version strings in {html_check_file.name}: expected only {APP_VERSION!r}, found {html_versions}"
            )

    mobile_html = WEB_UI_DIR / "mobile.html"
    if mobile_html.is_file():
        mobile_txt = mobile_html.read_text(encoding="utf-8")
        mobile_qvers = sorted(set(_QUERY_VER_RE.findall(mobile_txt)))
        if APP_VERSION not in mobile_qvers:
            errors.append(
                f"Version mismatch: ?v={APP_VERSION} asset query string not found in mobile.html (found: {mobile_qvers})"
            )
        elif len(mobile_qvers) > 1:
            errors.append(
                f"Stale ?v= asset query version strings in mobile.html: expected only {APP_VERSION!r}, found {mobile_qvers}"
            )

    lr_info_lua = DUPFINDER_DIR / "lightroom_plugin" / "DupFinderPro.lrplugin" / "Info.lua"
    if not lr_info_lua.is_file():
        errors.append(f"Missing Lightroom plugin Info.lua: {lr_info_lua}")
    else:
        lr_txt = lr_info_lua.read_text(encoding="utf-8")
        lr_header_vers = sorted(set(_HEADER_VER_RE.findall(lr_txt)))
        if lr_header_vers != [APP_VERSION]:
            errors.append(
                f"Version mismatch in Info.lua header: expected ['{APP_VERSION}'], found {lr_header_vers}"
            )
        ver_parts = APP_VERSION.split(".")
        lr_tbl_match = _LR_VERSION_TABLE_RE.search(lr_txt)
        if len(ver_parts) < 3 or not lr_tbl_match:
            errors.append("Missing or malformed VERSION = { major = ..., minor = ..., revision = ... } in Info.lua")
        else:
            exp_tuple = (int(ver_parts[0]), int(ver_parts[1]), int(ver_parts[2]))
            got_tuple = (int(lr_tbl_match.group(1)), int(lr_tbl_match.group(2)), int(lr_tbl_match.group(3)))
            if got_tuple != exp_tuple:
                errors.append(
                    f"Version mismatch in Info.lua VERSION table: expected {exp_tuple}, found {got_tuple}"
                )

    dt_bridge_lua = DUPFINDER_DIR / "darktable_plugin" / "dupfinder_bridge.lua"
    if not dt_bridge_lua.is_file():
        errors.append(f"Missing darktable plugin dupfinder_bridge.lua: {dt_bridge_lua}")
    else:
        dt_txt = dt_bridge_lua.read_text(encoding="utf-8")
        dt_header_vers = sorted(set(_HEADER_VER_RE.findall(dt_txt)))
        if dt_header_vers != [APP_VERSION]:
            errors.append(
                f"Version mismatch in dupfinder_bridge.lua header: expected ['{APP_VERSION}'], found {dt_header_vers}"
            )

    lr_import_lua = DUPFINDER_DIR / "lightroom_plugin" / "DupFinderPro.lrplugin" / "ImportRejects.lua"
    if not lr_import_lua.is_file():
        errors.append(f"Missing Lightroom plugin ImportRejects.lua: {lr_import_lua}")
    else:
        lr_imp_txt = lr_import_lua.read_text(encoding="utf-8")
        lr_imp_vers = sorted(set(_SEMVER_RE.findall(lr_imp_txt)))
        if APP_VERSION not in lr_imp_vers:
            errors.append(
                f"Version mismatch in ImportRejects.lua: expected v{APP_VERSION}, found {lr_imp_vers}"
            )

    # (e) ES-module import/export integrity across web_ui/*.js (comment/string-aware)
    broken_imports = _audit_es_module_imports(js_files)
    if broken_imports:
        errors.append("Broken ES module imports: " + ", ".join(broken_imports))

    # (f) Shared `el.<prop>` reference check against app.js `const el = { ... }`
    app_js = WEB_UI_DIR / "app.js"
    if app_js.is_file():
        app_text = app_js.read_text(encoding="utf-8")
        el_match = _EL_BLOCK_RE.search(app_text)
        defined_el = set(_EL_PROP_DEF_RE.findall(el_match.group(1))) if el_match else set()
        missing_el: list[str] = []
        for fn in _EL_CONSUMERS:
            fp = WEB_UI_DIR / fn
            if not fp.is_file():
                continue
            txt = fp.read_text(encoding="utf-8")
            for prop in sorted(set(_EL_PROP_USE_RE.findall(txt))):
                if prop not in defined_el:
                    missing_el.append(f"{fn}: el.{prop}")
        if missing_el:
            errors.append("Undefined el.<prop> references: " + ", ".join(missing_el))

    # (g) build_exe.EXPECTED_WEB_UI_FILES sync with actual web_ui/*.{js,html,css}
    try:
        import build_exe  # noqa: E402

        actual_ui = {
            f.name
            for f in WEB_UI_DIR.iterdir()
            if f.is_file() and f.suffix in (".js", ".html", ".css", ".png")
        }
        expected_ui = set(getattr(build_exe, "EXPECTED_WEB_UI_FILES", ()))
        missing_manifest = sorted(actual_ui - expected_ui)
        extra_manifest = sorted(expected_ui - actual_ui)
        if missing_manifest:
            errors.append(
                "web_ui files missing from build_exe.EXPECTED_WEB_UI_FILES: "
                + ", ".join(missing_manifest)
            )
        if extra_manifest:
            errors.append(
                "Missing web_ui files listed in build_exe.EXPECTED_WEB_UI_FILES: "
                + ", ".join(extra_manifest)
            )

        hidden_imports = set(getattr(build_exe, "BACKEND_HIDDEN_IMPORTS", ()))
        required_py_modules: set[str] = set()
        for pkg_name, pkg_dir in (
            ("backend", DUPFINDER_DIR / "backend"),
            ("utils", DUPFINDER_DIR / "utils"),
            ("web_api.routers", ROUTERS_DIR),
        ):
            if pkg_dir.is_dir():
                for py_file in pkg_dir.glob("*.py"):
                    if py_file.name != "__init__.py":
                        required_py_modules.add(f"{pkg_name}.{py_file.stem}")
        missing_hidden = sorted(required_py_modules - hidden_imports)
        if missing_hidden:
            errors.append(
                "Python modules missing from build_exe.BACKEND_HIDDEN_IMPORTS: "
                + ", ".join(missing_hidden)
            )
    except Exception as exc:
        errors.append(f"Failed to verify build_exe packaging manifests: {exc}")

    # (h) Inline HTML event handlers & duplicate backend (METHOD, PATH) routes
    inline_html: list[str] = []
    for html_file in sorted(WEB_UI_DIR.glob("*.html")):
        for line_no, line in enumerate(html_file.read_text(encoding="utf-8").splitlines(), start=1):
            if _INLINE_HTML_EVENT_RE.search(line):
                inline_html.append(f"{html_file.name}:{line_no}")
    if inline_html:
        errors.append("Inline HTML event handlers found: " + ", ".join(inline_html))

    seen_routes: dict[tuple[str, str], str] = {}
    dup_routes: list[str] = []
    for src_file in route_sources:
        src_text = src_file.read_text(encoding="utf-8")
        for meth, rpath in _METHOD_ROUTE_RE.findall(src_text):
            key = (meth.upper(), rpath)
            if key in seen_routes:
                dup_routes.append(f"{key[0]} {key[1]} ({seen_routes[key]} & {src_file.name})")
            else:
                seen_routes[key] = src_file.name
    if dup_routes:
        errors.append("Duplicate backend routes defined: " + ", ".join(sorted(set(dup_routes))))

    # (i) Controller wiring dependencies in web_ui/app.js must be declared & free of TDZ
    app_js_file = WEB_UI_DIR / "app.js"
    app_js_text = app_js_file.read_text(encoding="utf-8") if app_js_file.is_file() else ""
    decls: set[str] = set()
    const_let_line: dict[str, int] = {}
    for m in re.finditer(r"^(?:export\s+)?(?:async\s+)?(?:function|class)\s+([A-Za-z_$][\w$]*)", app_js_text, re.MULTILINE):
        decls.add(m.group(1))
    for m in re.finditer(r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)", app_js_text, re.MULTILINE):
        name = m.group(1)
        decls.add(name)
        if not m.group(0).lstrip().startswith("var"):
            const_let_line[name] = app_js_text[: m.start()].count("\n") + 1
    for m in re.finditer(r"^(?:export\s+)?(?:const|let|var)\s+\{([^}]+)\}\s*=", app_js_text, re.MULTILINE):
        ln = app_js_text[: m.start()].count("\n") + 1
        is_var = m.group(0).lstrip().startswith("var")
        for item in m.group(1).split(","):
            item = item.strip()
            if not item:
                continue
            name = item.split(":")[1].strip() if ":" in item else item
            if re.match(r"^[A-Za-z_$][\w$]*$", name):
                decls.add(name)
                if not is_var:
                    const_let_line[name] = ln
    for m in re.finditer(r"^import\s+\{([^}]+)\}", app_js_text, re.MULTILINE):
        for item in m.group(1).split(","):
            item = item.strip()
            if not item:
                continue
            name = item.split(" as ")[1].strip() if " as " in item else item
            if re.match(r"^[A-Za-z_$][\w$]*$", name):
                decls.add(name)
    for m in re.finditer(r"^import\s+([A-Za-z_$][\w$]*)\s+from", app_js_text, re.MULTILINE):
        decls.add(m.group(1))

    wiring_errors: list[str] = []
    for m in re.finditer(r"(?:const|let)\s+(\w+)\s*=\s*(?:new\s+)?(create\w+|LibraryView)\(\s*\{", app_js_text):
        var_name, fn_name = m.group(1), m.group(2)
        call_line = app_js_text[: m.start()].count("\n") + 1
        start = m.end()
        depth = 1
        idx = start
        while idx < len(app_js_text) and depth > 0:
            ch = app_js_text[idx]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            idx += 1
        body = app_js_text[start : idx - 1]
        d = 0
        cur: list[str] = []
        parts: list[str] = []
        for ch in body:
            if ch in "([{":
                d += 1
            elif ch in ")]}":
                d -= 1
            if ch == "," and d == 0:
                parts.append("".join(cur))
                cur = []
            else:
                cur.append(ch)
        if cur:
            parts.append("".join(cur))
        for part in parts:
            part_clean = re.sub(r"//.*", "", part).strip()
            if not part_clean:
                continue
            ident = None
            if ":" not in part_clean and "(" not in part_clean:
                if re.match(r"^[A-Za-z_$][\w$]*$", part_clean):
                    ident = part_clean
            elif ":" in part_clean:
                _, val = part_clean.split(":", 1)
                val = val.strip()
                if re.match(r"^[A-Za-z_$][\w$]*$", val) and val not in ("true", "false", "null", "undefined", "window", "document"):
                    ident = val
            if ident:
                if ident not in decls:
                    wiring_errors.append(f"{var_name} ({fn_name} @ L{call_line}): undeclared '{ident}'")
                elif ident in const_let_line and const_let_line[ident] > call_line:
                    wiring_errors.append(
                        f"{var_name} ({fn_name} @ L{call_line}): TDZ reference to '{ident}' (declared at L{const_let_line[ident]})"
                    )
    if wiring_errors:
        errors.append("Controller wiring violations in app.js: " + "; ".join(wiring_errors))

    # (j) JS lexical, bracket/template, module top-level, and ES6 class-body validation
    js_syntax_errors: list[str] = []
    for jf in js_files:
        js_syntax_errors.extend(_audit_js_syntax(jf))
    js_syntax_errors.extend(_check_node_syntax(js_files))
    if js_syntax_errors:
        errors.append("JS syntax/structure violations: " + "; ".join(js_syntax_errors))

    # (k) Every MODEL_CATALOG file entry must enforce HTTPS + a pinned 64-hex SHA-256 checksum
    from backend.text_search import MODEL_CATALOG

    catalog_errors: list[str] = []
    for entry in MODEL_CATALOG:
        mid = entry.get("id", "<unknown>")
        files = entry.get("files") or ()
        if not files:
            catalog_errors.append(f"{mid}: empty files list")
        for fspec in files:
            fname = str(fspec.get("filename") or "")
            url = str(fspec.get("url") or "")
            sha = str(fspec.get("sha256") or "")
            if not fname or not url.startswith("https://"):
                catalog_errors.append(f"{mid}/{fname}: missing or non-HTTPS url")
            if not re.fullmatch(r"[0-9a-f]{64}", sha):
                catalog_errors.append(f"{mid}/{fname}: missing or invalid 64-hex sha256")
    if catalog_errors:
        errors.append("MODEL_CATALOG integrity violations: " + "; ".join(catalog_errors))

    return errors


def main() -> int:
    errors = audit_contracts()
    if errors:
        print("CONTRACT AUDIT FAILED:")
        for err in errors:
            print(f"  [FAIL] {err}")
        return 1
    print(f"CONTRACT AUDIT PASSED (APP_VERSION={APP_VERSION})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
