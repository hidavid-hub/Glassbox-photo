# Step 3 — Maintainability, Modularization & Test Speed Specification

**Goal:** Reduce regression risk in `web_ui/app.js` (currently ~11,500 lines), eliminate version-bump test churn, and give developers a `< 60 s` daily test run while preserving the Zero-Build ES-Module architecture and 100% of existing tests.

---

## 3.1 Incremental Modularization of `web_ui/app.js`

### Current State
- Already cleanly modularized: `utils.js`, `compare.js`, `dashboard.js`, `people.js`, `autotag.js`, `library.js`, `map.js`, `survey.js`, `photobook.js`, `vlm.js`.
- Remaining monolith: `web_ui/app.js` (~11,500 lines) still holds several self-contained modals and controllers that can be extracted using the **exact same factory pattern** (`export function createXyzController(deps)`) used in `autotag.js` and `vlm.js` — requiring **zero bundler, zero HTML `<script>` changes, and zero global variables**.

### Target Module Extractions (Ordered Lowest → Highest Coupling)

| Order | New ES Module | Current `app.js` Lines | Responsibility & Public Surface |
| :--- | :--- | :--- | :--- |
| **1** | `web_ui/xmp_editor.js` | `7975 – 8088` + event bindings (`10488 – 10496`) | Non-destructive `.xmp` Rating / Color Label / Title / Location / Description modal (`openXmpEditorModal`, `closeXmpEditorModal`, `saveXmpEditorModal`, `bindEvents`). |
| **2** | `web_ui/albums_modal.js` | `7853 – 7974` + event bindings | Virtual Manual & Smart Albums creation/rename modal (`openAlbumModal`, `closeAlbumModal`, `saveAlbumModal`, `bindEvents`). |
| **3** | `web_ui/reverse_face.js` | `7638 – 7852` + dropzone bindings (`10620 – 10635`) | In-RAM Reverse Face Search ("Find Person by Photo…") modal, multi-face bbox picker, and Save/Merge actions (`openReverseFaceModal`, `closeReverseFaceModal`, `bindEvents`). |
| **4** | `web_ui/model_manager.js` | `1043 – 1561` + `9570 – 10223` | 3-tab AI Model Manager (`ONNX Models`, `Local VLM`, `Engines: OCR & Semantic`) + Personal Taste ("Cull like Me") training card (`openModelsModal`, `closeModelsModal`, `refreshModelCatalog`, `bindEvents`). |
| **5** | `web_ui/command_palette.js` | `8570 – 9319` + `9920 – 9979` | `Ctrl+K` Command Palette registry, fuzzy filtering, keyboard navigation, and action dispatch (`openCommandPalette`, `closeCommandPalette`, `toggleCommandPalette`, `handlePaletteKeydown`). |
| **6** | `web_ui/catalog_bridge_ui.js` | `1562 – 2197` | Lightroom Classic `.lrcat` & darktable `library.db` connection panel, auto-detect picker, 1-click Lua installer, and Catalog Export modal. |

### Extraction Rules (Preventing Contract Audit Breakage)
1. **`tools/audit_contracts.py` Compatibility:**
   - `audit_contracts.py` scans **all** `web_ui/*.js` files automatically (`WEB_UI_DIR.glob("*.js")`) for `apiFetch("/api/...")`, `document.getElementById(...)`, and forbidden `window.alert/confirm/prompt`.
   - Keep `apiFetch("/api/...")` string literals static (not hidden inside dynamic variables) so `audit_contracts.py` continues verifying 100% of frontend→backend routes!
2. **CSP & XSS Hygiene:**
   - Zero inline `onclick=` / `onerror=` / `onchange=` attributes; import `escapeHtml` from `./utils.js` in every extracted module.
3. **One Module per Commit:**
   - Extract one module at a time and run `python DupFinderPro/tools/audit_contracts.py` + `pytest DupFinderPro/tests/test_v980_library_parity.py` immediately after each extraction.

---

## 3.2 Eliminate Hardcoded Version Assertions in Tests

### Problem Observed in `v9.8.1`
Bumping `APP_VERSION` from `"9.8.0"` to `"9.8.1"` caused **16 test failures across 9 test files** solely because tests asserted hardcoded literals like `assert "v9.8.0" in html` or `assert payload["version"] == "9.8.0"`.

### Files to Update (One-Time Cleanup)
- `DupFinderPro/tests/test_web_api.py` (14 occurrences)
- `DupFinderPro/tests/test_v811_smart_culling.py` (line 236)
- `DupFinderPro/tests/test_v900_survey.py` (lines 46, 70)
- `DupFinderPro/tests/test_v910_library_backend.py` (line 541)
- `DupFinderPro/tests/test_v920_ocr.py` (line 404)
- `DupFinderPro/tests/test_v921_multi_prototype_faces.py` (line 370)
- `DupFinderPro/tests/test_v930_map_and_video_search.py` (line 360)
- `DupFinderPro/tests/test_v940_phase5b_siglip_and_packaging.py` (line 289)
- `DupFinderPro/tests/test_v950_step3_aesthetic_and_final.py` (line 303)

### Replacement Pattern
```python
from config import APP_VERSION

# HTML badge check:
assert f"v{APP_VERSION}" in html

# JSON API / catalog_actions.json check:
assert payload["version"] == APP_VERSION
```
*(Keep `tools/audit_contracts.py` enforcing that `config.APP_VERSION` matches `web_ui/index.html`, plus one dedicated semver-format check `assert re.fullmatch(r"\d+\.\d+\.\d+", APP_VERSION)` in `test_web_api.py`.)*

---

## 3.3 Fast Daily Test Tier (`< 60 s`) vs. Full Release Gate

### Problem
Running all 455+ tests takes ~7.5 minutes because heavy scale benchmarks, ONNX model inference tests, and multi-process fuzzers run alongside fast unit/API tests.

### Solution (`DupFinderPro/pytest.ini` + `tools/verify.ps1`)
1. Create `DupFinderPro/pytest.ini`:
   ```ini
   [pytest]
   markers =
       slow: heavy scale benchmarks, full ONNX inference, or multi-minute fuzz tests (deselect with '-m "not slow"')
   testpaths = tests
   ```
2. Decorate only the genuinely multi-second heavy stress/inference tests with `@pytest.mark.slow` (e.g. 50k-row SQLite/vector scale benchmark, full ONNX multi-model sweeps, multi-hundred-file corrupt-media fuzz loops) — **never** skip security (`403` path scoping, XXE, SSRF, CSP) or contract tests in the fast tier!
3. Add `-Fast` switch to `DupFinderPro/tools/verify.ps1`:
   - `.\tools\verify.ps1 -Fast` → runs `audit_contracts.py` + `bandit` + `pytest -m "not slow"` in **< 60 seconds** for rapid iteration.
   - `.\tools\verify.ps1` (default) → runs **100% of all tests** (including `slow`) + `bandit` + `pip-audit` + `audit_contracts.py` before releases.
4. **Live App DB Isolation Fixture (`tests/conftest.py`):**
   - Add an `autouse=True` session/function fixture in `DupFinderPro/tests/conftest.py` that monkeypatches `SETTINGS_FILE`, `PEOPLE_DB`, and `LAST_SESSION_FILE` to `tmp_path` whenever `web_api.server` is imported, preventing `[Errno 13] Permission denied` warnings when DupFinder Pro is running concurrently on the developer's desktop.
