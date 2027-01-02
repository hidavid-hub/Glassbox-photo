# GlassBox Photo v9.31.7

[![Latest Release](https://img.shields.io/github/v/release/hidavid-hub/Glassbox-photo?style=flat-square)](https://github.com/hidavid-hub/Glassbox-photo/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/hidavid-hub/Glassbox-photo/total?style=flat-square&color=brightgreen)](https://github.com/hidavid-hub/Glassbox-photo/releases)
[![License: MIT](https://img.shields.io/github/license/hidavid-hub/Glassbox-photo?style=flat-square)](../LICENSE)
![Windows](https://img.shields.io/badge/platform-Windows%2010%2F11%20%7C%20Linux%20(Source)-0078D6?style=flat-square)

**GlassBox Photo** is a **100% Local, Privacy-First Photo Archive, Glass-Box AI Culling & Integrity Suite** for Windows (Standalone & Source) and Linux (Source & Ubuntu CI) — built on multi-core Python engines (`ONNX Runtime`, `PyAV`, `LibRaw`, `SQLite WAL`) and a zero-build desktop Web-UI (`FastAPI` + `PyWebView`).

**Core Design Philosophy:**
- **Index, Never Own:** Your original photos, RAW files, Lightroom `.lrcat`, darktable `library.db`, digiKam `digikam4.db`, and RawTherapee/ART `.pp3`/`.arp` sidecars remain **100% read-only**. Non-destructive edits live strictly in `.xmp` sidecars or catalog bridge exports.
- **Glass-Box AI:** Every quality, aesthetic, face, and personal-taste score is displayed separately and explained transparently — never hidden behind a black-box number.
- **Zero Cloud, Zero Telemetry, Zero Preview Bloat:** Everything runs offline on your machine; SQLite stores only compact metadata/indexes and vectors stay in memory-mapped `float16` matrices (`24 MB` thumb + `16 MB` high-res preview LRU caps).

> **Need step-by-step instructions?** Read the **[Complete Illustrated User Manual (`USER_MANUAL.md`)](USER_MANUAL.md)** inline on GitHub, or open the **[Interactive Offline HTML Manual (`USER_MANUAL.html`)](USER_MANUAL.html)** in any browser for live search, clickable UI hotspot tours, interactive workflow checklists, and 1-click **Print / Save as PDF** export.

![GlassBox Photo — Library Mode, AI Visual Stacking & Live RGB Histogram Inspector](../docs/screenshots/01_library_stacks_and_inspector.png)

| Side-by-Side Compare A/B Knockout | Fast-Cull Loupe & Center-Playhead Filmstrip |
| :---: | :---: |
| ![Compare A/B Knockout & Dual Histograms](../docs/screenshots/02_compare_ab_knockout.png) | ![Fast-Cull Auto-Advance Loupe & Center Playhead](../docs/screenshots/03_fast_cull_loupe_playhead.png) |
| **Optical Lab & Real-World Lens Sweet-Spots** | **Bit-Rot Watch & 3-2-1 Multi-Drive Backup Auditor** |
| ![Optical Lab & Gear Analytics](../docs/screenshots/04_optical_lab_and_gear_analytics.png) | ![Archive Integrity & 3-2-1 Backup Redundancy Auditor](../docs/screenshots/05_archive_forensics_and_backup.png) |

---

## Table of Contents
1. [What's New in v9.31.7](#whats-new-in-v9317)
2. [Two Clean Workspaces: Session vs. Library](#two-clean-workspaces-session-vs-library)
3. [Session Mode — 9 Scan & Search Engines](#session-mode--9-scan--search-engines)
4. [Persistent Library Mode, World Map & Time Travel](#persistent-library-mode-world-map--time-travel)
5. [AI Culling, People Identity & Personal Taste ("Cull like Me")](#ai-culling-people-identity--personal-taste-cull-like-me)
6. [Local VLM Co-Pilot & Optical Lab](#local-vlm-co-pilot--optical-lab)
7. [Offline OCR, XMP/IPTC Editor & Photobook Sequencer](#offline-ocr-xmpiptc-editor--photobook-sequencer)
8. [Lightroom Classic & darktable Bridges](#lightroom-classic--darktable-bridges)
9. [Archive Integrity & Bit-Rot Watch](#archive-integrity--bit-rot-watch)
10. [Safe Cleanup, Recovery Vault & Undo/Redo](#safe-cleanup-recovery-vault--undoredo)
11. [Security & Performance Hardening](#security--performance-hardening)
12. [Quick Start, CLI Flags & Building the `.exe`](#quick-start-cli-flags--building-the-exe)
13. [Keyboard Shortcuts](#keyboard-shortcuts)
14. [Third-Party Licenses](#third-party-licenses)

---

## What's New in v9.31.7

| Feature | Highlights |
| :--- | :--- |
| **Full Compliance, Privacy, OWASP & OSS Binary-License Hardening (`v9.31.7`)** | Added canonical `licenses/` texts + root `LICENSE` into Windows ZIP & Linux AppImage bundles with accurate GPLv3/LGPL/CDDL native media-codec notices & 3-year Corresponding Source offer; fixed partial Privacy Export (`print_full_srgb`, `strip_all_exif=False`) to strip Exif Sub-IFD (`0x8769`) serials/MakerNote/UserComment & IFD1 embedded thumbnails; upgraded diagnostics redaction for arbitrary paths, UNC paths, POSIX mounts, live proofing tokens, and `client_errors`; fixed `review.js` filename attribute escaping; added Windows `os.path.normcase` in `is_path_protected()` + destination guards on `consolidate` & `ingest`; added `_NoRedirectHandler` & VLM license metadata; added `/mobile` pairing rate limiting, SHA-256-hashed proofing snapshots, conditional LAN auto-stop, visible `© OpenStreetMap contributors` ODbL attribution, WCAG `aria-label` / `:focus-visible`, and complete CSS tokens. |
| **500,000+ Photo Archive Scale Hardening, Dashboard Overview Studio Hub & Full Feature Synergies (`v9.31.6`)** | Verified on a **500,000-photo SQLite WAL archive**: added 9 covering/partial composite SQLite indexes + `64 MB` page cache + `256 MB` mmap, streaming `Optical Lab 2.0` & `3-2-1 Backup Auditor` (eliminating 500k dict RAM spikes), early-stop + revision-cached `Trip Chapters`, and closed all 23 remaining `faces.db`/`people.py` SQLite handle leaks. Redesigned **Dashboard → Overview** into a priority-ordered 4-tab **Archive Safety & Audits Hub** (`3-2-1 Backup` → `Integrity & Bit-Rot` → `Catalog vs. Disk` → `Corrupt/0-Byte`) with horizontal SPOF rows, 1-click **`Repair from Backup…`**, **`Health Report (.html)`**, and meaningful clean-CSV summary rows. Surfaced **`Export Offline HTML`**, **`Import Client JSON…`**, and **`Export ♥ Favorites`** in Client Proofing 2.0, clickable **`Esc`** in Command Palette + 4 new `Ctrl+K` commands, and enforced protected-folder guards on Proofing XMP sync. |
| **Final UX Polish: Full `Esc` Modal Coverage, Complete `EN / DE / FR` i18n, Unified Venv & 57 Manual Screenshots (`v9.31.5`)** | Wired `Esc` key closing for Phone/Tablet Pairing (stopping 3s polling), Culling Rules, and Travel Story Preview modals; added full **EN / DE / FR** translations (`web_ui/utils.js`) for all `v9.31.x` Trip ↔ Grid, Client Proofing vote review, and Gear & Storage headings; added a clear LAN Proofing lifecycle hint; unified `.vscode/settings.json` on `DupFinderPro/.venv`; and added manual screenshots `56` (**Gear & Storage Studio Redesign**) & `57` (**Client Proofing 2.0 Vote Review**) to `USER_MANUAL.md` & `USER_MANUAL.html`. |
| **4-Worker Deep Audit Hardening & Gear & Storage Studio Redesign (`v9.31.4`)** | Complete studio redesign of **Dashboard → Gear & Storage** (fixed top-right Refresh clipping, centered `1480px` container, 4 accent KPI cards, 2-col Storage charts, side-by-side Top People & Camera Bodies cards, sortable Lens Performance card with inline visual bars & health pills). Full security, concurrency & sync hardening: path guards on bit-rot repair/sidecar-diff/health-report/export truncation/culling-rule export, localhost `Host` DNS-rebinding protection, 53 SQLite handle leaks closed via `LibraryStore._connection()`, Proofing PIN rate-limiting & revoked QR `410`, Pop-Out Inspector snap-back & `#toast-container` fixes, Map Region Pin / Trips cache fixes, Mobile infinite-scroll dedup, and chapter-by-chapter Goal & Quick-Guide callouts across `USER_MANUAL.md` & `USER_MANUAL.html`. |
| **Client Proofing (LAN) 2.0, Trip ↔ Grid Navigation & Pop-Out Dual-Monitor Sync (`v9.31.3`)** | Unified **Client Proofing (LAN)** modal (Library + Trip Chapters, all trip photos, auto-started LAN QR) with sleek Mobile-Companion 3-column grid & Touch Loupe, desktop **Refresh Votes** review list with clickable thumbnails, per-photo **`✓ Accept` / `✕ Reject`**, and selective **`Sync Accepted → .xmp`** (writes `Green` color label + `GlassBox\|Proofing\|Favorite` tag + ratings/notes with instant Library DB & UI refresh). Bidirectional **Trip ↔ Grid** switching (`Show in Grid`, `Grid ↗`, `Show Trip Only ↔ Show All`, `← Back to Map`, Stack Mode `date_from`/`date_to` fix). Bidirectional **Pop-Out Inspector Pro** focus/XMP/theme sync + World Map `ResizeObserver` full-width expansion + rock-solid Windows WebView2 startup/shutdown. |
| **100% Full Linux Compatibility Suite (`v9.31.0 – v9.31.2`)** | Native `kdialog`/`zenity` Wayland/X11 file dialogs (`utils/linux_platform.py`), 2-level `/run/media/<user>` & `/media/<user>` SD-card detection, persistent `/dev/disk/by-uuid` volume tracking for 3-2-1 Backup Audits, `.desktop` + Dolphin/Nautilus integration helpers, and automated `ubuntu-latest` AppImage CI. |
| **Automatic Trip Chapters & Day Clustering (`v9.29.0`)** | Pure-Python spatio-temporal clustering engine (`backend/trip_chapters.py`, `GET /api/library/trips`) automatically groups shoots into Trips and chronological **Day Chapters** using EXIF timestamps, GPS coordinates (`distance_km` + downsampled route polyline), offline place names (`Zürich → Zermatt`), recognized people, and top daily highlights (`★ Winners` & `aesthetic_score`). |
| **Privacy-Safe Web / Social Batch Export (`v9.28.0`)** | 100% read-only on originals (`backend/export_pipeline.py`, `POST /api/export/privacy-batch`): exports selected winners to **JPEG / WebP / AVIF** (sRGB-verified via ICC conversion) with max long-edge resizing, atomic temp-file writes, and configurable **EXIF / GPS / Camera & Lens Serial Number / MakerNote stripping** (plus optional copyright notice). |
| **Optical Lab 2.0: Lens Sharpness Curve & AF Hit-Rate Engine (`v9.27.0`)** | Pure-Python read-only analytics engine (`backend/optical_lab_v2.py`, `GET /api/library/optical-lab-v2`) computing per-lens **Sharpness vs. Aperture curves** (with 1/3-stop f-number snapping, 10%-trimmed outlier filtering & automatic **Sweet-Spot Aperture** detection), a **3×3 Center-vs.-Mid-vs.-Edge AF Hit-Rate Heatmap** combining `backend/af_points.py` (8 camera brands) with per-photo sharpness, and a 7-range **Focal-Length Usage Advisor** with keeper rates. |
| **Local Client & Family Proofing Portal (`v9.26.0` — Zero-Cloud LAN)** | Strictly isolated tokenized read-only proofing sessions (`/proofing/<token>`, `/api/proofing/sessions`) using opaque photo IDs (`p0001`, …) with zero host path leakage, optional PBKDF2-HMAC-SHA256 PIN + `HttpOnly; SameSite=Strict` cookie, 1-click session revocation, and live favorites / `0–5★` votes / reviewer notes. |
| **Unified Viewer Switcher (`Loupe \| Compare A/B \| Survey Grid`) & Studio Gray Theme (`v9.26.0`)** | 1-click mode switcher directly inside Smart Review & Knockout Survey topbars with remembered compare preference, automatic 2-photo Session A/B Wipe, 1-click `✕ Clear` / `Esc` Session selection reset, distinct Amber Inspector focus ring in Library Grid, and a 3-way **`Dark → Studio Gray → Light`** theme toggle. |
| **Multi-Language UI (`EN / DE / FR`), Grouped Context Menu & Session Polish (`v9.25.0 – v9.25.2`)** | Lightweight zero-build i18n engine (`web_ui/utils.js`) with live **`Interface Language`** selector (`English`, `Deutsch`, `Français`) in **Settings → General**, 100 % EN/DE/FR coverage across Topbar, Session Mode, Library Mode & Context Menu; visually decluttered **Grouped Right-Click Context Menu** (`View & Cull`, `Metadata & GPS`, `AI & Analysis ▸`, `File & Organize ▸` with smart viewport flip-left/flip-up); wrapped Session Inspector toolbar with zero right-edge clipping; right-click **`Compare A/B (Side-by-Side / Wipe)`** directly in Session Mode; and Block-2 Security, Bandit & Regression Gate. |
| **Archive Forensics 2.0 & 3-2-1 Backup Repair (`v9.24.0 – v9.24.2`)** | Read-only **Primary vs. Backup Sidecar Diff Engine** (`audit_sidecar_drift`, `POST /api/backup/sidecar-diff`) comparing `.xmp`, `.pp3`, `.arp`, `.dop` & `.cos` via SHA-256 & mtime; **Guided Double-Verified Bit-Rot Repair** (`repair_bitrot_from_backup`, `POST /api/integrity/repair`) that verifies healthy backup SHA-256, quarantines damaged files into `~/.GlassBoxPhoto/bitrot_quarantine/` first, double-verifies the temp copy, and swaps atomically via `os.replace()`; and 1-click **Exportable Archive Health & 3-2-1 Compliance Report** (`POST /api/backup/health-report`, self-contained offline `@media print` HTML/PDF). |
| **Visual Culling Rules 2.0 & Toolbar Surface Cleanup (`v9.23.0 – v9.23.4`)** | Safe declarative JSON rule engine (`backend/culling_rules.py`, zero `eval()`), 5 curated starter presets, human-readable chips, **`72×72` visual Dry-Run Thumbnail Grid**, collapsible **Custom Rule Editor** (`Save Rule` / `Delete`), automatic protection for developed edits, `★ Winners` & reference folders, byte-exact **`Ctrl+Z` / `Ctrl+Y`** Undo/Redo (`ApplyCullingRuleCommand`), and a calm **single-row Library Toolbar** grouping secondary tools into **`AI & Culling ▾`**, **`Import & Export ▾`**, and **`Catalog ▾`** with zero feature loss. |
| **Official Linux Native Packaging (`v9.22.0 – v9.22.2`)** | Reproducible Linux x86_64 AppImage builder (`build_appimage.py`) & parallel `ubuntu-latest` job in `.github/workflows/release.yml`, rootless `.desktop` + KDE Dolphin / GNOME Nautilus / XFCE Thunar file-manager integration (`utils/linux_desktop.py`), and Wayland/X11/Headless WebKitGTK hardening in `main.py`. |
| **500k+ Archive Performance & Smart Prewarming (`v9.21.0 – v9.21.2`)** | 7 composite SQLite covering indexes + zero-count keyset pagination (`skip_count=1`, **`3.96 ms` median page turns** on 500,000-photo benchmarks — `12.5×` faster than deep `OFFSET`), idle-yielding post-ingest WebP `ThumbPrewarmer` for `OfflineThumbCache`, and automated scale + `tracemalloc` memory-hygiene tests. |
| :--- | :--- |
| **FOSS RAW Ecosystem Bridge: RawTherapee (`.pp3`), ART (`.arp`) & digiKam (`digikam4.db`) (`v9.20.0 – v9.20.2`)** | Strictly **100% read-only** RawTherapee (`.pp3`) & ART (`.arp`) sidecar adapter (`backend/rt_art_adapter.py`) automatically detecting `Rank`, `ColorLabel`, `InTrash`, `Notes`, and real develop edits across Library Sync, Session Mode, and Inspector (protecting developed masters from accidental cleanup); **digiKam (`digikam4.db`) Read-Only Catalog Bridge** (`DigiKamCatalogAdapter`, `mode=ro` + `PRAGMA query_only=ON`) alongside Lightroom Classic & darktable in **Settings → Catalog** with auto-detect, startup auto-reconnect, and **Cross-Catalog Audit** (`GET /api/catalog/audit`) reporting untracked files, missing catalog references, and developed `.pp3`/`.arp` sidecar counts. |
| :--- | :--- |
| **Highlight/Shadow Clipping „Blinkies“, Composition Guides & Focus Peaking 2.0 (`v9.19.0 – v9.19.2`)** | Real-time canvas **Clipping Blinkies** (Red = blown highlights `RGB ≥ 253`, Blue = crushed shadows `RGB ≤ 2`, shortcut **`Shift+H`**) across Photo Review Loupe, Compare A/B & Library Inspector; crisp vector **Composition Guides** (**`G`** cycles **Rule of Thirds `3×3`**, **Golden Ratio `φ`**, **Center Crosshair `+`**); multi-color **Focus Peaking 2.0** (Shift-click `Peaking` to cycle Green / Red / Yellow / Cyan); and GPU-composited `translate3d` 60-FPS pan/zoom. |
| **XMP/IPTC Metadata Templates & Copyright Presets (`v9.18.0 – v9.18.2`)** | Atomic, non-destructive reusable metadata presets (`backend/xmp_templates.py`, `~/.GlassBoxPhoto/xmp_templates.json`) for `dc:creator`, `dc:rights` (Copyright), `xmpRights:UsageTerms`, default location, and base hierarchical tags — preserving `darktable:history`, `crs:*`, ratings, labels, and GPS; built-in **Template Manager** in the XMP Editor modal; optional **auto-apply on SD-Card Ingest (`💾 Import Card…`)** while keeping the SD card 100% read-only; and full byte-exact **`Ctrl+Z` / `Ctrl+Y` Undo/Redo** (`WriteXmpTemplateBatchCommand`). |
| **Smart HDR, Focus-Stack & Panorama Set Detection (`v9.17.0 – v9.17.2`)** | Pure-Python EXIF bracketing & sequence detector (`backend/bracket_detector.py`, `POST /api/library/brackets/detect`) automatically identifies **HDR / AEB** (`≥ 0.65 EV` span), **Focus-Stack** sweeps, and **Panorama** sequences; **protects detected sets from `★ Auto-Cull Stacks` / `★ Pick Best`** so merge frames are never accidentally rejected; displays high-contrast **`HDR` / `Focus Stack` / `Pano`** badges in Library Stacks; and adds 1-click **`↗ Send Set to DT/LR`** named-group + tag handoff (`POST /api/library/brackets/export-catalog`). |
| **GPX Track-Log Auto-Geotagging & Multi-Day Merging (`v9.16.0 – v9.16.2`)** | Pure-Python, XXE-safe GPX 1.0/1.1 parser (`backend/gpx_matcher.py`, 25 MB cap, 400-pt polyline downsampling) with **Multi-Day `.gpx` Merging**, O(log N) linear timestamp & elevation interpolation, configurable Timezone Offset (`±14h`), Camera Clock Drift & Max-Gap controls, atomic `exif:GPSLatitude` / `exif:GPSLongitude` / `exif:GPSAltitude` `.xmp` writes, **1-click `Ctrl+Z` / `Ctrl+Y` Undo/Redo** (`WriteXmpGpsBatchCommand`), automatic **Embedded-EXIF-GPS protection**, and **Studio-Gray Light Mode** contrast polish. |
| **Multi-Camera AF-Point Overlay & Interactive Map GPS (`v9.15.0 – v9.15.7`)** | Header-only (`≤ 512 KB`), zero-dep MakerNote AF-Point parser (`backend/af_points.py`) across **8 camera brands** (Sony, Canon CR3/CR2, Nikon NEF, Fujifilm RAF, Olympus ORF, Panasonic RW2, Pentax PEF/DNG, Leica DNG) with `A` / `Shift+A` overlays in Review, Compare & Inspector; Culling Progress Bar + `Unreviewed (U)`; 1-click `darktable` import & 2-column `XMP Conflicts` diff modal; and **Interactive Map GPS Assignment** (`Right-Click → Assign GPS Location on Map…`, 34,501 offline places in `cities_offline.json.gz`, `RAW+JPG` companion pairing & Embedded-EXIF-GPS protection). |
| **Stability, XMP & Couch-Culling Milestone (`v9.14.5 – v9.14.30`)** | Hardened atomic XMP writes (`fsync` + Windows lock-retry + stale `.tmp` cleanup), bidirectional `darktable:colorlabels` (`0..4`) ↔ `xmp:Label` sync & `xmp:Rating="-1"` Reject preservation, UTF-16/BOM & XML-1.0 sanitization, per-path XMP write locks + `.xmp.bak.<ts>` corrupt recovery, SQLite WAL `busy_timeout=10s` + startup `PRAGMA quick_check` auto-quarantine across all 3 DBs, mid-sync USB/NAS disconnect protection + SMB/UNC long-path restoration, case-exact `RAW+JPEG` Batch Rename + sidecar Undo, `409` overlapping write-job coordinator, SSE standby/sleep auto-reconnect, modal focus restoration + optimistic rollback, Mobile/Tablet Couch-Culling infinite scroll + 3-slot preload ring + overscroll protection, and automated PyInstaller manifest parity tests. |
| **Persistent Unstack, People Re-Match & Dual CI (`v9.14.0`)** | Persistent `stack_exclusions` table in `library.db` (`GET/POST/DELETE /api/library/stacks/unstack`) with dedicated **`↗ Unstack`** & **`★ Set as Cover`** actions in expanded stack cards and **`Reset Unstacked (N)`** in the Stack Bar; 1-click **`Re-Match Unnamed`** (`POST /api/people/rematch-unnamed`) in People Manager matching all unnamed face clusters against learned multi-prototypes (`best-first` with group-photo protection); live People pill updates inside the open **Photo Review** overlay after *Identify Faces*; and dual-build `.github/workflows/release.yml` (`--models both --zip` → Lite + Full ZIP + `SHA256SUMS.txt`). |
| **True `RAW + JPEG` Pairing (`v9.14.1`)** | Non-destructive `RAW + JPEG` Pairing (`backend/raw_jpeg_pairing.py`, persisted `pair_raw_jpeg` setting, **`RAW+JPG`** Library toolbar toggle): collapses matching RAW+JPEG pairs in the same folder into a single card with a **`RAW+JPG`** badge and *Paired JPEG* details in the Library Inspector (preventing pairs from stacking as "2 similar photos"), with atomic **`Ctrl+Z`-undoable synced actions** across XMP ratings/labels/tags, `★ Winner`/`Reject`, Vault/Trash, Copy to Folder, and Batch Rename. |
| **Persistent Offline USB Thumbnail Cache (`v9.14.2`)** | Bounded 2-hex-sharded WebP disk LRU cache (`utils/offline_thumb_cache.py`, `~/.GlassBoxPhoto/offline_thumbs/`, `320px` WebP `q=78`, default `500 MB`, configurable `Off / 250 MB / 500 MB / 1 GB / 2 GB` + **`Clear Cache`** in *Settings → General*). Auto-populates while browsing online drives and seamlessly serves cached WebP previews across `/api/thumbnail`, `/api/survey/tile`, and `/api/image` even after external USB drives are unplugged. |
| **Read-Only SD-Card Ingest `💾 Import Card…` (`v9.14.3`)** | Dedicated `backend/card_ingest.py` + `web_ui/ingest_modal.js` workflow launched from **`💾 Import Card…`** in the Library toolbar. Strictly **read-only** on the SD card (never deletes or modifies source files), with automatic `DCIM/` drive detection, customizable date/event folder templates (`{YYYY}/{YYYY}-{MM}-{DD}_{Event}`), streaming `xxHash64` duplicate skip against `library.db`, direct EXIF + `xxHash64` auto-indexing, and 1-click **`Open Imported Shoot`**. |
| **True DOM Windowing for 50,000+ Photos (`v9.14.4`)** | True row-based **DOM Windowing** in Library Grid **`Show All`** mode (`> 500` items): renders only visible rows plus 3 overscan rows, keeping the live DOM at ~60–110 cards at smooth 60 FPS even across 50,000+ photos, with full `Shift+Click` range selection and keyboard stepping. |
| **Linux Readiness & Ubuntu CI (`v9.14.4`)** | Cross-platform OS file/folder helpers (`xdg-open`, `nautilus`/`dolphin`/`thunar`), automatic Linux darktable discovery (`~/.config/darktable`, `$XDG_CONFIG_HOME`, Flatpak & Snap paths), Linux PyWebView browser fallback in `main.py`, and an automated `ubuntu-latest` CI job in `.github/workflows/ci.yml`. |

### Highlights from v9.13.x, v9.12.x, v9.11.0, v9.10.x & v9.9.0
- **v9.13.1–v9.13.5:** Single-pass `os.scandir()` Library Sync + `read_xmp_bundle()` + blocked BLAS (`SGEMM`) `Stack Similar` (`92.6×` speedup on `4,000 × 768` SigLIP 2 vectors: `21.5s → 0.23s`, `10.4×` faster bursts), `24 MB` thumb + `16 MB` high-res `/api/image` preview byte LRU with weak `ETag`/`304` and `0-ms` in-place DOM card patching, Lightroom Classic 13/14 WAL sidecar support + 1-click `.lrplugin` / darktable `luarc` installers + Library Catalog Facets, Phone & Tablet Companion 2.0 (Pinch-to-Zoom, 30-step Undo, iPad layout, `0-ms` Desktop Live-SSE), Hold `\` Before/After Original RAW preview, Photo Review Right-Click Context Menu, Floating Multi-Select Bar (`Shift+Click` / `Esc`), 1-click **`★ Auto-Cull Stacks`**, and `--models both --zip` Full+Lite release builder.
- **v9.13.0:** End-to-End Embedded RAW Fast-Path (`~16–24 ms/.ARW`, `3.6×–15×` faster RAW scanning with `~85–98%` lower RAM + automatic `1:1` LibRaw `half_size=True` sensor upgrade) & Zero-Pixel RAW Header Scanner (`open_image_header_safe()`, `~0.28–0.9 ms/RAW` across `.ARW`/`.NEF`/`.DNG`/`.CR2`/`.ORF`/`.RW2`/`.RAF`/`.CR3`), Zero-Latency Fast-Cull Loupe (`Auto-Advance: On`) & Fixed Center-Playhead (`▼`) Filmstrip, 1-Click Recommended Offline AI Pack Banner (`#ai-setup-banner`), Zero-Telemetry On-Click GitHub Update Checker, 100% Pinned SHA-256 `MODEL_CATALOG`, and Synthetic HiDPI Screenshots + CI Workflow.
- **v9.12.1–v9.12.2:** SigLIP 2 Multilingual (768-D) & Lite-Bundle (`mobilenetv2-12`) Library Vector Sync, bundled Offline World Map (`world_countries_110m.geojson`) & CLIP BPE tokenizers in Lite builds, custom GlassBox Photo app icon & seamless `~/.DupFinderPro` → `~/.GlassBoxPhoto` migration, Library Similar & Time-Burst Stacks (`Stack Similar`), Compare A/B Knockout (`A`/`X`/`U`) + `A`/`B` XMP Switcher, global `?` interactive help hints, Session ↔ Library card parity, and PyAV `codec_context` modernization.
- **v9.12.0:** Offline HTML Proofing Gallery & Print Contact Sheet Export (`backend/gallery_export.py`), Template-Driven Batch Rename with `Ctrl+Z` Undo (`backend/batch_rename.py`), Opt-In Library Auto-Sync Folder Watcher (`backend/folder_watcher.py`), Pop-Out Inspector Pro (HiDPI Histogram, Sobel Focus Peaking, inline XMP/Tag editing), Persistent UI & Workflow Settings, DirectML GPU hint, and `routers/` + `results_view.js` modularization.
- **v9.11.0:** Offline QR Mobile Companion (`backend/qr_svg.py`, `backend/mobile_companion.py`, strict Safe-Scope with zero delete/settings routes), Couch-Culling Mobile PWA (`/mobile` with Library, Active Session & Album scopes), Bi-Directional PC ↔ Phone Wi-Fi transfer with instant `xxHash64` duplicate detection & auto-indexing, Multi-Folder Library selection (`root_ids`), Library Hover Quick-Bar, Live Query Chips (`+ term` / `− term`), and reorganized Settings → AI cards.
- **v9.10.4:** Read-only edited catalog previews (darktable `mipmaps-*.d` & Lightroom `Previews.lrdata`), resizable Library Inspector (`300px–75vw`), Fullscreen Single-Photo Loupe, Library `Pages (60)` vs. `Show All`, interactive AI & custom tag editing in Edit XMP Modal, and `boot_guard.js` + JS class/syntax audit gate.
- **v9.10.2:** Knockout Survey Glass-Box analysis badges & Pop-Out enrichment, live `?force=true` VLM probe + `Retry Check`, Library Inspector 3-tab layout (`Info` · `Tags & XMP` · `AI / OCR`), floating Compare A/B bar, 3-2-1 Backup Health Bar, single-click `★ WINNER` / `Rejected` toggles, and 5-file modular CSS split.
- **v9.10.1:** $O(\log N)$ keyset cursor pagination (`cursor` / `next_cursor`) across all 8 Library sort modes, 1-click **`Edited`** Library facet (`edited_only=true`), and automatic Session↔Library `markDirty()` sync.
- **v9.10.0:** Offline 3-2-1 Backup & Redundancy Auditor (`Protected 2+ Drives` vs. `SPOF`, `volume_serial` drive tracking, undoable backup sync, PyWebView-safe `exports/` CSV/JSON reports), `LR/DT/XMP Edited` badges, and `web_api/routers/` + ES-module extraction.
- **v9.9.0:** 1-Pass VLM Enrich (`dc:title` + `dc:description` + `dc:subject` tags with 1-step `Ctrl+Z` Undo), persisted VLM speed benchmarks + **Use Fastest** switch, `★ Winners` Library facet filter, Survey-tile DCT `draft()` & TTL-cache performance pass, and 5 extracted Zero-Build ES modules (`xmp_editor.js`, `albums_modal.js`, `reverse_face.js`, `command_palette.js`, `model_manager.js`).
- **v9.8.1:** Mini Laptop VLMs (`qwen3.5:0.8b`, `lfm3-vl:2b`), universal `think: false` CPU speedup, built-in `⚡ Test` / `⚡ Benchmark Installed` speed benchmark, server-persisted `survey_marks`, Library Inspector live XMP/AI hydration, and Auto-Tag custom tag commits.
- **v9.8.0:** CPU-Fast Vision-LLMs, Library Compound Keyword Search (`EXIF + Face AI + OCR + People + CLIP/SigLIP 2` + sensitivity), Library Smart Highlights (`POST /api/library/highlights`), and Dashboard + Vault directly reachable from Library Mode.
- **v9.7.0:** Local VLM Co-Pilot & Windows 1-Click Ollama Manager (`backend/vlm_copilot.py`, `web_ui/vlm.js`), Optical Lab (Aperture Sweet-Spot, Hand-Held Shutter Limit, 2D-FFT Motion Blur vs. Defocus), Persistent Knockout Survey & 1-Click `.xmp` Export.
- **v9.6.0:** "Cull like Me" Personal Taste Model, Silent Bit-Rot & Archive Integrity Watch, Smart Photobook & Print Sequencer, and Automatic "Then & Now" Time Travel.

---

## Two Clean Workspaces: Session vs. Library

Switch instantaneously between workspaces in the top header (`[ Session ] | [ Library ]` — your active workspace is remembered across restarts via `last_workspace`):
- **Session Mode:** Folder-based duplicate detection, burst culling, reverse image search, hybrid keyword search, highlights, Gear Analytics, Archive Integrity Dashboard, Recovery Vault, and 1-click **`Check in Library`** handoff.
- **Library Mode:** Persistent read-only index (`library.db` + `float16` mmap vectors) for instant browsing across **250,000+ photos** with Visual Timeline (**Months** `Jan–Dec` across all years & **Years** → Month drill-down), **Multi-Folder selection (`root_ids`)**, **Live Query Chips (`+ term` / `− term`)**, **Card Hover Quick-Bar** (`1★–5★`, Color Labels, `Tag`), Opt-in **Auto-Sync Folder Watcher**, Manual & Smart Albums, Interactive World Map, Collapsible & **Pop-Out Inspector Pro** (standalone window with arrow-key stepping, RGB Histogram, Focus Peaking & inline XMP/Tag editing), **Batch Rename with Templates**, Direct `Copy to Folder…`, and 1-click handoff into **Knockout Survey** (fixed 9-photo batches), **Photobook Sequencer**, or **Session Mode** (*Check in Session* → *All Photos*).

---

## Session Mode — 9 Scan & Search Engines

| Mode | Purpose & Engine |
| :--- | :--- |
| **Exact** | Byte-for-byte duplicates (`size` → 16 KB partial hash → full `xxHash64` / `SHA-256`) with NTFS hardlink inode deduplication. |
| **Similar + Burst** | Visual duplicates & `≤ 3s` EXIF bursts via `dHash`/`pHash` (Multi-Index Hashing / VP-Tree) or local ONNX vision models (**MobileNetV2**, **DINOv2-Small INT8**, **CLIP ViT-B/32 INT8**, optional **SigLIP 2 Base**). |
| **Videos** | 192-bit 3-keyframe perceptual video fingerprint (`PyAV` / FFmpeg fallback) across `.mp4`, `.mkv`, `.avi`, `.mov`, `.wmv`, `.webm`, `.m4v`, `.flv`. |
| **Audio** | 128-bit spectrogram fingerprint across `.mp3`, `.flac`, `.m4a`, `.wav`, `.ogg`, `.aac`, `.wma`, `.opus` with lossless-first ranking & A/B player. |
| **Empty** | Recursively locates empty folder trees for bulk cleanup. |
| **All Photos** | Fast chronological browser without duplicate filtering (cache-only Fast-Browse for 2,000+ photos) — ideal for Auto-Tagging, People & Gear Analytics. |
| **Reverse** | 1-to-N visual match against any single reference image (supports Windows Explorer right-click integration). |
| **Keywords** | Hybrid offline search combining **People**, **EXIF Gear/Year** (`Nikon +50mm +2025`), **Face AI** (`Smile`, `Eye Contact`), **Clutter**, **XMP Tags**, **OCR (`text:word`)**, and **CLIP / SigLIP 2** semantic embeddings (`+include -exclude`, 687-term DE→EN dictionary + compound splitter). |
| **Highlights** | **Maximal Marginal Relevance (MMR)** story picker curating diverse, sharp, non-blink, clutter-free highlight reels weighted by Quality, Eye Contact/Smile, Catalog Picks, Aesthetic Score, and optional Personal Taste. |

---

## Persistent Library Mode, World Map & Time Travel

- **250k+ Archive Performance:** Covering & expression SQLite indexes (`0` full-table scans verified by `tools/bench_library_scale.py`), `O(N)` `np.argpartition` top-K vector search, SQL `GROUP BY` World Map clustering & Facets, and periodic `PRAGMA wal_checkpoint(PASSIVE)` during large syncs.
- **Offline-Drive Safe:** Unmounted external drives are automatically marked `is_offline = 1` — their metadata, OCR text, and vectors remain searchable and are never wiped.
- **Collapsible Library Inspector:** Right-hand drawer with HiDPI **RGB + Rec.709 Luminance Histogram**, **Sobel Focus Peaking**, live `/api/exif` + `.xmp` hydration (tags, `dc:title`, `dc:description`, rating & color label), full Glass-Box metrics (`Quality`, `Aesthetic`, `Taste Match`, `Exposure`, `Horizon`, `Face AI`, `People`, `XMP / AI Tags`, `OCR Text`), and 1-click **`AI Tag`**, **`AI Caption`**, `XMP`, `OCR`, and `Faces` buttons.
- **Virtual Albums:** Create **Manual Albums** or save any filtered view as a **Smart Album** (whitelisted JSON query, zero raw SQL) with 1-click export to darktable/Lightroom, Photobook Sequencer, or `Copy to Folder…`.
- **Interactive World Map & Multi-Scene Video Search:**
  - Bundled **Natural Earth 110m** offline vector coastlines (`world-map-geojson`) plus opt-in cached Street Map layers (**Dark / Light / OSM** via same-origin proxy — zero API keys, strictly offline by default).
  - **Multi-Scene Video Search** indexes video keyframes (`video_frames` table, isolated per model) so semantic searches jump straight to the matching second, with **1-Click Frame Grab (`quality=95` JPG)** preserving original EXIF/timestamps.
- **Knockout Survey View & Dual-Monitor Pop-Out:** Adaptive 1–9 grid (`X` knockout, `U` undo, `Z` synchronized `1:1` Eye-Jump, `P` Focus Peaking, automatic `★ WINNER` crown) + `Pop Out ↗` browser window (`/survey.html`).

---

## AI Culling, People Identity & Personal Taste ("Cull like Me")

- **Face & Eye-Focus Culling (`face:v3`):** YuNet face detection + MediaPipe 478-landmark analysis for **Blinks (EAR)**, **Eye Sharpness**, **Eye Contact / Gaze**, **Smile**, **Wink**, **Open Mouth / Talking**, **Head Pose**, and **Portrait Framing** (`closeup`/`single`/`group`).
- **Multi-Prototype Face Identity (`PeopleStore`):** Local **OpenCV SFace** (`112×112` Umeyama alignment) storing **1–5 sub-centroids per person** (`person_prototypes` via spherical K-Means) for robust recognition across angles, lighting, glasses, and age. Includes **People Manager** with `224×224` hover zoom, **`★ Priority`** ranking boost, right-click **`Assign / Train Faces…`**, and in-RAM **Reverse Face Search ("Find Person by Photo")**.
- **Image Quality (`quality:v5`) & Glass-Box Aesthetic (`aesthetic:v1`):** Multi-scale tile-salient sharpness, pixel exposure classification (`balanced`/`overexposed`/`underexposed`/`backlit`), horizon tilt detection, OpenCLIP zero-shot **Clutter Detection** (`screenshot`, `document`, `meme`, `pocket_shot`, `motion_blur`), and `< 0.05 ms` Glass-Box **Aesthetic Score** (zero-download prompt axis + optional `.npz` linear/MLP head loader).
- **Personal Taste ("Cull like Me"):** Model-isolated `personal_taste_<model_id>.npz` (`allow_pickle=False`) trained locally via Dual-Ridge + 5-Fold CV with human-readable style traits (`top_traits`) and optional unrated-background fallback.
- **Model-Isolated Vector Storage & SigLIP 2:** 512-D CLIP and optional 768-D Multilingual **SigLIP 2 Base** (pure-Python Viterbi Unigram tokenizer + optional Rust `tokenizers` fast-path) live in strictly separated `library_vec_<model_id>.npy` matrices and `tag_matrix_<enc>_<hash>.npy` auto-tag caches.

---

## Local VLM Co-Pilot & Optical Lab

- **Local VLM Co-Pilot (Strictly Loopback):** Runs optional multimodal Vision-LLMs strictly on `127.0.0.1` / `localhost` / `::1` (with proxy bypass and HTTP `400` rejection for non-loopback hosts) via **Ollama** (1-click Windows `winget` opt-in, server launcher, streaming pull/delete of **10 curated Vision-LLMs** including the 2 Mini Laptop models `qwen3.5:0.8b` and `lfm3-vl:2b`, automatic `think: false` acceleration) or **LM Studio / llama.cpp** (`openai_compat`).
  - **Persisted Speed Benchmark & Smart Switch:** **`⚡ Test`** / **`⚡ Benchmark Installed`** measures pure CPU/GPU inference speed (`infer_sec`, `tok/s`, cold `load_sec`) on a 256×256 in-RAM test frame, persists results in `settings.json` (`vlm_benchmarks`, auto-cleared on model delete), and displays a 1-click **Use Fastest** banner when a benchmarked model is ≥ 1.5× faster.
  - **Knockout Survey `Ask VLM` & Persistent Winners:** Compares 2–8 shots with a custom prompt, auto-marks recommended winners (`★ Winner`, persisted in `library.db` `survey_marks`), and supports 1-click `.xmp` export (`5★` + `Green`) plus **`★ Winners`** Library filtering (`GET /api/library/query?survey_mark=winner`).
  - **1-Pass VLM Enrich (`Caption + Tags`):** Generates `dc:title`, `dc:description`, and up to 8 sanitized subject tags in a single VLM pass and writes `.xmp` atomically via `POST /api/xmp/enrich` (`library.db`-mirrored, **1-step `Ctrl+Z` Undo/Redo**).
  - **Logical VLM Filter:** Natural-language visual filtering over up to 24 selected photos with per-photo confidence, rationale, and Header Job Pill cancellation.
- **Optical Lab (Gear & Lens Analytics):** Computes each lens's empirical **Aperture Sweet-Spot**, **Personal Hand-Held Shutter Speed Limit** per focal length, and **2D-FFT Motion Blur vs. Defocus** classification (`motion_blur`, `defocus_blur`, `sharp`) directly from your existing photo archive without test charts (accessible in **Dashboard → Gear & Storage** from both Session and Library Mode).

---

## Offline OCR, XMP/IPTC Editor & Photobook Sequencer

- **100% Offline OCR & Document Deduplication (`ocr:v1`):** Uses built-in **Windows 10/11 `Windows.Media.Ocr`** out of the box (0 MB extra installs) with 1-click isolated installation of optional **`rapidocr-onnxruntime`** (`~/.GlassBoxPhoto/ocr_packages`; existing `~/.DupFinderPro` data folders are automatically migrated on first launch). Indexed into **SQLite FTS5** (`media_ocr_fts`) for instant `text:<word>` / `ocr:<word>` searches and Jaccard **Document Deduplication** (`POST /api/ocr/document-dups`).
- **Zero-Clutter Auto-Tagging:** Curated 380-term CLIP/SigLIP tag bank + 0-hallucination deterministic tags (People, EXIF optics, Face expressions, Offline GeoNames 34,269-city reverse-geocoding).
- **Non-Destructive XMP/IPTC Metadata & Tag Editor:** XXE-safe, namespace-preserving atomic `.xmp` reader/writer supporting `xmp:Rating` (`-1..5`), `xmp:Label`, `dc:title`, `dc:description`, `Iptc4xmpCore:Location`, and interactive **`dc:subject` / `lr:hierarchicalSubject` AI & custom tag editing** (rename, delete, batch delta add/remove) + direct `Auto-Tag…` shortcut and **byte-exact Undo/Redo** (`WriteXmpMetadataCommand`).
- **Smart Photobook & Print Sequencer:** Extracts 5-color palettes (`palette:v1`), groups photos into harmonious double-page spreads, flags **300 DPI print limits**, **face-near-edge crop risks (`< 5%`)**, and **highlight clipping**, supports drag-and-drop reordering, and exports numbered copies (`001_`, `002_`, …) via `CopyFilesCommand(numbered_prefix=True)`.
- **Offline HTML Proofing Gallery & Print Contact Sheet Export:** Generates a single self-contained `.html` file in `exports/` with embedded base64 JPEG previews and zero external dependencies — available as an **Interactive Proofing Gallery** (Lightbox, client/family pick checkboxes, and **"Copy Selected Filenames"**) or a **Print Contact Sheet** (`@media print` A4/PDF layout).

---

## Lightroom Classic & darktable Bridges

- **Strict Read-Only Catalog Inspection & Edited Previews:** Connects to `.lrcat` (Lightroom Classic) and `library.db` (darktable) read-only (`immutable` / URI read-only) to protect cataloged originals, display **read-only developed JPEG previews** directly from darktable `mipmaps-*.d` and Lightroom `Previews.lrdata` (`.lrprev`), recognize Pick/Rating/Stack/Group leaders, protect AI-enhanced derivatives (`-Enhanced-NR`, `-HDR`, `-Pano`, `RAW+JPEG` companions), and run **Catalog vs. Disk Audits**.
- **Lua Bridges (`catalog_actions.json` v2):** Includes bundled plugins (`lightroom_plugin/DupFinderPro.lrplugin` and 1-click `darktable_plugin/dupfinder_bridge.lua` installer) to apply Reject flags, Color Labels, and Hierarchical Auto-Tags inside your catalog safely.

---

## Archive Integrity & Bit-Rot Watch

- Accessible under **Dashboard → Archive Integrity & Bit-Rot Watch** (and `Ctrl+K` → *Run Archive Integrity & Bit-Rot Scrub*).
- Computes streaming 256-KB `xxHash64` checksums via `win_long_path()`, storing baselines in both `library.db` and `HashCache` (`full:xxHash`).
- Flags **`suspected_bitrot`** (silent byte flip with unchanged `size` & `mtime`), **`zero_byte`**, and **`unreadable`** files while skipping offline drives (`is_offline = 1`), supporting incremental *Unchecked Only* runs, mid-file cancellation, and PyWebView-safe **CSV/JSON report exports** to `exports/`.
- **Offline 3-2-1 Backup & Redundancy Auditor (`backend/backup_auditor.py`):** Audits *Important* (`4★+` / `★ Winners` / Manual Albums / Catalog Picks), *★ Winners*, or *All Photos* across online & `is_offline = 1` drives (distinguishing drives by Windows `volume_serial`), highlights **Single-Drive Risk (SPOF)** files, and syncs missing files to a second physical drive via background `CopyFilesCommand` (`Ctrl+Z` Undo + auto-registered backup root).

---

## Safe Cleanup, Recovery Vault & Undo/Redo

- **Move to Trash**, **Quarantine Folder**, **Recovery Vault** (1-click restore with full metadata), **NTFS Hardlink Deduplication**, **Batch Rename with Templates** (`{YYYY}-{MM}-{DD}_{Camera}_{Seq:03}`, `{Orig}`, collision-safe `_1`/`_2` deduplication, automatic `.xmp`/`.dop`/`.pp3`/`.cos` sidecar sync), **Consolidate / Copy Selected to Folder…** (with optional date subfolders, numbered prefixes, and automatic sidecar sync), and full **Undo/Redo (`Ctrl+Z` / `Ctrl+Y`)** across file ops, batch renames, and XMP edits.
- **`🔒 Protected` Reference Folders:** Hard backend write guard (`403 Forbidden`) prevents moving, deleting, renaming, or editing XMP inside master archive folders.

---

## Security & Performance Hardening

- **Localhost-Only & Strict Path-Scoping (`403`):** Binds strictly to `127.0.0.1`, enforces `realpath` + `commonpath` checks on every file endpoint, blocks non-localhost `Origin` headers on mutating requests, and sets strict CSP (`script-src 'self'`, `0` inline `onclick=`/`onerror=`, `0` `window.alert/confirm/prompt`).
- **Safe Parsing & Downloads:** Explicit XXE rejection (`<!DOCTYPE` / `<!ENTITY`) before XML parsing, `allow_pickle=False` on all `.npz` loads, HTTPS allowlist + SHA-256 verification on model downloads, `shell=False` on all subprocesses, and end-to-end Windows Long-Path (`\\?\`) support.
- **SQLite Self-Healing & Compaction:** Startup integrity checks + automatic `.corrupt.<ts>` quarantine & rebuild across `hash_cache.db`, `library.db`, and `people.db`, plus `POST /api/cache/compact` (`WAL TRUNCATE` + `VACUUM`).
- **Verified Quality:** `755+` automated `pytest` tests (covering GPX Track-Log parsing/multi-day merging/altitude/Undo, 8-brand MakerNote AF-Point overlays, Interactive Map GPS & Embedded-EXIF protection, Embedded RAW fast-path & zero-pixel RAW header parsing across `.ARW`/`.NEF`/`.DNG`/`.CR2`/`.ORF`/`.RW2`/`.RAF`/`.CR3`, single-pass `os.scandir()` + `.xmp` bundle sync, blocked BLAS `SGEMM` stacking, `ETag`/`304` RAM preview LRU, Lightroom WAL + 1-click plugin installer + Catalog Facets, Mobile Companion 2.0 + Live-SSE, Hold `\` Original RAW preview, Fast-Cull Loupe & Center-Playhead Filmstrip, on-click GitHub Update Checker & URL allowlisting, pinned `MODEL_CATALOG` SHA-256 verification, corrupt-media/XXE/long-path fuzzing, Offline 3-2-1 Backup & Redundancy Auditor, Batch Rename, Gallery Export, Branding/Migration, and VLM workflows), `0` Medium/High `bandit` findings, `0` known `pip-audit` CVEs, `0` SQL full-table scans on 50k–250k benchmarks, and `tools/audit_contracts.py` contract enforcement (`APP_VERSION=9.19.2`, 100% pinned `MODEL_CATALOG` SHA-256 audit, HTML & Lightroom/darktable Lua bridge version sync, block-scoped duplicate `const`/`let` detection, and comment/string-aware local ES module import/export verification).

---

## Quick Start, CLI Flags & Building the `.exe`

```powershell
pip install -r requirements.txt
python main.py
```
*(Backward-compatible shim `python main_v7.py` remains supported.)*

### CLI Flags
- `python main.py --browser` — Open in default browser instead of native PyWebView window.
- `python main.py --folder "D:\Photos"` — Pre-load folders (forwards to running instance if open).
- `python main.py --reverse-image "D:\Photos\sample.jpg"` — Launch directly in Reverse Image Search.
- `python main.py --new-instance` — Force a separate desktop instance.

### Dev Verification & 250k Benchmark
```powershell
pip install -r requirements-dev.txt
.\tools\verify.ps1 -Fast   # Rapid daily check (skips heavy stress/fuzz tests)
.\tools\verify.ps1         # Full verification suite
python tools/bench_library_scale.py --rows 250000
```

### Building the Standalone Windows `.exe` (`GlassBoxPhoto.exe`)
```powershell
python build_exe.py --models lite --zip   # Compact Lite Win64 .zip
python build_exe.py --models all --zip    # Full Offline AI Win64 .zip (default)
python build_exe.py --models both --zip   # Builds both Lite & Full .zip + unified dist/SHA256SUMS.txt
```
- `--models all` *(default)*: Bundles all **7 ONNX models + 2 tokenizer assets** (`mobilenetv2-12.onnx`, `dinov2-small-int8.onnx`, `clip-vit-b32-vision-int8.onnx`, `clip-vit-b32-text-int8.onnx` + `vocab.json` & `merges.txt`, YuNet, MediaPipe Landmarks, OpenCV SFace), plugins, offline GeoNames index, and docs (`verify_bundle()` checks every asset including `manual_images/`).
- `--models lite`: Bundles `mobilenetv2-12.onnx`, `world_countries_110m.geojson`, and CLIP BPE tokenizers (with a 1-click `#ai-setup-banner` on first launch to install offline SigLIP 2 Multilingual + Face Culling packs, or any model via Model Manager).
- `--models both --zip`: Builds both `GlassBoxPhoto_v9.19.2_Win64_lite.zip` and `GlassBoxPhoto_v9.19.2_Win64_all.zip` and writes a unified `dist/SHA256SUMS.txt` checksum manifest automatically.

---

## Keyboard Shortcuts

- **Global:** `Ctrl+K` Command Palette · `?` Shortcuts Help · `Ctrl+Z` / `Ctrl+Y` Undo / Redo · `Esc` close active overlay or clear Library multi-selection.
- **Results & Inspector:** `↑` / `↓` navigate · `Space` toggle selection · `Shift+Click` range select · `\` *(Hold)* Before/After Original RAW vs. LR/DT Edited Preview (`ORIGINAL / RAW` badge) · `1` / `2` Keep A / Keep B (when A/B Compare active) · `Z` `1:1` Focus Loupe · `Delete` default cleanup action.
- **Knockout Survey View:** `X` knock out tile · `U` / `Ctrl+Z` undo knockout · `Z` synchronized `1:1` Eye-Jump · `P` Focus Peaking · `←` / `→` focus · `Esc` close.
- **Library & World Map:** `I` toggle Library Inspector · `U` filter **Unreviewed Only** · `Enter` (or `⛶`) open single-photo Fullscreen Loupe · `Space` toggle selection · `Shift+Click` range select (opens floating multi-selection action bar) · `Esc` clear selection · `\` *(Hold)* Before/After Original RAW preview · Click **`Edited View` / `Original View`** to flip DT/LR previews · Click **`★ Auto-Cull Stacks`** for 1-click stack triage (auto-protects HDR/Focus-Stack/Pano sets) · Switch **`Pages (60)` / `Show All`** in pagination bar · Click Timeline bars (**Years** → **Months** drills into that year, or **Months** directly for all years) · Click Map pins to filter (Right-click for **Then & Now**) · `text:<word>` / `ocr:<word>` for FTS5 OCR search.
- **Fast-Cull Single-Photo Loupe & Pop-Out Inspector Pro:** `P` Pick (`★ Winner`) · `X` Reject (writes `-1` `.xmp` sidecar) · `U` Unflag · `1–5` Star Ratings · `6–9` Color Labels (Red / Yellow / Green / Blue) · `M` Mark for Vault/Trash · `A` / `Shift+A` Camera **AF-Point Overlay** / `1:1` AF Zoom · `H` Histogram & EXIF · `Shift+H` Highlight/Shadow **Clipping Blinkies** (Red/Blue) · `G` Cycle **Composition Guides** (`3×3` / `φ` / `+`) · `\` *(Hold)* Before/After Original RAW preview · `T` Edit XMP/Templates/Tags · `E` `1:1` Eye Jump · `←` / `→` step Center-Playhead (`▼`) Filmstrip · `Esc` close.
- **Fullscreen Review & Compare A/B:** `A` / `Shift+A` AF-Point Overlay / `1:1` AF Zoom · `Shift+H` Clipping Blinkies · `G` Composition Guides · `Shift+Click` on **Peaking** cycles Focus Peaking color (Green / Red / Yellow / Cyan) · `X` Reject B (auto-next) · `U` undo reject · `\` *(Hold)* Before/After Original RAW preview · `1` keep left · `2` keep right · `D` cleanup & advance · `I` ignore set · `S` / `Enter` / `→` next · `←` previous · `E` `1:1` Eye Jump · `H` Histogram & EXIF panel · `Esc` close.
- **Mobile & Tablet Companion Loupe (`/mobile`):** Touch **Pinch-to-Zoom (`1×–4×`) + Pan** · **Double-Tap `2.5×` Focus Check** · Swipe Right (`★ Winner`) / Left (`✕ Reject`) · Tap **`↶ Undo`** (30-step stack) · Hardware keyboard shortcuts: `P` Winner · `X` Reject · `U` Unflag · `0–5` Stars · `6–9` Color Labels · `Z` Toggle `2.5×` Zoom · `←` / `→` Navigate · `Esc` Close Loupe.

---

## Third-Party Licenses

| Component | License |
| :--- | :--- |
| OpenAI CLIP (ViT-B/32 Vision & Text) | MIT |
| Google SigLIP 2 (`siglip2-base-patch16-224-ONNX`, optional) | Apache-2.0 |
| Meta DINOv2 (ViT-S/14) | Apache-2.0 |
| MobileNetV2 | Apache-2.0 |
| YuNet Face Detection (OpenCV Zoo) | MIT |
| OpenCV SFace Face Recognition ONNX (OpenCV Zoo) | Apache-2.0 |
| MediaPipe Face Landmarker ONNX | Apache-2.0 |
| RapidOCR ONNX Runtime (optional OCR backend) | Apache-2.0 |
| Local Vision-LLMs via Ollama / llama.cpp (opt-in, not bundled: Qwen 3.5 / Qwen 3 VL / Qwen 2.5 VL, Liquid LFM3-VL, Moondream, Granite 3.2 Vision, Gemma 3, MiniCPM-V, LLaVA) | Apache-2.0 / Upstream Model Terms |
| Natural Earth 110m Vector Map (`world_countries_110m.geojson`) | Public Domain |
| OpenStreetMap Map Tiles (opt-in Street Map layers only) | ODbL 1.0 |
| GeoNames (`cities15000`, offline city index) | CC-BY-4.0 |
| FFmpeg + libx264 + libx265 (via PyAV binary wheels) | GPL-2.0+ (combined binary distribution: GPLv3; GlassBox Photo source remains MIT) |
| LibRaw (via rawpy) | LGPL-2.1 / CDDL-1.0 |
| libheif + libde265 + libx265 (via pillow-heif binary wheels) | LGPL-3.0 / GPL-2.0+ |
| ONNX Runtime / DirectML | MIT |
| FastAPI, Uvicorn, Pydantic, PyWebView, NumPy, SciPy, Pillow, imagehash, xxhash, send2trash | MIT / BSD-2-Clause / BSD-3-Clause / HPND |

---

## Support GlassBox Photo

GlassBox Photo is **100% free, local, and open-source** (MIT License) — no subscriptions, no cloud lock-in, no telemetry.  
If it saved you hours of culling or rescued space in your archive, you can support ongoing development:

- **Ko-fi (one-time coffee, no GitHub account required):** https://ko-fi.com/hi_david
- **GitHub Sponsors:** https://github.com/sponsors/hidavid-hub
