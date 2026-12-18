# GlassBox Photo v9.13.0 — Complete User Manual

Welcome to **GlassBox Photo** *(formerly DupFinder Pro)*, a **100% Local, Privacy-First Photo Archive, Glass-Box AI Culling & Integrity Suite** for Windows. Everything runs offline on your own hardware — no cloud uploads, no subscriptions, and no telemetry.

---

## Table of Contents
1. [Core Philosophy & Safety Guarantees](#1-core-philosophy--safety-guarantees)
2. [Quick Start & Interface Overview](#2-quick-start--interface-overview)
3. [Session Mode — 9 Scan & Search Engines](#3-session-mode--9-scan--search-engines)
4. [Visual Comparison, Review & Knockout Survey](#4-visual-comparison-review--knockout-survey)
5. [Persistent Library Mode (250,000+ Photos)](#5-persistent-library-mode-250000-photos)
6. [AI Features & Glass-Box Culling](#6-ai-features--glass-box-culling)
7. [Non-Destructive XMP/IPTC Editor & Photobook Sequencer](#7-non-destructive-xmpiptc-editor--photobook-sequencer)
8. [Lightroom Classic & darktable Integration](#8-lightroom-classic--darktable-integration)
9. [Dashboard, Gear Analytics & Bit-Rot Watch](#9-dashboard-gear-analytics--bit-rot-watch)
10. [Safe Cleanup, Protected Folders & Recovery Vault](#10-safe-cleanup-protected-folders--recovery-vault)
11. [Phone & Tablet Pairing (Offline QR Mobile Companion)](#11-phone--tablet-pairing-offline-qr-mobile-companion)
12. [Step-by-Step Photographer Workflows](#12-step-by-step-photographer-workflows)
13. [Settings, Storage, Diagnostics & Troubleshooting](#13-settings-storage-diagnostics--troubleshooting)
14. [Keyboard Shortcuts Reference](#14-keyboard-shortcuts-reference)

---

## 1. Core Philosophy & Safety Guarantees

GlassBox Photo is built around four strict rules so your photo archive stays safe even at 250,000+ files:

1. **Index, Never Own (Strictly Read-Only):** GlassBox Photo **never** modifies original photo/video files, Adobe Lightroom `.lrcat` catalogs, or darktable `library.db` databases. Metadata edits are written exclusively to non-destructive `.xmp` sidecar files or exported via catalog bridge actions.
2. **Glass-Box AI (No Black-Box Scores):** Sharpness (`quality:v5`), Aesthetic Score (`aesthetic:v1`), Personal Taste (`Taste Match`), Exposure, Horizon Tilt, and Face AI are always shown separately — and every `BEST` recommendation explains *why* it beat the runner-up.
3. **Zero Preview Bloat:** SQLite stores only compact metadata and indexes (never full-size preview BLOBs). Semantic embeddings live in compact `float16` memory-mapped files, and thumbnail RAM caches are strictly capped (`24 MB` main cache, `8 MB` Survey cache).
4. **Full Undo & Protected Reference Folders:** File actions (Vault, Move, Rename, Copy, Hardlink) and `.xmp` writes are undoable (`Ctrl+Z` / `Ctrl+Y`). Marking a folder as **`🔒 Protected`** blocks all destructive writes inside that folder at the backend level (`403 Forbidden`).

---

## 2. Quick Start & Interface Overview

### Launching GlassBox Photo
- **Desktop App (recommended):** Run `GlassBoxPhoto.exe` (or `python main.py` from source).
- **Browser Mode:** Run `python main.py --browser` to open the UI in Chrome/Edge.
- **Explorer Right-Click:** Enable Windows Explorer integration in **Settings → General** to right-click any folder (*Scan with GlassBox Photo*) or image (*Find Similar Images with GlassBox Photo*).

### Top Header Controls
- **`[ Session ] | [ Library ]` Workspace Switcher:** Remembers your active workspace across restarts (`last_workspace`).
  - **Session:** Active folder scans, duplicate cleanup, burst culling, keyword/reverse search, Dashboard, Recovery Vault, and 1-click **`Check in Library`** handoff.
  - **Library:** Persistent archive browser across all your indexed folders, Visual Timeline, Multi-Folder selection, Live Query Chips (`+ term` / `− term`), Card Hover Quick-Bar (`1★–5★`, Color Labels, `Tag`), Opt-in Auto-Sync Folder Watcher, Batch Rename with Templates, Albums, World Map, Time Travel, Smart Highlights, and Photobook Sequencer — with direct 1-click access to **Dashboard** (defaulting to *Full Library Archive*) and **Vault** right from the top navigation tabs!
- **📱 Phone / Tablet Pairing (Offline QR):** Click the smartphone icon in the top bar (or `Ctrl+K` → *Pair Phone / Tablet*) to start a temporary, Safe-Scope local Wi-Fi server for Couch-Culling (`★ Winner` / `✕ Reject` / `1★–5★`), PC → Phone downloads (single or ZIP), and Phone → PC Wi-Fi imports with instant `xxHash64` duplicate detection. Off by default; zero delete access from mobile devices.
- **Unified Background Job Pill:** Whenever a background job runs (*Library Sync*, *Offline OCR*, *Video Scene Indexing*, *Archive Integrity Scrub*, or *Local VLM Pull / Batch Job*), a single compact progress pill appears in the header with a **Cancel** button.
- **Command Palette (`Ctrl+K`):** Press `Ctrl+K` anywhere to jump to any action, workspace, tool, or setting by typing a few letters.
- **Interactive Help Hints (`?`):** Click the **`?`** button in the top-right header (saved in `settings.json`) to show or hide plain-language hover explanations at your cursor across Topbar, Session, Library, Smart Albums, Recovery Vault, and all Dashboard tools (plus **`↻ Refresh`** in Dashboard → Gear & Storage to recalculate Library stats on demand).
- **1-Click Recommended Offline AI Setup Banner (`--models lite` Builds):** On first launch of a Lite standalone release, a setup banner offers a 1-click download of the recommended offline **SigLIP 2 Multilingual** + **Face Culling (YuNet + Landmarks)** packs (`~153 MB`, SHA-256 verified), a button to open **Manage AI Models…**, or permanent dismissal (`dismissed_ai_setup_banner`).
- **Settings (`⚙`):** Organized into 5 clean tabs: **General · Culling · Catalog · AI · About** (including a zero-telemetry, strictly on-click **"Check for Updates"** button in *Settings → About*).

---

## 3. Session Mode — 9 Scan & Search Engines

Add one or more folders in the left sidebar (click **`+ Add Folder`**, drag & drop folders, or paste paths). Toggle **`🔒`** next to any folder to mark it as a **Protected Master Archive** (files inside will be preferred as `BEST` and cannot be deleted or overwritten).

### Duplicate Modes
1. **Exact:** Finds 100% byte-identical files across all file types using a 3-stage pipeline (exact file size → 16 KB head+tail partial hash → full `xxHash64` or `SHA-256`). Automatically ignores files already sharing the same NTFS hardlink inode.
2. **Similar (+ Burst Mode):** Finds resized, recompressed, cropped, or RAW↔JPEG↔HEIC similar photos:
   - **Perceptual Hash (`dHash` / `pHash`):** Ultra-fast vectorized Hamming matcher for exact/resized copies.
   - **AI Embedding (`AI-Embedding`):** Uses local ONNX vision models:
     - *MobileNetV2* (~13 MB): Fast everyday visual similarity (supports DirectML GPU).
     - *DINOv2-Small INT8* (~23 MB): Best for cropped, zoomed, or reframed shots.
     - *CLIP ViT-B/32 Vision INT8* (~85 MB): Semantic scene similarity & Keyword Search.
     - *SigLIP 2 Base Multilingual* (optional): 768-D native German/English/100+ language semantics.
   - **Burst Mode (`≤ 3s EXIF`):** Groups rapid-fire camera bursts taken within 3 seconds of each other so you can pick the sharpest frame with open eyes.
   - **Embedded RAW Fast-Path & Zero-Pixel Header Scanner:** Camera RAW files (`.ARW`, `.NEF`, `.CR2`, `.CR3`, `.DNG`, `.ORF`, `.RW2`, `.RAF`) extract embedded JPEG previews lazily via C-level `libjpeg` DCT `draft()` downscaling (`~16–24 ms/.ARW`, **`3.6×–15×` faster RAW scanning/indexing** with `~85–98%` lower RAM) while preserving true full-sensor dimensions (e.g., `6000×4000` 24-MP `.ARW` or `8192×5464` 45-MP `.CR3`) across Perceptual Hashing, AI Embeddings, `quality:v5` scoring, and 300-DPI Print Readiness. Tiny legacy previews (`< 0.75×` target size, such as `160×120` DNG postage stamps) are rejected automatically, `1:1` pixel inspection (`3200px+`) upgrades seamlessly to `raw.postprocess(half_size=True)` sensor demosaicing, and metadata-only steps (Library Sync headers, Burst Timestamping, Consolidate Date Folders, GPS Geotagging) parse RAW headers in `~0.28–0.9 ms` with zero pixel decoding.
3. **Videos:** Extracts 3 keyframes (15% / 50% / 85%) via `PyAV` and builds a 192-bit perceptual video fingerprint across `.mp4`, `.mkv`, `.avi`, `.mov`, `.wmv`, `.webm`, `.m4v`, `.flv`.
4. **Audio:** Computes a 128-bit FFT spectrogram fingerprint across `.mp3`, `.flac`, `.m4a`, `.wav`, `.ogg`, `.aac`, `.wma`, `.opus`, automatically ranking lossless and higher-bitrate files as `BEST`.
5. **Empty:** Recursively finds empty folders (including nested empty chains).

### Search & Browse Modes
6. **All Photos:** Loads all photos chronologically without duplicate filtering — ideal for browsing, batch Auto-Tagging, People clustering, Clutter detection, and Gear Analytics.
7. **Reverse:** Pick any reference photo (even outside your scan folders) to find all visually similar photos across your archive.
8. **Keywords (Hybrid Offline AI Search):** Combines **People (`PeopleStore`)**, **EXIF Gear/Year**, **Face AI**, **Clutter**, **XMP Tags**, **OCR (`text:word`)**, and **CLIP / SigLIP 2** in a single query:
   - Compound syntax: `Emma +beach -crowd`, `Nikon +50mm +2025`, `+"golden hour" -"birthday cake"`, `text:marathon`.
   - Includes a 687-term multilingual photography dictionary + automatic compound-word splitting (or native 100+ language understanding with optional SigLIP 2 Multilingual).
   - Choose sensitivity: **Strict**, **Balanced**, or **Broad**.
9. **Highlights:** Uses **Maximal Marginal Relevance (MMR)** to curate the **Best N** chronologically sorted, visually diverse highlight photos — automatically excluding blinks, blurry shots, clutter, and **Documents & Screenshots** (`Exclude Documents & Screenshots`, enabled by default) while boosting Eye Contact, Smiles, Priority People, Catalog Picks, Aesthetic Score, and optional Personal Taste.

---

## 4. Visual Comparison, Review & Knockout Survey

### Session Compare Inspector (Right Panel)
Click any file or **Set Header** (`Set 1`, `Set 2`, …) to load that set into the Compare Inspector (`Shift+Click` pins **A**), or use **`← Prev Set` / `Next Set →`** to step directly between duplicate sets without leaving Session View:
- **View Modes:** **Side-by-Side**, **Wipe Slider**, and **Pixel-Diff** (amplified difference map).
- **Zoom & Inspection:** Synchronized 1×–8× Zoom & Pan, **`1:1` Pixel Loupe (`Z`)**, **`Eye 1:1`** (jumps directly to MediaPipe eye landmarks), **Faces** overlay (EAR + eye sharpness), **Peaking** (neon-green Sobel focus peaking), **Histogram** (HiDPI RGB + Rec.709 luminance with highlight/shadow clipping indicators), **OCR**, and **XMP** quick buttons.
- **Glass-Box Metadata & Floating Compare Action-Bar:** Resolution, File Size, Modified Date, Quality (`Q/100 · S:...`), Aesthetic (`A/100`), Taste Match (when trained), Exposure, Horizon Tilt, Face Expression/Gaze, Clutter, People (clickable filter chips), XMP Tags, Develop / Edits (`LR Edited` / `DT Edited` / `XMP Edited`), and live EXIF + GPS (`Open Map ↗`). When comparing two images side-by-side, a floating bottom toolbar offers **`← Prev Set` · `Next Set →` · `1: Keep A` · `2: Keep B` · `★ Winner A` · `XMP A 5★` · `Close`** (also reachable via keys `1` and `2`).
- **Session Grid Hover Quick-Bar & Fullscreen Loupe:** Hover over any photo card in Session Grid view for instant `1★–5★` rating, Color Labels, `Tag` (XMP Editor), and `⛶` Fullscreen Enlarge — with live bidirectional sync to Library Mode.

### Fast-Cull Single-Photo Loupe & Center-Playhead Filmstrip
Open any single photo in Fullscreen Loupe (press **`Enter`**, click **`⛶`** on any card, or click **`Enlarge`** in the Inspector) — or open **Pop-Out Inspector Pro (`Pop Out ↗`)** — for zero-latency, Photo-Mechanic-style single-key culling:
- **`Auto-Advance: On` (`A`):** Enabled by default (`loupe_auto_advance` persisted in `settings.json`, toggled anytime with **`A`** or the toolbar toggle). Applying a flag, star rating, or color label advances to the next photo in **`0 ms`**, backed by a 3-photo lookahead preloader (`1:1` zoom automatically upgrades RAWs from embedded previews to `half_size=True` sensor demosaicing).
- **Single-Key Culling Shortcuts:**
  - **`P`** — Pick (`★ Winner`)
  - **`X`** — Reject (marks Rejected + writes a darktable/Lightroom `-1` `.xmp` sidecar)
  - **`U`** — Unflag (clears Pick/Reject state)
  - **`1`–`5`** — Write `1★`–`5★` star rating to `.xmp`
  - **`6`–`9`** — Write Color Label (**`6`** Red, **`7`** Yellow, **`8`** Green, **`9`** Blue)
  - **`M`** — Mark / toggle selection for Vault or Trash cleanup
  - **`T`** — Open full XMP Metadata & AI Tag Editor
- **Center-Playhead (`▼`) Filmstrip:** The active photo tile stays anchored under the center playhead marker (`▼`) while surrounding thumbnails glide smoothly underneath (with `±20` priority hydration, `IntersectionObserver` lazy loading, and horizontal mouse-wheel scrolling).

### Fullscreen Smart Review & Stack Compare A/B Mode
Click **Review** in the Session toolbar (or **A/B Compare** on any Library Stack) for distraction-free keyboard triage:
- **`A` Reject A** / **`X` Reject B** / **`U` Undo** — knocks out the weaker shot, marks it `REJ` in the filmstrip & `library.db`, and automatically slides the next active photo from the stack into place (crowning the sole survivor **`★ Winner`**).
- **Color-Coded `A` / `B` XMP Target Switcher:** Toggle **`A`** (blue) or **`B`** (green) in the bottom rating/label bar to edit stars, color labels, or **`Edit A XMP…` / `Edit B XMP…`** for the exact side you want.
- `1` keep left · `2` keep right · `D` clean up marked & advance · `I` ignore set · `E` 1:1 Eye Jump · `H` toggle Histogram & EXIF panel · `←` / `→` navigate.

### Knockout Survey View & Dual-Monitor Pop-Out
Select 2–9 candidate shots (or click **Survey** on any burst set / Library page — larger selections automatically step through **fixed 9-photo batches**) to open the adaptive **Knockout Grid**:
- Press **`X`** to knock out the weakest photo — remaining tiles automatically enlarge until only one photo remains, automatically crowned **`★ WINNER`** (reflected with green Winner / faded Loser styling in both Session and Library).
- **Persistent Across Restarts:** Winner & knocked-out marks are automatically saved locally so they survive closing and reopening GlassBox Photo (clear anytime via **`Clear Survey Marks`** in Library's status bar or `Ctrl+K` → *Clear Saved Knockout Survey Marks*).
- **1-Click `.xmp` Export on Winner Banner:** Click **`Save to .xmp (5★ / Reject)`** directly on the `★ WINNER` banner to write `5★` + `Green` to the winner and `Reject (-1)` + `Red` to all knocked-out shots as non-destructive `.xmp` sidecars (works in both in-app Survey and Pop-Out, mirrored into `library.db`, readable by Lightroom & darktable, fully undoable via `Ctrl+Z`).
- Press **`U`** (or `Ctrl+Z`) to undo the last knockout, **`Z`** for synchronized `1:1` Eye-Jump across all tiles, and **`P`** for Focus Peaking.
- Click **`Pop Out ↗`** to open `/survey.html` in a second browser window on a second monitor with live knockout sync.

---

## 5. Persistent Library Mode (250,000+ Photos)

Switch to **`[ Library ]`** in the top header to search and organize your entire archive instantaneously without re-scanning folders.

### Indexing & Offline-Drive Safety
1. Click **`+ Add Folder`** to register permanent archive root folders.
2. Click **`Sync Library`** to run an incremental background scan (`LibrarySyncWorker`). Already-computed `HashCache` (`quality:v5`, `face:v3`, `clutter:v1`, `ocr:v1`, `aesthetic:v1`) and `PeopleStore` entries are reused automatically.
3. **Offline Drives:** If an external USB drive or NAS share is disconnected, GlassBox Photo marks its entries as **`is_offline = 1`** (amber dot) instead of deleting them. You can still browse/search their metadata, tags, and OCR text offline.
4. **Opt-In Auto-Sync Folder Watcher:** Toggle **Auto-Sync Watcher** in Library / Settings to monitor online Library roots in the background (`backend/folder_watcher.py`) and automatically index newly added photos/videos (automatically skips `is_offline = 1` drives and stays off by default until enabled).

### Visual Timeline & Facets Sidebar
- **Visual Timeline:** Switch between **`Months`** (fixed **`Jan–Dec`** calendar bars aggregated across all years — click any month to filter that calendar month across your whole archive) and **`Years`** (chronological bars — click any year to reveal the **`<Year> Months:`** drill-down strip for available months).
- **Compound Keyword Search, Live Query Chips & Sensitivity (`Strict` / `Balanced` / `Broad`):** Type natural compound queries directly into the Library search bar — combining **EXIF** (`50mm`, `>80mm`, `f/1.8`, `ISO 1600`, `2025`), **Face AI** (`smile`, `eyecontact`, `blink`, `talking`), **Clutter / Blur / Exposure** (`blurry`, `screenshot`, `overexposed`), **OCR** (`text:marathon`), **People**, and **CLIP / SigLIP 2** semantic concepts. Active terms appear as interactive **Live Query Chips (`+ term` / `− term`)** that you can click to remove or refine on the fly.
- **Library Smart Highlights (`★ Highlights`):** Click **`★ Highlights`** in the Library toolbar (or `Ctrl+K` → *Library Smart Highlights…*) to run **MMR** curation directly over your currently filtered Library view (up to 4,000 candidates), excluding blinks, blurry shots, and documents/screenshots (`Exclude Documents & Screenshots`, enabled by default) while balancing Quality, Aesthetics, Personal Taste, and Visual Diversity.
- **Similar & Time-Burst Photo Stacks (`Stack Similar`):** Click **`Stack Similar`** in the Library toolbar (lights up in indigo as **`Stack Similar: On`**; preferences persist across restarts) to group near-identical photos into collapsible **`📚 N`** stack cards with the sharpest/best photo on top. Switch live between **Visual Similar** (whole filtered view) and **Time-Burst Series** (with configurable time window), adjust Strict/Balanced/Loose similarity, or check **`Stacks Only`** to hide singletons. Expanding a stack reveals an inline **Set Action Bar**: **`★ Pick Best (Reject Rest)`**, **`Survey`** (Knockout Survey with full analysis badges), **`A/B Compare`** (with **`× Reject A`** (`A`), **`× Reject B`** (`X`), **`Undo`** (`U`), and automatic next-photo loading from the stack), **`Select Set`**, and per-card **`Cover`** pinning.
- **Left Facets Sidebar:** Filter instantly with 1 click by:
  - **Library Folders** — supports **Multi-Folder selection (`root_ids`)** to combine any subset of archive folders, plus *Include Offline* toggle
  - **Media Type** (`All Media · Photos · Videos`)
  - **Albums & Smart Albums** (*+ Album* creates a manual album from selected photos; *Save Smart* saves your current active filters as a dynamic Smart Album)
  - **Rating & Color Label** (`3★+`, `4★+`, `5★`, Red/Yellow/Green/Blue/Purple dots)
  - **Smart Culling:** `★ Winners`, `Edited`, `Smiling`, `Eye Contact`, `Blinks`, `Clutter` — click **`★ Winners`** (or the clickable **`★ <N> Winners`** status-bar chip) anytime to isolate saved Knockout Survey & VLM Compare winners, or click **`Edited`** to filter RAW/XMP photos with Lightroom/darktable develop adjustments.
  - **Exposure** (`Overexposed`, `Underexposed`, `Backlit`)
  - **People, Places, Cameras, Lenses, Tags**
- **Search, Sort & Pagination (`Pages` vs. `Show All`):** Combine SQL instant search, `text:<word>` FTS5 OCR search, optional **`AI Search`** (visual content search via local CLIP / SigLIP 2 — e.g. *"dog on beach"*, *"red car"*, *"sunset"*), and sorting by **Newest**, **Oldest**, **Sharpest**, **Best Quality**, **Aesthetic (Best)**, **Taste Match (Best)**, or **Name A–Z**. At the bottom pagination bar, switch anytime between **`Pages (60)`** and **`Show All`** (continuous 200-photo chunked scrolling).
- **Live DT/LR Edited View Toggle:** Click **`Edited View` / `Original View`** at the right of the Library toolbar (or **`Edited`** inside the Inspector) to flip instantaneously between read-only darktable/Lightroom developed cache previews and original/embedded RAW previews.

### Collapsible & Resizable Library Inspector, Pop-Out Inspector Pro & Fullscreen Single-Photo Loupe
Click **`Inspector`** at the right end of the Library toolbar (or press **`I`**) to expand or collapse the right-hand photo inspector, and **drag its left border** freely between **300 px and 75% window width** (the high-res `1400 px` preview scales proportionally):
- **Library Card Hover Quick-Bar:** Hover over any photo card in the Library grid for instant 1-click **`1★–5★` star ratings**, **Color Labels**, and **`Tag`** shortcuts without opening a modal.
- **Pop-Out Inspector Pro (`Pop Out ↗`):** Detach the Inspector into a standalone Edge/Chrome app window (ideal for dual-monitor setups) with **Fast-Cull single-key shortcuts (`P`/`X`/`U`/`1–5`/`6–9`/`M`/`A` Auto-Advance)**, **arrow-key photo stepping**, live **HiDPI RGB Histogram**, **Sobel Focus Peaking**, and **inline XMP/Tag editing (`T`)**.
- **Enlarge Single Photo (Fast-Cull Fullscreen Loupe):** Click the **`⛶`** button on any photo card, press **`Enter`** on a focused photo, or click the Inspector preview / **`Enlarge`** button to open the **Fast-Cull Single-Photo Loupe** with `0 ms` Auto-Advance (`P` Pick, `X` Reject + `-1` `.xmp`, `U` Unflag, `1–5` Stars, `6–9` Color Labels, `M` Mark, `A` toggle Auto-Advance), a fixed **Center-Playhead (`▼`) Filmstrip**, `1×–8×` zoom (auto-upgrading RAWs to sensor demosaic at `1:1`), `1:1` Eye Focus, and an inline **quick rating / color label / tags bar**.
- Click any photo in the Library grid to inspect its preview, **HiDPI RGB+Luminance Histogram**, **Focus Peaking**, and 3 organized tabs below the histogram:
  - **`Info`:** Resolution, File Size, Quality, Sharpness, Aesthetic, Taste Match, Exposure, Horizon, Develop/Edits, and live EXIF + GPS (`Map ↗`).
  - **`Tags & XMP`:** Star Rating, Color Label, `dc:title`, `dc:description`, clickable `#tag` filter chips, and quick buttons (**`Edit XMP…`**, **`AI Tag…`**, **`AI Caption…`**).
  - **`AI / OCR`:** Clickable People chips, Face AI flags, Clutter classification, extracted OCR text (*Copy OCR*), and **`Run OCR` / `Assign Faces`** actions.

### Interactive World Map & Video Scene Search
- Switch **`Grid | Map`** in the Library toolbar to view geotagged photos as zoom-scaled GPS clusters.
- **Map Layers:** Starts 100% offline with **Offline Vector** (download the 0.8 MB Natural Earth 110m pack once via the toolbar button for crisp coastlines). Optionally switch to **Street Map (Dark / Light / OSM)** using the same-origin cached tile proxy (no API key required).
- **Click to Filter / Right-Click for Time Travel:** Left-click any cluster pin to filter the Library grid to that region; right-click a pin (or click **`Then & Now`** next to the active Map filter chip) for Location Time Travel.
- **Multi-Scene Video Search & Frame Grab:** Click **`Index Videos`** to sample keyframes across indexed videos. Semantic search hits display an **`@ MM:SS`** badge — double-click the video to jump directly to that timestamp and click **`Save Frame as JPG`** (`quality=95`, preserving original EXIF/timestamps).

### Library Action Bridges
- **`Batch Rename…` (Template Batch Rename):** Rename selected photos using customizable EXIF/metadata templates such as `{YYYY}-{MM}-{DD}_{Camera}_{Seq:03}` or `{Orig}` with live before/after preview, Windows-safe character sanitization, collision-safe `_1`/`_2` deduplication, automatic `.xmp`/`.dop`/`.pp3`/`.cos` sidecar sync, **`🔒 Protected` folder guard**, and full **`Ctrl+Z` Undo** (also available via `Ctrl+K` → *Batch Rename…*).
- **`Copy to Folder…`**: Copies selected photos (or the current album/page) to a target folder non-destructively (with Undo).
- **`Photobook…`**: Opens the **Smart Photobook & Print Sequencer** on selected photos or the current album.
- **`Check in Session`**: Switches directly to **Session → Search → All Photos** with the selected folders queued and ready to scan.
- **`Send to LR` / `Send to DT`**: Exports selected Library photos directly to your connected Lightroom Classic or darktable bridge.
- **Right-Click Context Menu:** Full access to *Open File*, *Open Folder*, *Copy Path*, *Rename*, *Fix EXIF Date*, *Find Similar*, *Auto-Tag* (supports multi-select batch!), *Assign / Train Faces*, *Extract OCR*, *Edit XMP Metadata*, *Add to Album*, and *Open in Survey View*.

---

## 6. AI Features & Glass-Box Culling

Manage optional local ONNX models anytime under **Settings → AI → Manage AI Models…** — every downloadable ONNX weight, tokenizer, and GeoJSON map asset in `MODEL_CATALOG` is pinned to an immutable upstream HTTPS URL and verified against a cryptographic 64-hex **SHA-256 checksum** before activation. In `--models lite` standalone builds, the first-run **AI Setup Banner** lets you install the recommended offline **SigLIP 2 Multilingual + Face Culling** pack (`~153 MB`) in a single click. The Model Manager also displays a **DirectML GPU Acceleration hint** indicating whether Windows DirectML (`onnxruntime-directml`) hardware acceleration is active or falling back to CPU.

### Face & Eye-Focus Culling (`face:v3`)
Enable in **Settings → Culling** to detect closed eyes (**Blinks**, configurable EAR threshold), eye sharpness, **Eye Contact**, **Smiles**, **Winks**, **Talking / Open Mouth**, **Head Pose**, and **Portrait Framing**. Use the compact **`Culling ▾`** dropdown in Session Results to filter by any culling trait.

### People Identity, Multi-Prototypes & Reverse Face Search
1. Download the optional **OpenCV SFace** model in **Manage AI Models…**.
2. Open **People Manager** (`Export / More… → People Manager…` or `Ctrl+K`) and click **Cluster Faces**.
3. Hover any avatar for a sharp `224×224` zoom preview, rename clusters inline, mark VIPs with **`★ Priority`** (prioritizes their open eyes in burst ranking & Highlights), or merge split clusters.
4. **Multi-Prototypes:** Each person automatically stores **1–5 sub-centroids** (covering frontal, profile, glasses, lighting, and age). Right-clicking any photo → **`Assign / Train Faces…`** lets you reassign individual faces (with optional batch propagation to similar faces) and immediately adds a manual prototype. Click **`Rebuild Face Models`** in People Manager anytime to refresh prototypes.
5. **Reverse Face Search ("Find Person by Photo"):** Click **`Find Person`** in Library or People Manager, drop any external photo (decoded strictly in RAM, never saved to disk), pick a face if it's a group shot, and find all matching photos across your archive — with 1-click **Save as New Person / Merge**.

### Zero-Clutter Auto-Tagging & Offline Geo
- Click **Auto-Tag** / **AI Tag** (or right-click selected photos → *Auto-Tag This Photo…*, or click **`Auto-Tag…`** directly inside the XMP Editor).
- Add custom tags anytime in the `+ Custom tag…` input (supports comma-separated lists like `sunset, portrait` and automatically strips leading `#`); any text left in the field is auto-committed when you click **Apply Selected Tags**.
- Combines a curated 380-term CLIP/SigLIP tag bank (with per-category caps and Zero-Tag fallback to avoid spam) with 0-hallucination deterministic tags: named people (`dupfinder|person|<Name>`), face counts/expressions, EXIF optics (`wide-angle`, `telephoto`, `long-exposure`), black-and-white detection, and 100% offline **GeoNames 34,269-city reverse-geocoding** (`dupfinder|place|<Country>|<City>`).

### Glass-Box Aesthetic Score (`aesthetic:v1`)
- Automatically scores cached CLIP or SigLIP 2 embeddings in `< 0.05 ms/photo` using a zero-download positive-vs-negative prompt axis (or an optional user-provided `.npz` linear/MLP head placed in `models/aesthetic_head_<encoder>.npz`).
- Shown strictly separately (`A82`, Inspector `Aesthetic` row), feeds gently into Smart Highlights (`aesthetic_weight=0.25`), and acts only as a downstream tie-breaker in duplicate ranking (never overriding blinks or blurry shots).

### "Cull like Me" — Personal Taste Model
1. Go to **Settings → AI → Personal Taste ("Cull like Me")**.
2. Click **`Train from Catalog & Ratings`** (needs at least 15 positive samples from Lightroom/darktable picks, 4★–5★ ratings, or manual albums, and 15 negatives — or leave **Use unrated / blink / blurry photos as negative background** checked if you rarely mark explicit rejects).
3. GlassBox Photo trains a local Dual-Form L2-Regularized Ridge model in `< 10 ms` (pure NumPy) with 5-Fold Cross-Validation, saves it per semantic model (`personal_taste_<model_id>.npz`), and displays your **CV Accuracy** and human-readable **Top Style Traits** (e.g., *Prefers: Eye Contact · Smiling · Wide Aperture*).
4. Sort your Library by **`Taste Match (Best)`**, inspect the dedicated **`Taste Match`** row in Library & Session Inspectors, or click **`Reset Model`** anytime to delete your local taste profile.

### Offline OCR & Document Deduplication
- Works out of the box on Windows 10/11 via built-in **`Windows.Media.Ocr`** (click **Windows Languages…** in AI Models to manage OS language packs) — or install optional **`rapidocr-onnxruntime`** with 1 click in **AI Models** (installed cleanly isolated in `~/.GlassBoxPhoto/ocr_packages`).
- Click **`Scan OCR`** in Library (or right-click → *Extract Text (OCR)…*) to index text into SQLite **FTS5**, then search instantly with `text:invoice` or `ocr:marathon`.
- Run **Export / More… → Document Deduplication (OCR)** to group near-duplicate receipts, invoices, or whiteboard photos taken at different angles via Jaccard token similarity.

### Automatic "Then & Now" Time Travel
- **Yearly Evolution (People):** Open **People Manager** and click **`Yearly Evolution`** on any person to view their single best open-eye, smiling, sharp portrait from every year chronologically in the Library grid.
- **Then & Now (Location):** Right-click any cluster pin on the **World Map** (or click **`Then & Now`** next to the active Map filter chip) to compare photos taken within 25–5000 m of that exact spot across years and seasons.

### Local VLM Co-Pilot & Windows 1-Click Model Downloads
Run optional local multimodal Vision-LLMs strictly on `127.0.0.1` / `localhost` / `::1` — your photos **never** leave your PC (external URLs are rejected with HTTP `400`, and loopback HTTP requests bypass system proxies):
1. **1-Click Windows Setup (`Settings → AI → Local Vision-LLM Co-Pilot`):**
   - Click **`Install Ollama (Windows)`** (opt-in `winget`, never runs automatically) or **`Start Local Ollama`** to launch `ollama serve`, or switch provider to **LM Studio / llama.cpp (OpenAI-Compat)** on a local loopback port.
   - Pick from **10 curated vision models** — led by **2 Mini Laptop VLMs** (**`qwen3.5:0.8b`** ~1.0 GB, **`lfm3-vl:2b`** ~1.5 GB) and **3 CPU-Fast lightweight models** (`qwen3-vl:2b`, `moondream:1.8b`, `granite3.2-vision:2b`, `≤ 2.4 GB` for laptops/CPUs without a discrete GPU) plus 5 mid/heavy models (`qwen2.5vl:3b`, `gemma3:4b`, `qwen2.5vl:7b`, `minicpm-v:8b`, `llava:7b`) — and click **`Download (Opt-In)`** for a live cancellable streaming pull (or **`Remove`** anytime to reclaim disk space). Thinking-capable models (`qwen3.5`, `qwen3-vl`, `lfm3`) automatically use `think: false` for 3–5× faster laptop CPU latency.
   - **Built-In Speed Benchmark (`⚡ Test` / `⚡ Benchmark Installed`):** Click **`⚡ Test`** on any installed model card (or **`⚡ Benchmark Installed`** to compare all installed models) to run a fast, 0-disk-I/O 256×256 vision test measuring pure inference time (`infer_sec`, excluding one-time cold SSD load), `tok/s`, speed tier (*Fast / Medium / Slow*), and a live description preview. Results persist in `settings.json` across restarts (and clear automatically if a model is removed), and a **Use Fastest** banner appears whenever a benchmarked model is ≥ 1.5× faster than your current choice.
2. **Ask VLM in Knockout Survey (`🤖 Ask VLM`):** Compare 2–8 candidate shots with a custom prompt (e.g., *"Which portrait has the most genuine expression?"*) to get a Glass-Box winner badge, per-photo `0–100` score, and concise rationale.
3. **1-Pass AI Captions + XMP Tags (`Library → 🤖 VLM Captions` or Inspector `AI Caption`):** Generate `dc:title`, `dc:description`, and optional subject tags (`Also suggest XMP Tags`, checked by default — toggle chips or add custom tags inline) in a single vision pass for 1–20 selected photos, saving everything atomically to `.xmp` sidecars (`POST /api/xmp/enrich`, immediately mirrored to `library.db` and undone in 1 step via `Ctrl+Z`).
4. **Logical VLM Filter (`Library → 🤖 VLM Filter`):** Filter up to 24 selected photos with natural-language visual conditions (e.g., *"dog jumping in mid-air"* or *"person holding a coffee cup"*) with per-photo match, confidence, reason, and live cancellation via the Header Job Pill.

---

## 7. Non-Destructive XMP/IPTC Editor & Photobook Sequencer

### Non-Destructive XMP/IPTC Metadata & Tag Editor
Open via right-click → **`Edit XMP Metadata…`**, the **`XMP`** button in the Session/Library Inspector, or `Ctrl+K`:
- Edit **Star Rating** (`Reject` / `0★`–`5★`), **Color Label** (None, Red, Yellow, Green, Blue, Purple), **Title** (`dc:title`), **Location (IPTC)** (`Iptc4xmpCore:Location`), **Description / Caption** (`dc:description`), and **Tags & AI Keywords** (`dc:subject` / `lr:hierarchicalSubject`).
- **Editing AI & Custom Tags:** Existing AI tags (`dupfinder|*`, highlighted in green) and manual tags appear as interactive chips — click any chip text to rename it, click **`×`** to remove it, or type new comma-separated tags (`Enter` / **`+ Add`**). When 2+ photos are selected, only your added/removed tags and explicitly modified fields are applied in batch so existing per-photo titles and unique tags are preserved.
- Click **`Auto-Tag…`** right inside the dialog to jump straight into AI Auto-Tagging for the same photo(s).
- Writes atomically to `.xmp` sidecars only (preserving all `darktable:*`, `crs:*`, `dc:subject`, and `lr:*` namespaces, XXE-safe) with **byte-exact `Ctrl+Z` Undo/Redo**. If a photo belongs to a connected Lightroom/darktable catalog, an inline hint reminds you to use *Read Metadata from File* in your catalog.

### Smart Photobook & Print Sequencer
Select photos (or open an Album) in **Library Mode** and click **`Photobook…`** (or `Ctrl+K → Open Photobook & Print Sequencer…`):
1. GlassBox Photo extracts 5-color palettes (`palette:v1` cached in `HashCache`) and pairs your photos into color-harmonized **double-page spreads** (`Cover`, `Pair`, `Hero`) balancing chronology, color temperature (`Warm`/`Neutral`/`Cool`), and visual rhythm.
2. Each photo displays its **300 DPI max print size** (`10×15 cm`, `13×18 cm`, `A4`, `A3`, `A2`, `A1 / Poster`), plus automatic **`Crop Warning`** badges if a detected face sits within `< 5%` of the frame edge and **`Highlight Check` / `Shadow Check`** softproof hints.
3. Drag and drop spreads (or use `↑` / `↓` / `⇄ Swap` / `× Remove`) to fine-tune your story.
4. Click **`Export Numbered Sequence (001_…)`** to copy your finalized sequence into a print/book folder with zero-padded prefixes (`001_IMG_...`, `002_IMG_...`) — 100% read-only on originals and fully undoable.

### Offline HTML Proofing Gallery & Print Contact Sheet Export
Share selections with clients, family, or print labs without cloud accounts or external links:
1. Select photos (or open an Album) in **Library Mode** or **Session Mode** and open **Offline HTML Gallery / Contact Sheet Export** (via the toolbar/export menu or `Ctrl+K`).
2. Choose a title and layout mode:
   - **Interactive Proofing Gallery (`gallery`):** Creates a single self-contained `.html` file with embedded JPEG previews, full-screen **Lightbox** inspection, interactive pick/favorite checkboxes for clients or family members, and a 1-click **`Copy Selected Filenames`** button so reviewers can send their chosen filenames back to you.
   - **Print Contact Sheet (`contact_sheet`):** Generates a print-ready A4/PDF contact sheet styled with `@media print` rules, clean thumbnail grids, and filename/metadata captions — open in any browser and press `Ctrl+P` to print or Save as PDF.
3. Click **Export** — GlassBox Photo writes the standalone `.html` file directly into `exports/` with **zero external URLs** (`http://`/`https://` free) and XSS-escaped metadata, ready to email, copy to a USB stick, or print offline.

---

## 8. Lightroom Classic & darktable Integration

Configure under **Settings → Catalog**:
1. Select **Lightroom Classic** (`.lrcat`) or **darktable** (`library.db`) and click **Auto-Detect** or browse to your catalog file (opened strictly read-only).
2. **Read-Only Edited Previews (`Show edited catalog previews`):** Enabled by default in **Settings → Catalog** (and toggleable live via **`Edited View`** in the Library toolbar). GlassBox Photo reads cached developed JPEGs directly from darktable's `mipmaps-*.d` folder or Lightroom Classic's `<Catalog> Previews.lrdata` (`.lrprev` containers + read-only `previews.db`) without spawning external processes or touching originals (`Eye 1:1` crops automatically use original geometry).
3. **Automatic Protection & Ranking:** Cataloged originals are marked with `LR`/`DT` badges, Picks/Ratings/Stack-Leaders/Group-Leaders rank higher as `BEST`, and AI derivatives (`-Enhanced-NR`, `-HDR`, `-Pano`, `-Edit`) & `RAW+JPEG` companions can be protected with a single toggle.
4. **Lua Bridges (`catalog_actions.json` v2):**
   - *darktable:* Click **Install darktable Lua Bridge** (1-click installer with automatic `luarc` backup).
   - *Lightroom Classic:* Add `lightroom_plugin/DupFinderPro.lrplugin` via *File → Plug-in Manager*.
   - Use **Send to LR / Send to DT** in Session or Library to export Rejects, Color Labels, and Hierarchical Auto-Tags safely into your catalog.
5. **Catalog vs. Disk Audit:** Check **Dashboard** to find untracked files on disk or missing files referenced by your catalog.

---

## 9. Dashboard, Gear Analytics & Bit-Rot Watch

Switch to the **Dashboard** tab from either **Session Mode** or **Library Mode**:
- **Overview (`[ Current Scan ] | [ Full Library Archive ]`):** Automatically defaults to **Full Library Archive** when opened from Library Mode (pure-SQL `GET /api/library/dashboard`). Shows total/reclaimable space KPIs, **Cloned Folders** (Session), clickable **Storage by Folder / File Type** charts (clicking any bar drills directly into the filtered Library Grid or Session results), **Library Health** (0-byte & `suspected_bitrot` files), and **Catalog vs. Disk Audit**.
- **Gear & Storage Sub-Tab & Optical Lab:**
  - Header-only EXIF telemetry showing shot counts, median sharpness, blurry/blink/keeper rates per **Camera** and **Lens**, plus focal-length histograms (click any row to filter results).
  - **Source Toggle (`Current Session` / `Full Library`):** Analyze either the active scan or your entire persistent `library.db` archive.
  - **Optical Lab Analytics:** Automatically computes each lens's **Aperture Sweet-Spot** (sharpness vs. f-stop curve), your **Personal Hand-Held Shutter Limit** (actual blur rate vs. reciprocal focal-length rule using `exposure_time_sec`), and a pure-NumPy **2D-FFT Blur Classifier** separating **Motion Blur (Camera Shake)** from **Defocus (Missed Focus)** so you know whether to raise shutter speed or adjust AF.
- **Archive Integrity & Bit-Rot Watch:**
  - Click **`Run Integrity Scrub`** (or **`Unchecked`** for incremental batches on huge NAS/HDD archives) to verify online Library files with streaming `xxHash64` checksums.
  - First run establishes baselines in `library.db` + `HashCache`. Subsequent runs flag:
    - **`Suspected Bit-Rot` (critical):** File contents changed even though `size` and `mtime` stayed identical.
    - **`0-Byte` / `Unreadable`:** Newly truncated, vanished, or I/O-failing files.
    - **`Modified`:** Normal edits where `size`/`mtime` changed.
  - Export full reports as **CSV** or **JSON** (written directly to `exports/`) or click **`Open Folder`** on any flagged file.
- **3-2-1 Backup & Redundancy Auditor:**
  - Located right next to *Archive Integrity & Bit-Rot Watch* in **Dashboard → Overview** (or via `Ctrl+K` → *Run 3-2-1 Backup & Redundancy Audit*).
  - Switch scopes between **`Important (4★ / Winners / Picks)`**, **`★ Winners`**, and **`All Photos`** to see which files are **Protected (2+ Drives)** vs. at **Single-Drive Risk (SPOF)** — including unplugged **`is_offline = 1`** backup drives (distinguishing drives by Windows `volume_serial`) and excluding any corrupt (`suspected_bitrot`/`unreadable`/`zero_byte`) copies.
  - Click **`Sync Missing to Backup Drive…`** to copy unbacked-up online files to a second physical drive as a cancellable background job (`CopyFilesCommand`, sidecar sync, `Ctrl+Z` Undo, and automatic Library backup-root registration), or export the SPOF risk list to `exports/` as **CSV / JSON**.

---

## 10. Safe Cleanup, Protected Folders & Recovery Vault

- **Move to Trash:** Sends selected duplicates to the Windows Recycle Bin (`send2trash`).
- **Move to Vault (Recommended Safe Default):** Moves files into `~/.GlassBoxPhoto/vault` with full path/metadata tracking. Open the **Vault** tab anytime to search, **Restore**, or **Permanently Delete**.
- **Quarantine Folder:** Moves selected files to a custom folder of your choice.
- **NTFS Hardlink (`Export / More…`):** Replaces exact duplicates on the same NTFS volume with hardlinks to reclaim 100% of disk space while keeping every folder path intact.
- **Consolidate / Copy Selected to Folder…:** Copies kept winners or selected photos into a clean output folder (optional `YYYY/YYYY-MM` date subfolders, numbered prefixes, and automatic `.xmp`/`.dop`/`.pp3`/`.cos` sidecar sync).
- **Batch Rename with Templates:** Rename sets of photos cleanly using tokens like `{YYYY}-{MM}-{DD}_{Camera}_{Seq:03}` and `{Orig}` with live preview, Windows forbidden-character & reserved-name safety, collision-safe `_1`/`_2` suffixes, automatic `.xmp` sidecar sync, **`🔒 Protected`** folder protection, and 1-step **`Ctrl+Z` Undo**.
- **Undo / Redo:** Press `Ctrl+Z` / `Ctrl+Y` (or use the header buttons) to reverse or replay file operations, batch renames, and `.xmp` edits.
- **1-Click Session ↔ Library Switching:** In **Session Mode**, click **`Check in Library`** in the Results toolbar (or `Ctrl+K` → *Check Current Session in Library*) to automatically register/sync your scanned folder in the persistent Library and jump straight to it. Conversely, from **Library Mode**, click **`Check in Session`** on any folder or selection to run duplicate/burst scans in Session Mode.

---

## 11. Phone & Tablet Pairing (Offline QR Mobile Companion)

GlassBox Photo includes an **off-by-default, 100% local Wi-Fi Mobile Companion** so you can cull photos on the couch, download winners straight to your phone, or import new phone photos onto your PC without cables or cloud accounts.

### Pairing Your Phone or Tablet
1. Click the **Smartphone icon** in the top-right header (or press `Ctrl+K` → *Pair Phone / Tablet via Offline QR Code…*).
2. Select your local Wi-Fi / LAN adapter (recommended IP is pre-selected) and click **`Start LAN Pairing`**.
   - On first start, Windows Firewall may ask to allow GlassBox Photo on **Private Networks** — click **Allow**.
3. Scan the **offline-generated QR code** with your iPhone, iPad, or Android camera.
   - The 10-minute **one-time pairing token** is immediately exchanged for a 256-bit `HttpOnly; SameSite=Strict` session cookie and stripped from the URL bar.
   - *Tip:* In iOS Safari or Android Chrome, choose **Add to Home Screen** to use GlassBox Photo Mobile like a full-screen native app.

### What You Can Do on Mobile (`/mobile`)
- **Browse Library & Active Session:** Filter between **`All`** (Library), **`Session (N)`** (any active Session scan currently open on your PC), **`★ Winners`**, **`Unmarked`**, and your **Manual Albums**, with automatic infinite scroll.
- **Couch-Culling (Fullscreen Swipe Loupe):** Tap any photo to open the crisp PC-rendered preview (including read-only darktable/Lightroom edited previews!):
  - **Swipe Right** → mark **`★ Winner`** (synced live to `library.db` `survey_marks`).
  - **Swipe Left** → mark **`✕ Reject`**.
  - **Tap `1★–5★`** → writes a non-destructive `.xmp` sidecar rating (originals untouched).
- **PC → Phone Download:** Tap **`⬇ Save`** inside the loupe for a single original photo, or use **`Select`** / **`⬇ ZIP`** in the header to download selected photos, an album, active Session photos, or all `★ Winners` as a streamed ZIP archive.
- **Phone → PC Wi-Fi Import (`⬆ Upload`):**
  - Choose your PC destination folder inside the Desktop QR modal (**Phone → PC Wi-Fi Import Folder → `Choose…`**).
  - Tap **`⬆ Upload`** on your phone to select one or more photos/videos. Files stream directly to disk and are checked on-the-fly with **`xxHash64`** against both `library.db` and the import folder — exact duplicates (even under a different filename) are automatically skipped.
  - **Automatic Library Indexing:** When your chosen import folder is inside a registered Library root, newly uploaded photos are automatically indexed into `library.db` immediately upon upload (`library_indexed: true`) so they appear in Library Mode without a manual sync.

### Security & Local HTTP Notice
- **Off by Default & Safe-Scope Only:** The main desktop app always stays bound strictly to `127.0.0.1`. The temporary LAN sub-server exposes **zero delete, trash, settings, or system endpoints**, and shuts down automatically when you close GlassBox Photo or click **`Stop Server`** / **`Disconnect All`**.
- **Why the Mobile Browser Shows *"Not Secure"*:** Browsers display *"Not Secure"* on all `http://192.168.x.x` local LAN addresses (just like a home router or printer) because public HTTPS certificates cannot be issued for private LAN IPs. On your private WPA2/WPA3 home Wi-Fi, traffic is encrypted at the Wi-Fi layer and gated by your one-time token. Use only on trusted private networks.

---

## 12. Step-by-Step Photographer Workflows

### Workflow A: Rapid Shoot Culling → Lightroom / darktable
1. Open **Session Mode**, add your shoot folder, select **Similar + Burst Mode (`≤ 3s`)**, and enable **Face & Eye-Focus Culling** in Settings → Culling.
2. Click **Scan Now**. Click **`Culling ▾` → Blinks**, step through shots at zero latency in **Fast-Cull Loupe** (`P` Pick / `X` Reject / `1–5` Stars with **`Auto-Advance: On`**), or open burst sets in **Knockout Survey (`X`/`Z`/`P`)** to crown winners.
3. Click **Smart Select → Keep Best Quality** (respects Priority People & open eyes), then **Send to LR / Send to DT** (or **Move to Vault**).

### Workflow B: Managing a 100,000+ Multi-Drive Photo Archive
1. Switch to **`[ Library ]`**, click **`+ Add Folder`** for each drive, and click **`Sync Library`**.
2. Use the **Visual Timeline**, **World Map**, **People**, **Places**, and **Smart Albums** to browse instantaneously — even when external drives are unplugged (`Include Offline`).
3. Run **Settings → AI → Personal Taste → Train Taste Model** once so **`Taste Match (Best)`** surfaces your strongest unpublished shots.

### Workflow C: Creating a Family Yearbook or Photobook
1. In **Library Mode**, filter by Year, Person, or a **Smart Album** (e.g., `4★+` + `Smiling`), or use **People Manager → Yearly Evolution**.
2. Click **`Photobook…`** to auto-sequence color-harmonized spreads, check 300 DPI print limits and face crop warnings, drag to reorder, and click **`Export Numbered Sequence (001_…)`**.

### Workflow D: Guarding an Archive Against Silent Bit-Rot
1. Ensure your archive folders are synced in **Library Mode** (with drives plugged in).
2. Open **Dashboard → Archive Integrity & Bit-Rot Watch** (directly from either **Session** or **Library Mode**) and click **`Run Integrity Scrub`** to create initial `xxHash64` baselines.
3. Periodically run **`Run Integrity Scrub`** (or **`Unchecked`** after adding new shoots) — any silent byte flip is flagged immediately as **`Suspected Bit-Rot`** so you can restore from backup before it spreads.

### Workflow E: Verifying 3-2-1 Backups for Your Best Photos
1. Index both your working drive and your external backup drive in **Library Mode** and run **Run Integrity Scrub (Unchecked)** so `xxHash64` baselines exist for both drives (afterward, the backup drive can be unplugged safely as `is_offline = 1`).
2. Open **Dashboard → 3-2-1 Backup & Redundancy Auditor** (or press `Ctrl+K` → *Run 3-2-1 Backup & Redundancy Audit*) and select **`Important (4★ / Winners / Picks)`** or **`★ Winners`**.
3. Plug in your backup drive and click **`Sync Missing to Backup Drive…`** — GlassBox Photo copies only the missing Single-Drive Risk files (with sidecars, `Ctrl+Z` Undo, and automatic Library registration) so your status immediately updates to **Protected (2+ Drives)**.

---

## 13. Settings, Storage, Diagnostics & Troubleshooting

### Local Storage Locations (`~/.GlassBoxPhoto/`)
> **Automatic Upgrade Migration:** Existing `~/.DupFinderPro/` folders (databases, Vault, settings, and OCR packages) are automatically migrated to `~/.GlassBoxPhoto/` on first launch.
- `hash_cache.db` — Perceptual hashes, `xxHash`, `quality:v5`, `face:v3`, `clutter:v1`, `ocr:v1`, `aesthetic:v1`, `palette:v1`, and AI embeddings.
- `library.db` + `library_vec_<model_id>.npy` — Persistent Library metadata, FTS5 OCR index, Albums, Integrity baselines, and `float16` vectors.
- `people.db` — Local face clusters and multi-prototype sub-centroids.
- `personal_taste_<model_id>.npz` — Optional local Personal Taste weights.
- `vault/` — Recovery Vault files & restore manifest.
- `settings.json` & `scan_errors.log` — App settings and rotating diagnostic logs. UI and workflow preferences — including **Fast-Cull Loupe Auto-Advance (`loupe_auto_advance`)**, **AI Setup Banner Dismissal (`dismissed_ai_setup_banner`)**, **AI Search**, **Auto-Sync Folder Watcher**, **Include Offline**, **Library & Session `Show All`**, **Edited Previews**, **Library Sort Order**, **Inspector Collapsed State**, and **Active Workspace (`last_workspace`)** — are saved automatically to `settings.json` and restored on next launch.

### Maintenance, Updates & Troubleshooting
- **On-Click Update Checker (Zero Telemetry):** Open **Settings → About**, **About & Licenses**, or press **`Ctrl+K` → Check for Updates** to query the latest release on GitHub **strictly when clicked** (GlassBox Photo never makes background update checks or telemetry calls). When a newer release is available, clicking the release button opens the verified GitHub Releases page (`https://github.com/hidavid-hub/Glassbox-photo/releases`) safely in your default browser.
- **Compact & Verify Databases:** Run **`Ctrl+K` → Compact Databases** (or in Settings → General) to run SQLite `PRAGMA quick_check`, WAL checkpoint, and `VACUUM` across `hash_cache.db`, `library.db`, and `people.db`. Corrupt databases are automatically quarantined (`.corrupt.<ts>`) and cleanly rebuilt on startup.
- **Diagnostics Bundle:** Open **Settings → About** to toggle **Verbose Debug Logging** or click **Copy Diagnostics** (home paths are automatically redacted to `~`).
- **WebView2 Issues on Windows:** Launch with `python main.py --browser` as an immediate fallback.

---

## 14. Keyboard Shortcuts Reference

| Context | Shortcut | Action |
| :--- | :--- | :--- |
| **Global** | `Ctrl+K` | Open Command Palette |
| **Global** | `?` | Toggle Keyboard Shortcuts Help |
| **Global** | `Ctrl+Z` / `Ctrl+Y` | Undo / Redo last file or XMP action |
| **Results** | `↑` / `↓` | Navigate files & update Inspector |
| **Results** | `Space` | Toggle selection on focused file |
| **Results** | `Shift+Click` | Range selection (or Pin A in Compare) |
| **Results** | `1` / `2` | Keep A / Keep B (when A/B Compare Inspector is open) |
| **Results** | `Z` | Toggle `1:1` (100%) Inspector Focus Loupe |
| **Results** | `Delete` | Run default cleanup action on selected files |
| **Survey View** | `X` | Knock out focused tile |
| **Survey View** | `U` / `Ctrl+Z` | Undo last knockout |
| **Survey View** | `Z` | Synchronized `1:1` Eye-Jump across all tiles |
| **Survey View** | `P` | Toggle Focus Peaking overlay |
| **Survey View** | `←` / `→` / `Esc` | Move focus / Close Survey |
| **Library** | `I` | Toggle collapsible Library Inspector |
| **Library** | `Enter` | Open focused photo in Fast-Cull Fullscreen Single-Photo Loupe |
| **Library** | `Space` | Toggle selection on focused Library card |
| **Fast-Cull Loupe / Pop-Out** | `P` / `X` / `U` | Pick (`★ Winner`) / Reject (writes `-1` `.xmp`) / Unflag |
| **Fast-Cull Loupe / Pop-Out** | `1`–`5` | Set `1★`–`5★` Star Rating (`.xmp` sidecar) |
| **Fast-Cull Loupe / Pop-Out** | `6`–`9` | Set Color Label (`6` Red · `7` Yellow · `8` Green · `9` Blue) |
| **Fast-Cull Loupe / Pop-Out** | `M` | Mark / toggle photo for Vault or Trash cleanup |
| **Fast-Cull Loupe / Pop-Out** | `A` | Toggle `Auto-Advance: On / Off` (`0 ms` optimistic advance) |
| **Fast-Cull Loupe / Pop-Out** | `T` | Edit XMP Rating, Color Label, Title, Caption & AI Tags |
| **Fast-Cull Loupe / Pop-Out** | `E` / `H` | `1:1` Eye Jump / Toggle Histogram & EXIF panel |
| **Fast-Cull Loupe / Pop-Out** | `←` / `→` / `Esc` | Step Center-Playhead (`▼`) Filmstrip / Close Loupe |
| **Compare A/B Review** | `A` / `X` | Reject A / Reject B & auto-load next photo from stack |
| **Compare A/B Review** | `U` | Undo last A/B rejection |
| **Compare A/B Review** | `1` / `2` | Keep Left / Keep Right |
| **Compare A/B Review** | `D` / `I` | Cleanup marked & advance / Ignore set |
| **Compare A/B Review** | `E` / `H` | `1:1` Eye Jump / Toggle Histogram & EXIF panel |
| **Compare A/B Review** | `←` / `→` / `S` / `Esc` | Previous / Next / Skip / Close |
