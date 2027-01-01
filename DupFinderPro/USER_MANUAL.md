# GlassBox Photo v9.31.6 — Complete Illustrated User Manual

Welcome to **GlassBox Photo v9.31.6** — your **100% Local, Privacy-First Photo Archive, Glass-Box AI Culling & Integrity Suite** for Windows 10/11 (Standalone & Source) and Linux (AppImage, Source & Ubuntu CI).

Whether you just returned from vacation with 2,000 burst shots on an SD card or you manage a 250,000-photo multi-drive family and client archive alongside **darktable** or **Adobe Lightroom Classic**, this guide walks you through every button, badge, and workflow step by step — in plain English, with zero intimidating jargon.

> **Prefer an interactive browser manual?** You can also open the **[Interactive HTML User Manual (`USER_MANUAL.html`)](USER_MANUAL.html)** directly in any web browser for instant sidebar navigation, the **9-Goal Workflow Wizard**, and zoomable screenshots.

---

## 🧭 What Do You Want to Do Today? (Quick-Action Roadmap)

| Your Goal Today | Fastest Path in GlassBox Photo v9.31.6 | Where to Read |
| :--- | :--- | :--- |
| **1. Safely check & clean a new SD card / folder** | **Session → Import Check** (master archive auto-locked `🔒 Protected`) → scan *Exact* or *Similar* → **Smart Select** → **Vault** (`Ctrl+Z` undoable) | [Ch. 1](#1-welcome-safety-guarantees--5-minute-quick-start), [Ch. 2A](#part-a-session-mode--active-scans-import-check--safe-cleanup) |
| **2. Cull 1,000+ RAW bursts at max speed** | **Library → Sync Library** → **Stack Similar: On** → **Knockout Survey** (`X` knock out, `Z` `1:1` Eye-Jump) or **Compare A/B** (`A`/`X`) → **Fast-Cull Loupe** (`P`/`X`/`1–5`) | [Ch. 2B](#part-b-persistent-library-mode--your-instant-250000-photo-archive), [Ch. 4](#4-the-3-culling-modes-knockout-survey-compare-ab--fast-cull-loupe) |
| **3. Sync picks, ratings & tags with darktable / Lightroom / digiKam / RT** | **Settings (⚙) → Catalog** → choose your editor & XMP naming → enable **Show edited catalog previews** + **XMP Conflicts** diff modal | [Ch. 6](#6-step-by-step-workflows-with-darktable--adobe-lightroom-classic-including-bridge-setup) |
| **4. Share a private album for family / client selection (Zero-Cloud)** | Select photos → start **Client Proofing (LAN)** (`♥` Favorites, `1–5★` votes, optional PIN, zero delete access) → 1-click **Sync to `.xmp`** or **Export Offline Proofing HTML** | [Ch. 6 — Proofing Portal](#local-client--family-proofing-portal-zero-cloud-new-in-v926x) |
| **5. Find each lens's sharpest aperture & AF hit rate** | Open **Dashboard → Optical Lab 2.0** → inspect outlier-trimmed **Sharpness vs. Aperture Curve** (`Sweet Spot: f/4`), **3×3 AF Hit-Rate Heatmap**, and **Focal Advisor** | [Ch. 6 — Optical Lab 2.0](#optical-lab-20-lens-sharpness-curve-3x3-af-hit-rate-heatmap--focal-advisor-new-in-v927x) |
| **6. Export privacy-safe Web/Social photos or check Print DPI** | Select photos → **`Import & Export ▾ → Export Photos & Galleries…`** → **`Photo Files (Web / Print)`** (No-GPS sRGB JPEG/WebP, optional watermark ON/OFF, live **Check DPI** Trim & 3 mm Safe-Bleed preview) | [Ch. 6 — Privacy Export & Print DPI](#privacy-safe-web--social-batch-export-new-in-v9280) |
| **7. Explore multi-day Trip Chapters & export an Offline Travel Story** | **Library → `Map`** → click **`Trips`** → click any trip for dashed amber Route Polyline & `D1/D2` markers → **`Export Story`** (live Preview modal → standalone offline `.html` with SVG map) | [Ch. 6 — Trip Chapters & Travel Story](#automatic-trip-chapters-map-route-polyline--offline-travel-story-exporter-new-in-v9290--v9292) |
| **8. Protect archive against Bit-Rot & single-drive failure (3-2-1)** | **Dashboard → Run Integrity Scrub** (SHA-256 / `xxHash64` baseline) → inspect **3-2-1 Backup Auditor** → **Sync Missing to Backup Drive…** | [Ch. 8](#8-dashboard-optical-lab-archive-integrity-scrub-bit-rot-watch--3-2-1-backup-auditor) |
| **9. Automate nightly NAS / Linux sync, scrub & local hooks** | Run `python glassbox_cli.py sync` / `scrub --json` / `backup-audit` / `export` via cron/systemd, and configure opt-in loopback/script hooks via **`/api/v1/hooks`** | [Ch. 6 — Headless CLI & Local Hooks](#headless-automation-cli-glassbox_clipy-local-hooks--stable-apiv1-api-new-in-v9300--v9302) |

---

## Table of Contents

1. [Welcome, Safety Guarantees & 5-Minute Quick Start](#1-welcome-safety-guarantees--5-minute-quick-start)
2. [Session Mode vs. Library Mode — Complete Visual Guide](#2-session-mode-vs-library-mode--complete-visual-guide)
   - [Part A: Session Mode (Folder Scans, Import Check, 9 Engines & Safe Cleanup)](#part-a-session-mode--active-scans-import-check--safe-cleanup)
   - [Part B: Persistent Library Mode (250,000+ Photos, Stacks, Timeline, Search & Offline Map)](#part-b-persistent-library-mode--your-instant-250000-photo-archive)
3. [Session Inspector, Library Inspector & Pop-Out Inspector Pro (Dual-Monitor Workflow)](#3-session-inspector-library-inspector--pop-out-inspector-pro-dual-monitor-workflow)
4. [The 3 Culling Modes: Knockout Survey, Compare A/B & Fast-Cull Loupe](#4-the-3-culling-modes-knockout-survey-compare-ab--fast-cull-loupe)
5. [Installing & Using Optional Local AI & Add-On Tools (100% Offline)](#5-installing--using-optional-local-ai--add-on-tools-100-offline)
6. [Step-by-Step Workflows with darktable, Adobe Lightroom Classic, digiKam, RawTherapee & ART (Including Bridge Setup)](#6-step-by-step-workflows-with-darktable-adobe-lightroom-classic-digikam-rawtherapee--art-including-bridge-setup)
7. [Phone & Tablet Pairing — Offline-QR Mobile Companion](#7-phone--tablet-pairing--offline-qr-mobile-companion)
8. [Dashboard, Optical Lab, Archive Integrity Scrub (Bit-Rot Watch) & 3-2-1 Backup Auditor](#8-dashboard-optical-lab-archive-integrity-scrub-bit-rot-watch--3-2-1-backup-auditor)
9. [Post-Culling Tools: XMP Editor, Auto-Tagging, Batch Rename, Photobook & HTML Gallery / Print](#9-post-culling-tools-xmp-editor-auto-tagging-batch-rename-photobook--html-gallery--print)
10. [Troubleshooting, Data Locations (`~/.GlassBoxPhoto/`) & Complete Keyboard Shortcuts Cheat-Sheet](#10-troubleshooting-data-locations-glassboxphoto--complete-keyboard-shortcuts-cheat-sheet)

---

## 1. Welcome, Safety Guarantees & 5-Minute Quick Start

> **🎯 Chapter Goal:** Understand how GlassBox Photo keeps your original photos 100% safe and complete your first duplicate scan or Library setup in under 5 minutes.
> **🪜 Simple Quick Guide:** (1) Launch GlassBox Photo → (2) Choose **Session** (quick folder cleanup) or **Library** (permanent archive) → (3) Add your photo folder(s) → (4) Click **Start Scan** or **Sync Library** → (5) Review results safely using **Vault** (fully undoable with `Ctrl+Z`).

### Why Photographers Trust GlassBox Photo: The 4 Ironclad Safety Rules

Many photo organizers lock your pictures inside a proprietary database, silently alter your files, or upload thumbnails to cloud servers. GlassBox Photo is built around four strict promises:

1. **Index, Never Own (100% Read-Only Originals & Catalogs):**
   GlassBox Photo **never** modifies pixels or embedded headers inside your original JPEGs, HEICs, camera RAWs, videos, Adobe Lightroom `.lrcat` catalogs, or darktable `library.db` databases. Star ratings, color labels, titles, captions, and keywords are saved exclusively to non-destructive **`.xmp` sidecar files** next to your photos (or exported cleanly via one-way catalog bridge actions).
2. **Glass-Box AI (Zero Mystery "Black-Box" Numbers):**
   Whenever GlassBox Photo recommends a `BEST` or `★ WINNER` photo, it shows every measurement separately — **Sharpness (`S:`)**, **Technical Quality (`Q/100`, `quality:v5`)**, **Aesthetic Composition (`A/100`, `aesthetic:v1`)**, **Personal Taste (`Taste Match`)**, **Exposure**, **Horizon Tilt**, and **Eye Focus / Blink Detection (`face:v3`)** — and tells you in plain words *why* that photo beat the runner-up.
3. **100% Offline, Zero Cloud, Zero Preview Bloat:**
   Every calculation happens locally on your own Windows PC. There are no accounts, no subscriptions, and zero background telemetry. Databases stay tiny and fast even at **250,000+ photos** because SQLite stores only compact text/numbers (never giant preview blobs), AI search vectors live in compact `float16` memory-mapped files, and RAM preview caches are strictly capped (`24 MB` thumbnail LRU + `16 MB` high-res preview LRU with weak `ETag` / `304` browser caching).
4. **Reversible Everything (`Ctrl+Z`, Recovery Vault & `🔒 Protected` Master Folders):**
   Every file action (Vault, Move, Copy, Batch Rename, Hardlink) and every `.xmp` metadata edit can be undone with **`Ctrl+Z`** (`Ctrl+Y` to redo). Even better: locking any folder with **`🔒 Protected`** blocks all deletions, moves, renames, and edits inside that folder at the backend security layer (`HTTP 403 Forbidden`).

> **Safety Guarantee:** If you ever feel unsure while learning, leave your default cleanup action set to **Recovery Vault** (the factory default). Moving a photo to the Vault simply tucks it into `~/.GlassBoxPhoto/vault` with its original folder address recorded, so you can restore it in one click days or weeks later.

---

### Downloading, Verifying & Launching on Windows 10 / 11

#### Step 1: Verify Your Download *(Optional Security Check)*
Each official GitHub release includes a `SHA256SUMS.txt` file next to the `.zip` download so you can verify your download was not corrupted or tampered with. Open **PowerShell** in your Downloads folder and run:

```powershell
Get-FileHash .\GlassBoxPhoto-win64.zip -Algorithm SHA256
```

Compare the printed 64-character hash with the matching line in `SHA256SUMS.txt`. If they match, your archive is 100% authentic.

#### Step 2: Unzip & Launch (Understanding Windows SmartScreen)
1. Right-click the downloaded `.zip` file, click **Extract All…**, and extract it to any folder you like (for example `C:\Apps\GlassBoxPhoto\`).
2. Double-click **`GlassBoxPhoto.exe`** (or run `python main.py` if running from Python source).

> **Beginner Tip — Why Windows SmartScreen May Appear on First Launch:**
> Because GlassBox Photo is free, independent open-source software (MIT License) rather than a paid corporate subscription product with a commercial Extended Validation certificate, Windows Defender SmartScreen may show a blue *"Windows protected your PC"* notice the very first time you launch a brand-new release.
>
> After downloading from the official GitHub Releases page (`https://github.com/hidavid-hub/Glassbox-photo/releases`) — and optionally checking `SHA256SUMS.txt` above — simply click **More info** → **Run anyway**. Windows remembers your choice for future launches.

#### Advanced Launch Options & CLI Flags *(For Power Users & Developers)*
You can also launch GlassBox Photo from PowerShell or Command Prompt with optional flags:
- `GlassBoxPhoto.exe --browser` *(or `python main.py --browser`)* — Opens the interface inside your default Chrome/Edge browser instead of a standalone desktop window.
- `GlassBoxPhoto.exe --folder "D:\Photos\2026"` *(or `python main.py --folder "D:\Photos\2026"`)* — Pre-loads a folder into Session Mode (automatically forwards to your already-running GlassBox Photo window if open).
- `GlassBoxPhoto.exe --reverse-image "D:\Photos\sample.jpg"` — Opens directly in **Reverse Image Search** mode with that photo loaded as the reference.
- `GlassBoxPhoto.exe --new-instance` — Forces a separate window instance.
- *(Source builds)* `python build_exe.py --models all --zip` builds the full offline bundle (all 7 ONNX models + tokenizers + offline GeoNames + vector map), `python build_exe.py --models lite --zip` builds the compact Lite edition, and **`python build_exe.py --models both --zip`** builds both `GlassBoxPhoto_v9.14.4_Win64_lite.zip` and `GlassBoxPhoto_v9.14.4_Win64_all.zip` together with a unified `dist/SHA256SUMS.txt` (`python main_v7.py` also remains supported as a legacy entry shim).
- *(Linux from source)* GlassBox Photo also runs directly from Python source on Linux (`python main.py`), featuring native `xdg-open` / `nautilus` / `dolphin` / `thunar` file-manager helpers, automatic Linux darktable discovery (`~/.config/darktable`, `$XDG_CONFIG_HOME`, Flatpak & Snap), and automatic browser fallback if a native PyWebView GTK/Qt backend is unavailable. *(Note: No prebuilt AppImage/Flatpak binary yet; Windows-only extras are the Explorer registry context menu, DirectML GPU acceleration [use CPU or `onnxruntime-gpu` on Linux], and Windows WinRT OCR [use optional `rapidocr-onnxruntime` on Linux].)*

---

### Visual Tour of the Top Header Bar

No matter where you are in GlassBox Photo, the slim top header bar keeps navigation, undo, and help one click away:

![Top Navigation Header Bar](manual_images/01_topbar_navigation_crop.png)

| Control (Left → Right) | What It Does | Beginner Tip |
| :--- | :--- | :--- |
| **`[ Session ] \| [ Library ]`** | Switches instantly between **Session Mode** (ad-hoc folder scanning & duplicate cleanup) and **Library Mode** (your permanent, searchable photo archive). | GlassBox Photo remembers whichever workspace you used last (`last_workspace`). |
| **`Results` · `Dashboard` · `Vault`** | **Results** shows your active photos/sets; **Dashboard** opens storage charts, Optical Lab, Bit-Rot & 3-2-1 Backup tools; **Vault** opens your safe Recovery Vault. | Available directly from **both** Session Mode and Library Mode! |
| **Unified Background Job Pill** *(center, appears only when busy)* | Shows live progress and a **Cancel** button whenever a background task runs (*Library Sync*, *Scan OCR*, *Index Videos*, *Integrity Scrub*, or *Local VLM*). | You can keep browsing photos while background jobs run. |
| **`↶` Undo / `↷` Redo** | Reverses (`Ctrl+Z`) or replays (`Ctrl+Y`) your last file move, Vault cleanup, Batch Rename, or `.xmp` metadata edit. | Works across both file moves and `.xmp` star/tag changes! |
| **`⌘K` / Search Icon (`Ctrl+K`)** | Opens the **Command Palette** — type a few letters (like `survey`, `backup`, `rename`, or `darktable`) to jump straight to any tool. | Fastest way to trigger any feature without hunting through menus. |
| **`📱` Phone / Tablet Icon** | Opens the **Offline-QR Mobile Companion** modal so you can pair your phone/tablet over home Wi-Fi. | Off by default until you explicitly click **Start LAN Pairing**. |
| **`⚙` Settings** | Opens Settings organized into 5 clean tabs: **General · Culling · Catalog · AI · About**. | All preferences save automatically to `settings.json`. |
| **`?` Interactive Help Hints** | Toggles plain-English hover explanation popups whenever you point your mouse at toolbar buttons and controls. | Leave **`?`** glowing (active) during your first week — it explains controls right under your cursor! *(Press `?` on your keyboard anytime for the Shortcuts Cheat-Sheet.)* |
| **`☀ / 🌙` Theme Toggle** | Switches immediately between the studio **Dark Theme** (ideal for accurate color & contrast judging) and **Light Theme**. | Dark Theme is recommended for photo culling so bright borders don't fool your eyes on exposure. |

---

### First-Run 1-Click Offline AI Setup Banner *(Lite Edition)*

If you downloaded the compact **Lite** standalone package (`--models lite`), basic perceptual duplicate scanning (`dHash` / `pHash`) and `MobileNetV2` visual similarity already work out of the box with zero downloads. On your first launch, you will see a friendly banner right under the header bar:

![First-Run 1-Click Recommended Offline AI Pack Banner](manual_images/02_lite_ai_setup_banner_crop.png)

- **`Install in 1 Click` *(Recommended)*:** Downloads and verifies (`SHA-256`) the two most popular offline packs — **SigLIP 2 Multilingual Semantic Search** (search photos by content in English, German, and 100+ languages) + **Face & Eye-Focus Culling** (automatic Blink, Eye Sharpness, Eye Contact & Smile detection) — about `~153 MB` total, stored locally in `~/.GlassBoxPhoto/models`. Once installed, you never need the internet again.
- **`Choose Models…`:** Opens the full AI Model Manager so you can cherry-pick individual models.
- **`×` Dismiss:** Hides the banner permanently (`dismissed_ai_setup_banner` in `settings.json`). You can still install models anytime under **Settings (`⚙`) → AI → AI Models…**.

---

### Your First 5 Minutes: 3 Easy Starter Recipes

#### Recipe 1: Clean Up Duplicates & Blurry Bursts in One Folder *(2 Minutes)*
1. Make sure **`[ Session ]`** is selected in the top-left header.
2. Click **`+ Add Folder`** in the left sidebar and pick a folder of photos (for example, a recent trip or `Downloads`).
3. Leave Scan Mode on **`Similar`**, check **`Group Burst Shots (≤ 3s EXIF)`**, and click **`Start Scan`**.
4. Browse the grouped sets: GlassBox Photo highlights the sharpest, open-eye shot as **`BEST`**. Click **`Smart Select…` → `Keep Best Quality`** to check all inferior duplicates automatically, then click **`Vault`** to move them safely into the Recovery Vault.

#### Recipe 2: Check an SD Card Before Importing So You Never Import Twice *(1 Minute)*
1. Plug in your camera SD card.
2. In **`[ Session ]`**, click **`Import Check`** at the top of the left sidebar.
3. Pick your SD card as the **New Import Folder** and your main photo drive as the **`🔒 Protected` Master Archive**, then click **Run Import Check**. Any photos already in your archive are flagged immediately while your archive stays 100% locked against changes.

#### Recipe 3: Build Your Permanent Searchable Photo Library *(2 Minutes)*
1. Click **`[ Library ]`** in the top-left header.
2. Click **`+ Add Folder`**, choose your main `Pictures` or external photo archive folder, and click **`Sync Library`**.
3. As soon as syncing finishes, click bars in the **Visual Timeline**, turn on **`Stack Similar`**, filter by **`Smiling`** or **`Eye Contact`** in the left sidebar, or check **`AI Search`** and type `"sunset"` or `"dog running"` — everything responds instantaneously!

---

## 2. Session Mode vs. Library Mode — Complete Visual Guide

> **🎯 Chapter Goal:** Know when to use **Session Mode** (fast one-off scans, SD-card Import Check, 9 duplicate/similarity engines) vs. **Library Mode** (instant browsing across 250,000+ photos, Visual Timeline, AI Stacks, World Map & Trip Chapters).
> **🪜 Simple Quick Guide:** For quick folder deduplication, open **Session → Add Folder → pick a Scan Mode → Start Scan → Smart Select → Vault**. For ongoing archive browsing, open **Library → + Add Folder → Sync Library**, then filter with the Timeline, Facets, Search bar, or **Map → Trips (`Show in Grid` ↔ `← Back to Map`)**.

GlassBox Photo gives you **two dedicated workspaces** so quick cleanup tasks never clutter your permanent photo archive.

### Which Workspace Should I Use? (At-a-Glance Decision Table)

| What You Want to Do Today | Best Workspace | Why |
| :--- | :---: | :--- |
| Clean up exact duplicates, resized copies, or messy `Downloads` / desktop folders | **`[ Session ]`** | Scans any ad-hoc folder(s) without adding temporary junk folders to your permanent Library index. |
| Check a fresh SD card against your master archive before importing | **`[ Session ]`** (`Import Check`) | Dedicated 2-folder wizard automatically locks your master archive as **`🔒 Protected`**. |
| Find duplicate **videos**, duplicate **audio/music** files, or **empty folders** | **`[ Session ]`** | Session Mode includes specialized perceptual Video, Audio spectrogram, and recursive Empty-Folder engines. |
| Cull a brand-new wedding, sports, or portrait shoot before opening Lightroom / darktable | **Either!** (`[ Session ]` or `[ Library ]`) | Use **Session** (`Similar + Group Burst Shots`) for quick folder cleanup into Vault, or **Library** (`Stack Similar` + `Fast-Cull Loupe`) if the shoot already lives in your archive folder. |
| Browse & search **10,000 to 250,000+ photos** instantaneously across multiple drives | **`[ Library ]`** | Remembers everything in `library.db` — zero waiting for re-scans, even when external USB drives are unplugged! |
| Organize **Albums & Smart Albums**, view the **Offline World Map**, sequence a **Photobook**, or **Batch Rename** | **`[ Library ]`** | Library Mode provides persistent organization, timeline bars, collapsible visual stacks, and publishing tools. |
| Check **Optical Lab** lens sharpness, run **Bit-Rot Watch**, or audit **3-2-1 Multi-Drive Backups** | **`Dashboard`** *(from either mode)* | Accessible right from the top bar in both Session and Library! |

---

### Part A: Session Mode — Active Scans, Import Check & Safe Cleanup

Here is the complete **Session Mode** workspace after scanning a folder of portraits and burst shots:

![Full Session Mode Workspace](manual_images/03_session_workspace_full.png)

Session Mode is divided into three clean columns:
- **Left Scan Sidebar:** Where you pick folders, lock `🔒 Protected` reference folders, choose one of the **9 Scan Modes**, and click **`Start Scan`**.
- **Center Results Stage:** Where duplicate groups, camera bursts, or search matches appear (in **List** or **Grid** view) with clear Glass-Box badges (`★ WINNER`, `BEST`, `Eye Focus`, `Smile`, `Soft / Blurry`).
- **Right Visual Compare Inspector:** Where you compare candidate **A** vs. candidate **B** side-by-side, drag a wipe slider, check dual RGB histograms, or jump straight to `1:1` eye sharpness.

---

#### The Session Left Scan Sidebar & `🔒 Protected` Master Folders

![Session Left Scan Sidebar](manual_images/04_session_scan_sidebar_crop.png)

1. **Presets *(top accordion)*:** Save your favorite folder + scan mode combinations as named profiles (e.g., *"SD Card Cull"* or *"Monthly NAS Dedup"*) and reload them anytime in 1 click.
2. **Scan Folders:**
   - Click **`+ Add Folder`** (or drag-and-drop folders from Windows Explorer, click **`Paste`** to paste paths, or pick from **`Recent ▾`**).
   - **The Padlock Icon (`🔒 Protected`):** Click the padlock next to any folder in the list to turn it into a **Protected Master Archive**.
     - Files inside a `🔒 Protected` folder are automatically preferred as the **`BEST`** keeper in every duplicate group.
     - Smart Select will **never** check files inside a `🔒 Protected` folder for removal.
     - Even if you try to delete, move, vault, or rename a protected file manually, the backend refuses with a hard security lock (`403 Forbidden`).

---

#### 1-Click `Import Check` Wizard (SD Card vs. Master Archive)

Not sure whether you already copied last month's photos off an SD card or portable SSD? Click **`Import Check`** at the top of the **Scan Folders** box:

![1-Click Import Check Wizard Modal](manual_images/06_import_check_wizard_crop.png)

1. **New Import / SD Card Folder:** Select the memory card, phone dump, or incoming folder you want to check.
2. **Master Archive Folder (`🔒 Protected`):** Select your main photo archive. GlassBox Photo automatically enables **`🔒 Protected`** on this folder so zero files in your archive can ever be touched.
3. **Comparison Mode:**
   - Choose **`Exact`** *(fastest)* if your files were never renamed/resized and you want byte-for-byte confirmation.
   - Choose **`Similar`** *(recommended if you exported JPEGs from RAWs or transferred via apps)* to catch resized, recompressed, or format-converted copies too.
4. Click **Start Import Check**. Once results load, choose **`Smart Select…` → `Select Unprotected Dupes`** to select *only* the already-imported duplicates sitting on the SD card!

---

#### All 9 Session Scan & Search Modes Explained

Session Mode splits its 9 engines into **5 Duplicate Modes** and **4 Search & Browse Modes**:

| Scan Mode | What It Finds | When to Use It | Recommended Beginner Default |
| :--- | :--- | :--- | :--- |
| **1. `Similar`** | Visually identical or near-identical photos — even if resized, re-saved at lower JPEG quality, watermarked, cropped, or saved as both **RAW + JPEG + HEIC**. | Everyday photo deduplication and **camera burst culling**. | Algorithm: **`dHash (Fast, Recommended)`**, Hamming Threshold: **`5`**, plus check **`Group Burst Shots (≤ 3s EXIF)`** for action/portrait shoots. |
| **2. `Exact`** | 100% byte-for-byte identical files across *any* file format using a blazing-fast 3-stage pipeline (file size → 16 KB head+tail partial hash → full `xxHash64` or `SHA-256`). Automatically ignores files already sharing an NTFS hardlink. | Reclaiming disk space with zero visual judgment needed (backed-up folders, copied ZIPs, twice-downloaded files). | Exact Hash Algorithm: **`xxHash (Ultra Fast)`** *(use `SHA-256` only when strict cryptographic compliance is required)*. |
| **3. `Videos`** | Duplicate or re-encoded videos across `.mp4`, `.mkv`, `.avi`, `.mov`, `.wmv`, `.webm`, `.m4v`, `.flv` by sampling 3 keyframes (15% / 50% / 85%) via `PyAV` into a 192-bit perceptual video fingerprint. | Finding WhatsApp/phone compressed copies of original 4K camera clips. | Video Similarity Threshold: **`10`** *(ranks higher-resolution / higher-bitrate original as `BEST`)*. |
| **4. `Audio`** | Duplicate music or voice recordings across `.mp3`, `.flac`, `.m4a`, `.wav`, `.ogg`, `.aac`, `.wma`, `.opus` using a 128-bit FFT audio spectrogram fingerprint. | Cleaning music libraries where the same song exists as both `.flac` and 128 kbps `.mp3`. | Audio Similarity Threshold: **`8`** *(automatically ranks lossless `.flac`/`.wav` and higher bitrates as `BEST`)*. |
| **5. `Empty`** | Empty folders — including deeply nested chains of folders that only contain other empty subfolders. | Tidying up messy directory trees after moving or consolidating old drives. | Click **`Start Scan`** — no sliders needed. |
| **6. `All Photos`** | Loads every photo chronologically **without** filtering for duplicates. | Browsing a shoot folder to run **Auto-Tagging**, **People Clustering**, **Detect Clutter (CLIP)**, or **Gear Analytics**. | Great companion to `Check in Library` when inspecting an external folder temporarily. |
| **7. `Reverse`** | Finds every photo in your scanned folders that visually matches **one single reference photo** (even an image from outside your archive). | *"Where is the full-resolution RAW original of this tiny social-media JPEG?"* | Click **`Choose Image…`** (or right-click an image in Windows Explorer → *Find Similar Images with GlassBox Photo*). |
| **8. `Keywords`** | Hybrid offline search combining **People names**, **EXIF camera/lens/year**, **Face AI** (`smile`, `eyecontact`), **XMP tags**, **OCR text** (`text:word`), and **CLIP / SigLIP 2** AI visual understanding. | Finding specific scenes inside unindexed folders without manually tagging anything first. | Sensitivity: **`Balanced`**. Supports `+include -exclude` (e.g. `Emma +beach -crowd`). |
| **9. `Highlights`** | Uses **Maximal Marginal Relevance (MMR)** to curate the **Best N** sharpest, best-composed, visually diverse highlight shots in chronological order. | Picking the top 25–50 story photos from a 1,500-photo vacation or event in seconds. | Target Count: **`25`**, Scene Diversity: **`50%`**, and leave **`Exclude Blinks`**, **`Exclude Blurry Shots`**, and **`Exclude Documents & Screenshots`** checked! |

> **Beginner Tip — Choosing the Right `Visual Hash Algorithm` in `Similar` Mode:**
> - **`dHash` *(Default, Threshold `5`)*:** Super fast; catches resized copies, WhatsApp compressions, RAW+JPEG pairs, and minor exposure tweaks. Start here 90% of the time!
> - **`pHash` *(Accurate)*:** Uses frequency-domain DCT math — slightly more resilient to color shifts or watermarks.
> - **`AI Embedding (ONNX / Visual)`:** Uses local neural vision models (**MobileNetV2** ~13 MB for fast everyday similarity; **DINOv2-Small INT8** ~23 MB for **heavily cropped, zoomed, or reframed** shots; **CLIP ViT-B/32 INT8** ~85 MB or optional **SigLIP 2 Base Multilingual** for scene-level matching).

> **Under the Hood (Without the Jargon) — How Camera RAW Files Scan `3.6×–15×` Faster in GlassBox Photo:**
> Modern camera RAW files (`.ARW`, `.NEF`, `.CR2`, `.CR3`, `.DNG`, `.ORF`, `.RW2`, `.RAF`) are huge (25–80 MB each), and full sensor decoding normally bogs down computers. GlassBox Photo v9.14.4 uses an **Embedded RAW Fast-Path & Zero-Pixel Header Scanner** paired with single-pass `os.scandir()` Library Sync:
> 1. Every camera embeds a high-resolution JPEG preview inside each RAW file. GlassBox Photo extracts and scales that preview directly in C-level memory (`~16–24 ms` per `.ARW`, using `~85–98%` less RAM) while still reading the **true full-sensor resolution** (such as `6000×4000` 24 MP or `8192×5464` 45 MP) so quality rankings and 300-DPI print checks are 100% accurate!
> 2. If an older DNG only has a tiny `160×120` postage-stamp thumbnail (`< 0.75×` needed size), GlassBox Photo automatically skips the tiny preview and decodes the real RAW data so sharpness scores are never fooled.
> 3. Metadata-only tasks (burst timestamps, Library sync headers, GPS maps) read RAW headers in **`~0.28–0.9 ms`** without decoding a single pixel — and when *you* zoom in to **`1:1`** (`3200px+`) in the Inspector or Loupe, GlassBox Photo seamlessly upgrades the view to a crisp sensor demosaic (`raw.postprocess(half_size=True)`).

#### Optional Scan Filters
Expand **`Filters (Optional)`** at the bottom of the left sidebar whenever you want to narrow a scan before it starts:
- **File Extensions:** Limit to specific types such as `.cr3 .arw .jpg`.
- **Min Size / Max Size:** Skip tiny web icons (e.g., Min Size `100KB`) or huge video archives (e.g., Max Size `500MB`).
- **Modified After:** Only scan files created or modified after a specific date.
- **Exclude Patterns:** Comma-separated folder/file wildcards to ignore (e.g., `Backup*, .git, node_modules, Thumbs.db`).

---

#### Session Results Toolbar, `Smart Select` & Safe Cleanup Actions

Once a scan finishes, the **Session Results Action Toolbar** appears above your sets:

![Session Results Action Toolbar & Filter Chips](manual_images/05_session_action_toolbar_crop.png)

##### Understanding the Glass-Box Result Badges
- **`BEST` *(Green)*:** The top-ranked file in a duplicate or burst set — chosen transparently using resolution, lossless/RAW format preference, `🔒 Protected` folder priority, Connected Catalog Pick/Star status, `quality:v5` sharpness, open eyes (`face:v3`), and `aesthetic:v1` tie-breaking.
- **`★ WINNER` *(Gold/Emerald)*:** A photo explicitly crowned by you (or `Ask VLM`) in **Knockout Survey**, **Compare A/B**, or **Fast-Cull Loupe**.
- **`Eye Focus` / `Smile` / `Eye Contact`:** Confirmed sharp eyes and positive portrait expression.
- **`Soft / Blurry` / `Blink` / `Overexposed`:** Instant warning badges explaining why a candidate scored lower.
- **`LR` / `DT` & `LR Edited` / `DT Edited` / `XMP Edited`:** Indicates the photo is tracked in your connected Lightroom Classic or darktable catalog — and whether it already has develop edits!

##### 1-Click Selection with `Smart Select…`
Never check hundreds of boxes by hand! Open the **`Smart Select...`** dropdown on the far left of the toolbar:
- **`Keep Best Quality` *(Recommended Default)*:** Leaves the `BEST` photo in every set **unchecked** (safe!) and checks all lower-quality duplicates so they are ready for Vault cleanup. Respects `🔒 Protected` folders, Priority People, and open eyes.
- **`Keep Highest Res` / `Keep Oldest` / `Keep Newest` / `Keep Shortest Path`:** Alternative rules when organizing backups by date or folder depth.
- **`Select Unprotected Dupes`:** Checks only duplicates sitting outside `🔒 Protected` folders (perfect right after **Import Check**!).
- **`Select Blurry Photos` / `Select Blinks (Eyes Closed)` / `Select Bad Shots`:** Targets technical rejects during shoot culling.
- **`Select All Clutter (Screenshots / Docs / Memes)`:** Works right alongside the **`Detect Clutter (CLIP)`** filter chip to isolate phone screenshots, receipts, memes, and pocket shots.
- **`Select Best Portraits (Sharp + Eye Contact + Smile)`:** Selects your strongest people shots so you can batch **Auto-Tag**, **Copy to Folder**, or **Send to LR / DT**!

##### Safe Cleanup Options & Pair Protections (`Settings → General` & `Settings → Culling`)

![Settings — General & Default Cleanup Action](manual_images/20_settings_general_crop.png)

Before cleaning up checked duplicates, you have five safe options — none of which permanently destroy files behind your back:

| Cleanup Action | Where Files Go | Can I Undo It? | Best Used When… |
| :--- | :--- | :---: | :--- |
| **`Vault`** *(Recommended Beginner Default)* | Moved to `~/.GlassBoxPhoto/vault` with full original path & timestamp manifest. | **Yes!** (`Ctrl+Z` immediately, or restore selectively anytime from the **Vault** tab) | Everyday duplicate cleanup and burst culling with 100% peace of mind. |
| **`Trash`** | Sent to the standard **Windows Recycle Bin** (`send2trash`). | Restore from Windows Recycle Bin | You prefer managing deleted files through Windows Explorer's Recycle Bin. |
| **`Quarantine`** | Moved into a custom folder you pick on disk (preserving structure). | **Yes!** (`Ctrl+Z`) | You want to move duplicates onto an external "To Review Later" USB drive. |
| **`Export / More… → Consolidate Best Files…`** | Copies *(or moves)* the single `BEST` winner from every set into a clean new destination folder (optional `YYYY/MM` subfolders + dry-run preview). | **Yes!** (`Ctrl+Z`) | Merging three messy old hard drives into one clean, organized master archive. |
| **`Export / More… → NTFS Hardlink Deduplication`** | Replaces **100% byte-identical** files on the same Windows NTFS drive with hardlinks pointing to one shared copy on disk. | **Yes!** (`Ctrl+Z` unlinks back into separate copies) | Two project folders *both* need the exact same file path to keep working, while you reclaim 100% of the duplicate disk space. |

> **Beginner Tip — Automatic RAW+JPEG, Derivative & Sidecar Protections (`Settings → Culling`):**
> Open **Settings (`⚙`) → Culling** to customize three photographer lifesavers:
> - **`Ignore RAW+JPEG & Live-Photo pairs`:** Prevents your camera's matching `DSC001.ARW` + `DSC001.JPG` pair (or iPhone Live Photo pair) from being treated as unwanted duplicates of each other.
> - **`Protect AI-Enhanced & Derivative Copies`:** Automatically protects Lightroom/Photoshop/Topaz derivatives (`-Enhanced-NR`, `-HDR`, `-Pano`, `-Edit`, `.tif`, `.psd`) so a sharpened denoised DNG never gets swept up as a duplicate of the raw original.
> - **`Sync sidecars (.xmp, .dop, .pp3, .cos)`:** Whenever GlassBox Photo vaults, moves, copies, or renames a photo, its matching darktable/Lightroom `.xmp`, DxO `.dop`, RawTherapee `.pp3`, or Capture One `.cos` edit file travels right alongside it automatically!
> - **`Preserve earliest file date on kept file` *(Earliest-Date Rescue)*:** Rescues the oldest creation timestamp onto your kept winner before vaulting an older lower-res copy.

---

### Part B: Persistent Library Mode — Your Instant 250,000+ Photo Archive

Click **`[ Library ]`** in the top-left header to enter your permanent, high-speed photo archive:

![Full Persistent Library Mode Workspace](manual_images/08_library_workspace_full.png)

Unlike Session Mode, **Library Mode remembers your entire photo collection across restarts** inside a high-speed local SQLite WAL index (`library.db`) and memory-mapped vector matrices (`library_vec_<model_id>.npy`). Even with **250,000+ photos** spread across internal SSDs, external USB drives, and NAS folders, filtering by year, camera, person, lens, rating, GPS map pin, or AI visual search happens instantaneously — with zero re-scanning.

---

#### Adding Folders, Offline-Drive Safety & Opt-In `Auto-Sync`

![Library Search Bar, Action Toolbar & Stack Mode Switcher](manual_images/09_library_topbar_and_stackbar_crop.png)

1. **Register Your Photo Roots (`+ Add Folder`):** Click **`+ Add Folder`** in the Library toolbar to add your permanent photo folders (e.g., `D:\Photos`, `E:\Archive_2015_2022`). Remember: GlassBox Photo **indexes in place** — it never moves or copies your files into a hidden library bundle!
2. **Incremental `Sync Library`:** Click **`Sync Library`**. Unchanged photos are skipped in sub-milliseconds, and any quality/face/OCR/AI scores already cached from earlier Session scans (`hash_cache.db`) are reused automatically.
3. **Unplug External Drives Without Worry (`Offline-Drive Safety` & Persistent Offline USB Thumbnail Cache):**
   If an external USB drive or NAS share is unplugged when you sync or browse, GlassBox Photo **never** wipes those photos from your Library! Instead, it marks that folder with an amber **Offline dot** (`is_offline = 1`). Leave **`Include Offline`** checked in the left sidebar to keep searching all your unplugged drives' metadata, tags, ratings, GPS pins, and OCR text anytime — and thanks to the **Persistent Offline USB Thumbnail Cache** (`~/.GlassBoxPhoto/offline_thumbs/`, bounded `320px` WebP LRU cache, default `500 MB`, configurable under **Settings → General → Offline Thumbnail Cache** as `Off / 250 MB / 500 MB / 1 GB / 2 GB` + **`Clear Cache`**), cached WebP previews continue to display across the Library Grid, Survey tiles, and Inspector even while the USB drive sits in a drawer!
4. **Opt-In Background Folder Watcher (`Auto-Sync: Off / On`):**
   Click **`Auto-Sync: Off`** in the Library toolbar to toggle it to **`Auto-Sync: On`**. While enabled, GlassBox Photo quietly watches your connected online Library folders in the background and automatically indexes new photos or videos as soon as you copy them onto disk (off by default, and automatically skips unplugged offline drives).
5. **Read-Only SD-Card Ingest (`💾 Import Card…`):**
   Click **`💾 Import Card…`** in the Library toolbar to safely ingest photos from a camera SD card or card reader into your archive:
   - **Strictly Read-Only on the SD Card:** GlassBox Photo **never** deletes, moves, or modifies any file on your memory card.
   - **Auto-Detection & Folder Templates:** Automatically detects mounted `DCIM/` drives and organizes copied files into customizable date/event folders (e.g. `{YYYY}/{YYYY}-{MM}-{DD}_{Event}`).
   - **Streaming `xxHash64` Duplicate Skip & Instant Indexing:** Skips photos already present in `library.db` by streaming `xxHash64`, writes full EXIF + `xxHash64` baselines directly during ingest, and finishes with a 1-click **`Open Imported Shoot`** button.
6. **True Non-Destructive `RAW + JPEG` Pairing (`RAW+JPG` Toggle):**
   Shoot `RAW + JPEG` in the same folder? Toggle **`RAW+JPG`** in the Library toolbar (persisted as `pair_raw_jpeg`) to collapse matching RAW+JPEG companions into a single clean card marked with a **`RAW+JPG`** badge (and *Paired JPEG* info in the Library Inspector) — preventing pairs from cluttering `Stack Similar` as "2 similar photos". Ratings, color labels, tags, `★ Winner` / `Reject`, Vault/Trash, Copy to Folder, and Batch Rename automatically stay **synced across both files** with atomic **`Ctrl+Z` Undo**!

---

#### Interactive Visual Timeline (`Months` & `Years`)

Right below the Library toolbar sits the **Interactive Visual Timeline**:

![Interactive Visual Timeline](manual_images/10_library_visual_timeline_crop.png)

- **`Years` View:** Displays a proportional bar chart for every year in your archive. Click any year bar (e.g., `2025`) to filter the grid immediately *and* reveal a **`2025 Months:`** drill-down strip so you can pinpoint `Jun` or `Dec` in one more click.
- **`Months` View:** Aggregates your entire lifetime archive into fixed **`Jan`–`Dec`** calendar bars. Click **`Oct`** to see every autumn photo you have ever shot across every year! Click the active bar again anytime to clear the date filter.

---

#### Left Facets Sidebar, Multi-Folder Selection & Smart Albums

The left sidebar lets you slice through tens of thousands of photos with single clicks — and every facet combines live with your search bar and timeline:

![Library Left Facets & Albums Sidebar](manual_images/11_library_facets_sidebar_crop.png)

- **Library Folders (Multi-Folder Selection):** Click any folder to view just that drive/folder, or select **multiple folders together** (`Ctrl+Click` / checkboxes via `root_ids`) to browse any custom combination of drives at once. Green dots show online drives; amber dots show unplugged offline drives.
- **Media Type:** Switch between **`All Media`**, **`Photos`**, and **`Videos`**.
- **Albums & Smart Albums:**
  - **Manual Albums (`+ Album`):** Select your favorite photos in the grid (or right-click → *Add to Album*) and click **`+ Album`** to group them into a virtual collection (like *"Portfolio"* or *"Grandma's 80th"*) without duplicating or moving a single file on disk.
  - **Dynamic Smart Albums (`Save Smart`):** Set up any combination of filters you love — for example, `2026` + `4★+` + `Smiling` + `Emma` — and click **`Save Smart`**. Whenever new matching photos are synced in the future, they appear in that Smart Album automatically!
- **Rating & Color Label:** 1-click filters for **`3★+`**, **`4★+`**, **`5★`**, and Red / Yellow / Green / Blue / Purple color dots.
- **Smart Culling & Catalog Facet Chips:**
  - **`★ Winners`:** Isolates every photo you crowned `★ WINNER` in Knockout Survey, Compare A/B, Fast-Cull Loupe, VLM Compare, or Mobile Couch-Culling.
  - **`Edited`:** Shows only photos that have darktable, Lightroom Classic, or `.xmp` develop adjustments!
  - **`Smiling` · `Eye Contact` · `Blinks` · `Clutter`:** Instant portrait and cleanup filters.
  - **Catalog Facets *(when Lightroom Classic or darktable is connected)*:** 1-click **`In Catalog`**, **`Untracked`** *(files on disk not yet imported)*, **`Catalog Edited`**, and **`Catalog Rejected`** chips — working seamlessly across Library queries, Stacks, Smart Highlights, and Smart Albums!
- **Exposure & Gear Facets:** Filter by **`Overexposed`**, **`Underexposed`**, **`Backlit`**, **People**, **Places**, **Cameras**, **Lenses**, and **Tags**.

---

#### Compound Keyword Search, `AI Search` & Live Query Chips

The Library search bar at the top-left is a full **Hybrid Offline Search Engine**. Check **`AI Search`** next to the search box whenever you want local **CLIP / SigLIP 2** visual content understanding alongside instant metadata search!

As you type, active terms appear below the bar as clickable **Live Query Chips (`+ term` / `− term`)** so you can see exactly how GlassBox Photo understood your query and click any chip to remove it.

##### Complete Compound Search Operators Cheat-Sheet

| What You Type | What GlassBox Photo Searches | Real-World Example |
| :--- | :--- | :--- |
| Plain words *(with `AI Search` on)* | Visual photo content (even on completely untagged photos!) in English, German & 100+ languages (with SigLIP 2) | `golden retriever running in snow` |
| **`+term`** and **`-term`** | Must include `+term` and must **exclude** `-term` | `beach +sunset -crowd` or `boy -flower` |
| **`"exact phrase"`** | Keeps multi-word visual concepts grouped together | `+"birthday cake" -candles` |
| **Focal length & comparisons** | Exact EXIF lens focal length or range (`<` / `>`) | `50mm`, `>85mm` *(telephoto)*, `<35mm` *(wide-angle)* |
| **Aperture, ISO & Year** | Camera EXIF exposure settings and capture year | `f/1.8`, `ISO 1600`, `2025` |
| **Camera / Lens brand** | Matches EXIF camera body or lens model | `Nikon +85mm +2025` or `Sony +f/1.4` |
| **Portrait & Face AI traits** | Matches `face:v3` eye/expression flags | `smile`, `eyecontact`, `blink`, `talking` |
| **Technical & Clutter traits** | Matches sharpness, exposure, and clutter flags | `blurry`, `overexposed`, `underexposed`, `screenshot` |
| **`text:word`** or **`ocr:word`** | Instant SQLite FTS5 search inside text read from images (signs, bibs, receipts, slides) | `text:marathon`, `ocr:invoice`, `text:Zurich` |
| **Person Name** | Filters to photos containing a named person from **People Manager** | `Emma +beach +smile` |

- **Search Sensitivity (`Strict` / `Balanced` / `Broad`):** Leave on **`Balanced`** *(recommended default)* for everyday searches; switch to **`Strict`** for high-precision matches, or **`Broad`** when exploring abstract ideas like *"cozy autumn mood"*.
- **7 Sort Modes & True DOM Windowing (`Pages (60)` vs. `Show All`):** Sort instantaneously by **Newest First**, **Oldest First**, **Sharpest First**, **Best Quality**, **Aesthetic (Best)**, **Taste Match (Best)**, or **Name A–Z**. At the bottom bar, switch anytime between **`Pages (60)`** and **`Show All`**. Above `500` photos, `Show All` automatically activates **True Row-Based DOM Windowing** — rendering only visible rows plus 3 overscan rows (~60–110 DOM cards) for smooth 60 FPS scrolling even across **50,000+ photos**, with full `Shift+Click` range selection and keyboard stepping!
- **Library Smart Highlights (`Highlights` button):** Curates the **Best N** sharpest, non-blink, non-document (`Exclude Documents & Screenshots` on by default), visually diverse highlights from whatever folder, year, or search view you currently have open!
- **Floating Multi-Selection Action Bar (`Shift+Click` & `Esc`):**
  - Click any photo's checkbox (or press **`Space`**), then **`Shift+Click`** another card to range-select every photo in between.
  - A sleek **Floating Multi-Selection Action Bar** slides up at the bottom of the screen (`X selected · ★ Winner · ✕ Reject · 1★–5★ · Auto-Tag · LR/DT · Rename · Clear`) so you can rate, tag, rename, or export dozens of photos without scrolling back to the top! Press **`Esc`** anytime to clear your selection — and thanks to `0-ms` in-place card patching, stars and badges update instantaneously without reloading thumbnails.
- **Card Hover Quick-Bar & Multi-Scene Video Search:**
  - Hover your mouse over any photo tile in the Library (or Session Grid!) to click **`1★–5★`**, **Color Dots**, **`Tag`**, or **`⛶` Fullscreen Loupe** directly on the card without opening a menu.
  - Click **`Index Videos`** in the toolbar to index scenes inside video clips. When `AI Search` matches a moment inside a video, the card shows an **`@ MM:SS`** timestamp badge — double-click it to jump straight to that exact second and click **`Save Frame as JPG`** (`quality=95`, preserving original EXIF dates)!

---

#### Decluttering Your Grid with `Stack Similar` (Visual Similar vs. Time-Burst Series)

When you shoot 6 frames of the same pose, seeing all 6 side-by-side in your main Library grid creates visual clutter. Click **`Stack Similar`** in the Library toolbar (it lights up indigo as **`Stack Similar: On`** and remembers your setting across restarts):

![Close-Up of an Expanded Similar Stack & Inline Set Action Bar](manual_images/12_library_expanded_stack_crop.png)

1. **Collapsed Stacks (`📚 3`):** Near-identical shots automatically fold into a single clean card showing the sharpest/best cover photo on top with a **`📚 N`** count pill.
2. **Choose Your Grouping Rule (Stack Bar):**
   - **`Visual Similar`:** Groups visually matching photos across your whole filtered view (great for catching exported copies or repeated compositions).
   - **`Time-Burst Series`:** Groups consecutive rapid-fire camera bursts taken seconds apart (configurable burst window).
   - Adjust **`Similarity`** (`Strict` / `Balanced` / `Loose`) or check **`Stacks Only`** whenever you want to hide single photos and jump exclusively from burst to burst!
3. **Expand Any Stack for Instant Set Culling (or 1-Click `★ Auto-Cull Stacks`):** Click a stack's **`📚 N`** badge to expand its members inline with a dedicated **Set Action Bar**:
   - **`★ Pick Best (Reject Rest)`:** Crowns the top-scoring shot **`★ WINNER`** and dims the rest as **`Rejected ×`** in a single click!
   - **`★ Auto-Cull Stacks` *(in the Stack Bar)*:** Ready to triage an entire shoot in one go? Click **`★ Auto-Cull Stacks`** to crown every visible stack cover as **`★ Winner`** and mark all remaining stack members as **`Rejected`** — backed by 1-click / `Ctrl+Z` Undo! *(Powered by blocked BLAS `SGEMM` clustering, `Stack Similar` groups `4,000 × 768` SigLIP 2 vectors in `~0.23s`.)*
   - **`Survey`:** Opens the stack in Fullscreen **Knockout Survey** with all Glass-Box quality badges (`S:`, `Q`, `A`).
   - **`A/B Compare`:** Opens Fullscreen **Compare A/B** tournament mode (knocking out A or B automatically slides the next shot from the stack into place!).
   - **`Select Set`** / **`★ Set as Cover`** / **`↗ Unstack`** / **`▲ Collapse`:** Select all members for batch actions, pin any favorite frame as the stack's cover via **`★ Set as Cover`**, eject a falsely grouped photo permanently with **`↗ Unstack`** (persisted in `library.db`'s `stack_exclusions` table — restore anytime via **`Reset Unstacked (N)`** in the Stack Bar!), or fold the stack back up.

---

#### 100% Offline Interactive World Map & Automatic "Then & Now" Time Travel

Click **`Map`** in the **`Grid | Map`** toggle at the left of the Library toolbar to explore every GPS-tagged photo on an interactive globe:

![100% Offline Interactive World Map](manual_images/14_world_map_offline_crop.png)

- **100% Offline by Default:** Renders crisp vector coastlines locally using the bundled **Natural Earth 110m** map (`world_countries_110m.geojson`) with zero internet requests. If you ever want street-level detail while online, you can optionally switch the map layer to **Street Map (Dark / Light / OSM)** via a privacy-preserving local tile cache (zero API keys needed).
- **Left-Click Any Cluster Pin to Filter:** Clicking a numbered GPS pin filters your Library grid to photos taken in that region.
- **Automatic "Then & Now" Time Travel:**
  - **Location Spot Time Travel:** **Right-click** any GPS cluster pin on the World Map (or click **`Then & Now`** next to the active Map filter chip) to find every photo taken within `25 m – 5,000 m` of that exact spot across different years and seasons!
  - **People `Yearly Evolution`:** Open **People Manager** (`Ctrl+K` → *People Manager*) and click **`Yearly Evolution`** on any family member or friend to pull up their single sharpest, open-eye, smiling portrait from every year in chronological order.

---

#### Seamless 1-Click Handoff Between Session & Library

You never have to choose permanently between workspaces:
- **In Session Mode → click `Check in Library`:** Automatically registers your scanned folder in `library.db` (if not already added), runs a fast incremental sync, and jumps straight to that folder in **Library Mode** so you can use Timeline, Map, or Albums.
- **In Library Mode → click `Check in Session`:** Sends your selected Library folder(s) directly to **Session Mode** (`All Photos` or duplicate engines) whenever you want to run Video/Audio dedup or Vault cleanup.

---

## 3. Session Inspector, Library Inspector & Pop-Out Inspector Pro (Dual-Monitor Workflow)

> **🎯 Chapter Goal:** Inspect sharpness, focus peaking, camera AF points, RGB histograms, and RAW vs. Edited previews side-by-side — on one screen or across two monitors.
> **🪜 Simple Quick Guide:** (1) Click any photo (or press `I` in Library) to open the Right-Hand Inspector → (2) Press `Z` for `1:1` zoom, `E` for Eye Focus, or hold `\` for Original RAW preview → (3) On dual monitors, click **`Pop Out ↗`** to move the Inspector to Monitor 2 while Monitor 1 expands your Grid or World Map to 100% width with live bidirectional focus sync.

Both workspaces feature a **resizable Right-Hand Glass-Box Inspector** — drag its left border anywhere from **300 px up to 75% of your window width** whenever you want a giant studio preview alongside your grid.

### The Session Visual Compare Inspector (`Side-by-Side` · `Wipe Slider` · `Diff`)

Click any file or **Set Header** (`Set 1`, `Set 2`…) in Session Mode to compare candidates directly against the set's `BEST` shot (`Shift+Click` any file to pin it as **Image A** on the left):

![Session Right-Hand Visual Compare Inspector](manual_images/07_session_inspector_crop.png)

- **3 Visual Comparison Modes:**
  - **`Side-by-Side`:** Synchronized zoom (`1×–8×` mouse wheel) and pan across **A** (blue badge) and **B** (green badge) — zoom into an eyelash on A, and B zooms to the exact same coordinates automatically.
  - **`Wipe Slider`:** Overlays A directly on top of B with a draggable vertical curtain so subtle color grading, cropping, or JPEG compression blocks pop out immediately.
  - **`Diff`:** Computes an amplified pixel-by-pixel difference map (identical pixels turn dark; changed areas glow bright).
- **Precision Focus & Exposure Tools:**
  - **`1:1` (`Z`):** Locks zoom to true `100%` pixel-for-pixel sharpness inspection.
  - **`Eye 1:1` (`E`):** Uses MediaPipe facial landmarks to jump zoom **straight onto the subject's eye at `1:1`**! In group photos, click **`Eye 1:1`** (or press `E`) repeatedly to cycle cleanly from person to person.
  - **`Faces`:** Overlays detected face boxes, Eye Aspect Ratio (EAR blink measurements), and eye-sharpness readouts.
  - **`Peaking`:** Highlights razor-sharp in-focus edges with a neon-green **Sobel Focus Peaking** overlay (just like a mirrorless camera viewfinder) so you can see immediately whether focus landed on the eyelashes or the background ear.
  - **`Histogram`:** Displays live **HiDPI RGB + Rec.709 Luminance Histograms** for both A and B, complete with blown-highlight and crushed-shadow clipping warnings.
  - **`OCR` & `XMP`:** Extract text (with optional bounding `Boxes` overlay) or edit non-destructive `.xmp` ratings/tags on the spot.
- **Floating Bottom Action Bar:** Step rapidly through duplicate sets without touching the mouse list using **`← Prev Set`**, **`Next Set →`**, **`1: Keep A`** (key `1`), **`2: Keep B`** (key `2`), **`★ Winner A`**, or **`XMP A 5★`**.

---

### The Library Glass-Box Inspector (`Info` · `Tags & XMP` · `AI / OCR`)

In **Library Mode**, click **`Inspector`** at the far right of the toolbar (or press **`I`**) to open or collapse the single-photo Inspector:

![Library Right-Hand Glass-Box Inspector](manual_images/13_library_inspector_crop.png)

Below the high-resolution preview, tool buttons (`Pop Out ↗`, `Enlarge`, `Edited`, `Histogram`, `Peaking`, `OCR`, `XMP`, `AI Tag`, `AI Caption`, `Faces`), and live **`RGB HISTOGRAM`**, everything is neatly organized into three tabs:
1. **`Info` Tab:** Resolution, File Size, Technical Quality (`Q/100`), Sharpness (`S:`), Aesthetic (`A/100`), `Taste Match` (when trained), Exposure classification, Horizon tilt angle, Catalog Develop status (`LR Edited` / `DT Edited` / `XMP Edited`), Camera/Lens/Shutter/Aperture/ISO EXIF, and a clickable GPS **`Map ↗`** link.
2. **`Tags & XMP` Tab:** Interactive Star Rating, Color Label, `Title`, `Description`, clickable `#tag` filter chips (click any tag to filter your Library to that tag!), and 1-click **`Edit XMP…`**, **`AI Tag…`**, and **`AI Caption…`** buttons.
3. **`AI / OCR` Tab:** Clickable named **People** chips, Face AI portrait badges, Clutter classification, extracted **OCR Text** (with `Copy OCR`), and **`Run OCR`** / **`Assign Faces`** shortcuts.

---

### How Previews Stay Both Instant & Truthful (`Edited` View vs. `1:1` Sensor Upgrade)

- **Flipping Between `Edited View` and `Original View` (Plus Hold `\` Before/After!):**
  When you connect Adobe Lightroom Classic or darktable (Section 6), **`Edited View`** is enabled by default. GlassBox Photo reads your catalog's own pre-rendered developed JPEG cache (darktable `mipmaps-*.d` or Lightroom `Previews.lrdata`) **strictly read-only** — so you see your black-and-white conversions, crops, and color grades right inside GlassBox Photo! Click **`Edited View`** in the toolbar (or **`Edited`** inside the Inspector) anytime to toggle permanently, or simply **hold `\` (Backslash)** in the Library Inspector, Fullscreen Fast-Cull Loupe, Pop-Out Inspector Pro, or Compare A/B to flash the untouched original RAW preview (with an **`ORIGINAL / RAW`** pill badge) and release `\` to snap straight back to your developed edit! *(Smart detail: `Eye 1:1` automatically maps eye coordinates cleanly using the original uncropped geometry.)*
- **Automatic `1:1` RAW Sensor Demosaic Upgrade:**
  While browsing thumbnails or normal fit-to-screen views, camera RAWs display instantaneously via the Embedded RAW Fast-Path (`~16–24 ms`). The moment you click **`1:1`** (or press `Z` / `E`) on an unedited RAW photo (`3200px+`), GlassBox Photo automatically upgrades the preview in the background using **LibRaw sensor demosaicing** (`raw.postprocess(half_size=True)`) so you judge true optical lens sharpness rather than camera JPEG compression!

---

### Dual-Monitor Studio Setup: `Pop Out ↗` Inspector Pro

Have two monitors? Click **`Pop Out ↗`** at the top of the Library Inspector!
- **Monitor 1:** Keep your full Library Grid, Visual Timeline, Facets, or World Map maximized — popping out or collapsing the Inspector automatically expands the World Map to 100% width.
- **Monitor 2:** Drag the standalone **Pop-Out Inspector Pro** window onto your second display (automatically matches your Dark / Studio Gray / Light theme).
- **Bidirectional Live Sync (`v9.31.6`):** Every photo you click on Monitor 1 updates Monitor 2 live — and stepping **`← Prev` / `Next →`** (or Auto-Advance) in the Pop-Out window moves the **orange focus ring** and smoothly scrolls the main Library Grid on Monitor 1 (including collapsed stacks), while star ratings & color labels sync live back to the main window!
- Supports **full Fast-Cull single-key shortcuts** (`P` Pick, `X` Reject, `U` Unflag, `1–5` Stars, `6–9` Color Labels, `M` Mark, `A` Auto-Advance, `T` inline XMP/Tag editing, `←` / `→` photo stepping), live **HiDPI RGB Histogram**, and **Sobel Focus Peaking**!

---

## 4. The 3 Culling Modes: Knockout Survey, Compare A/B & Fast-Cull Loupe

> **🎯 Chapter Goal:** Pick the sharpest winner from bursts and cull hundreds of photos in minutes using the right fullscreen viewer for the job.
> **🪜 Simple Quick Guide:** Select 2–9 burst frames and click **`Survey`** (`X` knocks out weak shots, `Z` jumps all tiles to `1:1` eyes); use **`Compare A/B`** (`A` / `X`) for head-to-head judging; or press **`Enter`** for the **Fast-Cull Loupe** (`P` Pick, `X` Reject, `1–5` Stars, `6–9` Color Labels with `0 ms` Auto-Advance). Switch modes anytime via the topbar switcher.

Every photographer culls differently depending on the situation — picking 1 hero portrait out of 8 burst frames feels very different from flying through 600 documentary shots one by one. GlassBox Photo gives you **three specialized fullscreen culling modes**:

| Culling Mode | How Many Photos on Screen? | Best Used When… | Signature Superpower |
| :--- | :---: | :--- | :--- |
| **1. Knockout Survey** (`Survey` / `Survey Page`) | **2 to 9** side-by-side | Picking the single best frame from a **camera burst, group portrait, or top-9 shortlist**. | Press **`Z`** to jump **all 9 tiles simultaneously** to `1:1` Eye Focus, then press **`X`** to knock out weak shots until 1 **`★ WINNER`** remains! |
| **2. Compare A/B** (`Review Mode` / Stack `A/B Compare`) | **2** (`A` vs. `B`) + filmstrip | Head-to-head pixel judging between **two very close contenders** or stepping through a Library Stack. | Pressing **`A`** (Reject A) or **`X`** (Reject B) knocks out the loser and **auto-slides the next candidate from the stack** into the ring! |
| **3. Fast-Cull Loupe** (`Enter` / `⛶` / `Enlarge`) | **1** huge photo + **`▼` Filmstrip** | High-speed **Photo-Mechanic-style** single-key rating & rejecting across hundreds of sequential shots. | **`Auto-Advance: On`** advances to the next preloaded photo in **`0 ms`** the instant you press `P`, `X`, `1–5`, or `6–9`! |

---

### Mode 1: Fullscreen Knockout Survey (`Survey`)

Select 2–9 photos (or click **`Survey`** on any Session burst set, expanded Library Stack, or **`Survey Page`** in the Library toolbar — if you select more than 9 photos, GlassBox Photo automatically steps you cleanly through **fixed 9-photo batches**):

![Fullscreen Knockout Survey Mode](manual_images/15_knockout_survey_full.png)

#### Step-by-Step Knockout Survey Recipe
1. **Read the Glass-Box Badges at a Glance:** Every tile shows its filename, **`S:`** (Sharpness), **`Q`** (Technical Quality `/100`), **`A`** (Aesthetic `/100`), plus green **`Eye Focus` / `Smile`** or amber **`Blink` / `Soft`** pills.
2. **Press `Z` for Synchronized `1:1` Eye-Jump:** All tiles zoom straight to the subject's eyes simultaneously! Press **`P`** if you also want neon-green **Focus Peaking** across every tile.
3. **Eliminate the Weakest Shots (`X`):** Move focus with arrow keys (or number keys `1`–`9`, or hover/click the `×` button on any tile) and press **`X`**. That tile disappears and the surviving candidates **automatically expand larger** to fill your screen! Made a mistake? Press **`U`** (or `Ctrl+Z`) to bring the last knocked-out photo right back.
4. **Crown Your `★ WINNER` & Save to `.xmp` in 1 Click:**
   - The moment only **one photo** survives, GlassBox Photo crowns it **`★ WINNER`** (automatically persisted across restarts in `library.db` `survey_marks`).
   - Click **`Save to .xmp (5★ / Reject)`** right on the green Winner banner to write **`5★` + `Green`** to your winner and **`Reject (-1)` + `Red`** to every knocked-out shot as non-destructive `.xmp` sidecars (immediately readable by darktable and Lightroom Classic, and 100% undoable via `Ctrl+Z`!).
5. **Dual-Monitor Survey & `🤖 Ask VLM`:** Click **`Pop Out ↗`** to run `/survey.html` on a second monitor with live knockout sync, or click **`🤖 Ask VLM`** (when Local VLM Co-Pilot is enabled) to ask a custom question like *"Which group shot has everyone looking at the camera with natural smiles?"*.

---

### Mode 2: Fullscreen Compare A/B (`Smart Review`)

Click **`Review Mode`** in the Session toolbar or **`A/B Compare`** on any expanded Library Stack for distraction-free 2-up judging:

![Fullscreen Compare A/B — Smart Review](manual_images/16_compare_ab_full.png)

- **Dual Histograms & Live Camera Telemetry:** Press **`H`** to view stacked **RGB Histograms for both A and B** alongside side-by-side shutter speed, aperture, ISO, focal length, and Glass-Box quality metrics. Press **`E`** for `1:1` Eye Focus or **`W`** for Wipe mode.
- **King-of-the-Hill Stack Auto-Advance (`A` / `X` / `U`):**
  Look closely at the bottom Knockout & Target-Aware XMP Bar:

![Compare A/B Knockout & Target-Aware XMP Bottom Bar](manual_images/17_compare_ab_bottom_bar_crop.png)

  - Is left photo **A** slightly soft? Press **`A`** (`× Reject A`). Is right photo **B** blinking? Press **`X`** (`× Reject B`).
  - GlassBox Photo marks the rejected photo `REJ` in the filmstrip & `library.db`, keeps your stronger photo on screen, and **automatically loads the next unreviewed photo from the stack** into the open slot! When the last contender falls, the survivor is automatically crowned **`★ Winner`**. Press **`U`** anytime to undo the last rejection.
- **Color-Coded `A` / `B` Target-Aware XMP Switcher:**
  Want to rate **A** `5★` Green and **B** `3★` Yellow without leaving Compare view? Click **`A`** (glows **blue**) or **`B`** (glows **green**) on the left of the XMP bar — the stars (`1★–5★`), color dots, and **`Edit A XMP…` / `Edit B XMP…`** button immediately target whichever side you selected!
- **Quick Set Triage Keys:** In Session duplicate review, press **`1`** (`Keep A`), **`2`** (`Keep B`), **`I`** (`Ignore Set`), or **`D`** (`Vault Marked` and advance to the next duplicate set).

---

### Mode 3: Fast-Cull Single-Photo Loupe & Fixed Center-Playhead (`▼`) Filmstrip

In **Library Mode** or **Session Grid**, select any photo and press **`Enter`** (or click **`⛶`** on the card, or **`Enlarge`** in the Inspector) to enter the **Fast-Cull Single-Photo Loupe**:

![Fullscreen Fast-Cull Single-Photo Loupe](manual_images/18_fast_cull_loupe_full.png)

Built for photographers who want **zero-latency, Photo-Mechanic-style speed**, Fast-Cull Loupe preloads the next 3 high-resolution frames in RAM ahead of you so there is **zero spinner or loading flicker** when moving from shot to shot.

![Fixed Center-Playhead Filmstrip & Single-Key Culling Bar](manual_images/19_center_playhead_filmstrip_crop.png)

- **`Auto-Advance: On` (Toggle Anytime with `A`):**
  Enabled by default (and saved across restarts in `settings.json` as `loupe_auto_advance`). The instant you press a rating, color, pick, or reject key, GlassBox Photo applies your badge optimistically in **`0 ms`** and glides immediately to the next photo! Turn `Auto-Advance` off with **`A`** whenever you want to apply *both* a star rating *and* a color label to the same photo before stepping forward with **`→`**.
- **Single-Key Fast-Cull Controls (Memorize These 5 Keys in 30 Seconds!):**
  - **`P`** → **Pick (`★ Winner`)**
  - **`X`** → **Reject** *(marks `Rejected` AND writes a darktable / Lightroom `-1` Reject `.xmp` sidecar!)*
  - **`U`** → **Unflag** *(clears Pick/Reject state)*
  - **`1` – `5`** → Writes **`1★` – `5★` Star Rating** to `.xmp`
  - **`6` – `9`** → Writes **Color Label** to `.xmp` (**`6`** = Red, **`7`** = Yellow, **`8`** = Green, **`9`** = Blue)
  - **`M`** → **Mark / Toggle Selection** for Vault or Trash cleanup
  - **`T`** → Opens the full **Edit XMP Metadata & AI Tags** dialog
  - **`E` / `Z` / `H` / Hold `\`** → `1:1` Eye Focus / `1:1` Pixel Zoom *(auto-upgrades RAWs to sensor demosaic!)* / Toggle live RGB Histogram & EXIF panel / **Hold `\` (Backslash)** for instant Before/After **`ORIGINAL / RAW`** preview!
  - **Right-Click (Stage, Pane A/B, or Filmstrip)** → Opens the full **Context Menu** directly above Photo Review (e.g., **Identify Faces** to train/assign people, **Edit XMP**, **Auto-Tag**, **OCR**, **VLM Caption**, **Rename**, **Add to Album**) without closing the Loupe!
- **Fixed Center-Playhead (`▼`) Filmstrip:**
  Instead of forcing your eyes to chase a moving highlight box from left to right across the bottom of the screen, your active photo stays **locked dead-center underneath the `▼` playhead marker** while upcoming and previous thumbnails glide smoothly underneath (also scrollable with your mouse wheel!).

---

### Multi-Camera AF-Point Overlay (`A` / `Shift+A`), Culling Progress & Unreviewed Filter (`U`) *(New in v9.15)*

![Multi-Camera AF-Point Overlay in Fast-Cull Loupe](manual_images/34_af_point_overlay_loupe_crop.png)

- **Instant Camera AF-Point Overlay (8 Camera Ecosystems — Zero Pixel Decoding):**
  Press **`A`** (or click **`AF Points`**) in **Fast-Cull Loupe**, **Compare A/B**, or **Library Inspector** to draw your camera's exact autofocus frame(s) directly over the photo (automatically rotated for all 8 EXIF portrait/landscape orientations). Press **`Shift+A`** in Loupe to jump straight into **`1:1` zoom centered on the active AF point!**
  - Supported natively via header-only (`≤ 512 KB`, `< 1 ms` LRU-cached) MakerNote parsing: **Sony** (`.ARW`, `.JPG` — incl. APS-C crop mode), **Canon** (`.CR3` ISOBMFF, `.CR2`, `.JPG`), **Nikon** (`.NEF`, `.JPG` — Z-Mount & DSLR), **Fujifilm** (`.RAF`, `.JPG`), **OM System / Olympus** (`.ORF`, `.JPG`), **Panasonic Lumix** (`.RW2`, `.JPG`), **Pentax / Ricoh** (`.PEF`, `.DNG`, `.JPG`), and **Leica** (`.DNG`, `.JPG`).
- **Live Culling Progress Bar & 1-Click `Unreviewed (U)` Filter:**
  The Library toolbar displays a real-time progress bar (`Reviewed X / Y (Z%) · ★ Keep · ✕ Reject · ○ Unreviewed`) computed in memory with zero extra API calls. Click **`Unreviewed (U)`** (or press **`U`** in Library Grid) to isolate only unreviewed shots immediately.

---

## 5. Installing & Using Optional Local AI & Add-On Tools (100% Offline)

> **🎯 Chapter Goal:** Unlock semantic text search, face recognition, personal taste ("Cull like Me"), offline OCR, and local VLM captioning without ever sending a photo to the cloud.
> **🪜 Simple Quick Guide:** (1) Open **Settings (⚙) → AI Models** → (2) Download the recommended local ONNX model (e.g., **SigLIP 2 Base** for multilingual search) → (3) Run **Sync Library** once to index vectors → (4) Search naturally in the Library bar (e.g., `"sunset at the beach"` or `"red jacket"`), name people in **People**, or run **Offline OCR**.

Every AI feature in GlassBox Photo is **100% local, optional, and free**. Nothing ever phones home, and your photos never leave your computer.

Open **Settings (`⚙`) → AI** to view your four local AI control cards at a glance:

![Settings — AI, Vision & Compute, VLM, Face Identity & Personal Taste](manual_images/22_settings_ai_and_taste_crop.png)

- **Automatic GPU Acceleration (`DirectML`):** Leave the compute dropdown set to **`Auto (GPU / CPU)`** *(recommended default)*. On Windows 10/11 PCs with NVIDIA, AMD, or Intel Arc/Iris graphics (`onnxruntime-directml`), GlassBox Photo automatically uses DirectML GPU acceleration and falls back seamlessly to multi-core CPU if needed.

---

### 1. ONNX Model Manager (`Settings → AI → AI Models…`)

Click **`AI Models…`** in `Settings → AI` (or press `Ctrl+K` → *Manage AI Models*) to open the 3-tab **AI Model Manager**, starting on the **`ONNX Models`** tab:

![AI Model Manager — ONNX Models Tab](manual_images/24_ai_model_manager_onnx_crop.png)

> **Security Guarantee — 100% Cryptographic SHA-256 Verification:**
> Every model weight, tokenizer, and map file in GlassBox Photo's catalog is pinned to an immutable `https://` release URL and verified against a hardcoded **64-character SHA-256 cryptographic checksum** before saving into `~/.GlassBoxPhoto/models`. If even a single byte doesn't match, the file is rejected and deleted automatically. *(Full `--models all` releases already bundle the core ONNX models out of the box!)*

| ONNX Model Pack | Approx. Size | What It Unlocks | Do Beginners Need It? |
| :--- | :---: | :--- | :--- |
| **MobileNetV2** | `~13 MB` | Fast everyday `AI-Embedding` visual similarity & Library vector stacks. | **Bundled by default** in both Full and Lite builds. |
| **Face & Eye-Focus Culling (`YuNet` + `MediaPipe Landmarks`)** | `~12 MB` | Detects closed eyes (**Blinks**), eye sharpness, **`Eye 1:1`** focus jump, **Eye Contact**, and **Smiles**. | **Highly Recommended!** *(Included in the 1-Click Lite Banner.)* |
| **CLIP ViT-B/32 Vision & Text (INT8)** | `~145 MB` | English + 687-term German `AI Search`, `Auto-Tagging`, `Detect Clutter`, and `aesthetic:v1` scoring (512-D). | Great on English-first setups (bundled in Full builds). |
| **SigLIP 2 Base Multilingual** | `~141 MB` | Next-generation 768-D semantic `AI Search` & `Auto-Tagging` with native understanding across **English, German, French, Spanish, Japanese & 100+ languages**. | **Highly Recommended!** *(Included in the 1-Click Lite Banner.)* |
| **DINOv2-Small (INT8)** | `~23 MB` | Best-in-class matching for **heavily cropped, zoomed, rotated, or reframed** copies of a photo. | Optional — install if you hunt cropped social-media exports. |
| **OpenCV SFace Face Identity** | `~37 MB` | Powers **People Manager** local face clustering, named person auto-tags, and **`Find Person`** reverse face search. | Install whenever you want to browse/search by family & friends! |

---

### 2. Local VLM Co-Pilot & 1-Click Windows Ollama Setup (`Local VLM` Tab)

While fast ONNX models (`CLIP` / `SigLIP 2`) handle instant search across 250,000 photos, sometimes you want a **multimodal Vision-Language Model (VLM)** that can actually *read a scene like a human assistant* — writing natural titles and captions, judging subtle expressions in Knockout Survey, or answering logical questions like *"Which photos show a dog catching a frisbee in mid-air?"*.

Switch to the **`Local VLM (Ollama / LLMs)`** tab inside the AI Model Manager (or click **`VLM Setup…`** in `Settings → AI`):

![AI Model Manager — Local VLM Co-Pilot & 1-Click Ollama Setup](manual_images/25_vlm_copilot_ollama_setup_crop.png)

> **Strict Loopback Privacy (`127.0.0.1` Only):** GlassBox Photo enforces a hard security rule on VLM connections: only local loopback addresses (`127.0.0.1`, `localhost`, `::1`) are accepted, system HTTP proxies are bypassed, and any external internet URL is rejected immediately (`HTTP 400`). Your photos never leave your PC.

#### Step-by-Step Local VLM Setup (No Terminal Needed!)
1. **Install or Start Ollama:**
   - Don't have Ollama yet? Click **`Install Ollama (Windows)`** (runs official `winget` installation only when you click it — never silently).
   - Once installed, click **`Start Local Ollama`** (or connect **LM Studio / `llama.cpp`** using the `OpenAI-Compatible` local port option).
2. **Pick the Best Vision Model for Your Hardware & Click `Download (Opt-In)`:**

| Your Computer Hardware | Recommended Curated Model(s) | Download Size | Why It's Ideal |
| :--- | :--- | :---: | :--- |
| **Everyday Laptop / Office PC (CPU-Only, No Dedicated GPU)** | **`qwen3.5:0.8b`** or **`lfm3-vl:2b`** *(Mini Laptop VLMs)* | `~1.0 – 1.5 GB` | Ultra-light RAM footprint; GlassBox Photo automatically enables `think: false` for **3×–5× faster CPU replies**! |
| **Modern Multi-Core CPU or Integrated Graphics (16 GB+ RAM)** | **`qwen3-vl:2b`**, **`moondream:1.8b`**, or **`granite3.2-vision:2b`** | `≤ 2.4 GB` | Crisp scene descriptions and reliable tag suggestions while staying responsive without a big GPU. |
| **Dedicated GPU (`6–8 GB+ VRAM`, NVIDIA / AMD)** | **`qwen2.5vl:3b`** or **`gemma3:4b`** | `~3.2 – 3.5 GB` | Richer photographic critique, detailed captions, and nuanced Survey comparison rationales. |
| **Workstation GPU (`10–16 GB+ VRAM`)** | **`qwen2.5vl:7b`**, **`minicpm-v:8b`**, or **`llava:7b`** | `~4.7 – 5.5 GB` | Maximum visual reasoning detail for tricky multi-person prompts and editorial captioning. |

3. **Benchmark Your Speed (`⚡ Benchmark Installed` & `Use Fastest`):**
   Click **`⚡ Test`** on any downloaded model (or **`⚡ Benchmark Installed`** to race them all on an in-RAM 256×256 test image with zero disk wear). GlassBox Photo measures pure inference time (`infer_sec` and `tok/s`), saves your speed tiers (*Fast / Medium / Slow*), and offers a 1-click **`Use Fastest`** button whenever another installed model is `≥ 1.5×` faster!

#### 3 Ways to Use Your Local VLM Co-Pilot
- **1-Pass AI Captions + XMP Tags (`AI Caption` in Inspector or `Ask VLM` → Captions):** Generates a clean **Title** (`dc:title`), **Description** (`dc:description`), and up to 8 clickable **Subject `#tags`** (`Also suggest XMP Tags` checked by default) for 1–20 selected photos in a single pass — written atomically to `.xmp` sidecars and undoable in 1 step with **`Ctrl+Z`**!
- **`🤖 Ask VLM` in Knockout Survey:** Ask a custom tie-breaker prompt across 2–8 candidates to get `0–100` scores, a concise explanation, and an automatic `★ WINNER` badge.
- **Logical VLM Filter (`Ask VLM` in Library Toolbar):** Filter up to 24 selected candidates with precise logical rules that ordinary keyword search can't test (e.g., *"person wearing glasses holding a coffee mug"*).

---

### 3. Offline OCR Text Search & Semantic Engine Switcher (`Engines` Tab)

Click the third tab in the AI Model Manager — **`Engines (OCR & Semantic)`**:

![AI Model Manager — Offline OCR & Semantic Search Engines Tab](manual_images/26_ocr_and_semantic_engines_crop.png)

#### Reading Text Inside Photos (`Offline OCR` + Duplicate Document Finder)
- **Works Out of the Box (`0 MB`):** By default (`Auto` / `Windows OCR`), GlassBox Photo uses your built-in **Windows 10/11 `Windows.Media.Ocr`** engine with zero extra downloads! Need another language like German, French, or Japanese? Click **`Windows Languages…`** to add official Windows offline language packs.
- **Optional 1-Click `Install RapidOCR`:** Want dense multi-angle text recognition (tilted receipts, race bibs, street signs, whiteboards) powered by PaddleOCR ONNX? Click **`Install RapidOCR`** — it installs cleanly inside an isolated folder (`~/.GlassBoxPhoto/ocr_packages`) without touching your system Python.
- **How to Search & Deduplicate Documents:**
  1. In **Library Mode**, click **`Scan OCR`** in the toolbar (or right-click specific photos → *Extract Text (OCR)…*).
  2. Type **`text:marathon`** or **`ocr:invoice`** in the search bar to find matching photos instantaneously via SQLite FTS5!
  3. photographed the same receipt or whiteboard slide three times at slightly different angles? Run **`Export / More… → Document Deduplication (OCR)`** (or `Ctrl+K` → *Duplicate Documents*) to group overlapping text documents (`≥ 55%` Jaccard word overlap) even when they look visually different!

#### Switching Between `CLIP ViT-B/32` and `SigLIP 2 (DE/EN)` Safely
In the **Semantic Search & Auto-Tagging Engine** card, leave the selector on **`Auto`** *(recommended — automatically uses SigLIP 2 Multilingual once installed, or CLIP ViT-B/32 otherwise)*, or pick explicitly. Because GlassBox Photo stores Library and Video vectors in **separate per-model files** (`library_vec_<model_id>.npy`), switching engines never mixes or corrupts your index!

---

### 4. People Identity (`People Manager`, Multi-Prototypes & `Find Person`)

Want to find every photo of your daughter, partner, or client across 15 years of shoots — from toddler to teenager, with or without sunglasses?

1. Ensure **OpenCV SFace** is installed in `AI Models…` and enable **`Enable local Face Clustering (SFace)`** under **Settings → AI → Face Identity (People)**.
2. Open **People Manager** (`Settings → AI → People Manager…`, `Export / More… → People Manager…`, or `Ctrl+K`):
   - Click **`Cluster Active Scan`** (or sync your Library). Hover over any circular face avatar for a crisp `224×224` zoom preview!
   - Click a cluster label to type a real name (e.g., `Emma`), merge two clusters if needed, or star VIP family members with **`★ Priority`** (so burst ranking and Smart Highlights always prioritize *their* open, sharp eyes in group shots!).
3. **One Correction Teaches New Angles (`Assign & Train Faces` Multi-Prototypes & `Re-Match Unnamed`):**
   Unlike simple face taggers that keep only one average vector per person, GlassBox Photo stores **1 to 5 multi-prototype sub-centroids per person** (covering frontal portraits, side profiles, sunglasses, harsh lighting, and childhood vs. adult faces). Whenever a tricky side-profile is missed, **right-click the photo → `Assign / Train Faces…`** (including directly inside the open **Photo Review** overlay, where People pills update live!), pick the person's name (leaving **`Also re-assign similar faces in other photos`** checked), and click **Save & Train** — future recognition improves immediately! After naming or training a few people, click **`Re-Match Unnamed`** in **People Manager** to match all remaining unnamed clusters against your learned multi-prototypes in 1 click (best-first matching with group-photo protection, honoring your configured `face_cluster_threshold`).
4. **Reverse Face Search (`Find Person`):**
   Click **`Find Person`** in the Library toolbar, drop *any* reference photo onto the window (decoded **100% in RAM**, never saved to disk), click the target face if it's a group shot, and adjust the similarity slider (`0.42` default) to find every matching photo across your archive!

---

### 5. Personal Taste (`"Cull like Me"`)

Sharpness tells you if a photo is in focus, and `aesthetic:v1` measures general composition — but **only you** know whether you prefer moody black-and-white street candid shots, wide-aperture golden-hour portraits, or dramatic telephoto wildlife.

1. Open **Settings (`⚙`) → AI → Personal Taste ("Cull like Me")**.
2. Once you have rated at least **15 favorite photos** (`4★–5★`, `★ Winners`, Manual Albums, or connected Lightroom/darktable Picks), click **`Train Taste Model`**. *(Rarely mark explicit rejects? Leave **`Auto-fill negatives if <15 rejects exist`** checked — GlassBox Photo safely uses unrated/blink/blurry shots as neutral background contrast!)*
3. In **`< 10 ms`** (pure local NumPy Dual-Ridge regression with 5-Fold Cross-Validation), GlassBox Photo trains a private profile (`personal_taste_<model_id>.npz`), shows your **CV Accuracy**, and lists your **Top Style Traits** in plain English (for example: *Prefers: Eye Contact · Smiling · Wide Aperture*).
4. Switch the Library sort dropdown to **`Taste Match (Best)`** to surface hidden gems from old drives that match your signature style! Click **`Reset`** anytime to erase the profile.

---

### 6. Windows Explorer Right-Click Menu & Zero-Telemetry Update Check

- **Windows Explorer Right-Click Integration (`Settings → General`):**
  Turn on **`Add 'Scan with GlassBox Photo' to folder right-click`** in `Settings → General`. From then on, you can right-click any folder in Windows Explorer and choose **Scan with GlassBox Photo**, or right-click any single image file and choose **Find Similar Images with GlassBox Photo**!

![Settings — About, Zero-Telemetry Update Check & Diagnostics](manual_images/23_settings_about_updates_crop.png)

- **Zero-Telemetry On-Click `Check for Updates` (`Settings → About`):**
  GlassBox Photo **never** connects to the internet in the background on startup. Whenever *you* want to check if a newer version is out, open **Settings (`⚙`) → About** (or press `Ctrl+K` → *Check for Updates*) and click **`Check for Updates`**. If a new release is available, click **`Download Update ↗`** to open the verified official GitHub Releases page (`https://github.com/hidavid-hub/Glassbox-photo/releases`) in your browser.

---

## 6. Step-by-Step Workflows with darktable, Adobe Lightroom Classic, digiKam, RawTherapee & ART (Including Bridge Setup)

> **🎯 Chapter Goal:** Connect GlassBox Photo cleanly to your RAW editor, share local Client Proofing galleries, analyze lens sharpness, export privacy-safe photos/print sheets, build Travel Stories, and automate nightly archive jobs.
> **🪜 Simple Quick Guide:** (1) Open **Settings (⚙) → Catalog** and pick your editor + `.xmp` sidecar naming → (2) Cull in GlassBox Photo and sync picks/ratings via `.xmp` or **Send to Catalog** → (3) Use **`Import & Export ▾`** for **Client Proofing (LAN)** (review votes with thumbnails & `Accept/Reject` → `Sync Accepted → .xmp`), **Privacy-Safe Web/Print Export**, or **`Trips → Export Story`**.

GlassBox Photo is designed from the ground up to sit **peacefully alongside darktable and Adobe Lightroom Classic** — speeding up duplicate cleanup, burst eye-focus culling, and AI keywording before (or after!) you import into your raw developer.

Open **Settings (`⚙`) → Catalog** to configure your catalog connection and `.xmp` sidecar format:

![Settings — Catalog Bridge & XMP Sidecar Naming](manual_images/21_settings_catalog_bridge_crop.png)

> **Safety Guarantee — Strictly Read-Only Catalog Connection:**
> When you connect a Lightroom `.lrcat` or darktable `library.db` file, GlassBox Photo opens it in **strict SQLite read-only / immutable mode**. It **never** writes directly to your catalog database, so there is zero risk of catalog corruption — even while Lightroom or darktable is installed on the same machine.

---

### Step 1: Pick the Right `.xmp` Sidecar Naming Mode First!

Darktable and Adobe programs expect slightly different `.xmp` filenames next to your photos. Set **`XMP Sidecar Naming`** in **Settings → Catalog** once to match your main editor:

| Setting Option in `Settings → Catalog` | Example Sidecar Created for `IMG_1234.CR3` / `IMG_1234.JPG` | Choose This When You Use… |
| :--- | :--- | :--- |
| **`IMG_1234.JPG.xmp (darktable)`** *(Filename + `.xmp`)* | `IMG_1234.CR3.xmp` and `IMG_1234.JPG.xmp` | **darktable** *(or DigiKam / Geeqie)*. Appends `.xmp` to the full filename so a RAW+JPEG pair (`IMG_1234.CR3` + `IMG_1234.JPG`) each keep their own separate sidecar without colliding! |
| **`IMG_1234.xmp (Adobe/LR)`** *(Stem + `.xmp`)* | `IMG_1234.xmp` | **Adobe Lightroom Classic**, **Adobe Bridge / Camera Raw**, **Capture One**, or **Photo Mechanic**. |

> **Good to Know:** GlassBox Photo automatically **reads** existing `.xmp` sidecars of *either* naming style, and whenever it updates an existing `.xmp` file, it preserves **100% of your existing darktable develop history (`darktable:*`) and Lightroom develop sliders (`crs:*`)** untouched!

---

### Complete Step-by-Step Workflow for **darktable**

You can connect GlassBox Photo and darktable in under 60 seconds using the built-in 1-click Lua Bridge installer:

#### One-Time Setup (60 Seconds)
1. Close darktable if it is currently open.
2. In GlassBox Photo, open **Settings (`⚙`) → Catalog** and click **`darktable`** at the top of **Photo Catalog Bridge (Read-Only)**.
3. Set **`XMP Sidecar Naming`** to **`IMG_1234.JPG.xmp (darktable)`**.
4. Click **`Auto-Detect`** (or **`Connect library.db…`** to browse manually to `%LOCALAPPDATA%\darktable\library.db` on Windows, or `~/.config/darktable/library.db`, `$XDG_CONFIG_HOME/darktable`, Flatpak & Snap config paths automatically detected on Linux) to link your darktable library read-only.
5. Click **`Install Lua Bridge`**.
   - GlassBox Photo's self-healing installer automatically backs up your `%LOCALAPPDATA%\darktable\luarc` configuration file, fixes any stale paths, and adds the two lines needed to load `darktable_plugin/dupfinder_bridge.lua`.
   - *(Prefer manual setup? Simply add `package.path = package.path .. ";<PATH_TO_GLASSBOXPHOTO>/darktable_plugin/?.lua"` and `require "dupfinder_bridge"` to your darktable `luarc` file.)*

#### Daily Culling & Tagging Workflow with darktable
1. **Cull & Tag in GlassBox Photo:**
   - Already imported photos into darktable? Notice how GlassBox Photo automatically marks cataloged shots with **`DT`** badges, shows your darktable edits live via **`Edited View`**, and prioritizes your darktable stars/groups as `BEST`!
   - Run a **Session** duplicate/burst scan or cull stacks in **Library Mode** (`Survey`, `Compare A/B`, or `Fast-Cull Loupe`).
2. **Send Actions to the Bridge (`Send to DT`):**
   - Select the duplicates/rejects (or culled sets) and click **`Send to DT`** in the Session or Library toolbar.
   - Check the actions you want to queue:
     - **Mark selected duplicates as Reject / Red**
     - **Mark BEST winners as Pick / Green**
     - **Export `1★–5★` Star Ratings & all 5 Color Labels** (`Red`, `Yellow`, `Green`, `Blue`, `Purple`)
     - **Group duplicate/burst sets** *(groups bursts cleanly in darktable with the `BEST` winner as Group Leader!)*
     - **Export AI Keyword Tags** *(attached cleanly under flat `"GlassBox|..."` tags)*
   - Click **`Export to Catalog`** (this writes `~/.GlassBoxPhoto/catalog_actions.json` safely on disk).
3. **Apply in 1 Click Inside darktable:**
   - Launch **darktable** and stay in **Lighttable** view.
   - Look at the right-hand panel and expand the **`GlassBox Photo`** module.
   - Choose which actions/colors to apply (and optionally check *Auto-select matched images*), then click **`Import Actions from GlassBox Photo`**.
   - Done! All your Rejects (`-1` + Red), Green Picks, grouped burst stacks, and hierarchical AI tags apply instantaneously inside darktable.

> **Alternative Pure-`.xmp` Tip for darktable:** If you rate/reject photos directly with `.xmp` sidecars in Fast-Cull Loupe (`1–5`, `6–9`, `X`) or Knockout Survey (`Save to .xmp`), simply enable **"look for updated xmp files on startup"** in *darktable Preferences → storage → xmp* — darktable will detect and offer to reload your updated `.xmp` ratings automatically!

#### 1-Click "Import to darktable" & XMP Conflict Diff View *(New in v9.15)*

![Library Culling Progress Bar and 2-Column XMP Conflicts Diff Modal](manual_images/35_culling_progress_and_xmp_conflicts_crop.png)

- **1-Click `darktable` Button (Library Toolbar):** Select photos (or leave nothing selected to send your current **`★ Winners`**) and click **`darktable`**. GlassBox syncs their `.xmp` sidecars non-destructively (preserving `darktable:history`), queues `import_paths` in `catalog_actions.json` for `dupfinder_bridge.lua` (`dt.database.import`), and optionally launches darktable directly.
- **2-Column `XMP Conflicts` Diff Modal:** If you edited ratings, color labels, or tags in darktable while GlassBox was closed, click **`XMP Conflicts`** in the Library toolbar to inspect a clear side-by-side diff (**GlassBox DB vs. Disk `.xmp`**) and resolve per file or in bulk (**`Keep GlassBox → Write .xmp`** or **`Reload from .xmp → Update DB`**).

#### Interactive Map GPS Assignment (`Right-Click → Assign GPS Location on Map…`) *(New in v9.15.7)*

![Interactive Map GPS Assignment Modal with Offline City Search](manual_images/36_assign_gps_map_modal_crop.png)

- Ideal for mirrorless cameras without built-in GPS (e.g. Sony A6600 / A7 IV / A6700): select 1 or hundreds of photos, **right-click → `Assign GPS Location on Map…`**, type any city in the **100% offline city search** (powered by `cities_offline.json.gz`) or click/drag directly on the Web-Mercator map to drop a pin, and click **`Save GPS to XMP`**.
- Writes standard Adobe/darktable/Lightroom EXIF-in-XMP GPS tags (`exif:GPSLatitude`, `exif:GPSLongitude`, `exif:GPSVersionID="2.2.0.0"`) atomically without touching `darktable:history`, and updates `library.db` + the **World Map** live (preserved across all future Library Syncs!).
- **Automatic Embedded EXIF GPS Protection:** If a mixed selection includes smartphone `.JPG`/`.HEIC` or GPS-equipped camera RAWs that *already* contain embedded EXIF GPS, GlassBox **refuses to overwrite or clear** their original geotag — instead it preserves the original coordinates, syncs them safely into the `.xmp` sidecar, and notifies you clearly.

#### GPX Track-Log Auto-Geotagging & Multi-Day Merging (`Pin on Map | GPX Track Log`) *(New in v9.16.x)*

![GPX Track-Log Auto-Geotagging & Multi-Day Route Map](manual_images/37_gpx_track_log_geotagging.png)

- Switch to the **`GPX Track Log`** tab inside the GPS Assignment Modal to load or drag-and-drop **one or multiple `.gpx` track files** (Garmin, Komoot, Strava, OsmAnd, GPX 1.0/1.1 — merged chronologically for multi-day trips).
- GlassBox matches your photos' EXIF capture timestamps via O(log N) linear interpolation, renders the track polyline and matched photo dots live on the map, and offers **Timezone Offset (`±14h`)**, **Camera Clock Drift (seconds)**, and **Max Gap** controls.
- Clicking **`Apply GPX to XMP`** writes standard `exif:GPSLatitude`, `exif:GPSLongitude`, and interpolated elevation (`exif:GPSAltitude` / `exif:GPSAltitudeRef`) atomically into `.xmp` sidecars (including `RAW+JPG` companions), while preserving existing embedded camera/smartphone EXIF GPS (`🔒`).
- **1-Click Undo / Redo (`Ctrl+Z` / `Ctrl+Y`):** Every GPX batch run is wrapped in `WriteXmpGpsBatchCommand`, allowing instant byte-exact `.xmp` and `library.db` rollback.

#### Smart HDR, Focus-Stack & Panorama Set Detection & Protection *(New in v9.17.x)*

![Smart HDR, Focus-Stack & Panorama Stack Protection in Library Mode](manual_images/38_hdr_focus_pano_stacks.png)

- In **Library Stacks** (`Stack Similar`), GlassBox automatically analyzes EXIF exposure values, `SubjectDistance`, and panning cadence to recognize **HDR / AEB** brackets (`≥ 0.65 EV` span), **Focus-Stack** sweeps, and **Panorama** sequences.
- Detected sets display high-contrast **`HDR`**, **`Focus Stack`**, or **`Pano`** badges and are **automatically protected** against **`★ Auto-Cull Stacks`** and **`★ Pick Best (Reject Rest)`** so frames needed for merging are never accidentally rejected.
- Expand any protected set and click **`↗ Send Set to DT/LR`** to queue the entire set as a named group and tag (`GlassBox|HDR`, `GlassBox|FocusStack`, `GlassBox|Pano`) for darktable or Lightroom Classic.

#### XMP/IPTC Metadata Templates & Copyright Presets *(New in v9.18.x)*

- Open **Edit XMP Metadata** on any photo or multi-selection to save reusable Copyright & IPTC presets (`dc:creator`, `dc:rights`, `xmpRights:UsageTerms`, default location, and base tags) stored in `~/.GlassBoxPhoto/xmp_templates.json`.
- Templates merge **non-destructively** into `.xmp` sidecars (preserving `darktable:history`, `crs:*`, ratings, labels, and GPS) with full **`Ctrl+Z` / `Ctrl+Y`** Undo/Redo (`WriteXmpTemplateBatchCommand`), and can also be applied automatically during **`💾 Import Card…`** while keeping your SD card 100% read-only.

#### Live Highlight/Shadow Clipping „Blinkies“, Composition Guides & Focus Peaking 2.0 *(New in v9.19.x)*

![Fullscreen Photo Review Loupe with Clipping Blinkies, 3x3 Rule-of-Thirds Grid & RGB Histogram](manual_images/39_loupe_blinkies_grid_overlays.png)

- In **Photo Review Loupe**, **Compare A/B**, and **Library Inspector**, toggle **`Blinkies`** (**`Shift+H`**) to highlight blown highlights in red (`RGB ≥ 253`) and crushed shadows in blue (`RGB ≤ 2`), press **`G`** to cycle vector **Composition Guides** (`3×3` Rule of Thirds → `φ` Golden Ratio → `+` Center Crosshair), or press **`Shift+P`** for **Focus Peaking 2.0** (`Shift+Click` `Peaking` cycles Green / Red / Yellow / Cyan).

---

### Complete Step-by-Step Workflow for **Adobe Lightroom Classic**

#### One-Time Setup (90 Seconds)
1. In GlassBox Photo, open **Settings (`⚙`) → Catalog** and leave the provider on **`Lightroom`**.
2. Set **`XMP Sidecar Naming`** to **`IMG_1234.xmp (Adobe/LR)`**.
3. Click **`Auto-Detect`** (or **`Connect .lrcat…`**) and select your main Lightroom Classic `.lrcat` catalog file. *(Even while Lightroom Classic 13/14 is open and actively editing, GlassBox Photo safely reads live WAL sidecars `.lrcat-wal` + `.lrcat-shm` alongside a read-only snapshot fallback!)*
4. Click **`Install Lightroom Plugin`** (1-Click Installer) in the same Settings card — GlassBox Photo automatically installs `DupFinderPro.lrplugin` directly into `%APPDATA%\Adobe\Lightroom\Modules\DupFinderPro.lrplugin`! *(Or click **`Plugin Folder`** if you prefer to browse manually.)*
5. Open (or restart) **Adobe Lightroom Classic**:
   - Confirm **`GlassBox Photo Bridge`** appears under **File → Plug-in Manager…** (`Ctrl+Alt+Shift+,`) with a green *"Installed and running"* status dot (if you installed manually, click **Add** and select `DupFinderPro.lrplugin`).

#### Daily Culling & Tagging Workflow with Lightroom Classic
1. **Option A — Cull *Before* Importing into Lightroom *(Fastest Shoot Triage!)*:**
   - Copy your SD card onto your SSD, open that folder in GlassBox Photo (**Session Mode** or **Fast-Cull Loupe**), move blurry shots/blinks/duplicates to the **Vault**, and write `1★–5★` / color labels to `.xmp`.
   - Open Lightroom Classic and **Import** the surviving folder — Lightroom reads all your `.xmp` star ratings, color labels, titles, and keywords automatically on import!
2. **Option B — Cull & Deduplicate Photos *Already Inside* Your Lightroom Catalog:**
   - Scan or browse your cataloged folders in GlassBox Photo (notice **`LR`** and **`LR Edited`** badges, automatic protection of `-Enhanced-NR` / `-HDR` / `-Pano` derivatives, and read-only developed previews from `<Catalog> Previews.lrdata`!).
   - **Never delete cataloged files on disk behind Lightroom's back** (which would create `!` missing-file icons in Lightroom). Instead, select duplicates via `Smart Select` and click **`Send to LR`**!
   - Check your desired actions (**Mark selected duplicates as Reject / Red**, **Mark BEST winners as Pick / Green**, **Export `1★–5★` Star Ratings & all 5 Color Labels** `Red`/`Yellow`/`Green`/`Blue`/`Purple`, **Group duplicate/burst sets** into Collection Set `"GlassBox Photo — Review Sets"`, and/or **Export AI Keyword Tags** formatted as `GlassBox Photo > <term>`) and click **`Export to Catalog`**.
   - Switch to **Adobe Lightroom Classic** and click **Library → Plug-in Extras → Import Actions from GlassBox Photo** *(also available under File → Plug-in Extras)*.
   - Lightroom flags every duplicate as **Rejected (`X`)** inside your catalog! Now simply press `Ctrl+Backspace` (*Photo → Delete Rejected Photos…*) inside Lightroom Classic whenever you're ready to remove them cleanly from both catalog and disk.
   - *(If you edited `.xmp` captions or tags directly on already-imported photos, select them in Lightroom Grid and choose **Metadata → Read Metadata from Files**.)*

---

### Read-Only FOSS Ecosystem: **digiKam (`digikam4.db`)**, **RawTherapee (`.pp3`)** & **ART (`.arp`)** *(New in v9.20.x)*

![Settings Catalog Bridge with digiKam, RawTherapee & ART Badges](manual_images/40_foss_ecosystem_digikam_rt_art.png)

GlassBox Photo natively extends its read-only philosophy across the wider FOSS photography ecosystem:

- **digiKam (`digikam4.db`) Read-Only Catalog Bridge:**
  1. Open **Settings (`⚙`) → Catalog** and select **`digiKam`** in the 3-way provider switcher (`Lightroom | darktable | digiKam`).
  2. Click **`Auto-Detect`** (or **`Connect digikam4.db…`**) to attach your `digikam4.db` SQLite database strictly in read-only mode (`mode=ro` + `PRAGMA query_only=ON` — zero writes, zero WAL locks).
  3. GlassBox Photo immediately surfaces your digiKam star ratings (`ImageInformation`), Pick Labels (`Accepted` / `Rejected`), Color Labels (`Red`–`Purple`), user tags, and develop history (`ImageHistory` / `ImageRelations`), and supports **Catalog vs. Disk Audit** (`Dashboard`) to spot untracked disk files or missing catalog entries.
- **RawTherapee (`.pp3`) & ART (`.arp`) Auto-Detected Sidecars (Read-Only):**
  - No setup required — whenever a photo has a matching `.pp3` (RawTherapee) or `.arp` (ART) sidecar (`IMG_1234.ARW.pp3` or `IMG_1234.pp3`), GlassBox Photo automatically reads `Rank`, `ColorLabel`, `InTrash`, `Notes`, and real develop edits (ignoring untouched default profiles) strictly read-only.
  - Developed RawTherapee/ART masters are protected against accidental cleanup in Smart Select & Auto-Cull and reported under `sidecar_editors` in **Catalog vs. Disk Audit**.
- **XMP Sidecar Naming Tip:** Keep **`IMG_1234.JPG.xmp (darktable / digiKam / RT / ART)`** selected for FOSS editors so RAW+JPEG pairs never collide; digiKam also reads **`IMG_1234.xmp (Lightroom / Adobe / digiKam compat)`** if you share folders with Adobe tools.

#### Visual Culling Rule Engine (`Rules…` — Mandatory Dry-Run & 1-Click `Ctrl+Z` Undo) *(New in v9.23.x)*

![Visual Culling Rule Engine Modal with Dry-Run Preview & Undoable Apply](manual_images/41_visual_culling_rule_engine.png)

- Click **`Rules…`** in the Library toolbar to open the declarative **Visual Culling Rule Engine** (100 % safe JSON rules, zero `eval()`).
- Choose one of the **5 built-in starter presets** (*Reject Closed Eyes or Very Blurry*, *Queue 5★ Green Keepers to darktable*, *Mark Smiling Eye-Contact Portraits as Winners*, *Flag Overexposed Unrated Shots*, *Tag Photos Missing GPS Coordinates*) or your own saved rules, configure **`Match ALL / ANY`**, and keep **`Protect Developed Edits`** and **`Protect ★ Winners`** enabled.
- Click **`Dry-Run Preview`** first to inspect the exact matched count, protected skip count, and sample filenames before **`Apply Rule (Undoable)`** unlocks. Every applied rule is 100 % undoable via **`Ctrl+Z` / `Ctrl+Y`**.
- **500k+ Archive Performance & Official Linux AppImage (`v9.21.x – v9.22.x`):** Composite SQLite covering indexes + zero-count keyset pagination keep page turns under `~4 ms` even on 500,000-photo libraries, paired with a low-priority post-ingest WebP thumbnail prewarmer, official Linux x86_64 AppImage builds (`build_appimage.py`), rootless `.desktop`/Dolphin/Nautilus/Thunar integration, and Wayland/X11 WebKitGTK hardening.
- **Calm Single-Row Library Toolbar (`v9.23.4`):** Core actions (`Grid | Map`, `+ Add Folder`, `Sync Library`, `Stack Similar`, `Edited View`, `RAW+JPG`, `Inspector`) stay directly accessible while secondary tools live cleanly inside **`AI & Culling ▾`**, **`Import & Export ▾`**, and **`Catalog ▾`** dropdowns (zero feature loss).

#### Archive Forensics 2.0: Sidecar Diff, Bit-Rot Repair & 3-2-1 Health Report *(New in v9.24.x)*

![Archive Forensics 2.0 — Sidecar Drift Diff, Double-Verified Bit-Rot Repair & 3-2-1 Compliance Report](manual_images/42_archive_forensics_bitrot_repair.png)

![Dashboard → Overview Studio Hub — Priority-Ordered 4-Tab Archive Safety & Audits Hub with Horizontal SPOF Rows & Storage Breakdown](manual_images/58_dashboard_overview_audit_hub.png)

- **Primary vs. Backup Sidecar Drift Diff (`POST /api/backup/sidecar-diff`):** Compares `.xmp`, `.pp3`, `.arp`, `.dop`, and `.cos` sidecars between primary and backup drives strictly read-only via SHA-256 & mtime, spotting `missing_in_backup`, `primary_newer`, `backup_newer`, and `content_mismatch` drift.
- **Guided Double-Verified Bit-Rot Repair (`POST /api/integrity/repair`):** When Integrity Scrub detects a damaged file and a SHA-256-verified healthy backup copy exists on another drive, GlassBox first quarantines the damaged file safely into `~/.GlassBoxPhoto/bitrot_quarantine/`, copies the healthy backup to a temp file, re-hashes to double-verify, and swaps atomically via `os.replace()` — keeping the backup source 100 % read-only.
- **Exportable Archive Health & 3-2-1 Compliance Report (`POST /api/backup/health-report`):** Exports a self-contained, offline, `@media print`-ready HTML/PDF compliance report combining Integrity Scrub stats, 3-2-1 drive redundancy, Sidecar Drift summary, and Top-100 Single-Point-of-Failure files.

#### Multi-Language UI (`EN / DE / FR`), Grouped Context Menu & Session Compare A/B *(New in v9.25.x)*

![Multi-Language Interface (EN/DE/FR), Single-Row Toolbar & Grouped Right-Click Context Menu](manual_images/43_multilang_grouped_context_menu.png)

- **Live Interface Language (`Settings → General`):** Switch instantly between **English (`EN`)**, **Deutsch (`DE`)**, and **Français (`FR`)** with zero rebuilds, automatic English fallback, and `localStorage` persistence across Topbar, Session Mode, Library Mode, and the Context Menu.
- **Clean Grouped Right-Click Context Menu:** Reorganized from a long flat list into 3 clear sections (**View & Cull**, **Metadata & GPS**, **Tools & File**) with 2 compact submenus (**`AI & Analysis ▸`** and **`File & Organize ▸`**) featuring automatic viewport `flip-left` and `flip-up` positioning.

![Session Inspector Wrapped Toolbar & Fullscreen A/B Wipe Compare Overlay](manual_images/44_session_inspector_compare_ab.png)

- **Session Inspector & Direct A/B Compare:** The Session Inspector zoom & overlay toolbar wraps cleanly on narrower panes (zero right-edge clipping on `OCR`, `XMP`, `\ Raw`, `Eye 1:1`), checking **2 photos** in Session loads them **automatically** into the right-hand **A/B Wipe** Inspector (or press **`C`** / click **`Compare Grid (N)`** for 3+ photos), and **`✕ Clear`** / **`Esc`** clears Session selection in 1 click.
- **Unified Viewer Switcher (`Loupe | Compare A/B | Survey Grid`) & Studio Gray Theme (`v9.26.x`):** Switch seamlessly inside Smart Review and Knockout Survey without closing menus — GlassBox remembers whether you prefer `Compare A/B` or `Survey Grid` for future right-clicks. In Library Grid, the active Inspector card now stands out with a distinct **Amber focus ring** even among blue-selected cards. Click the top-right theme button to cycle **`Dark → Studio Gray → Light`** (with a color-neutral Studio Gray culling theme).

![Unified Viewer Mode Switcher (Loupe | Compare A/B | Survey Grid) & Studio Gray Theme](manual_images/46_unified_viewer_studio_gray_theme.png)

#### Local Client & Family Proofing Portal (Zero-Cloud LAN & Offline HTML Export) *(New in v9.26.x)*

![Local Client & Family Proofing Portal — Read-Only LAN Gallery, Favorites, Star Votes & Offline Export](manual_images/45_proofing_portal_client_gallery.png)

![Client Proofing (LAN) 2.0 — Desktop Vote Review Panel with Clickable Thumbnails, Accept/Reject & Selective XMP Sync](manual_images/57_client_proofing_vote_review_xmp.png)

- **Strictly Isolated Read-Only Sessions (`/api/proofing/sessions` → `/proofing/<token>`):** Share a curated album or photo selection locally over Wi-Fi/LAN with family or clients via a 128-bit tokenized link + offline QR SVG — with optional **PBKDF2-protected PIN** (`HttpOnly; SameSite=Strict`), automatic expiration (`0.25h–72h`), and 1-click session revocation (`410 Gone`).
- **Interactive Mobile-Grade Client Gallery & Selective Vote Review (`v9.26.1` → `v9.31.6`):** Open **`Client Proofing (LAN)`** from **`Import & Export ▾`**, the **`Export`** modal, or a World Map **Trip Chapter** (all trip photos, auto-started LAN Wi-Fi QR code). Reviewers browse in a responsive 3-column grid + full-screen Touch Loupe with **`♥` Favorites**, **`1–5★` Star Votes**, reviewer name, and notes. On Desktop, click **`Refresh Votes`** to review every vote with **clickable `52×52` thumbnails** (`512px` inline zoom) and per-photo **`✓ Accept` / `✕ Reject`** (+ **`Accept All` / `Reject All`**), then click **`Sync Accepted → .xmp`** to write only approved votes (`Green` color label + `GlassBox|Proofing|Favorite` tag + `xmp:Rating` + `dc:description`) with instant live Library refresh!
- **100% Offline Proofing HTML Package & JSON Feedback Import (`v9.26.2`):** Export a single self-contained offline HTML file (`POST /api/proofing/sessions/{token}/export-offline`) with embedded previews and zero host paths so remote family/clients can send back a `proofing_feedback_*.json` file for allowlist-validated import (`POST /api/proofing/sessions/{token}/import-feedback`).

#### Optical Lab 2.0: Lens Sharpness Curve, 3×3 AF Hit-Rate Heatmap & Focal Advisor *(New in v9.27.x)*

![Optical Lab 2.0 — Outlier-Trimmed Lens Sharpness Curve, 3×3 AF Hit-Rate Heatmap & Focal-Length Advisor](manual_images/47_optical_lab_v2_charts_heatmap.png)

![Dashboard → Gear & Storage Studio Redesign — Accent KPI Cards, Storage Charts, Top People, Camera Bodies & Sortable Lens Performance](manual_images/56_gear_storage_studio_redesign.png)

- **Outlier-Trimmed Lens Sharpness Curve (`GET /api/library/optical-lab-v2`):** Snaps EXIF apertures to standard 1/3-stops (`f/1.0`–`f/22`), trims extreme shake outliers (`10%` trimmed mean), and automatically highlights each lens's real-world **Sweet-Spot Aperture** (`Sweet Spot: f/4 · S:...`) alongside median, P75, and `★` keeper rates.
- **3×3 Center vs. Mid vs. Edge AF Hit-Rate Heatmap:** Correlates active camera AF points (`backend/af_points.py`, 8 camera brands) with per-photo sharpness into a color-coded 3×3 frame grid, plus a 7-range **Focal-Length Usage Advisor** (`<24mm` to `200mm+`) and a revision-keyed SQLite aggregation cache (`< 1 ms` repeat Dashboard loads).

#### Privacy-Safe Web / Social Batch Export *(New in v9.28.0)*

![Privacy-Safe Web / Social Batch Export — sRGB JPEG/WebP/AVIF with EXIF, GPS & Serial Number Stripping](manual_images/48_privacy_safe_web_export.png)

- **Safe Online Sharing Without Touching Originals (`POST /api/export/privacy-batch`):** Export selected winners to **JPEG**, **WebP**, or **AVIF** with automatic **sRGB ICC color-space conversion**, configurable max long edge (`2048 px`, `3840 px`, or full-res), quality slider, and `dry_run` preview.
- **Automatic GPS, Serial Number & MakerNote Stripping:** Removes `GPSInfo` (home/private coordinates), `CameraOwnerName`, `BodySerialNumber`, `LensSerialNumber`, and MakerNotes while optionally embedding only a clean ASCII copyright notice — original files remain **100% read-only and byte-identical**.

#### Print DPI & Aspect-Ratio Crop Checker + Toggleable Watermark & Export Presets *(New in v9.28.1 – v9.28.2)*

![Print DPI & Aspect-Ratio Crop Checker with 3mm Safe-Bleed Guides & Proofing Favorites Check](manual_images/49_print_dpi_crop_checker.png)

- **Print DPI & Aspect-Ratio Crop Checker (`GET /api/export/print-presets`, `POST /api/export/print-check`):** 9 real-world print presets (`10×15`, `13×18`, `20×30`, `30×45`, `A4`, `A3`, `A2`, `Square 20×20`, `Photobook Spread 40×20`) + custom `cm` sizes. Auto-matches landscape/portrait orientation, computes exact effective DPI (including 3 mm bleed), crop-loss %, normalized crop/safe-bleed boxes, and sharpness/low-res warnings — directly usable on **Proofing `♥ Favorites`** via `proofing_token` (plus 1-click `POST /api/proofing/sessions/{token}/export-favorites`).

![Batch Export Presets & Toggleable Subtle Watermark (ON / OFF)](manual_images/50_watermark_and_export_presets.png)

- **Toggleable Subtle Watermark & 4 Export Preset Profiles (`GET /api/export/presets`):** Off by default (`watermark_enabled: false`) and freely toggleable on/off per export with configurable text, corner/center position, and opacity (`0.1–0.95`). Includes 4 reusable presets: `web_2048_no_gps`, `web_webp_compact`, `client_preview_watermark`, and `print_full_srgb`.
- **Unified 3-Tab `Export` Modal & Live Print DPI Preview (`v9.29.2`):** Open **`Import & Export ▾ → Export Photos & Galleries…`** (or Right-Click → **`Export Photos & Galleries…`**) to switch cleanly between **`Photo Files (Web / Print)`** (with live visual trim & 3 mm safe-bleed crop preview and flicker-free `◀ / ▶` photo stepping), **`Offline Web Gallery (.html)`**, and **`Print Contact Sheet (A4)`**.

#### Automatic Trip Chapters, Map Route Polyline & Offline Travel Story Exporter *(New in v9.29.0 – v9.29.2)*

![World Map with Automatic Trip Chapters, Dashed Amber Route Polyline & Numbered Day Markers](manual_images/51_trip_chapters_map_route.png)

- **Spatio-Temporal Trip & Day-Chapter Detection (`GET /api/library/trips`):** Automatically groups timestamped & geotagged shoots into logical multi-day **Trips** and chronological **Day Chapters** with ordered stop labels (e.g., `Day 1 · Zürich → Lucerne · 31 photos`), recognized people summary, great-circle distance (`km`), and ranked daily highlight strips (`★ Winner` > `xmp_rating` > `aesthetic_score` > `quality_score`).
- **Seamless Trip ↔ Grid Navigation (`v9.31.6`):** Click **`Show in Grid`** (entire trip) or **`Grid ↗`** (single day) inside the Trips drawer — or simply toggle to **`Grid`** while a trip is selected — to filter the Library Grid (including Stack Mode) to that exact trip, flip anytime with **`Show Trip Only ↔ Show All`**, and click **`← Back to Map`** to return straight to that Trip on the map.
- **Interactive World Map Route Polyline & Faster Tile Caching:** Click **`Trips`** in the World Map toolbar to draw a dashed amber **Route Polyline** and numbered Day Markers (`D1`, `D2`, …) directly on the Web-Mercator map (works across Offline Vector and Street Map layers). Street Map tiles now use a **256-tile RAM LRU**, persistent **HTTP/HTTPS keep-alive connection pooling**, concurrent in-flight deduplication, asynchronous cache pruning, and smooth non-blanking zoom transitions.

![Self-Contained 100% Offline HTML Travel Story with Embedded Vector Route Map & Day Chapters](manual_images/52_offline_travel_story_html.png)

- **1-Click Offline Travel Story Exporter (`POST /api/library/trips/preview-story`, `POST /api/library/trips/export-story`):** Click **`Export Story`** in the World Map `Trips` drawer to open the live **Travel Story Preview** modal (editable title, image size, highlights per day, and embedded offline SVG vector map with real country borders & coordinates), then export a single 100% self-contained offline `.html` travel journal.

![Travel Story Preview Modal — Editable Title, Live Offline SVG Country-Border Map & Day-by-Day Highlights](manual_images/54_travel_story_preview_modal.png)

#### Headless Automation CLI (`glassbox_cli.py`), Local Hooks & Stable `/api/v1` API *(New in v9.30.0 – v9.31.6)*

![Headless Automation CLI (glassbox_cli.py) — NAS / Linux Cron Status, Integrity Scrub, 3-2-1 Backup Audit & Local Hooks](manual_images/53_headless_cli_automation.png)

- **Headless CLI for NAS, Linux Cron & Systemd (`glassbox_cli.py`):** Run GlassBox Photo completely headless with zero GUI imports, `--json` output, and clean automation exit codes (`0` = clean, `1` = error, `2` = audit findings):
  - `python glassbox_cli.py status --json`
  - `python glassbox_cli.py sync [--root /mnt/photos]`
  - `python glassbox_cli.py scrub --limit 1000` *(exits `2` on bit-rot/missing files)*
  - `python glassbox_cli.py backup-audit --target /mnt/nas_backup` *(exits `2` on unprotected files)*
  - `python glassbox_cli.py xmp-conflicts` · `gpx-tag --gpx track.gpx --folder ... [--apply]` · `export --output ... --preset web_2048_no_gps <files...>` · `trips --export-story <trip_id>`
- **Opt-In Local Hooks & Stable `/api/v1` Contract (`GET /api/v1/schema/meta`, `/api/v1/hooks`):** Trigger strictly local loopback webhooks (`127.0.0.1`/`localhost`, remote SSRF & proxy leakage blocked) or verified local scripts (`shell=False`) on lifecycle events (`library.sync.completed`, `export.completed`, `proofing.synced`, `scrub.completed`, `trip.exported`).

#### Connected Synergies & Automatic Pre-Upgrade Safety *(New in v9.30.3 – v9.31.6)*

![Connected Trip Chapters Drawer — 1-Click Photobook, Proofing Portal with Offline SVG QR Code, + GPS/GPX & Video Clips](manual_images/55_synergy_suite_trips_qr_ingest.png)

- **Trip Chapters → 1-Click `Photobook`, `Proofing` (+ Offline SVG `QR` Code) & `+ GPS / GPX` (`v9.30.3`, `v9.30.4`, `v9.30.12`, `v9.31.6`):** Directly inside the World Map `Trips` drawer, send any trip's highlights to the **Photobook Builder**, create a read-only **LAN Proofing Portal** with an instant scannable **Offline SVG QR Code** (`GET /api/proofing/sessions/{token}/qr.svg`), or click **`+ GPS / GPX`** to geotag an entire shoot on the map or from a `.gpx` track. Trips now also include timestamped **video clips** (`video_count`) and blend your trained **Personal Taste (`taste_score`)** into daily highlight ranking (`v9.30.9`).
- **Nightly Headless Pipeline (`v9.30.5`):** Run `python glassbox_cli.py nightly` to execute **Sync → Integrity Scrub → 3-2-1 Backup Audit** in one unattended pass, dispatching `library.sync.completed` & `scrub.completed` local hooks automatically (`exit 0` clean, `exit 2` findings).
- **Culling Rules × Privacy Export, Offline OCR & SD-Card Ingest (`v9.30.6`, `v9.30.10`, `v9.30.11`):**
  - New `export_preset` rule action + starter preset **`Auto-Export 5★ Winners (Web 2048px No-GPS)`** (with `is_winner` condition).
  - New `has_ocr_text` & `ocr_text` rule fields + **`Tag Scanned Documents & Receipts (OCR)`** preset, plus `{ocr}` / `{text}` filename tokens in **Batch Rename**.
  - Optional **`Auto-Run Culling Rule After Import`** dropdown inside **`Import Card…`** (`Ctrl+Z` undoable).
- **Optical Lab 2.0 Interactive Library Filter (`v9.30.7`):** Click the **`Sweet Spot`** badge or any aperture point on the Sharpness Curve to jump straight into the Library filtered to that lens.
- **Automatic Pre-Upgrade Snapshots (`v9.30.8`):** Before any version update touches SQLite schemas (`library.db`, `people.db`), GlassBox Photo automatically saves a compact atomic ZIP backup of your databases, settings, culling rules, hooks, and Vault manifest into **`~/.GlassBoxPhoto/upgrade_backups/`** (rotates automatically, keeping the latest 5 snapshots; inspectable via `GET /api/system/upgrade-backups`).

---

### Read-Only Edited Previews & Catalog vs. Disk Audit

- **Seeing Your Crop & Color Grades (`Show edited catalog previews`):** Checked by default in `Settings → Catalog` (and toggleable anytime via **`Edited View`** in the Library toolbar). GlassBox Photo reads darktable's `mipmaps-*.d` cache and Lightroom Classic's `<Catalog> Previews.lrdata` (`.lrprev` containers + read-only `previews.db`) with zero external processes.
- **Library Catalog Facet Chips & Catalog vs. Disk Audit:** While a catalog is connected, use the Library sidebar's 1-click **`In Catalog`**, **`Untracked`**, **`Catalog Edited`**, and **`Catalog Rejected`** chips to filter your archive live — or open the **`Dashboard`** tab anytime to run **Catalog vs. Disk Audit** (with automatic Library-root fallback) to spot **untracked files sitting on disk** that you forgot to import into Lightroom/darktable, as well as **missing catalog references** pointing to moved drives!

---

## 7. Phone & Tablet Pairing — Offline-QR Mobile Companion

> **🎯 Chapter Goal:** Cull, star-rate, color-label, or transfer photos from your phone or tablet over your local Wi-Fi with zero cloud accounts.
> **🪜 Simple Quick Guide:** (1) Click **Phone / Tablet** in the top bar → (2) Start the local Wi-Fi server and scan the offline QR code with your phone camera → (3) Swipe right (`★ Winner`) or left (`✕ Reject`), pinch-to-zoom `1×–4×`, or tap **Upload** to send phone photos directly into your PC archive.

Want to lean back on the couch with your iPad or phone to swipe through today's shoot (`★ Winner` / `✕ Reject`), grab 5 full-resolution winners straight onto your phone for family sharing, or beam new phone photos onto your PC over Wi-Fi without hunting for USB cables or paying for cloud storage?

Click the **`📱` Smartphone Icon** in the top-right header bar (or press `Ctrl+K` → *Pair Phone / Tablet via Offline QR Code…*):

![Phone & Tablet Offline-QR Pairing Modal](manual_images/27_mobile_qr_pairing_modal_crop.png)

### How Safe-Scope Security Protects Your PC

- **100% Off by Default:** Your main GlassBox Photo desktop server *always* stays locked strictly to `127.0.0.1` (unreachable from outside your PC). The temporary LAN companion server runs **only** while you explicitly turn it on, and shuts down automatically the moment you click **`Stop Server`**, **`Disconnect All`**, or close GlassBox Photo.
- **Strict Safe-Scope (Zero Delete Access):** Even an authenticated phone on your Wi-Fi has **zero access** to delete, trash, vault, rename, or change PC settings. Mobile devices can only browse previews, toggle non-destructive culling marks/ratings, download copies, and upload new photos into your chosen import folder.
- **One-Time 10-Minute Token:** The QR code is rendered **100% offline as an SVG** on your PC (zero internet QR generator APIs!). The moment your phone scans it, the 10-minute one-time token is consumed, exchanged for a 256-bit `HttpOnly; SameSite=Strict` session cookie, and stripped out of the browser URL bar.

> **Beginner Tip — Two Normal Prompts You'll See on First Pairing:**
> 1. **Windows Firewall Prompt:** The first time you click **`Start LAN Pairing`**, Windows Defender Firewall may ask permission for GlassBox Photo on **Private networks** (your home Wi-Fi). Make sure **Private networks** is checked (leave *Public networks* unchecked for café/airport safety!) and click **Allow**.
> 2. **Why Your Phone Browser Says *"Not Secure"* on `http://192.168.x.x`:** Just like logging into your home Wi-Fi router (`192.168.1.1`) or network printer, public SSL authorities cannot issue HTTPS certificates for private local home IP addresses. On your password-protected home Wi-Fi (WPA2/WPA3), all wireless traffic is already encrypted at the Wi-Fi radio layer and gated by your 256-bit pairing cookie. Only use LAN pairing on trusted private networks.

---

### Step-by-Step Phone / Tablet Pairing & Couch-Culling

1. Make sure your Windows PC and your iPhone, iPad, or Android device are connected to the **same home Wi-Fi / LAN network**.
2. Click **`📱`** in the top header bar:
   - Verify your Wi-Fi / Ethernet LAN adapter is selected at the top (GlassBox Photo pre-selects your active private LAN IP automatically).
   - *(Optional)* Under **Phone → PC Wi-Fi Import Folder**, click **`Choose…`** to pick where phone uploads should land on your PC (e.g., `D:\Photos\Phone_Imports`).
   - Click **`Start LAN Pairing`**.
3. Open the built-in **Camera app** on your iPhone, iPad, or Android phone and point it at the QR code on your monitor, then tap the link banner.
4. **Pro Tip — Install as a Fullscreen Home-Screen App (PWA):**
   - **iPhone / iPad (Safari):** Tap the **Share** icon → **Add to Home Screen**.
   - **Android (Chrome):** Tap the **`⋮` Menu** → **Add to Home screen** / **Install app**.

### Everything You Can Do from Your Phone or Tablet (`/mobile` — Companion 2.0)

- **Rich Scopes, Smart Albums & Instant Filters:** Switch anytime between **`All`** (your entire Library), **`Session (N)`** (active PC scan), **`★ Winners`**, **`✕ Rejects`**, **`Unmarked`** *(native SQL pagination — never starved by newer marked photos!)*, and all **Manual & Smart Albums** (marked with an **`⚡`** badge). Narrow down further with the **Search bar (`q`)**, **`1★–5★` minimum star filter**, and **Color Label filter**!
- **Touch Companion 2.0 Loupe (Pinch-to-Zoom, Undo, Tablet Keyboard & `0-ms` Desktop Live-SSE):**
  Tap any thumbnail to open a crisp PC-rendered preview (backed by the shared RAM preview LRU + `ETag`/`304` browser caching, including darktable/Lightroom edited previews!):
  - **2-Finger Pinch-to-Zoom (`1×–4×`) + Pan & Double-Tap `2.5×` Focus Check:** Zoom right into eyes to judge sharpness (horizontal swipes are automatically suppressed while zoomed in!).
  - **Swipe Right** → Crowns the photo **`★ Winner`** — and syncs in **`0 ms`** live to your open PC desktop Library via Server-Sent Events (`mobile_activity`)!
  - **Swipe Left** → Marks **`✕ Reject`**.
  - **1-Tap `↶ Undo` Stack (30 Actions):** Accidentally swiped left on a keeper? Tap **`↶ Undo`** to revert your last Winner, Reject, Star, or Color Label action immediately.
  - **Tap `1★`–`5★` & Color Dots (`Red`–`Purple`):** Writes non-destructive `.xmp` sidecar star ratings and color labels directly on your PC.
  - **iPad / Tablet Pro Layout (`>= 768px`) & Hardware Keyboard Shortcuts:** On tablets with a keyboard, cull at desktop speed using **`P`** (Winner), **`X`** (Reject), **`U`** (Unflag), **`0–5`** (Stars), **`6–9`** (Color Labels), **`Z`** (`2.5×` Focus Zoom), **`←`/`→`** (Navigate), and **`Esc`** (Close Loupe).
- **PC → Phone Download (Single Original or Streamed ZIP):**
  Tap **`⬇ Save`** inside the loupe to save a single full-resolution photo straight to your phone's Camera Roll / Files, or tap **`Select`** → **`⬇ ZIP`** in the mobile header to download an entire Album, active Session, or all your **`★ Winners`** as a streamed `.zip`!
- **Phone → PC Wi-Fi Import with Instant `xxHash64` Deduplication & Bit-Rot Baseline (`⬆ Upload`):**
  Tap **`⬆ Upload`** on your phone and pick as many photos or videos from your camera roll as you want:
  - Files stream straight onto your PC disk over fast local Wi-Fi.
  - As each file streams in, GlassBox Photo computes an on-the-fly **`xxHash64` checksum** and compares it against *both* your destination folder and your entire `library.db` — so **any photo you already imported weeks ago is automatically skipped** (even if iOS/Android renamed the file!).
  - Newly uploaded photos are **automatically indexed into Library Mode** with full EXIF metadata and a pre-seeded **`xxHash64` Bit-Rot / 3-2-1 backup baseline** right away!

---

## 8. Dashboard, Optical Lab, Archive Integrity Scrub (Bit-Rot Watch) & 3-2-1 Backup Auditor

> **🎯 Chapter Goal:** Understand your storage usage, discover each lens's sharpest sweet-spot aperture, detect silent file corruption (bit-rot), and verify true 3-2-1 multi-drive backup redundancy.
> **🪜 Simple Quick Guide:** (1) Open **Dashboard → Gear & Storage** to inspect Storage, Top People, Camera Bodies, Lens Performance, and **Optical Lab 2.0** (click any row/dot to filter your Library) → (2) Switch to **Overview** and run **Integrity Scrub** to baseline SHA-256/xxHash64 checksums → (3) Run **3-2-1 Backup Audit** and use **Sync Missing** or **Bit-Rot Repair** if needed.

Click **`Dashboard`** in the top header bar from either **Session Mode** or **Library Mode** to unlock deep visual analytics, real-world lens testing, silent file-corruption checks, and multi-drive backup auditing.

---

### 1. Dashboard → Overview: Storage Breakdown & Archive Health

![Dashboard — Overview, Storage Breakdown & Archive Health](manual_images/32_dashboard_overview_top_full.png)

- **`[ Current Scan ] | [ Full Library Archive ]` Toggle:** When opened from Library Mode, Overview automatically shows your **Full Library Archive**; when opened from Session Mode, you can inspect your active duplicate scan (including **Reclaimable Space** and **Cloned Folders**) or flip to your full Library in 1 click.
- **Interactive Click-to-Filter Storage Charts:** Every bar under **Archive Space by Folder** and **Space by File Type** (`.ARW`, `.CR3`, `.JPG`, `.MP4`, `.HEIC`…) is clickable — click `.MP4` or a bulky folder bar to jump straight into the filtered photo/video grid!
- **Archive Health Banner:** Gives you an instant green/amber health readout of `0-byte` truncated files and any `suspected_bitrot` alerts across your collection, right alongside your **Catalog vs. Disk Audit** summary.

---

### 2. Dashboard → Gear & Storage: The Optical Lab

Click the **`Gear & Storage`** sub-tab inside Dashboard (and switch between **`Current Session`** or **`Full Library`**, clicking **`↻ Refresh`** anytime to recalculate after new shoots):

![Dashboard — Gear & Storage and Optical Lab](manual_images/31_dashboard_optical_lab_full.png)

Most photographers buy lenses based on laboratory brick-wall test charts — **Optical Lab** analyzes *your own real-world photographs* using ultra-fast EXIF header telemetry and cached sharpness/FFT measurements:

1. **Camera & Lens Keeper Table + Focal-Length / Aperture Histograms:** Shows shot count, median sharpness, blur rate, blink rate, and keeper rate for every camera body and lens you own (click any camera or lens row to filter your photos to that exact gear!).
2. **Aperture Sweet-Spot Curve (Per Lens):** Plots real-world sharpness across `f/1.4`, `f/2.8`, `f/4`, `f/5.6`, `f/8`, `f/11+` for each lens so you can see empirically where softness at wide-open aperture clears up and where diffraction starts softening `f/16`.
3. **Personal Hand-Held Shutter Limit:** Measures your *actual* blur percentage at different shutter speeds against the classic reciprocal rule (`1 / focal_length`) — revealing whether your steady hands + IBIS let you shoot cleanly down to `1/15s` at `50mm`, or whether fast kids/pets require `1/250s+`.
4. **2D-FFT Motion Blur vs. Missed Focus Diagnosis:**
   Not sure *why* your discarded shots were blurry? GlassBox Photo runs a directional **2D Fast Fourier Transform (2D-FFT)** classifier on soft images to separate:
   - **Motion Blur (Camera Shake / Subject Motion):** Directional streak energy → *Fix by raising shutter speed or Auto-ISO minimum shutter.*
   - **Defocus (Missed Autofocus):** Uniform isotropic blur → *Fix by using Eye-AF, checking AF micro-adjustment, or stopping down aperture.*

---

### 3. Archive Integrity & Bit-Rot Watch (Guarding Against Silent File Corruption)

Scroll down in **Dashboard → Overview** to the forensics cards (or press `Ctrl+K` → *Run Archive Integrity & Bit-Rot Scrub*):

![Dashboard — Archive Integrity Bit-Rot Watch & 3-2-1 Backup Auditor](manual_images/33_dashboard_bitrot_and_321_backup_full.png)

#### What Is "Bit-Rot" (in Plain English)?
Over years of sitting on aging USB hard drives, cheap SSDs left unpowered in a drawer, or faulty RAM/cables during drive copies, microscopic magnetic or flash-cell charge decay can silently flip bytes inside an old RAW or JPEG file. Because the file's **size** and **last-modified date** stay completely unchanged, Windows Explorer and ordinary backup tools think the file is healthy — and may even overwrite your good backup copy with the corrupted file!

#### Step-by-Step Bit-Rot Protection Routine
1. **Build Your Initial Health Baseline (First Run):**
   Plug in your Library drives and click **`Run Integrity Scrub`**. GlassBox Photo reads every online photo in smooth 256-KB streaming chunks (supporting Windows Long Paths `\\?\` and cancellable anytime from the top Header Job Pill) and records a fast **`xxHash64` fingerprint** in `library.db` + `hash_cache.db`.
2. **Baseline New Shoots Fast (`Unchecked` Button):**
   After importing a new shoot next week, click **`Unchecked`** — it fingerprints *only* brand-new photos that don't have a baseline yet (finishing in seconds even on huge NAS archives).
3. **Seasonal Health Check (`Run Integrity Scrub`):**
   Every few months (or before retiring/cloning an old hard drive), click **`Run Integrity Scrub`** to re-verify your archive against stored baselines:

| Status Reported | What It Means | What You Should Do |
| :--- | :--- | :--- |
| **`Verified OK`** *(Green)* | Every single byte on disk matches its original `xxHash64` baseline. | Nothing — your files are 100% healthy! |
| **`Suspected Bit-Rot`** *(Red Critical)* | **Silent corruption caught!** The file's bytes changed even though its file size and modified timestamp stayed identical. | Click **`Open Folder`** on the flagged row and **restore that photo from your backup drive** *before* running your next backup sync! |
| **`0-Byte` / `Unreadable`** *(Red/Amber)* | A power loss, bad cable, or dying sector truncated the file to `0 B` or triggered a disk read error. | Restore from backup and check the drive's SMART health. |
| **`Modified`** *(Blue Info)* | Normal intentional edit where file size or modified date legitimately changed (e.g., rotating a JPEG externally). | Normal — baseline updates cleanly once verified. |

- Click **Export CSV / JSON** anytime to save a full timestamped audit report into `exports/`.

---

### 4. Offline 3-2-1 Backup & Redundancy Auditor

Right next to Bit-Rot Watch sits the **Offline 3-2-1 Backup & Redundancy Auditor** (`Ctrl+K` → *Run 3-2-1 Backup & Redundancy Audit*).

#### How It Knows Whether Your Best Photos Really Exist on 2+ Separate Physical Drives
Copying a photo into two different folders on the *same* `D:\` hard drive is **not** a real backup — if `D:\` fails, both copies vanish together (**Single Point of Failure / SPOF**).

GlassBox Photo reads each drive's hardware **Windows Volume Serial (`volume_serial`)** and compares verified content hashes (`xxHash64`) across drives:
- Even when your external backup USB drive is **unplugged and sitting safely in a drawer (`is_offline = 1`)**, GlassBox Photo remembers every verified hash on that drive's `volume_serial`!
- Any copy flagged as `suspected_bitrot`, `zero_byte`, or `unreadable` is **automatically excluded** so a damaged backup copy never gives you a false sense of security.

#### Step-by-Step 3-2-1 Backup Workflow
1. Add both your main photo drive (e.g., `D:\Photos`) and your external backup drive (e.g., `F:\PhotoBackup`) to **Library Mode** once, click **`Sync Library`**, and run **`Unchecked`** in Bit-Rot Watch so both drives have `xxHash64` fingerprints. *(Afterward, you can unplug `F:\` whenever you're not backing up!)*
2. In **3-2-1 Backup & Redundancy Auditor**, pick the scope you want to audit:
   - **`Important (4★ / Winners / Picks)` *(Recommended Default)*:** Checks every `4★–5★` photo, `★ Winner`, Manual Album photo, and connected Lightroom/darktable Pick.
   - **`★ Winners`:** Checks exclusively your crowned survey/culling winners.
   - **`All Photos`:** Audits every single photo across your entire Library.
3. Review the health bar: green shows **`Protected (2+ Drives)`**; amber/red highlights **`Single-Drive Risk (SPOF)`** photos that currently live on only one physical drive.
4. **Fix Missing Backups in 1 Click (`Sync Missing to Backup Drive…`):**
   Plug in your external backup drive, click **`Sync Missing to Backup Drive…`**, and choose a folder on that second drive. GlassBox Photo copies *only* the unbacked-up SPOF files (along with their `.xmp`/sidecar files!), registers the backup root in your Library automatically, supports **`Ctrl+Z` Undo**, and updates your health bar straight to **`Protected (2+ Drives)`**!

---

## 9. Post-Culling Tools: XMP Editor, Auto-Tagging, Batch Rename, Photobook & HTML Gallery / Print

> **🎯 Chapter Goal:** Polish metadata, rename files safely, and deliver finished outputs — from offline HTML galleries and A4 contact sheets to 300 DPI photobooks.
> **🪜 Simple Quick Guide:** Select your keeper photos in Library or Session, then right-click (or open **`Import & Export ▾`**) to run **Edit XMP Metadata & Templates (`T`)**, **Auto-Tag**, **Batch Rename** (with live preview & `Ctrl+Z` undo), **Photobook Builder**, or **Export Photos & Galleries…** (Photo Files / Offline HTML / Contact Sheet / Client Proofing).

Once you have picked your best photos, GlassBox Photo helps you tag, caption, rename, sequence for print, and share them — 100% offline and non-destructively.

---

### 1. Non-Destructive Edit XMP Metadata Modal (`XMP` / `T`)

Right-click any photo (or multi-selection of photos!) → **`Edit XMP Metadata…`**, click **`XMP`** in the Inspector, or press **`T`** inside Fast-Cull Loupe / Pop-Out Inspector Pro:

![Non-Destructive Edit XMP Metadata Modal](manual_images/28_xmp_metadata_editor_crop.png)

- **Fields You Can Edit:**
  - **Star Rating:** `Reject` (`-1`), `0☆` (clear), or `1★`–`5★`.
  - **Color Label:** `None`, `Red`, `Yellow`, `Green`, `Blue`, `Purple`.
  - **Title** (`dc:title`), **Location (IPTC)** (`Iptc4xmpCore:Location`), and **Description / Caption** (`dc:description`).
  - **Interactive Tags & AI Keywords (`dc:subject` & `lr:hierarchicalSubject`):**
    - AI-generated hierarchical tags (`dupfinder|...`) appear as **green chips**; manual tags appear as standard chips.
    - **Click any chip's text** to rename it inline, click **`×`** to remove it, or type comma-separated tags (e.g., `sunset, portrait, Alps`) and press `Enter` / **`+ Add`**.
    - **Smart Multi-Photo Batch Safety:** When you open the XMP Editor with **2 or more photos selected**, GlassBox Photo applies *only* the specific tags you add/remove and the fields you actually modify — so each photo keeps its own unique existing title and individual tags intact!
- Click **`Auto-Tag…`** at the bottom-left of the dialog to jump straight into AI Auto-Tagging, or click **`Save to .xmp`** (atomic, XXE-safe sidecar write, preserving all Lightroom/darktable develop settings, with byte-exact **`Ctrl+Z` Undo**).

---

### 2. Zero-Clutter AI Auto-Tagging & Offline GeoNames Reverse-Geocoding

Click **`Auto-Tag`** in the Session toolbar, **`AI Tag`** in the Library Inspector, or right-click selected photos → **`Auto-Tag…`**:
1. **Nothing Is Written Behind Your Back:** GlassBox Photo analyzes your photos locally and shows a clean **Review & Approve** checklist per photo. You can toggle individual tag chips on/off or type custom comma-separated tags in `+ Custom tag…` (automatically committed when you click **`Apply Selected Tags`**).
2. **Zero Tag-Spam Guarantee:** Combines a curated 380-term CLIP / SigLIP 2 photography vocabulary (with strict confidence thresholds and per-category caps — configurable under **Settings → Catalog → Zero-Clutter Auto-Tagging** in **English `EN`** or **Deutsch `DE`**, default max `5` tags/photo) with **zero-hallucination deterministic facts**:
   - **Named People:** `dupfinder|person|<Name>` from People Manager.
   - **100% Offline GPS City & Country Lookup:** Uses a bundled **34,269-city GeoNames** spatial index (`dupfinder|place|<Country>|<City>`) to reverse-geocode GPS coordinates with zero internet calls!
   - **EXIF Optics & Portrait Traits:** `wide-angle`, `telephoto`, `long-exposure`, `black-and-white`, `smiling`, `group-portrait`, and optional season tags.

---

### 3. Template Batch Rename Modal (`Batch Rename…`)

Tired of camera filenames like `DSC04819.ARW` and `IMG_0042.JPG` colliding across cameras? Select photos in **Library Mode** and click **`Batch Rename…`** in the toolbar (or press `Ctrl+K` → *Batch Rename…*):

![Template Batch Rename Modal](manual_images/29_batch_rename_modal_crop.png)

- **Easy Metadata Tokens:** Combine tokens such as `{YYYY}-{MM}-{DD}_{Camera}_{Seq:03}` (produces `2026-06-15_NikonZ6_001.NEF`), `{HH}{mm}{ss}`, or `{Orig}` (keeps original stem).
- **Live Before → After Collision Check:** Inspect every single filename in the preview table *before* renaming a single file on disk!
- **Built-In Safety Nets:**
  - Automatically sanitizes forbidden Windows characters (`\ / : * ? " < > |`) and reserved device names.
  - Appends collision-safe `_1` / `_2` suffixes if two rapid-fire burst shots share the exact same pattern.
  - Automatically renames matching `.xmp`, `.dop`, `.pp3`, and `.cos` sidecars in lockstep.
  - Blocks writes inside **`🔒 Protected`** folders and reverses the entire batch in **one `Ctrl+Z` keystroke**!

---

### 4. Smart Photobook & 300-DPI Print Sequencer (`Photobook…`)

Planning a printed family yearbook, wedding album, or exhibition portfolio? Select an Album or set of photos in **Library Mode** and click **`Photobook…`** (`Ctrl+K` → *Open Photobook & Print Sequencer…*):

1. **Color-Harmonized Double-Page Spreads:** GlassBox Photo extracts a 5-color palette (`palette:v1`) from every photo and automatically arranges **Cover**, **Double-Page Pair**, and **Full-Bleed Hero** spreads that balance chronological storytelling with harmonious color temperatures (`Warm` / `Neutral` / `Cool`).
2. **Pre-Flight Print & Crop Warnings:**
   - **300 DPI Max Print Size:** Computes true sensor/pixel dimensions to badge every photo with its crisp 300-DPI print limit (`10×15 cm`, `13×18 cm`, `A4`, `A3`, `A2`, `A1 / Poster`) — warning you before you blow up a cropped JPEG onto an A3 spread!
   - **`Crop Warning` (`< 5%` Edge Guard):** Alerts you if a detected face sits dangerously close (`< 5%`) to the edge of the frame where book gutter binding or print bleed trimming could clip a forehead or chin.
   - **`Highlight Check` / `Shadow Check`:** Flags clipped pure-white paper highlights or deep shadow regions for soft-proofing attention.
3. **Drag-and-Drop & Read-Only Export:** Reorder spreads (`↑` / `↓` / `⇄ Swap` / `× Remove`) and click **`Export Numbered Sequence (001_…)`** to copy numbered files (`001_...`, `002_...`) into a dedicated print/book folder — leaving your archive originals 100% untouched (and `Ctrl+Z` undoable).

---

### 5. Offline HTML Proofing Gallery & A4/PDF Print Contact Sheet (`Gallery / Print…`)

Want a family member or portrait client to pick their favorite shots — without uploading private photos to a third-party cloud gallery — or want a clean printed contact sheet for a binder? Select photos (or open an Album) and click **`Gallery / Print…`** in the Library toolbar (or via `Export / More…` / `Ctrl+K`):

![Offline HTML Proofing Gallery & Print Contact Sheet Export Modal](manual_images/30_gallery_contact_sheet_modal_crop.png)

Choose your title and pick one of two self-contained formats:
1. **`Interactive Proofing Gallery`:** Exports **one single standalone `.html` file** into `exports/` with embedded JPEG previews and **zero external internet links** (`http://` / `https://` free). Email it or put it on a USB stick: your client or spouse opens it in any browser, clicks thumbnails for a fullscreen **Lightbox**, checks their favorites, and clicks **`Copy Selected Filenames`** to paste their exact picks straight back to you!
2. **`Print Contact Sheet`:** Generates a crisp, `@media print`-formatted A4 contact sheet grid with filenames and camera metadata captions. Open it in Chrome/Edge and press **`Ctrl+P`** to print on paper or choose **Save as PDF**.

---

## 10. Troubleshooting, Data Locations (`~/.GlassBoxPhoto/`) & Complete Keyboard Shortcuts Cheat-Sheet

> **🎯 Chapter Goal:** Quickly resolve common issues, locate your local databases/logs/pre-upgrade backups, and master every keyboard shortcut across Desktop and Mobile.
> **🪜 Simple Quick Guide:** Press **`?`** anywhere in the app for the live shortcuts card, open **Settings (⚙) → Diagnostics** to inspect logs or copy a redacted support report, and check `~/.GlassBoxPhoto/` (plus `~/.GlassBoxPhoto/upgrade_backups/`) whenever you want to back up or migrate your GlassBox configuration.

### Where GlassBox Photo Stores Its Local Data (`~/.GlassBoxPhoto/`)

GlassBox Photo keeps your photo folders clean (aside from standard `.xmp` sidecars when you rate/tag photos). All databases, downloaded AI models, settings, and Recovery Vault files live inside one tidy folder in your Windows user profile:

`C:\Users\<YourUsername>\.GlassBoxPhoto\` *(also written as `~/.GlassBoxPhoto/` or `%USERPROFILE%\.GlassBoxPhoto\`)*

> **Seamless Upgrade Note:** If you previously used an older *DupFinder Pro* release (`~/.DupFinderPro/`), GlassBox Photo automatically migrates your databases, settings, Recovery Vault, and OCR packages to `~/.GlassBoxPhoto/` on first launch.

| File or Folder Inside `~/.GlassBoxPhoto/` | What It Stores | Safe to Back Up / Reset? |
| :--- | :--- | :--- |
| **`library.db`** | Your persistent Library Mode catalog (registered roots, EXIF metadata, Albums & Smart Albums, `survey_marks` winners, `stack_exclusions` unstacked pairs, FTS5 OCR search index, and Bit-Rot `xxHash64` baselines). | **Back up** if you want to preserve manual albums, survey winners & Bit-Rot baselines across PCs. |
| **`offline_thumbs/`** | Bounded 2-hex-sharded `320px` WebP LRU cache (`Off / 250 MB / 500 MB / 1 GB / 2 GB`, default `500 MB`) serving previews when external USB drives are unplugged. | Safe to clear anytime under **Settings → General → Offline Thumbnail Cache → `Clear Cache`**. |
| **`library_vec_<model_id>.npy`** | Compact `float16` memory-mapped AI visual search vectors (isolated separately for `clip`, `siglip2`, `mobilenetv2-12`, etc.). | Automatically rebuilt if deleted during `Sync Library`. |
| **`hash_cache.db`** | Cached perceptual hashes (`dHash`/`pHash`), `xxHash64`, `quality:v5`, `face:v3`, `clutter:v1`, `ocr:v1`, `aesthetic:v1`, and `palette:v1` scores so re-scans fly. | Can be pruned or compacted anytime under **Settings → General → Hash Cache**. |
| **`people.db`** | Named face clusters, `★ Priority` VIP flags, and 1–5 multi-prototype sub-centroids per person. | Back up to keep named people; clear anytime in `Settings → AI → Face Identity → Clear Data`. |
| **`personal_taste_<model_id>.npz`** | Your optional local `"Cull like Me"` Personal Taste regression weights (`allow_pickle=False`). | Retrain or click `Reset` anytime in `Settings → AI`. |
| **`vault/`** | Photos moved into the **Recovery Vault** plus their JSON restore manifest. | **Keep safe** until you click `Empty Vault` or `Restore Selected` in the **Vault** tab! |
| **`models/`** & **`ocr_packages/`** | SHA-256 verified ONNX models downloaded via Model Manager and optional isolated RapidOCR files. | Re-downloadable anytime in `AI Models…`. |
| **`catalog_actions.json`** | One-way bridge queue read by the darktable Lua module and Lightroom Classic `DupFinderPro.lrplugin`. | Re-generated each time you click `Send to DT` / `Send to LR`. |
| **`settings.json`** & **`scan_errors.log`** | Your saved UI preferences (Theme, Workspace, `loupe_auto_advance`, VLM benchmarks, XMP naming, etc.) and rotating troubleshooting logs. | Safe to inspect in any text editor. |
| **`<AppFolder>/exports/`** | Exported HTML Proofing Galleries, Print Contact Sheets, Bit-Rot CSV/JSON reports, and 3-2-1 Backup SPOF lists. | Ready to share or archive anywhere. |

---

### Database Maintenance & Quick Troubleshooting Guide

#### Routine Database Health Check (`Compact & Check`)
Every few months (or after removing a huge old folder), open **Settings (`⚙`) → General → Hash Cache → `Compact & Check`** (or press `Ctrl+K` → *Compact Databases*). GlassBox Photo runs SQLite `PRAGMA quick_check`, flushes WAL journals, and runs `VACUUM` across `hash_cache.db`, `library.db`, and `people.db` to keep disk size compact and searches snappy. *(If a power outage ever corrupts a local cache file, GlassBox Photo's startup self-healer automatically quarantines it as `.corrupt.<timestamp>` and rebuilds cleanly without crashing.)*

#### Common Questions & Instant Fixes

| Symptom / Question | Why It Happens & 10-Second Fix |
| :--- | :--- |
| **Desktop window opens blank white on a fresh Windows install** | Microsoft Edge **WebView2 Runtime** may be disabled or outdated on stripped-down Windows builds. Run **`GlassBoxPhoto.exe --browser`** (or `python main.py --browser`) to open immediately in Chrome/Edge, or install Microsoft's standard WebView2 Evergreen Runtime. |
| **My external USB drive shows an amber dot in Library Mode** | Amber means **`Offline` (`is_offline = 1`)** — GlassBox Photo preserved your index while the drive was unplugged! Plug the drive back in (ensure Windows assigns the same drive letter) and click **`Sync Library`** to turn the dot green again. |
| **I rated photos in GlassBox Photo, why don't stars show in Lightroom Classic yet?** | For photos *already imported* into Lightroom Classic, Lightroom caches metadata in `.lrcat` until told to re-read sidecars. Either use **`Send to LR`** → *Library → Plug-in Extras → Import Actions from GlassBox Photo*, or select the photos in Lightroom Grid and choose **Metadata → Read Metadata from Files** (ensuring `XMP Sidecar Naming` is set to `IMG_1234.xmp (Adobe/LR)`). |
| **A 45-MP camera RAW looks slightly soft at fit-to-screen, then sharpens at `1:1`** | Completely normal! Fit-to-screen uses the camera's ultra-fast embedded preview (`~16–24 ms`) for instant browsing; pressing **`Z`** (`1:1`) or **`E`** (`Eye 1:1`) automatically triggers full LibRaw `half_size=True` sensor demosaicing for pixel-accurate focus judging. |
| **Phone scanning the Mobile QR code says *"Site can't be reached"*** | Check two quick things: (1) Your phone isn't on a "Guest Wi-Fi" network with AP Client Isolation turned on in your router, and (2) Windows Defender Firewall allowed GlassBox Photo on **Private networks** (pick your active Wi-Fi/Ethernet IP in the QR modal dropdown and click `Start LAN Pairing`). |
| **Local VLM Co-Pilot says *"Offline"*** | Open `Settings → AI → VLM Setup…` and click **`Start Local Ollama`** (and confirm at least one vision model like `qwen3.5:0.8b` is downloaded). |
| **How do I share diagnostic info for a bug report without leaking file paths?** | Open **Settings (`⚙`) → About** and click **`Copy Diagnostics`** or **`Export Bundle`** (enable `Verbose Debug Logging` first if reproducing an issue). Your Windows home folder path is **automatically redacted to `~`** for privacy! |

---

### Complete Keyboard Shortcuts Cheat-Sheet

Press **`?`** on your keyboard anywhere in GlassBox Photo (outside text inputs) to pop up the in-app shortcuts card, or keep this complete reference table handy:

#### Global Shortcuts (Work Everywhere)

| Shortcut | Action |
| :--- | :--- |
| **`Ctrl + K`** | Open **Command Palette** (jump to any tool, scan mode, model, or setting) |
| **`Ctrl + Z`** / **`Ctrl + Y`** | **Undo** / **Redo** last file cleanup, Batch Rename, or `.xmp` metadata edit |
| **`?`** | Open **Keyboard Shortcuts Cheat-Sheet** modal |
| **`Esc`** | Close active modal, fullscreen overlay, context menu, Command Palette, or **clear Library multi-selection** |

#### Session Results, Library Grid & Right-Hand Inspector

| Shortcut | Action |
| :--- | :--- |
| **`↑` / `↓` / `←` / `→`** | Navigate files / photo cards and update the Right-Hand Inspector live |
| **`Space`** | Toggle selection checkbox on the focused file or Library card |
| **`Shift + Click`** | Select a range of cards in Library *(opens Floating Action Bar)* or Session *(or **Pin as Image A** in Session Compare Inspector)* |
| **`\` *(Hold)*** | **Before / After Original RAW Preview** — temporarily show untouched original RAW (`ORIGINAL / RAW` pill) across Library Inspector, Fast-Cull Loupe, Pop-Out Pro & Compare A/B |
| **`Enter`** | Open focused photo in **Fullscreen Fast-Cull Single-Photo Loupe** |
| **`I`** | Expand or collapse the **Library Right-Hand Inspector** |
| **`Z`** | Toggle **`1:1` (100%) Pixel Focus Loupe** in the Inspector |
| **`E`** | Jump to **`1:1` Eye Focus** *(press again to cycle faces in group portraits)* |
| **`1`** / **`2`** | **Keep A** / **Keep B** *(when Session A/B Compare Inspector is active)* |
| **`Delete`** | Run your **Default Cleanup Action** (`Vault` by default) on selected Session files |

#### Mode 1: Fullscreen Knockout Survey (`Survey`)

| Shortcut | Action |
| :--- | :--- |
| **`X`** | **Knock out** focused candidate tile (surviving tiles auto-enlarge; last survivor crowned **`★ WINNER`**) |
| **`U`** *(or `Ctrl + Z`)* | **Undo** last knockout and restore the eliminated tile |
| **`Z`** | **Synchronized `1:1` Eye-Jump** across **all** candidate tiles simultaneously |
| **`P`** | Toggle neon-green **Sobel Focus Peaking** overlay across tiles |
| **`1` – `9`** / **`←` `→`** | Focus candidate tile `1`–`9` directly / Step focus left or right |
| **`PageUp` / `PageDown`** *(or **`[` / `]`**)* | Step to previous / next page in multi-page Survey grids |
| **`Esc`** | Close Knockout Survey (all `★ WINNER` & knockout marks stay saved!) |

#### Mode 2: Fullscreen Compare A/B (`Review Mode` / Stack `A/B Compare`)

| Shortcut | Action |
| :--- | :--- |
| **`X`** | **Reject Right Photo (`× Reject B`)** & automatically load next active photo from the stack *(to reject Left, click **`× Reject A`** or press **`2`** to Keep B)* |
| **`U`** | **Undo** last A/B stack rejection |
| **`1`** / **`2`** | **Keep A (Left)** / **Keep B (Right)** |
| **`W`** | Toggle **Wipe Slider** overlay vs. Side-by-Side view |
| **`E`** | Jump to **`1:1` Eye Focus** *(press repeatedly to cycle faces)* |
| **`A`** / **`Shift + A`** | Toggle **Camera AF-Point Overlay** (8 brands) / **`Shift+A`** jumps to **`1:1` AF Zoom** |
| **`Shift + P`** / **`Shift + H`** / **`G`** | Toggle **Focus Peaking 2.0** / **Clipping Blinkies** / Cycle **Composition Guides** (`3×3` / `φ` / `+`) |
| **`+` / `-` / `0`** | **Zoom In** / **Zoom Out** / **Reset Zoom (100%)** |
| **`H`** | Toggle **Dual RGB Histograms & Live Camera EXIF** panel |
| **`D`** / **`I`** | **Cleanup Marked** (`Vault` / `Trash`) & advance to next set / **Ignore Set** |
| **`←` / `→` / `S` / `Esc`** | Previous / Next / Skip / Close Compare A/B |

#### Mode 3: Fast-Cull Single-Photo Loupe & Pop-Out Inspector Pro

| Shortcut | Action |
| :--- | :--- |
| **`P`** | **Pick (`★ Winner`)** *(advances in `0 ms` when `Auto-Advance: On`)* |
| **`X`** | **Reject** *(marks `Rejected` + writes `-1` `.xmp` sidecar for Lightroom / darktable)* |
| **`U`** | **Unflag** *(clears Pick / Reject status)* |
| **`1` – `5`** | Set **`1★` – `5★` Star Rating** in `.xmp` sidecar |
| **`6` – `9`** | Set **Color Label** in `.xmp` (**`6`** Red · **`7`** Yellow · **`8`** Green · **`9`** Blue) |
| **`M`** | **Mark / Toggle Selection** for Vault or Trash cleanup |
| **`T`** | Open **Edit XMP Metadata & Copyright Templates** (Rating, Color Label, Title, Location, Caption, Copyright Presets & AI `#tags`) |
| **`E`** / **`Z`** | Jump to **`1:1` Eye Focus** / Toggle **`1:1` Pixel Zoom** *(auto-upgrades RAWs to sensor demosaic)* |
| **`A`** / **`Shift + A`** *(Loupe / Compare)* | Toggle **Camera AF-Point Overlay** (8 camera brands) / **`Shift+A`** jumps to **`1:1` zoom on active AF point** |
| **`Shift + P`** *(Loupe / Compare)* | Toggle **Focus Peaking 2.0** *(`Shift+Click` `Peaking` cycles Green / Red / Yellow / Cyan)* |
| **`U`** *(Library Grid)* | Toggle **1-Click `Unreviewed Only`** culling filter |
| **`H`** | Toggle live **RGB & Luminance Histogram + EXIF** overlay |
| **`Shift+H`** | Toggle live **Highlight/Shadow Clipping „Blinkies“** (Red = blown highlights, Blue = crushed shadows) |
| **`G`** | Cycle **Composition Guides** (`3×3` Rule of Thirds → `φ` Golden Ratio → `+` Center Crosshair → Off) |
| **`\` *(Hold)*** | **Before / After Original RAW Preview** (`ORIGINAL / RAW` pill badge vs. Lightroom/darktable edited preview) |
| **Right-Click** *(Session / Library / Review)* | Open the grouped **Context Menu** (**View & Cull** incl. inline **Compare A/B Wipe** in Session Inspector, **Metadata & GPS** incl. Map/GPX & XMP Templates, **`AI & Analysis ▸`**, **`File & Organize ▸`**) |
| **`←` / `→`** *(or Mouse Wheel)* | Step backward / forward along the **Fixed Center-Playhead (`▼`) Filmstrip** |
| **`Esc`** | Close open Context Menu first, then close Fast-Cull Loupe |

#### Phone & Tablet Companion 2.0 (`/mobile` Loupe — Touch & Hardware Keyboard)

| Gesture / Key | Action |
| :--- | :--- |
| **Pinch (`1×–4×`) / Pan / Double-Tap (`2.5×`)** | Smooth touch zoom & pan for eye-sharpness checks *(swipes auto-paused while zoomed)* |
| **Swipe Right / Left** | Mark **`★ Winner`** / **`✕ Reject`** *(syncs live in `0 ms` to Desktop via SSE)* |
| **`↶ Undo` button** | Revert last culling, star, or color-label action *(30-action undo stack)* |
| **`P` / `X` / `U`** *(Hardware Keyboard)* | Pick **`★ Winner`** / **`✕ Reject`** / **Unflag** |
| **`0`–`5` / `6`–`9`** *(Hardware Keyboard)* | Set **`0★–5★` Star Rating** / **Color Label** (`Red` / `Yellow` / `Green` / `Blue`) in `.xmp` |
| **`Z` / `←` `→` / `Esc`** *(Hardware Keyboard)* | Toggle **`2.5×` Focus Zoom** / Navigate Previous–Next / Close Mobile Loupe |
