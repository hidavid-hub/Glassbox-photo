# GlassBox Photo v9.30.13

[![Latest Release](https://img.shields.io/github/v/release/hidavid-hub/Glassbox-photo?style=flat-square)](https://github.com/hidavid-hub/Glassbox-photo/releases/latest)
[[User Manual]](https://hidavid-hub.github.io/Glassbox-photo/DupFinderPro/USER_MANUAL.html)
[![Downloads](https://img.shields.io/github/downloads/hidavid-hub/Glassbox-photo/total?style=flat-square&color=brightgreen)](https://github.com/hidavid-hub/Glassbox-photo/releases)
[![License: MIT](https://img.shields.io/github/license/hidavid-hub/Glassbox-photo?style=flat-square)](LICENSE)
![Windows](https://img.shields.io/badge/platform-Windows%2010%2F11%20%7C%20Linux%20(Source)-0078D6?style=flat-square)

**100% Local, Privacy-First Photo Archive, Glass-Box AI Culling & Archive Integrity Suite for Windows (Standalone & Source) and Linux (Source & Ubuntu CI).**

Built on multi-core Python engines (`ONNX Runtime`, `PyAV`, `LibRaw`, `SQLite WAL`) and a zero-build desktop Web-UI (`FastAPI` + `PyWebView`).

- **Index, Never Own:** Your original photos, RAWs, Adobe Lightroom Classic `.lrcat`, darktable `library.db`, digiKam `digikam4.db`, and RawTherapee/ART `.pp3`/`.arp` sidecars remain **100% read-only**. Non-destructive edits live strictly in `.xmp` sidecars or catalog bridge actions.
- **Glass-Box AI:** Every quality, sharpness, aesthetic, face, and personal-taste score is displayed separately and explained transparently — never hidden behind a black-box number.
- **Zero Cloud, Zero Telemetry, Zero Subscriptions:** Runs completely offline on your PC (with an optional, off-by-default LAN QR Mobile Companion for couch-culling & Wi-Fi photo transfer).

---

## Screenshots

![GlassBox Photo — Library Mode, AI Visual Stacking & Live RGB Histogram Inspector](docs/screenshots/01_library_stacks_and_inspector.png)

| Side-by-Side Compare A/B Knockout | Fast-Cull Loupe & Center-Playhead Filmstrip |
| :---: | :---: |
| ![Compare A/B Knockout & Dual Histograms](docs/screenshots/02_compare_ab_knockout.png) | ![Fast-Cull Auto-Advance Loupe & Center Playhead](docs/screenshots/03_fast_cull_loupe_playhead.png) |
| **Optical Lab & Real-World Lens Sweet-Spots** | **Bit-Rot Watch & 3-2-1 Multi-Drive Backup Auditor** |
| ![Optical Lab & Gear Analytics](docs/screenshots/04_optical_lab_and_gear_analytics.png) | ![Archive Integrity & 3-2-1 Backup Redundancy Auditor](docs/screenshots/05_archive_forensics_and_backup.png) |

*(All demo photographs shown above are 100% synthetic AI-generated test images.)*

---

## Documentation

- **[Complete Illustrated User Manual (`DupFinderPro/USER_MANUAL.md`)](DupFinderPro/USER_MANUAL.md)** — Full step-by-step guide with 55 annotated full & partial UI screenshots rendered inline on GitHub.
- **[Interactive Offline HTML Manual (`DupFinderPro/USER_MANUAL.html`)](DupFinderPro/USER_MANUAL.html)** — 100% offline browser manual (included in standalone `.zip` releases & repo) featuring live `Ctrl+K` search, a 9-goal Workflow Wizard, clickable UI Hotspot Maps, Shortcut Explorer, Dark/Light mode, and a 1-click **Print / Save as PDF** button.
- **[Full Feature Overview (`DupFinderPro/README.md`)](DupFinderPro/README.md)**
- **[Release Notes (`DupFinderPro/RELEASE_NOTES.txt`)](DupFinderPro/RELEASE_NOTES.txt)**
- **[License (`LICENSE`, MIT)](LICENSE)** & **[Third-Party Licenses (`DupFinderPro/THIRD_PARTY_LICENSES.txt`)](DupFinderPro/THIRD_PARTY_LICENSES.txt)**

---

## Quick Start (From Source)

```powershell
cd DupFinderPro
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

Or run the standalone Windows build from the [GitHub Releases](../../releases) page (verify with the included `SHA256SUMS.txt`).

> **Linux (Source & Ubuntu CI):** GlassBox Photo also runs directly from Python source on Linux (`python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt && python main.py`), with native `xdg-open` / `nautilus` / `dolphin` / `thunar` file-manager helpers, automatic Linux darktable discovery (`~/.config/darktable`, `$XDG_CONFIG_HOME`, Flatpak & Snap), automatic browser fallback if PyWebView GTK/Qt is unavailable, and continuous `ubuntu-latest` CI verification. *(Note: No prebuilt AppImage/Flatpak binary yet; Windows-only extras are the Explorer registry menu, DirectML GPU acceleration [use CPU or `onnxruntime-gpu` on Linux], and Windows WinRT OCR [use optional `rapidocr-onnxruntime` on Linux].)*

### Building Standalone Full & Lite Releases

```powershell
cd DupFinderPro
python build_exe.py --models lite --zip   # Compact Lite Win64 .zip
python build_exe.py --models all --zip    # Full Offline AI Win64 .zip (all 7 ONNX models)
python build_exe.py --models both --zip   # Builds both Lite & Full .zip + unified dist/SHA256SUMS.txt
```

---

## Running Tests & Audits

```powershell
cd DupFinderPro
pip install -r requirements-dev.txt
python tools/audit_contracts.py
pytest tests -q
```

---

## Support GlassBox Photo

GlassBox Photo is **100% free and open-source** (MIT License). If it saved you hours of culling or rescued space in your photo archive:

- **Ko-fi (one-time coffee, no GitHub account required):** https://ko-fi.com/hi_david
- **GitHub Sponsors:** https://github.com/sponsors/hidavid-hub
