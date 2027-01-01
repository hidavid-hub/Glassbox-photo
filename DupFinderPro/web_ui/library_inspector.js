/**
 * GlassBox Photo — Library Mode Inspector & EXIF Panel Mixin (extracted from web_ui/library.js in v9.14.28)
 * Zero-Build Vanilla ES Module — Strict CSP compliant.
 */
import { renderProHistogram, renderClippingBlinkies, formatBytes, formatDate, formatAfBrandLabel, renderAfPointOverlay } from "./compare.js";

export function applyLibraryInspectorMethods(
  LibraryViewClass,
  { formatLeafTag, isNoiseTag, escHtml, getBasename, formatInspectorDevelop }
) {
  class _LibraryInspectorMixin {
  // ============================================================================
  // Collapsible Library Inspector (Preview, RGB Histogram, Peaking & Metadata)
  // ============================================================================

  _withPreviewRev(url) {
    if (!url || !this.previewRev) return url;
    const sep = url.includes("?") ? "&" : "?";
    return `${url}${sep}_pv=${this.previewRev}`;
  }

  _clampInspectorWidth(widthPx) {
    const num = Number(widthPx);
    const maxViewport = Math.max(300, Math.min(1200, Math.floor(window.innerWidth * 0.75)));
    if (!Number.isFinite(num)) return Math.min(420, maxViewport);
    return Math.max(300, Math.min(maxViewport, Math.round(num)));
  }

  applyInspectorWidth(widthPx, persist = false) {
    const clamped = this._clampInspectorWidth(widthPx);
    this.inspectorWidth = clamped;
    if (this.el.inspectorPanel) {
      this.el.inspectorPanel.style.width = `${clamped}px`;
    }
    if (persist) {
      try {
        localStorage.setItem("dupfinder_lib_inspector_width", String(clamped));
      } catch {
        // ignore storage quota errors
      }
    }
  }

  _initInspectorResizer() {
    const resizer = this.el.inspectorResizer;
    const panel = this.el.inspectorPanel;
    if (!resizer || !panel || resizer.dataset.bound === "1") return;
    resizer.dataset.bound = "1";
    let dragging = false;
    resizer.addEventListener("pointerdown", (e) => {
      if (!this.inspectorOpen) return;
      dragging = true;
      resizer.classList.add("dragging");
      resizer.setPointerCapture(e.pointerId);
    });
    resizer.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const newWidth = this._clampInspectorWidth(window.innerWidth - e.clientX);
      panel.style.width = `${newWidth}px`;
    });
    const finishResize = () => {
      if (!dragging) return;
      dragging = false;
      resizer.classList.remove("dragging");
      const currentPx = parseInt(panel.style.width, 10) || panel.getBoundingClientRect().width;
      this.applyInspectorWidth(currentPx, true);
    };
    resizer.addEventListener("pointerup", finishResize);
    resizer.addEventListener("pointercancel", finishResize);
  }

  setEditedPreviewEnabled(enabled, { bumpRev = false, rerender = false, persist = false } = {}) {
    this.editedPreviewEnabled = Boolean(enabled);
    if (bumpRev) {
      this.previewRev += 1;
    }
    if (persist) {
      this._persistSetting({ library_show_edited: this.editedPreviewEnabled });
    }
    const btn = this.el.btnEditedPreview;
    if (btn) {
      btn.classList.toggle("active", this.editedPreviewEnabled);
      btn.setAttribute("aria-pressed", String(this.editedPreviewEnabled));
      btn.textContent = this.editedPreviewEnabled ? "Edited View" : "Original View";
    }
    const inspBtn = this.el.inspectorPanel?.querySelector("#btn-lib-insp-edited");
    if (inspBtn) {
      inspBtn.classList.toggle("active", this.editedPreviewEnabled);
      inspBtn.setAttribute("aria-pressed", String(this.editedPreviewEnabled));
    }
    if (rerender) {
      this.renderGrid();
      if (this.inspectorOpen) {
        this.renderInspector();
      }
    }
  }

  setPairRawJpeg(enabled, { reload = false } = {}) {
    this.pairRawJpeg = Boolean(enabled);
    const btn = this.el.btnPairRawJpeg;
    if (btn) {
      btn.classList.toggle("active", this.pairRawJpeg);
      btn.setAttribute("aria-pressed", String(this.pairRawJpeg));
    }
    if (reload) {
      this.filters.offset = 0;
      if (this.stackMode && this.stackMode !== "off") {
        this.queryStacks();
      } else {
        this.queryItems();
      }
    }
  }

  _expandPathsWithPairs(paths) {
    const out = [];
    const seen = new Set();
    const list = Array.isArray(paths) ? paths : [];
    const byPath = new Map();
    if (this.pairRawJpeg && Array.isArray(this.items)) {
      for (const it of this.items) {
        if (it?.path) byPath.set(String(it.path), it);
      }
    }
    for (const raw of list) {
      const p = String(raw || "");
      if (!p || seen.has(p)) continue;
      seen.add(p);
      out.push(p);
      if (this.pairRawJpeg) {
        const item = byPath.get(p);
        const paired = item?.is_raw_jpeg_pair && item?.paired_path ? String(item.paired_path) : "";
        if (paired && !seen.has(paired)) {
          seen.add(paired);
          out.push(paired);
        }
      }
    }
    return out;
  }

  bumpPreviewRev({ rerender = true } = {}) {
    this.previewRev += 1;
    if (rerender) {
      this.renderGrid();
      if (this.inspectorOpen) {
        this.renderInspector();
      }
    }
  }

  toggleInspector(forceState = null, { persist = true } = {}) {
    const next = typeof forceState === "boolean" ? forceState : !this.inspectorOpen;
    this.inspectorOpen = next;
    if (this.el.inspectorPanel) {
      this.el.inspectorPanel.classList.toggle("hidden", !next);
      if (next) {
        this.applyInspectorWidth(this.inspectorWidth, false);
      }
    }
    this.el.inspectorResizer?.classList.toggle("hidden", !next);
    if (this.el.btnInspectorToggle) {
      this.el.btnInspectorToggle.classList.toggle("active", next);
      this.el.btnInspectorToggle.setAttribute("aria-pressed", String(next));
    }
    if (persist) {
      try {
        localStorage.setItem("dupfinder_lib_inspector", next ? "1" : "0");
      } catch {
        // ignore storage quota errors
      }
      this._persistSetting({ library_inspector_collapsed: !next });
    }
    if (next) {
      if (!this.focusedPath && this.items.length > 0) {
        this.focusedPath = this.items[0].path || null;
      }
      this.renderInspector();
    } else {
      this._disconnectInspectorAfObserver();
    }
    if (this.viewMode === "map" && this.mapView) {
      requestAnimationFrame(() => {
        this.mapView?.render?.();
      });
    }
  }

  _serializeInspectorItem(item) {
    if (!item?.path) return null;
    return {
      path: item.path,
      filename: item.filename || getBasename(item.path),
      width: item.width || 0,
      height: item.height || 0,
      camera: item.camera || "",
      lens: item.lens || "",
      sharpness: item.sharpness ?? null,
      quality_score: item.quality_score ?? null,
      aesthetic_score: item.aesthetic_score ?? null,
      taste_score: item.taste_score ?? null,
      xmp_rating: item.xmp_rating ?? 0,
      xmp_label: item.xmp_label || "",
      xmp_title: item.xmp_title || "",
      previewRev: this.previewRev || 0,
    };
  }

  _buildInspectorPayload(item) {
    const payload = this._serializeInspectorItem(item);
    if (!payload) return null;
    const list = (Array.isArray(this.items) ? this.items : [])
      .filter((it) => it?.path && String(it.media_type || "image").toLowerCase() !== "video")
      .slice(0, 500)
      .map((it) => this._serializeInspectorItem(it))
      .filter(Boolean);
    const idx = list.findIndex((it) => it.path === payload.path);
    return {
      ...payload,
      items: list,
      index: idx >= 0 ? idx : 0,
    };
  }

  _broadcastInspectorFocus(item) {
    const payload = this._buildInspectorPayload(item);
    if (!payload) return;
    try {
      localStorage.setItem("dupfinder.inspectorFocus", JSON.stringify(payload));
    } catch {
      // ignore storage quota errors
    }
    this._inspectorChannel?.postMessage({ type: "focus", item: payload });
    // Mirror focus server-side so a popped-out browser window stays live-synced with PyWebView
    this.apiFetch("/api/inspector/focus", {
      method: "POST",
      body: { item: payload },
    }).catch(() => {});
  }

  async openInspectorPopout() {
    const item = this.items.find((it) => it.path === this.focusedPath) || this.items[0] || null;
    const payload = item ? this._buildInspectorPayload(item) : null;
    if (item) this._broadcastInspectorFocus(item);
    try {
      const res = await this.apiFetch("/api/window/inspector", {
        method: "POST",
        body: { item: payload },
      });
      this.toggleInspector(false);
      if (res?.opened) {
        this.showToast("Opened Library Inspector in browser window (dual-monitor live sync).", "success");
      } else {
        this.showToast(`Inspector pop-out ready at ${res?.url || "/inspector.html"}`, "info");
      }
    } catch (err) {
      this.showToast(`Pop-out failed: ${err.message}`, "error");
    }
  }

  setFocusedPath(path, { broadcast = true, scrollIntoView = false } = {}) {
    if (!path) return;
    this.focusedPath = path;
    const focusedItem = this.items.find((it) => it.path === path) || null;
    if (broadcast && focusedItem) this._broadcastInspectorFocus(focusedItem);
    if (this._virtualGrid?.active && this.el.grid) {
      const idx = this.items.findIndex((it) => it?.path === path);
      if (idx >= 0 && (idx < this._virtualGrid.startIdx || idx >= this._virtualGrid.endIdx)) {
        const scrollEl = this._virtualGrid.scrollEl || this._resolveVirtualScrollContainer();
        const cols = Math.max(1, this._virtualGrid.cols || 1);
        const rowHeight = Math.max(40, this._virtualGrid.rowHeight || 256);
        const row = Math.floor(idx / cols);
        const gridInner = this.el.grid.querySelector(".library-grid");
        const gridTop = gridInner && gridInner.offsetParent === scrollEl ? gridInner.offsetTop : 0;
        const targetTop = Math.max(
          0,
          gridTop + row * rowHeight - Math.floor((scrollEl?.clientHeight || 0) / 3)
        );
        if (scrollEl) {
          scrollEl.scrollTop = targetTop;
        }
        this._renderVirtualWindow(true);
      }
    }
    if (this.el.grid) {
      this.el.grid.querySelectorAll(".lib-card.is-focused").forEach((card) => {
        if ((card.getAttribute("data-lib-path") ?? card.dataset?.libPath) !== path) {
          card.classList.remove("is-focused");
        }
      });
      let matchedCard = null;
      this.el.grid.querySelectorAll(".lib-card").forEach((card) => {
        if ((card.getAttribute("data-lib-path") ?? card.dataset?.libPath) === path) {
          card.classList.add("is-focused");
          matchedCard = card;
        }
      });
      // In Stack Mode, if the photo belongs to a collapsed stack, highlight its stack cover card too
      if (!matchedCard && this.stackMode && Array.isArray(this.stackData?.entries)) {
        const ownerEntry = this.stackData.entries.find(
          (e) => e.kind === "stack" && Array.isArray(e.items) && e.items.some((it) => it.path === path)
        );
        const coverPath = ownerEntry?.cover_path || ownerEntry?.items?.[0]?.path || null;
        if (coverPath) {
          this.el.grid.querySelectorAll(".lib-card").forEach((card) => {
            if ((card.getAttribute("data-lib-path") ?? card.dataset?.libPath) === coverPath) {
              card.classList.add("is-focused");
              matchedCard = card;
            }
          });
        }
      }
      if (scrollIntoView && matchedCard && typeof matchedCard.scrollIntoView === "function") {
        matchedCard.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "smooth" });
      }
    }
    if (this.inspectorOpen) {
      this.renderInspector();
    }
  }

  renderInspector() {
    const panel = this.el.inspectorPanel;
    if (!panel || !this.inspectorOpen) return;
    if (typeof this.afPointsOverlayEnabled !== "boolean") {
      this.afPointsOverlayEnabled = false;
    }
    this._ensureInspectorAfKeyHandler();
    this._disconnectInspectorAfObserver();
    const token = ++this._inspectorRenderToken;

    const item =
      (this.focusedPath ? this.items.find((it) => it.path === this.focusedPath) : null) ||
      this.items[0] ||
      null;

    if (!item) {
      panel.innerHTML = `
        <div class="lib-insp-head">
          <span class="lib-insp-title">INSPECTOR</span>
          <div class="lib-insp-head-actions">
            <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-insp-popout" title="Open Inspector in a separate Pop-Out window (dual-monitor live sync)">Pop Out &#8599;</button>
            <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-insp-close" title="Collapse Inspector">&times;</button>
          </div>
        </div>
        <div class="empty-state compact">
          <h3>Library Inspector</h3>
          <p>Click any photo in the Library to inspect its RGB histogram, focus peaking, EXIF, and AI metadata.</p>
        </div>
      `;
      panel.querySelector("#btn-lib-insp-popout")?.addEventListener("click", () => this.openInspectorPopout());
      panel.querySelector("#btn-lib-insp-close")?.addEventListener("click", () => this.toggleInspector(false));
      return;
    }
    this._broadcastInspectorFocus(item);

    const path = String(item.path || "");
    const name = item.filename || item.name || getBasename(path);
    const isVideo = String(item.media_type || "").toLowerCase() === "video";
    const previewUrl = this._buildInspectorPreviewUrl(path, this._rawPreviewHeld);

    // Format metadata fields matching Session Inspector
    const w = Number(item.width || 0);
    const h = Number(item.height || 0);
    const mp = w > 0 && h > 0 ? ((w * h) / 1e6).toFixed(1) : "";
    const resStr = w > 0 && h > 0 ? `${w}×${h} (${mp} MP)` : "—";
    const sizeStr = typeof item.size === "number" && item.size > 0 ? formatBytes(item.size) : "—";
    const dateTakenTs = Number(item.exif_ts || 0);
    const takenStr = dateTakenTs > 0 ? formatDate(dateTakenTs) : "—";
    const modifiedStr = Number(item.mtime || 0) > 0 ? formatDate(item.mtime) : "—";

    const hasQual = typeof item.quality_score === "number" && Number.isFinite(item.quality_score);
    const hasSharp = typeof item.sharpness === "number" && Number.isFinite(item.sharpness);
    const qualStr = hasQual
      ? `${Math.round(item.quality_score)}/100${hasSharp ? ` (S:${Math.round(item.sharpness)})` : ""}`
      : hasSharp
        ? `S:${Math.round(item.sharpness)}`
        : "—";

    const hasAes = typeof item.aesthetic_score === "number" && Number.isFinite(item.aesthetic_score) && item.aesthetic_score > 0;
    const aesStr = hasAes ? `${Math.round(item.aesthetic_score)}/100` : "—";
    const hasTaste = typeof item.taste_score === "number" && Number.isFinite(item.taste_score) && item.taste_score > 0;
    const tasteStr = hasTaste ? `${Math.round(item.taste_score)}/100` : "—";

    const expMap = {
      balanced: "Balanced",
      overexposed: "Overexposed",
      underexposed: "Underexposed",
      backlit: "Backlit",
    };
    const expStr = expMap[String(item.exposure_status || "").toLowerCase()] || "—";

    const tiltVal = Number(item.horizon_tilt);
    const tiltStr = Number.isFinite(tiltVal) && Math.abs(tiltVal) >= 1.5 ? `Tilted ${Math.abs(tiltVal).toFixed(1)}°` : "";

    const faceFlags = [];
    if (item.any_smile) faceFlags.push("Smile");
    if (item.any_eye_contact) faceFlags.push("Eye Contact");
    if (item.is_blink) faceFlags.push("Blink");
    if (item.any_talking) faceFlags.push("Mouth Open");

    const clutterRaw = String(item.clutter_type || "").trim().toLowerCase();
    const clutterMap = {
      screenshot: "Screenshot",
      document: "Document",
      meme: "Meme",
      pocket_shot: "Pocket Shot",
      motion_blur: "Motion Blur",
    };
    const clutterStr = clutterRaw ? clutterMap[clutterRaw] || clutterRaw : "";

    const people = Array.isArray(item.people_names) ? item.people_names.filter(Boolean) : [];
    const peopleHtml = people.length
      ? `<div class="inspector-people-chips">${people
          .map(
            (p) =>
              `<button type="button" class="inspector-person-chip" data-lib-insp-person="${escHtml(p)}" title="Filter Library by ${escHtml(p)}">${escHtml(p)}</button>`
          )
          .join("")}</div>`
      : "";

    const rawTags = Array.isArray(item.xmp_tags) ? item.xmp_tags : [];
    const cleanTags = rawTags.filter((t) => !isNoiseTag(t));
    const seenTagLeaves = new Set();
    const uniqueTags = [];
    for (const raw of cleanTags) {
      const leaf = formatLeafTag(raw);
      const lk = leaf.toLowerCase();
      if (!leaf || seenTagLeaves.has(lk)) continue;
      seenTagLeaves.add(lk);
      uniqueTags.push({ raw, leaf });
    }
    const tagsHtml = uniqueTags.length
      ? `<div class="inspector-people-chips">${uniqueTags
          .map(
            (t) =>
              `<button type="button" class="inspector-xmp-tag-chip" data-lib-insp-tag="${escHtml(t.raw)}" title="${escHtml(t.raw)}">#${escHtml(t.leaf)}</button>`
          )
          .join("")}</div>`
      : "";

    const ratingVal = Number(item.xmp_rating);
    let ratingHtml = "—";
    if (Number.isFinite(ratingVal) && ratingVal !== 0) {
      ratingHtml = ratingVal < 0 ? `<span class="lib-insp-reject">Rejected</span>` : `<span class="lib-insp-stars">${"★".repeat(Math.min(5, Math.round(ratingVal)))}</span>`;
    }
    const lblVal = String(item.xmp_label || "").trim();
    const lblLower = lblVal.toLowerCase();
    const labelDotHtml = ["red", "yellow", "green", "blue", "purple"].includes(lblLower)
      ? `<span class="lib-insp-label-pill"><span class="lib-color-dot is-${lblLower}"></span>${escHtml(lblVal)}</span>`
      : "";

    const xmpTitle = String(item.xmp_title || "").trim();
    const xmpDesc = String(item.xmp_description || "").trim();
    const ocrText = String(item.ocr_text || "").trim();
    const cachedExif = this._exifCache.get(path) || null;
    const devMeta = formatInspectorDevelop(item, cachedExif);
    const cachedAfPoints = Array.isArray(cachedExif?.af_points) ? cachedExif.af_points : [];
    const hasCachedAf = !isVideo && cachedAfPoints.length > 0;
    const afBrand = formatAfBrandLabel(cachedExif?.af_camera_brand);
    const afBtnActive = Boolean(this.afPointsOverlayEnabled) && hasCachedAf;
    const afBtnTitle = hasCachedAf
      ? afBrand
        ? `AF (${afBrand}) — Toggle Camera AF Points overlay (A)`
        : "Toggle Camera AF Points overlay (A)"
      : "No Camera AF Points in EXIF";

    // Shot summary from library.db (will be enriched live with /api/exif)
    const shotParts = [];
    if (typeof item.focal_35mm === "number" && item.focal_35mm > 0) shotParts.push(`${Math.round(item.focal_35mm)}mm`);
    if (typeof item.aperture === "number" && item.aperture > 0) shotParts.push(`f/${Number(item.aperture).toFixed(1).replace(/\.0$/, "")}`);
    if (typeof item.iso === "number" && item.iso > 0) shotParts.push(`ISO ${Math.round(item.iso)}`);
    const initialShotStr = shotParts.length ? shotParts.join(" · ") : "—";

    let gpsHtml = "—";
    if (typeof item.lat === "number" && typeof item.lon === "number" && Number.isFinite(item.lat) && Number.isFinite(item.lon)) {
      const coords = `${item.lat.toFixed(4)}, ${item.lon.toFixed(4)}`;
      const latEnc = encodeURIComponent(item.lat.toFixed(6));
      const lonEnc = encodeURIComponent(item.lon.toFixed(6));
      const osmUrl = `https://www.openstreetmap.org/?mlat=${latEnc}&mlon=${lonEnc}#map=15/${latEnc}/${lonEnc}`;
      const locLbl = item.place_tag ? `<span class="exif-gps-place" title="${escHtml(coords)}">${escHtml(item.place_tag)}</span>` : `<span class="exif-gps-coords">${escHtml(coords)}</span>`;
      gpsHtml = `<span class="exif-gps-cell">${locLbl} <a class="exif-map-link" href="${osmUrl}" target="_blank" rel="noopener noreferrer">Map &#8599;</a></span>`;
    } else if (item.place_tag) {
      gpsHtml = escHtml(item.place_tag);
    }

    const inspTab = ["info", "tags", "ai"].includes(this.inspectorTab) ? this.inspectorTab : "info";
    const tagsBadge = uniqueTags.length ? ` (${uniqueTags.length})` : "";
    const aiHasContent = Boolean(ocrText || people.length || faceFlags.length || clutterStr);
    const pairedFilename =
      item.is_raw_jpeg_pair && item.paired_path
        ? String(item.paired_filename || getBasename(item.paired_path))
        : "";
    const pairedSizeStr =
      pairedFilename && typeof item.paired_size === "number" && item.paired_size > 0
        ? ` (${formatBytes(item.paired_size)})`
        : "";

    panel.innerHTML = `
      <div class="lib-insp-head">
        <div class="lib-insp-head-left">
          <span class="lib-insp-title">INSPECTOR</span>
          <span class="lib-insp-filename" title="${escHtml(path)}">${escHtml(name)}</span>
        </div>
        <div class="lib-insp-head-actions">
          <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-insp-popout" title="Open Inspector in a separate Pop-Out window (dual-monitor live sync)">Pop Out &#8599;</button>
          <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-insp-close" title="Collapse Inspector">&times;</button>
        </div>
      </div>

      <div class="lib-insp-toolbar">
        <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-insp-enlarge" title="Open Large Fullscreen View (Enter)">Enlarge</button>
        <button type="button" class="btn btn-ghost btn-xs ${this.editedPreviewEnabled ? "active" : ""}" id="btn-lib-insp-edited" aria-pressed="${this.editedPreviewEnabled}" title="Toggle DT/LR Edited vs. Original Preview">Edited</button>
        <button type="button" class="btn btn-ghost btn-xs btn-raw-hold ${this._rawPreviewHeld ? "active" : ""}" id="btn-lib-insp-raw-hold" aria-pressed="${this._rawPreviewHeld}" title="Hold \ (or press &amp; hold) to preview Original / RAW vs. Edited">&#92; Raw</button>
        <button type="button" class="btn btn-ghost btn-xs ${this.inspectorShowHistogram ? "active" : ""}" id="btn-lib-insp-hist" aria-pressed="${this.inspectorShowHistogram}" title="Toggle RGB &amp; Luminance Histogram">Histogram</button>
        <button type="button" class="btn btn-ghost btn-xs ${this.inspectorShowPeaking ? "active" : ""}" id="btn-lib-insp-peaking" aria-pressed="${this.inspectorShowPeaking}" title="Toggle Neon-Green Focus Peaking overlay">Peaking</button>
        <button type="button" class="btn btn-ghost btn-xs ${this.inspectorShowBlinkies ? "active" : ""}" id="btn-lib-insp-blinkies" aria-pressed="${Boolean(this.inspectorShowBlinkies)}" title="Toggle Highlight/Shadow Clipping Blinkies (Red = blown highlights, Blue = crushed shadows)">Blinkies</button>
        <button type="button" class="btn btn-ghost btn-xs ${afBtnActive ? "active" : ""}" id="btn-lib-insp-af-points" aria-pressed="${afBtnActive}" ${hasCachedAf ? "" : "disabled"} title="${escHtml(afBtnTitle)}">AF</button>
        <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-insp-ocr" title="Extract OCR text from this photo">OCR</button>
        <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-insp-xmp" title="Edit XMP Rating, Color Label, Title &amp; Description">XMP</button>
        <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-insp-autotag" title="AI Auto-Tag this photo">AI Tag</button>
        <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-insp-caption" title="Generate Local VLM AI Title &amp; Description (.xmp)">AI Caption</button>
        <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-insp-faces" title="Assign / Train Faces in this photo">Faces</button>
      </div>

      <div class="lib-insp-scroll">
        <div class="lib-insp-stage" id="lib-insp-stage" title="Click to open large fullscreen view">
          <img class="lib-insp-img" id="lib-insp-img" src="${escHtml(previewUrl)}" alt="${escHtml(name)}" />
          <span class="raw-preview-pill ${this._rawPreviewHeld ? "" : "hidden"}" id="lib-insp-raw-pill" aria-live="polite">ORIGINAL / RAW</span>
          <canvas class="lib-insp-peaking-canvas ${this.inspectorShowPeaking ? "" : "hidden"}" id="lib-insp-peaking-canvas"></canvas>
          <canvas class="lib-insp-peaking-canvas ${this.inspectorShowBlinkies ? "" : "hidden"}" id="lib-insp-blinkies-canvas"></canvas>
          <div class="af-point-overlay hidden" id="lib-insp-af-overlay" aria-hidden="true"></div>
          <span class="lib-insp-enlarge-chip" aria-hidden="true">&#x26F6; Enlarge</span>
          <span class="lib-insp-img-fallback hidden" id="lib-insp-fallback">NO PREVIEW</span>
          ${isVideo ? `<button type="button" class="btn btn-primary btn-xs lib-insp-play-video" id="btn-lib-insp-play-video">Play Video / Grab Frame</button>` : ""}
        </div>

        <div class="lib-insp-hist-card ${this.inspectorShowHistogram ? "" : "hidden"}" id="lib-insp-hist-card">
          <div class="lib-insp-hist-head">
            <span class="lib-insp-hist-label">RGB HISTOGRAM</span>
            <span class="hist-badge" id="lib-insp-hist-badge">Analyzing…</span>
          </div>
          <canvas class="lib-insp-hist-canvas" id="lib-insp-hist-canvas"></canvas>
        </div>

        <div class="lib-insp-tabs" role="tablist" aria-label="Inspector Sections">
          <button type="button" class="lib-insp-tab ${inspTab === "info" ? "active" : ""}" data-lib-insp-tab="info" role="tab" aria-selected="${inspTab === "info"}">Info</button>
          <button type="button" class="lib-insp-tab ${inspTab === "tags" ? "active" : ""}" data-lib-insp-tab="tags" role="tab" aria-selected="${inspTab === "tags"}">Tags &amp; XMP${tagsBadge}</button>
          <button type="button" class="lib-insp-tab ${inspTab === "ai" ? "active" : ""}" data-lib-insp-tab="ai" role="tab" aria-selected="${inspTab === "ai"}">AI / OCR${aiHasContent ? " &#9679;" : ""}</button>
        </div>

        <div class="lib-insp-meta-wrap">
          <div class="lib-insp-pane ${inspTab === "info" ? "" : "hidden"}" data-lib-insp-pane="info" role="tabpanel">
            <table class="meta-table lib-insp-meta-table">
              <thead>
                <tr>
                  <th>METRIC</th>
                  <th>VALUE</th>
                </tr>
              </thead>
              <tbody>
                <tr><td>Resolution</td><td>${escHtml(resStr)}</td></tr>
                <tr><td>File Size</td><td>${escHtml(sizeStr)}</td></tr>
                ${
                  pairedFilename
                    ? `<tr class="lib-insp-pair-row"><td>Paired JPEG</td><td title="${escHtml(item.paired_path)}"><span class="lib-pill lib-pill-pair">RAW+JPG</span> <span class="lib-insp-pair-name">${escHtml(pairedFilename)}${escHtml(pairedSizeStr)}</span></td></tr>`
                    : ""
                }
                <tr><td>Modified</td><td>${escHtml(modifiedStr)}</td></tr>
                <tr><td>Quality</td><td>${escHtml(qualStr)}</td></tr>
                ${hasAes ? `<tr><td>Aesthetic</td><td>${escHtml(aesStr)}</td></tr>` : ""}
                ${hasTaste ? `<tr><td>Taste Match</td><td>${escHtml(tasteStr)}</td></tr>` : ""}
                <tr><td>Exposure</td><td>${escHtml(expStr)}</td></tr>
                ${tiltStr ? `<tr><td>Horizon</td><td>${escHtml(tiltStr)}</td></tr>` : ""}
                <tr>
                  <td>Develop / Edits</td>
                  <td id="lib-insp-develop" title="${escHtml(devMeta.title)}">${escHtml(devMeta.text)}</td>
                </tr>
                <tr class="meta-section-row"><td colspan="2">EXIF METADATA</td></tr>
                <tr><td>Camera</td><td id="lib-insp-exif-camera">${escHtml(item.camera || "—")}</td></tr>
                <tr><td>Lens</td><td id="lib-insp-exif-lens">${escHtml(item.lens || "—")}</td></tr>
                <tr><td>Taken</td><td id="lib-insp-exif-taken">${escHtml(takenStr)}</td></tr>
                <tr><td>Shot</td><td id="lib-insp-exif-shot">${escHtml(initialShotStr)}</td></tr>
                <tr><td>Location</td><td id="lib-insp-exif-gps">${gpsHtml}</td></tr>
                <tr class="hidden" id="lib-insp-exif-software-row"><td>Software</td><td id="lib-insp-exif-software">—</td></tr>
              </tbody>
            </table>
          </div>

          <div class="lib-insp-pane ${inspTab === "tags" ? "" : "hidden"}" data-lib-insp-pane="tags" role="tabpanel">
            <table class="meta-table lib-insp-meta-table">
              <thead>
                <tr>
                  <th>XMP / TAGS</th>
                  <th>VALUE</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Rating / Label</td>
                  <td class="lib-insp-rating-cell" id="lib-insp-rating-cell">${ratingHtml} ${labelDotHtml}</td>
                </tr>
                <tr id="lib-insp-xmp-tags-row"><td>XMP / AI Tags</td><td id="lib-insp-xmp-tags-cell">${tagsHtml || "—"}</td></tr>
                <tr id="lib-insp-xmp-title-row"><td>Title</td><td id="lib-insp-xmp-title-cell">${xmpTitle ? escHtml(xmpTitle) : "—"}</td></tr>
                <tr id="lib-insp-xmp-desc-row"><td>Description</td><td id="lib-insp-xmp-desc-cell">${xmpDesc ? escHtml(xmpDesc) : "—"}</td></tr>
              </tbody>
            </table>
            <div class="lib-insp-pane-actions">
              <button type="button" class="btn btn-secondary btn-xs" id="btn-lib-insp-pane-xmp">Edit XMP&hellip;</button>
              <button type="button" class="btn btn-secondary btn-xs" id="btn-lib-insp-pane-autotag">AI Tag&hellip;</button>
              <button type="button" class="btn btn-secondary btn-xs" id="btn-lib-insp-pane-caption">AI Caption&hellip;</button>
            </div>
          </div>

          <div class="lib-insp-pane ${inspTab === "ai" ? "" : "hidden"}" data-lib-insp-pane="ai" role="tabpanel">
            <table class="meta-table lib-insp-meta-table">
              <thead>
                <tr>
                  <th>AI / OCR</th>
                  <th>RESULT</th>
                </tr>
              </thead>
              <tbody>
                <tr><td>People</td><td>${peopleHtml || "—"}</td></tr>
                <tr><td>Face AI</td><td>${faceFlags.length ? escHtml(faceFlags.join(" · ")) : "—"}</td></tr>
                ${clutterStr ? `<tr><td>Clutter</td><td>${escHtml(clutterStr)}</td></tr>` : ""}
                <tr>
                  <td>OCR Text</td>
                  <td>
                    ${
                      ocrText
                        ? `<div class="lib-insp-ocr-box">
                            <div class="lib-insp-ocr-text">${escHtml(ocrText.length > 360 ? `${ocrText.slice(0, 360)}…` : ocrText)}</div>
                            <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-insp-copy-ocr">Copy OCR</button>
                          </div>`
                        : "—"
                    }
                  </td>
                </tr>
              </tbody>
            </table>
            <div class="lib-insp-pane-actions">
              <button type="button" class="btn btn-secondary btn-xs" id="btn-lib-insp-pane-ocr">Run OCR</button>
              <button type="button" class="btn btn-secondary btn-xs" id="btn-lib-insp-pane-faces">Assign Faces</button>
            </div>
          </div>
        </div>

        <div class="lib-insp-footer">
          <div class="lib-insp-path" title="${escHtml(path)}">${escHtml(path)}</div>
          <div class="lib-insp-footer-actions">
            <button type="button" class="btn btn-secondary btn-xs" id="btn-lib-insp-open">Open File</button>
            <button type="button" class="btn btn-secondary btn-xs" id="btn-lib-insp-copy-path">Copy Path</button>
            <button type="button" class="btn btn-secondary btn-xs" id="btn-lib-insp-survey">Survey</button>
          </div>
        </div>
      </div>
    `;

    // Bind header & toolbar actions (strictly CSP-compliant, zero inline handlers)
    panel.querySelector("#btn-lib-insp-popout")?.addEventListener("click", () => this.openInspectorPopout());
    panel.querySelector("#btn-lib-insp-close")?.addEventListener("click", () => this.toggleInspector(false));
    panel.querySelector("#btn-lib-insp-enlarge")?.addEventListener("click", () => {
      if (isVideo) this.onOpenVideo?.(item);
      else this.onOpenSinglePreview?.(path);
    });
    panel.querySelector("#btn-lib-insp-edited")?.addEventListener("click", () => {
      this.onToggleEditedPreview?.(!this.editedPreviewEnabled);
    });
    const rawHoldBtn = panel.querySelector("#btn-lib-insp-raw-hold");
    if (rawHoldBtn) {
      rawHoldBtn.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        this.setInspectorRawPreviewHeld(true);
      });
      ["pointerup", "pointerleave", "pointercancel"].forEach((evName) => {
        rawHoldBtn.addEventListener(evName, () => {
          if (this._rawPreviewHeld) this.setInspectorRawPreviewHeld(false);
        });
      });
    }
    panel.querySelector("#lib-insp-stage")?.addEventListener("click", (e) => {
      if (e.target.closest("#btn-lib-insp-play-video")) return;
      if (isVideo) this.onOpenVideo?.(item);
      else this.onOpenSinglePreview?.(path);
    });
    panel.querySelector("#btn-lib-insp-hist")?.addEventListener("click", () => {
      this.inspectorShowHistogram = !this.inspectorShowHistogram;
      try {
        localStorage.setItem("dupfinder_lib_insp_hist", this.inspectorShowHistogram ? "1" : "0");
      } catch {
        // ignore
      }
      const btn = panel.querySelector("#btn-lib-insp-hist");
      const card = panel.querySelector("#lib-insp-hist-card");
      btn?.classList.toggle("active", this.inspectorShowHistogram);
      btn?.setAttribute("aria-pressed", String(this.inspectorShowHistogram));
      card?.classList.toggle("hidden", !this.inspectorShowHistogram);
      if (this.inspectorShowHistogram) {
        const img = panel.querySelector("#lib-insp-img");
        const canvas = panel.querySelector("#lib-insp-hist-canvas");
        const badge = panel.querySelector("#lib-insp-hist-badge");
        if (img && img.complete && img.naturalWidth > 0) {
          renderProHistogram(img, canvas, badge);
        }
      }
    });
    panel.querySelector("#btn-lib-insp-peaking")?.addEventListener("click", () => {
      this.inspectorShowPeaking = !this.inspectorShowPeaking;
      const btn = panel.querySelector("#btn-lib-insp-peaking");
      const pCanvas = panel.querySelector("#lib-insp-peaking-canvas");
      btn?.classList.toggle("active", this.inspectorShowPeaking);
      btn?.setAttribute("aria-pressed", String(this.inspectorShowPeaking));
      pCanvas?.classList.toggle("hidden", !this.inspectorShowPeaking);
      if (this.inspectorShowPeaking) {
        const img = panel.querySelector("#lib-insp-img");
        if (img && img.complete && img.naturalWidth > 0) {
          this._drawInspectorPeaking(img, pCanvas);
        }
      }
    });
    panel.querySelector("#btn-lib-insp-blinkies")?.addEventListener("click", () => {
      this.inspectorShowBlinkies = !this.inspectorShowBlinkies;
      const btn = panel.querySelector("#btn-lib-insp-blinkies");
      const bCanvas = panel.querySelector("#lib-insp-blinkies-canvas");
      btn?.classList.toggle("active", this.inspectorShowBlinkies);
      btn?.setAttribute("aria-pressed", String(this.inspectorShowBlinkies));
      bCanvas?.classList.toggle("hidden", !this.inspectorShowBlinkies);
      if (this.inspectorShowBlinkies && bCanvas) {
        const img = panel.querySelector("#lib-insp-img");
        if (img && img.complete && img.naturalWidth > 0) {
          renderClippingBlinkies(img, bCanvas);
        }
      }
    });
    panel.querySelector("#btn-lib-insp-af-points")?.addEventListener("click", () => {
      this.toggleInspectorAfPoints();
    });
    panel.querySelector("#btn-lib-insp-ocr")?.addEventListener("click", () => this.onRunOcr?.(path));
    panel.querySelector("#btn-lib-insp-xmp")?.addEventListener("click", () => this.onEditXmp?.(path));
    panel.querySelector("#btn-lib-insp-autotag")?.addEventListener("click", () => this.onAutoTag?.(path));
    panel.querySelector("#btn-lib-insp-caption")?.addEventListener("click", () => this.onVlmCaption?.(path));
    panel.querySelector("#btn-lib-insp-faces")?.addEventListener("click", () => this.onIdentifyFaces?.(path));
    panel.querySelector("#btn-lib-insp-pane-xmp")?.addEventListener("click", () => this.onEditXmp?.(path));
    panel.querySelector("#btn-lib-insp-pane-autotag")?.addEventListener("click", () => this.onAutoTag?.(path));
    panel.querySelector("#btn-lib-insp-pane-caption")?.addEventListener("click", () => this.onVlmCaption?.(path));
    panel.querySelector("#btn-lib-insp-pane-ocr")?.addEventListener("click", () => this.onRunOcr?.(path));
    panel.querySelector("#btn-lib-insp-pane-faces")?.addEventListener("click", () => this.onIdentifyFaces?.(path));
    panel.querySelectorAll("[data-lib-insp-tab]").forEach((tabBtn) => {
      tabBtn.addEventListener("click", () => {
        const nextTab = tabBtn.dataset.libInspTab;
        if (!["info", "tags", "ai"].includes(nextTab)) return;
        this.inspectorTab = nextTab;
        try {
          localStorage.setItem("dupfinder_lib_insp_tab", nextTab);
        } catch {
          // ignore
        }
        panel.querySelectorAll("[data-lib-insp-tab]").forEach((b) => {
          const active = b.dataset.libInspTab === nextTab;
          b.classList.toggle("active", active);
          b.setAttribute("aria-selected", String(active));
        });
        panel.querySelectorAll("[data-lib-insp-pane]").forEach((pEl) => {
          pEl.classList.toggle("hidden", pEl.dataset.libInspPane !== nextTab);
        });
      });
    });
    panel.querySelector("#btn-lib-insp-open")?.addEventListener("click", () => this.onOpenFile?.(path));
    panel.querySelector("#btn-lib-insp-copy-path")?.addEventListener("click", () => this.onCopyPath?.(path));
    panel.querySelector("#btn-lib-insp-play-video")?.addEventListener("click", () => this.onOpenVideo?.(item));
    panel.querySelector("#btn-lib-insp-survey")?.addEventListener("click", () => {
      const allImgs = this.items
        .filter((it) => it?.path && String(it.media_type || "image").toLowerCase() !== "video")
        .map((it) => it.path);
      const curIdx = allImgs.indexOf(path);
      const startIdx = curIdx >= 0 ? curIdx : 0;
      let paths = allImgs.slice(startIdx, startIdx + 180);
      if (!paths.includes(path)) paths = [path, ...paths].slice(0, 180);
      this.onOpenSurvey?.(paths, `Library Survey (${paths.length} photos)`);
    });
    panel.querySelector("#btn-lib-insp-copy-ocr")?.addEventListener("click", () => {
      this.onCopyPath?.(ocrText);
      this.showToast("Copied OCR text to clipboard.", "success");
    });

    // Clickable People & Tag chips inside Inspector filter the Library directly
    panel.querySelectorAll("[data-lib-insp-person]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const personVal = btn.dataset.libInspPerson || "";
        if (!personVal) return;
        this.filters.person = this.filters.person === personVal ? null : personVal;
        this.filters.offset = 0;
        this.renderFacets();
        this.queryItems();
      });
    });
    panel.querySelectorAll("[data-lib-insp-tag]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tagVal = btn.dataset.libInspTag || "";
        if (!tagVal) return;
        this.filters.tag = this.filters.tag === tagVal ? null : tagVal;
        this.filters.offset = 0;
        this.renderFacets();
        this.queryItems();
      });
    });

    // Wire image load -> RGB Histogram + Focus Peaking
    const imgEl = panel.querySelector("#lib-insp-img");
    const fallbackEl = panel.querySelector("#lib-insp-fallback");
    const histCanvas = panel.querySelector("#lib-insp-hist-canvas");
    const histBadge = panel.querySelector("#lib-insp-hist-badge");
    const peakingCanvas = panel.querySelector("#lib-insp-peaking-canvas");
    const blinkiesCanvas = panel.querySelector("#lib-insp-blinkies-canvas");

    if (imgEl) {
      const onLoaded = () => {
        if (this._inspectorRenderToken !== token) return;
        if (this.inspectorShowHistogram && histCanvas) {
          renderProHistogram(imgEl, histCanvas, histBadge);
        }
        if (this.inspectorShowPeaking && peakingCanvas) {
          this._drawInspectorPeaking(imgEl, peakingCanvas);
        }
        if (this.inspectorShowBlinkies && blinkiesCanvas) {
          renderClippingBlinkies(imgEl, blinkiesCanvas);
        }
        this._renderInspectorAfOverlay(this._exifCache.get(path) || null);
      };
      imgEl.addEventListener("load", onLoaded);
      imgEl.addEventListener("error", () => {
        imgEl.style.display = "none";
        fallbackEl?.classList.remove("hidden");
        if (histBadge) histBadge.textContent = "Unavailable";
      });
      if (imgEl.complete && imgEl.naturalWidth > 0) {
        onLoaded();
      }
      const stageEl = panel.querySelector("#lib-insp-stage");
      if (stageEl && typeof ResizeObserver !== "undefined") {
        this._inspAfResizeObserver = new ResizeObserver(() => {
          if (this._inspectorRenderToken !== token || !this.inspectorOpen) return;
          if (this.afPointsOverlayEnabled) {
            this._renderInspectorAfOverlay(this._exifCache.get(path) || null);
          }
        });
        this._inspAfResizeObserver.observe(stageEl);
      }
    }

    // Enrich EXIF live (shutter speed, exact software, lens, DateTimeOriginal) when online
    if (!item.is_offline && !isVideo) {
      this._loadInspectorExif(path, token);
    }
  }

  _disconnectInspectorAfObserver() {
    if (this._inspAfResizeObserver) {
      this._inspAfResizeObserver.disconnect();
      this._inspAfResizeObserver = null;
    }
  }

  _ensureInspectorAfKeyHandler() {
    if (this._inspAfKeyHandlerBound) return;
    this._inspAfKeyHandlerBound = true;
    document.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || e.repeat) return;
      if (e.key !== "a" && e.key !== "A") return;
      const tag = (e.target?.tagName || "").toUpperCase();
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.target?.isContentEditable) return;
      if (
        document.querySelector(
          ".modal-backdrop:not(.hidden), .survey-overlay:not(.hidden), .review-overlay:not(.hidden), .cmd-palette-backdrop:not(.hidden)"
        )
      ) {
        return;
      }
      const panel = this.el?.inspectorPanel;
      if (!this.inspectorOpen || !panel || panel.classList.contains("hidden") || panel.offsetParent === null) {
        return;
      }
      const exif = this.focusedPath ? this._exifCache.get(this.focusedPath) : null;
      if (!Array.isArray(exif?.af_points) || !exif.af_points.length) return;
      e.preventDefault();
      this.toggleInspectorAfPoints();
    });
  }

  _syncInspectorAfUi(exif) {
    const panel = this.el?.inspectorPanel;
    if (!panel) return;
    const btn = panel.querySelector("#btn-lib-insp-af-points");
    if (!btn) return;
    const points = Array.isArray(exif?.af_points) ? exif.af_points : [];
    const hasAf = points.length > 0;
    btn.disabled = !hasAf;
    const active = hasAf && Boolean(this.afPointsOverlayEnabled);
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
    const brand = formatAfBrandLabel(exif?.af_camera_brand);
    btn.title = hasAf
      ? brand
        ? `AF (${brand}) — Toggle Camera AF Points overlay (A)`
        : "Toggle Camera AF Points overlay (A)"
      : "No Camera AF Points in EXIF";
  }

  _renderInspectorAfOverlay(exifOverride = null) {
    const panel = this.el?.inspectorPanel;
    if (!panel) return;
    const overlay = panel.querySelector("#lib-insp-af-overlay");
    const img = panel.querySelector("#lib-insp-img");
    if (!overlay || !img) return;
    const exif = exifOverride || (this.focusedPath ? this._exifCache.get(this.focusedPath) : null);
    const points = Array.isArray(exif?.af_points) ? exif.af_points : [];
    const visible = Boolean(this.afPointsOverlayEnabled) && points.length > 0;
    renderAfPointOverlay(overlay, img, points, visible);
  }

  toggleInspectorAfPoints() {
    const exif = this.focusedPath ? this._exifCache.get(this.focusedPath) : null;
    const hasAf = Array.isArray(exif?.af_points) && exif.af_points.length > 0;
    if (!hasAf) return;
    this.afPointsOverlayEnabled = !Boolean(this.afPointsOverlayEnabled);
    this._syncInspectorAfUi(exif);
    this._renderInspectorAfOverlay(exif);
  }

  _drawInspectorPeaking(img, canvas) {
    if (!img || !img.naturalWidth || !img.naturalHeight || !canvas) return;
    const maxDim = 540;
    const scale = Math.min(1, maxDim / Math.max(img.naturalWidth, img.naturalHeight));
    const w = Math.max(3, Math.round(img.naturalWidth * scale));
    const h = Math.max(3, Math.round(img.naturalHeight * scale));
    const off = document.createElement("canvas");
    off.width = w;
    off.height = h;
    const offCtx = off.getContext("2d", { willReadFrequently: true });
    if (!offCtx) return;
    let data;
    try {
      offCtx.drawImage(img, 0, 0, w, h);
      data = offCtx.getImageData(0, 0, w, h).data;
    } catch {
      return;
    }
    const gray = new Uint8Array(w * h);
    for (let i = 0, p = 0; i < data.length; i += 4, p++) {
      gray[p] = (data[i] * 77 + data[i + 1] * 150 + data[i + 2] * 29) >> 8;
    }
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const outImg = ctx.createImageData(w, h);
    const out = outImg.data;
    const threshold = 115;
    for (let y = 1; y < h - 1; y++) {
      const rowPrev = (y - 1) * w;
      const rowCurr = y * w;
      const rowNext = (y + 1) * w;
      for (let x = 1; x < w - 1; x++) {
        const gx =
          -gray[rowPrev + x - 1] +
          gray[rowPrev + x + 1] -
          2 * gray[rowCurr + x - 1] +
          2 * gray[rowCurr + x + 1] -
          gray[rowNext + x - 1] +
          gray[rowNext + x + 1];
        const gy =
          -gray[rowPrev + x - 1] -
          2 * gray[rowPrev + x] -
          gray[rowPrev + x + 1] +
          gray[rowNext + x - 1] +
          2 * gray[rowNext + x] +
          gray[rowNext + x + 1];
        const mag = Math.abs(gx) + Math.abs(gy);
        if (mag > threshold) {
          const idx = (rowCurr + x) * 4;
          out[idx] = 34;
          out[idx + 1] = 197;
          out[idx + 2] = 94;
          out[idx + 3] = Math.min(245, 130 + ((mag - threshold) >> 1));
        }
      }
    }
    ctx.putImageData(outImg, 0, 0);
  }

  invalidateExifCache(paths = null) {
    if (!paths) {
      this._exifCache.clear();
      return;
    }
    for (const p of Array.isArray(paths) ? paths : [paths]) {
      if (p) this._exifCache.delete(p);
    }
  }

  async _loadInspectorExif(path, token) {
    let exif = this._exifCache.get(path);
    if (!exif) {
      try {
        exif = await this.apiFetch(`/api/exif?path=${encodeURIComponent(path)}`);
        if (this._exifCache.size > 200) {
          const firstKey = this._exifCache.keys().next().value;
          if (firstKey) this._exifCache.delete(firstKey);
        }
        this._exifCache.set(path, exif);
      } catch {
        return;
      }
    }
    if (this._inspectorRenderToken !== token || !this.el.inspectorPanel || !exif) return;

    const panel = this.el.inspectorPanel;

    // Live-hydrate XMP tags from disk (merging with any Library-mirrored tags so pending catalog-bridge tags stay visible)
    if (Array.isArray(exif.xmp_tags) && exif.xmp_tags.length > 0) {
      const liveItem = this.items.find((it) => it && it.path === path);
      const mergedRaw = [];
      const seenRaw = new Set();
      for (const t of [...(Array.isArray(liveItem?.xmp_tags) ? liveItem.xmp_tags : []), ...exif.xmp_tags]) {
        const s = String(t || "").trim();
        if (s && !seenRaw.has(s.toLowerCase())) {
          seenRaw.add(s.toLowerCase());
          mergedRaw.push(s);
        }
      }
      if (liveItem) liveItem.xmp_tags = mergedRaw;
      const cleanLive = mergedRaw.filter((t) => !isNoiseTag(t));
      const seen = new Set();
      const chips = [];
      for (const raw of cleanLive) {
        const leaf = formatLeafTag(raw);
        const lk = leaf.toLowerCase();
        if (!leaf || seen.has(lk)) continue;
        seen.add(lk);
        chips.push(
          `<button type="button" class="inspector-xmp-tag-chip" data-lib-insp-tag="${escHtml(raw)}" title="Filter Library by ${escHtml(raw)}">#${escHtml(leaf)}</button>`
        );
        if (chips.length >= 16) break;
      }
      const tagsRow = panel.querySelector("#lib-insp-xmp-tags-row");
      const tagsCell = panel.querySelector("#lib-insp-xmp-tags-cell");
      if (tagsRow && tagsCell && chips.length > 0) {
        tagsCell.innerHTML = `<div class="inspector-people-chips">${chips.join("")}</div>`;
        tagsCell.querySelectorAll("[data-lib-insp-tag]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const tagVal = btn.dataset.libInspTag || "";
            if (!tagVal) return;
            this.filters.tag = this.filters.tag === tagVal ? null : tagVal;
            this.filters.offset = 0;
            this.renderFacets();
            this.queryItems();
          });
        });
        tagsRow.classList.remove("hidden");
      }
    }

    // Live-hydrate XMP Title, Description, Rating & Label from disk (.xmp sidecar)
    const liveItemMeta = this.items.find((it) => it && it.path === path);
    if (liveItemMeta) {
      if (exif.lr_edited !== undefined) liveItemMeta.lr_edited = Boolean(exif.lr_edited);
      if (exif.xmp_edited !== undefined) liveItemMeta.xmp_edited = Boolean(exif.xmp_edited);
      if (exif.edit_source !== undefined) liveItemMeta.edit_source = String(exif.edit_source || "");
      if (exif.lr_pick !== undefined) liveItemMeta.lr_pick = exif.lr_pick;
      if (exif.catalog_provider !== undefined) liveItemMeta.catalog_provider = exif.catalog_provider;
    }
    const devCell = panel.querySelector("#lib-insp-develop");
    if (devCell) {
      const devMeta = formatInspectorDevelop(liveItemMeta || { path }, exif);
      devCell.textContent = devMeta.text;
      devCell.title = devMeta.title;
    }
    const liveTitle = String(exif.xmp_title || "").trim();
    const liveDesc = String(exif.xmp_description || "").trim();
    if (liveTitle) {
      if (liveItemMeta) liveItemMeta.xmp_title = liveTitle;
      const tRow = panel.querySelector("#lib-insp-xmp-title-row");
      const tCell = panel.querySelector("#lib-insp-xmp-title-cell");
      if (tRow && tCell) {
        tCell.textContent = liveTitle;
        tRow.classList.remove("hidden");
      }
    }
    if (liveDesc) {
      if (liveItemMeta) liveItemMeta.xmp_description = liveDesc;
      const dRow = panel.querySelector("#lib-insp-xmp-desc-row");
      const dCell = panel.querySelector("#lib-insp-xmp-desc-cell");
      if (dRow && dCell) {
        dCell.textContent = liveDesc;
        dRow.classList.remove("hidden");
      }
    }
    if (
      (typeof exif.xmp_rating === "number" && exif.xmp_rating !== 0) ||
      (typeof exif.xmp_label === "string" && exif.xmp_label.trim())
    ) {
      const rVal = typeof exif.xmp_rating === "number" ? exif.xmp_rating : Number(liveItemMeta?.xmp_rating || 0);
      const lVal = String(exif.xmp_label || liveItemMeta?.xmp_label || "").trim();
      if (liveItemMeta) {
        if (typeof exif.xmp_rating === "number") liveItemMeta.xmp_rating = exif.xmp_rating;
        if (exif.xmp_label) liveItemMeta.xmp_label = lVal;
      }
      const rCell = panel.querySelector("#lib-insp-rating-cell");
      if (rCell) {
        let rHtml = "—";
        if (Number.isFinite(rVal) && rVal !== 0) {
          rHtml =
            rVal < 0
              ? `<span class="lib-insp-reject">Rejected</span>`
              : `<span class="lib-insp-stars">${"★".repeat(Math.min(5, Math.round(rVal)))}</span>`;
        }
        const lLow = lVal.toLowerCase();
        const lHtml = ["red", "yellow", "green", "blue", "purple"].includes(lLow)
          ? `<span class="lib-insp-label-pill"><span class="lib-color-dot is-${lLow}"></span>${escHtml(lVal)}</span>`
          : "";
        rCell.innerHTML = `${rHtml} ${lHtml}`;
      }
    }

    this._syncInspectorAfUi(exif);
    this._renderInspectorAfOverlay(exif);

    if (!exif.has_exif) return;

    const camEl = panel.querySelector("#lib-insp-exif-camera");
    const lensEl = panel.querySelector("#lib-insp-exif-lens");
    const takenEl = panel.querySelector("#lib-insp-exif-taken");
    const shotEl = panel.querySelector("#lib-insp-exif-shot");
    const swRow = panel.querySelector("#lib-insp-exif-software-row");
    const swEl = panel.querySelector("#lib-insp-exif-software");

    if (camEl && exif.camera) camEl.textContent = String(exif.camera);
    if (lensEl && exif.lens) lensEl.textContent = String(exif.lens);
    if (takenEl && exif.date_taken) takenEl.textContent = String(exif.date_taken);
    if (shotEl) {
      const parts = [];
      if (exif.exposure) parts.push(String(exif.exposure));
      if (exif.fnumber) parts.push(String(exif.fnumber));
      if (exif.iso) parts.push(`ISO ${exif.iso}`);
      if (exif.focal_length) parts.push(String(exif.focal_length));
      if (parts.length) shotEl.textContent = parts.join(" · ");
    }
    if (swRow && swEl && exif.software) {
      swEl.textContent = String(exif.software);
      swRow.classList.remove("hidden");
    }
  }
  }

  for (const name of Object.getOwnPropertyNames(_LibraryInspectorMixin.prototype)) {
    if (name === "constructor") continue;
    const desc = Object.getOwnPropertyDescriptor(_LibraryInspectorMixin.prototype, name);
    if (desc) Object.defineProperty(LibraryViewClass.prototype, name, desc);
  }
}
