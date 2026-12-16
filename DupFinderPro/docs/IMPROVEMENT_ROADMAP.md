# DupFinder Pro — Technical Improvement Roadmap (Post-v9.8.1)

**Baseline:** DupFinder Pro `v9.8.1` (Verified Backup: `backups/DupFinderPro_v9.8.1_verified_20261211_141333.zip`)

This directory contains concrete, file- and line-accurate implementation specifications for the remaining improvement phases identified during the `v9.8.1` live diagnostics & code audit.

---

## Status Overview

| Step | Focus Area | Status | Document |
| :--- | :--- | :--- | :--- |
| **Step 1** | **Reliability & Persistence Fixes**<br>*(Server-side `survey_marks` in `library.db`, darktable `db_info` version detection, universal `think: false` fixing `lfm3-vl:2b` to 0.86 s / 30.6 tok/s)* | **Completed (`v9.8.1`)** | Implemented & tested (`test_v981_survey_marks.py`, `test_v981_darktable_version.py`, `test_vlm_copilot.py`) |
| **Step 2** | **Performance Optimization**<br>*(Survey tiles `3.4 s → < 250 ms`, Model/OCR/VLM TTL caching `5.4 s → < 30 ms`, non-blocking `/api/jobs/status`, fast Photobook palettes)* | **Completed (`v9.9.0`)** | [`STEP2_PERFORMANCE_PLAN.md`](STEP2_PERFORMANCE_PLAN.md) |
| **Step 3** | **Maintainability & Test Architecture**<br>*(`web_ui/app.js` ES-module extraction, `APP_VERSION` dynamic test assertions, `< 60 s` fast pytest tier)* | **Completed (`v9.9.0`)** | [`STEP3_MAINTAINABILITY_AND_TESTS.md`](STEP3_MAINTAINABILITY_AND_TESTS.md) |
| **Step 4** | **Workflow Enhancements**<br>*(1-Pass VLM Caption + Auto-Tag, persisted VLM benchmark recommendations, `★ Winners` Library facet filter)* | **Completed (`v9.9.0`)** | [`STEP4_WORKFLOW_FEATURES.md`](STEP4_WORKFLOW_FEATURES.md) |
| **v9.10.0–v9.10.4** | **3-2-1 Backup Auditor, Edited Catalog Previews & UI Integrity Gate**<br>*(Offline 3-2-1 Redundancy Auditor, Keyset Cursor Pagination + `Show All`, Read-Only darktable/Lightroom Edited Previews, Resizable Library Inspector & Loupe, XMP AI-Tag Editor, `boot_guard.js` + Check `(j)` JS Class/Syntax Audit)* | **Completed (`v9.10.4`)** | Verified (`495` pytest tests, `audit_contracts.py`, `build_exe.py`) |

---

## Mandatory Architecture Invariants (Apply to All Steps)

1. **Strictly Read-Only on Originals & Catalogs:** Original photo/video files, Lightroom `.lrcat`, and darktable `library.db` are never modified directly. Non-destructive metadata edits go exclusively through atomic `.xmp` sidecar commands (`Ctrl+Z` Undo/Redo) or `catalog_actions.json` v2.
2. **Zero Preview Bloat:** Never store full-size image BLOBs in SQLite; keep RAM caches strictly bounded (`24 MB` main thumbnail LRU, `8 MB` Survey tile LRU).
3. **Glass-Box AI & Lazy Startup:** Keep individual scores transparent and separate; never import heavy libraries (`onnxruntime`, `rawpy`, `av`) eagerly at cold startup; release ONNX sessions in `finally` blocks and `AppContext.shutdown()`.
4. **Windows & Security Hardening:**
   - Use `win_long_path()` for all filesystem I/O while keeping unprefixed canonical paths as database/cache keys.
   - Enforce `_require_allowed_path()` (`realpath` + `commonpath` -> HTTP `403`) and `ctx.is_path_protected()` on every file endpoint.
   - Zero inline event handlers (`onclick=`, `onerror=`, `onchange=`) and zero blocking browser dialogs (`window.alert/confirm/prompt`) across `web_ui/`.
   - Local VLM endpoints strictly locked to `127.0.0.1` / `localhost` / `::1` via `validate_loopback_base_url()` with proxy bypass.

---

## Verification Gate After Each Step

Run before committing or tagging a release:

```powershell
# 1. Fast contract & CSP hygiene check (< 2 seconds)
.venv\Scripts\python.exe DupFinderPro\tools\audit_contracts.py

# 2. Static security scan (must report 0 Medium/High findings)
DupFinderPro\.venv\Scripts\bandit.exe -r DupFinderPro\backend DupFinderPro\web_api DupFinderPro\utils DupFinderPro\main.py DupFinderPro\config.py -ll -q

# 3. Automated test suite
DupFinderPro\.venv\Scripts\pytest.exe DupFinderPro\tests -q
```
