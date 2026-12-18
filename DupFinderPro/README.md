# GlassBox Photo v9.13.0

[![Latest Release](https://img.shields.io/github/v/release/hidavid-hub/Glassbox-photo?style=flat-square)](https://github.com/hidavid-hub/Glassbox-photo/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/hidavid-hub/Glassbox-photo/total?style=flat-square&color=brightgreen)](https://github.com/hidavid-hub/Glassbox-photo/releases)
[![License: MIT](https://img.shields.io/github/license/hidavid-hub/Glassbox-photo?style=flat-square)](../LICENSE)
![Windows](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6?style=flat-square)

**GlassBox Photo** *(formerly DupFinder Pro)* is a **100% Local, Privacy-First Photo Archive, Glass-Box AI Culling & Integrity Suite** for Windows — built on multi-core Python engines (`ONNX Runtime`, `PyAV`, `LibRaw`, `SQLite WAL`) and a zero-build desktop Web-UI (`FastAPI` + `PyWebView`).

**Core Design Philosophy:**
- **Index, Never Own:** Your original photos, RAW files, Lightroom `.lrcat`, and darktable `library.db` remain **100% read-only**. Non-destructive edits live strictly in `.xmp` sidecars or catalog bridge exports.
- **Glass-Box AI:** Every quality, aesthetic, face, and personal-taste score is displayed separately and explained transparently — never hidden behind a black-box number.
- **Zero Cloud, Zero Telemetry, Zero Preview Bloat:** Everything runs offline on your machine; SQLite stores only compact metadata/indexes and vectors stay in memory-mapped `float16` matrices (`24 MB` / `8 MB` LRU thumbnail caps).

> **Need step-by-step instructions?** Read the **[Complete Illustrated User Manual (`USER_MANUAL.md`)](USER_MANUAL.md)** inline on GitHub, or open the **[Interactive Offline HTML Manual (`USER_MANUAL.html`)](USER_MANUAL.html)** in any browser for live search, clickable UI hotspot tours, interactive workflow checklists, and 1-click **Print / Save as PDF** export.

![GlassBox Photo — Library Mode, AI Visual Stacking & Live RGB Histogram Inspector](../docs/screenshots/01_library_stacks_and_inspector.png)

| Side-by-Side Compare A/B Knockout | Fast-Cull Loupe & Center-Playhead Filmstrip |
| :---: | :---: |
| ![Compare A/B Knockout & Dual Histograms](../docs/screenshots/02_compare_ab_knockout.png) | ![Fast-Cull Auto-Advance Loupe & Center Playhead](../docs/screenshots/03_fast_cull_loupe_playhead.png) |
| **Optical Lab & Real-World Lens Sweet-Spots** | **Bit-Rot Watch & 3-2-1 Multi-Drive Backup Auditor** |
| ![Optical Lab & Gear Analytics](../docs/screenshots/04_optical_lab_and_gear_analytics.png) | ![Archive Integrity & 3-2-1 Backup Redundancy Auditor](../docs/screenshots/05_archive_forensics_and_backup.png) |

---

## Table of Contents
1. [What's New in v9.13.0](#whats-new-in-v9130)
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

## What's New in v9.13.0

| Feature | Highlights |
| :--- | :--- |
| **End-to-End Embedded RAW Fast-Path & Zero-Pixel Header Scanner** | Lazily extracts embedded RAW JPEG previews via `BytesIO` + C-level `libjpeg` DCT `draft()` (`~16–24 ms/.ARW`, **`3.6×–15×` faster RAW scanning** with `~85–98%` lower RAM) while `get_native_image_size()` preserves full-sensor resolution (`6000×4000` `.ARW`, `8192×5464` `.CR3`) across hashing, AI embeddings, `quality:v5` & 300-DPI print checks — rejecting `< 0.75 × max_dim` postage stamps and upgrading to `raw.postprocess(half_size=True)` on `1:1` zoom (`3200px+`). Paired with `open_image_header_safe()` (`~0.28–0.9 ms/RAW`, 0 pixels decoded) across TIFF/NEF/ARW/DNG/CR2, `.ORF`, `.RW2`, `.RAF`, and `.CR3` (`moov → uuid → CMT1/CMT2/CMT4`). |
| **Zero-Latency "Fast-Cull Loupe" & Center-Playhead Filmstrip** | Photo-Mechanic-style single-key culling in Fullscreen Single-Photo Loupe & Pop-Out Inspector Pro with **`Auto-Advance: On`** (`loupe_auto_advance`, toggled via **`A`**): **`P`** (Pick / `★ Winner`), **`X`** (Reject + darktable/Lightroom `-1` `.xmp` sidecar), **`U`** (Unflag), **`1–5`** (Stars), **`6–9`** (Color Labels Red/Yellow/Green/Blue), and **`M`** (Mark for Vault/Trash) — backed by `0 ms` optimistic UI advance, 3-photo lookahead preloading, and a fixed **Center-Playhead (`▼`) Filmstrip** (`±20` hydration + horizontal wheel scroll). |
| **1-Click Recommended Offline AI Pack Banner (`#ai-setup-banner`)** | First-run setup banner in `--models lite` standalone builds lets users install recommended offline **SigLIP 2 Multilingual** + **Face Culling (YuNet + Landmarks)** packs (`~153 MB`, SHA-256 verified) in 1 click, open the Model Manager, or dismiss permanently (`dismissed_ai_setup_banner`). |
| **Zero-Telemetry On-Click GitHub Update Checker** | Manual **"Check for Updates"** button in *Settings → About*, *About & Licenses*, and Command Palette (`Ctrl+K`) queries GitHub Releases **strictly on click** (zero background network calls or telemetry) and opens verified release pages (`POST /api/system/open-release-url`, allowlisted strictly to `https://github.com/hidavid-hub/Glassbox-photo/releases`). |
| **100% Pinned Cryptographic SHA-256 Checksums (`MODEL_CATALOG`)** | Every downloadable ONNX model, tokenizer, and GeoJSON asset in `MODEL_CATALOG` is pinned to an immutable upstream URL and verified 64-hex SHA-256 checksum, enforced automatically by `tools/audit_contracts.py` rule `(k)` alongside expanded HTML & Lightroom/darktable Lua bridge version-sync checks in rule `(d)`. |
| **Synthetic HiDPI Screenshots, CI Workflow & GitHub Templates** | Added 5 privacy-safe synthetic HiDPI workflow screenshots in `docs/screenshots/`, automated GitHub Actions CI (`.github/workflows/ci.yml`, Node 24 Actions ready), and GitHub Issue/PR templates (**`579/579`** passing `pytest` tests). |

### Highlights from v9.12.x, v9.11.0, v9.10.x & v9.9.0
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
- **Verified Quality:** `579/579` automated `pytest` tests (covering Embedded RAW fast-path & zero-pixel RAW header parsing across `.ARW`/`.NEF`/`.DNG`/`.CR2`/`.ORF`/`.RW2`/`.RAF`/`.CR3`, Fast-Cull Loupe & Center-Playhead Filmstrip, on-click GitHub Update Checker & URL allowlisting, pinned `MODEL_CATALOG` SHA-256 verification, corrupt-media/XXE/long-path fuzzing, read-only darktable & Lightroom edited preview caches, Similar & Time-Burst Stacks, interactive XMP AI-tag editing & Undo, persistent UI/workflow settings, JS syntax/class-body/duplicate-declaration/ES-module & bootstrap integrity, Offline 3-2-1 Backup & Redundancy Auditor, Mobile Companion, Batch Rename, Gallery Export, Branding/Migration, and VLM workflows), `0` Medium/High `bandit` findings, `0` known `pip-audit` CVEs, `0` SQL full-table scans on 50k–250k benchmarks, and `tools/audit_contracts.py` contract enforcement (`APP_VERSION=9.13.0`, 100% pinned `MODEL_CATALOG` SHA-256 audit, HTML & Lightroom/darktable Lua bridge version sync, block-scoped duplicate `const`/`let` detection, and comment/string-aware local ES module import/export verification).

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
python build_exe.py --models all --zip
```
- `--models all` *(default)*: Bundles all **7 ONNX models + 2 tokenizer assets** (`mobilenetv2-12.onnx`, `dinov2-small-int8.onnx`, `clip-vit-b32-vision-int8.onnx`, `clip-vit-b32-text-int8.onnx` + `vocab.json` & `merges.txt`, YuNet, MediaPipe Landmarks, OpenCV SFace), plugins, offline GeoNames index, and docs (`verify_bundle()` checks every asset).
- `--models lite`: Bundles `mobilenetv2-12.onnx`, `world_countries_110m.geojson`, and CLIP BPE tokenizers (with a 1-click `#ai-setup-banner` on first launch to install offline SigLIP 2 Multilingual + Face Culling packs, or any model via Model Manager).
- `--zip`: Packages `dist/GlassBoxPhoto/` (with `GlassBoxPhoto.exe`) into a portable Win64 `.zip`.

---

## Keyboard Shortcuts

- **Global:** `Ctrl+K` Command Palette · `?` Shortcuts Help · `Ctrl+Z` / `Ctrl+Y` Undo / Redo.
- **Results & Inspector:** `↑` / `↓` navigate · `Space` toggle selection · `Shift+Click` range select · `1` / `2` Keep A / Keep B (when A/B Compare active) · `Z` `1:1` Focus Loupe · `Delete` default cleanup action.
- **Knockout Survey View:** `X` knock out tile · `U` / `Ctrl+Z` undo knockout · `Z` synchronized `1:1` Eye-Jump · `P` Focus Peaking · `←` / `→` focus · `Esc` close.
- **Library & World Map:** `I` toggle Library Inspector · `Enter` (or `⛶`) open single-photo Fullscreen Loupe · `Space` toggle selection · Click **`Edited View` / `Original View`** to flip DT/LR previews · Switch **`Pages (60)` / `Show All`** in pagination bar · Click Timeline bars (**Months** `Jan–Dec` or **Years** → Month drill-down) · Click Map pins to filter (Right-click for **Then & Now**) · `text:<word>` / `ocr:<word>` for FTS5 OCR search.
- **Fast-Cull Single-Photo Loupe & Pop-Out Inspector Pro:** `P` Pick (`★ Winner`) · `X` Reject (writes `-1` `.xmp` sidecar) · `U` Unflag · `1–5` Star Ratings · `6–9` Color Labels (Red / Yellow / Green / Blue) · `M` Mark for Vault/Trash · `A` Toggle **`Auto-Advance: On/Off`** · `T` Edit XMP/Tags · `E` `1:1` Eye Jump · `H` Histogram & EXIF · `←` / `→` step Center-Playhead (`▼`) Filmstrip · `Esc` close.
- **Fullscreen Review & Compare A/B:** `A` Reject A (auto-next) · `X` Reject B (auto-next) · `U` undo reject · `1` keep left · `2` keep right · `D` cleanup & advance · `I` ignore set · `S` / `Enter` / `→` next · `←` previous · `E` `1:1` Eye Jump · `H` Histogram & EXIF panel · `Esc` close.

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
| FFmpeg (via PyAV) | LGPL-2.1+ |
| LibRaw (via rawpy) | LGPL-2.1 / CDDL |
| libheif (via pillow-heif) | LGPL-3.0 |
| ONNX Runtime / DirectML | MIT |
| FastAPI, Uvicorn, Pydantic, PyWebView, NumPy, SciPy, Pillow, imagehash, xxhash, send2trash | MIT / BSD-2-Clause / BSD-3-Clause / HPND |

---

## Support GlassBox Photo

GlassBox Photo is **100% free, local, and open-source** (MIT License) — no subscriptions, no cloud lock-in, no telemetry.  
If it saved you hours of culling or rescued space in your archive, you can support ongoing development:

- **Ko-fi (one-time coffee, no GitHub account required):** https://ko-fi.com/hi_david
- **GitHub Sponsors:** https://github.com/sponsors/hidavid-hub
