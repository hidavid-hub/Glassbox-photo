/**
 * Smart-Review Fullscreen Triage Overlay (v8.5.0)
 * Fast keyboard-driven triage: 1=Keep Left, 2=Keep Right, D=Vault/Trash Marked, I=Ignore Set, W=Wipe, E=Eye 1:1 Jump, S/Right=Skip, Left=Prev, Esc=Close
 */
import {
  COMPOSITION_LABELS,
  COMPOSITION_MODES,
  PEAKING_COLOR_PALETTE,
  computeEyeFocusPoint,
  drawFaceOverlayOnCanvas,
  escapeHtml,
  formatAfBrandLabel,
  formatBytes,
  formatDuration,
  renderAfPointOverlay,
  renderClippingBlinkies,
  renderCompositionGrid,
  renderProHistogram,
} from "./compare.js";
import { renderCurationPillsHtml } from "./utils.js";

function formatRes(res) {
  if (Array.isArray(res) && res.length === 2 && res[0] && res[1]) {
    return `${res[0]}×${res[1]}`;
  }
  return "—";
}

export class ReviewOverlay {
  constructor(overlayEl, callbacks) {
    this.overlayEl = overlayEl;
    this.callbacks = callbacks; // { getDefaultAction(), onCleanupPaths(paths, mode), onTrashPaths(paths), onIgnoreSet(paths), onClose() }
    this.sets = [];
    this.setIndex = 0;
    this.leftIdx = 0;
    this.rightIdx = 1;
    this.markedPaths = new Set();
    this.winnerPaths = new Set();
    this.rejectedPaths = new Set();
    this.rejectHistory = [];
    this.mode = "side-by-side";
    this.defaultAction = "trash";
    this.singleImageMode = false;
    this.autoAdvance = true;
    this._preloadRing = new Map();
    this._loadedFilmThumbs = new Set();
    this._lastFilmScrollLeft = null;
    this._filmObserver = null;
    this.initialFocusedPath = null;
    this.wipePercent = 50;
    this.zoom = 1;
    this.panX = 0;
    this.panY = 0;
    this.isOpen = false;
    this.busy = false;
    this.metaA = null;
    this.metaB = null;
    this.xmpTarget = "A";
    this.showFaceOverlay = false;
    this.showInfoPanel = false;
    this.afPointsVisible = false;
    this._afPointsCache = new Map();
    this._afResizeRaf = 0;
    this._afResizeObserver = null;
    this.previewRev = 0;
    this.rawPreviewHeld = false;
    this._exifCache = new Map();
    this.isOneToOne = false;
    this.eyeJumpIdx = 0;
    this._renderToken = 0;
    this._faceDrawnRoles = new Set();
    this._peakingDrawnRoles = new Set();
    this._blinkiesDrawnRoles = new Set();
    this.showPeaking = false;
    this.peakingColor = "green";
    this.showBlinkies = false;
    this.compositionMode = "off";

    this.reviewCompare = {
      jumpToEyeFocus: () => this.jumpToEyeFocus(),
      toggleFaceOverlay: () => this.toggleFaceOverlay(),
      hasFaces: () => this._hasAnyFaces(),
      togglePeaking: () => this.togglePeaking(),
      toggleBlinkies: () => this.toggleBlinkies(),
      cycleCompositionGrid: () => this.cycleCompositionGrid(),
    };

    this._onKeyDown = this._handleKeyDown.bind(this);
    this._onKeyUp = this._handleKeyUp.bind(this);
    this._onWindowBlur = this._handleWindowBlur.bind(this);
    this._onWindowResize = this._handleWindowResize.bind(this);
    this._onContextMenu = this._handleContextMenu.bind(this);
    this.overlayEl?.addEventListener("contextmenu", this._onContextMenu);
  }

  _handleContextMenu(e) {
    if (!this.isOpen || typeof this.callbacks?.onContextMenu !== "function") return;
    if (e.target?.closest("input, textarea, select")) return;

    let targetMeta = null;
    const filmItem = e.target?.closest(".rev-film-item[data-film-idx]");
    if (filmItem) {
      const idx = Number(filmItem.dataset.filmIdx);
      const metas = this._getCurrentSet()?.metas || [];
      if (Number.isInteger(idx) && idx >= 0 && idx < metas.length) {
        targetMeta = metas[idx];
      }
    } else if (e.target?.closest('.rev-pane-b, [data-review-role="B"]')) {
      targetMeta = this.metaB || this.metaA;
    } else if (e.target?.closest(".rev-pane-a, .rev-stage-wrap, .rev-wipe-wrap")) {
      targetMeta = this.metaA;
    }

    if (!targetMeta?.path) return;
    e.preventDefault();
    e.stopPropagation();
    this.callbacks.onContextMenu(e.clientX, e.clientY, targetMeta.path, targetMeta);
  }

  _buildImageUrl(path, raw = false) {
    if (!path) return "";
    const base = `/api/image?path=${encodeURIComponent(path)}&max_dim=1600${raw ? "&raw_preview=1" : ""}`;
    return this._withPreviewRev(base);
  }

  setRawPreviewHeld(active) {
    const next = Boolean(active && this.isOpen);
    this.rawPreviewHeld = next;
    const pill = this.overlayEl?.querySelector("#single-photo-raw-pill");
    pill?.classList.toggle("hidden", !next);
    const btn = this.overlayEl?.querySelector("#rev-btn-raw-hold");
    btn?.classList.toggle("active", next);
    btn?.setAttribute("aria-pressed", String(next));
    if (this.metaA?.path) {
      const urlA = this._buildImageUrl(this.metaA.path, next);
      this.overlayEl?.querySelectorAll('img[data-review-role="A"]').forEach((img) => {
        if (img.getAttribute("src") !== urlA) img.src = urlA;
      });
    }
    if (this.metaB?.path && !this._isSingleImageMode()) {
      const urlB = this._buildImageUrl(this.metaB.path, next);
      this.overlayEl?.querySelectorAll('img[data-review-role="B"]').forEach((img) => {
        if (img.getAttribute("src") !== urlB) img.src = urlB;
      });
    }
  }

  _handleKeyUp(e) {
    if (!this.isOpen) return;
    if ((e.key === "\\" || e.code === "Backslash") && this.rawPreviewHeld) {
      this.setRawPreviewHeld(false);
    }
  }

  _handleWindowBlur() {
    if (this.rawPreviewHeld) {
      this.setRawPreviewHeld(false);
    }
  }

  _handleWindowResize() {
    if (!this.isOpen || !this.afPointsVisible) return;
    if (this._afResizeRaf) cancelAnimationFrame(this._afResizeRaf);
    this._afResizeRaf = requestAnimationFrame(() => {
      this._afResizeRaf = 0;
      this._repositionAfOverlays();
    });
  }

  setPreviewRev(rev) {
    const n = Number(rev);
    this.previewRev = Number.isFinite(n) && n > 0 ? Math.round(n) : 0;
  }

  _withPreviewRev(url) {
    if (!url || !this.previewRev) return url;
    const sep = url.includes("?") ? "&" : "?";
    return `${url}${sep}_pv=${this.previewRev}`;
  }

  _getCleanupAction() {
    const raw = this.callbacks?.getDefaultAction ? this.callbacks.getDefaultAction() : this.defaultAction;
    return raw === "vault" ? "vault" : "trash";
  }

  open(sets, startIndex = 0, initialCompare = null, options = null) {
    if (!Array.isArray(sets) || !sets.length) return;
    if (options && typeof options.defaultAction === "string") {
      this.defaultAction = options.defaultAction === "vault" ? "vault" : "trash";
    }
    this.singleImageMode = Boolean(options?.singleImageMode);
    this._forceCompareMode = false;
    if (typeof options?.autoAdvance === "boolean") {
      this.autoAdvance = options.autoAdvance;
    } else if (typeof this.callbacks?.getAutoAdvance === "function") {
      this.autoAdvance = Boolean(this.callbacks.getAutoAdvance());
    }
    this.initialFocusedPath = typeof options?.focusedPath === "string" ? options.focusedPath : null;
    this.sets = sets.map((s) => ({ ...s, metas: [...(s.metas || [])] }));
    this.setIndex = Math.max(0, Math.min(this.sets.length - 1, startIndex));
    this.markedPaths.clear();
    this.winnerPaths.clear();
    this.rejectedPaths.clear();
    this.rejectHistory = [];
    this._lastFilmScrollLeft = null;
    this.xmpTarget = "A";
    if (Array.isArray(options?.winnerPaths)) {
      for (const wp of options.winnerPaths) {
        if (wp) this.winnerPaths.add(String(wp));
      }
    }
    if (Array.isArray(options?.rejectedPaths)) {
      for (const rp of options.rejectedPaths) {
        if (rp) this.rejectedPaths.add(String(rp));
      }
    }
    this.zoom = 1;
    this.panX = 0;
    this.panY = 0;
    this.isOpen = true;
    this._resetCompForCurrentSet(initialCompare);
    this.overlayEl.classList.remove("hidden");
    document.addEventListener("keydown", this._onKeyDown, true);
    document.addEventListener("keyup", this._onKeyUp, true);
    window.addEventListener("blur", this._onWindowBlur);
    window.addEventListener("resize", this._onWindowResize);
    this.render();
  }

  close() {
    if (!this.isOpen) return;
    this.isOpen = false;
    this.rawPreviewHeld = false;
    this.singleImageMode = false;
    this.initialFocusedPath = null;
    this.metaA = null;
    this.metaB = null;
    this.xmpTarget = "A";
    this.isOneToOne = false;
    this.eyeJumpIdx = 0;
    this._renderToken++;
    this._faceDrawnRoles.clear();
    this._preloadRing.clear();
    this._lastFilmScrollLeft = null;
    if (this._filmObserver) {
      this._filmObserver.disconnect();
      this._filmObserver = null;
    }
    this.overlayEl.classList.add("hidden");
    this.overlayEl.innerHTML = `
      <div class="rev-topbar" id="rev-topbar">
        <div class="rev-title">
          <strong>Smart Review</strong>
        </div>
        <div class="rev-controls">
          <button class="btn btn-ghost btn-xs" id="btn-review-eye-jump" type="button" disabled title="Jump to 1:1 Eye Focus (E) — click again to cycle faces">Eye 1:1</button>
          <button class="btn btn-ghost btn-xs" id="btn-review-face-overlay" type="button" aria-pressed="false" disabled title="Toggle Face &amp; Eye overlay">Faces</button>
          <button class="btn btn-ghost btn-xs" id="btn-review-af-points" type="button" aria-pressed="false" title="Toggle Camera AF Points (A) · Shift+A to zoom to AF point">AF Points</button>
          <button class="btn btn-ghost btn-xs" id="btn-review-peaking" type="button" aria-pressed="false" title="Toggle Focus Peaking · Shift+Click to cycle color">Peaking</button>
          <button class="btn btn-ghost btn-xs" id="btn-review-blinkies" type="button" aria-pressed="false" title="Toggle Highlight/Shadow Clipping Blinkies (Shift+H)">Blinkies</button>
          <button class="btn btn-ghost btn-xs" id="btn-review-grid" type="button" aria-pressed="false" title="Cycle Composition Guide: 3×3 / Golden Ratio / Crosshair (G)">Grid</button>
        </div>
      </div>
    `;
    document.removeEventListener("keydown", this._onKeyDown, true);
    document.removeEventListener("keyup", this._onKeyUp, true);
    window.removeEventListener("blur", this._onWindowBlur);
    window.removeEventListener("resize", this._onWindowResize);
    if (this._afResizeRaf) {
      cancelAnimationFrame(this._afResizeRaf);
      this._afResizeRaf = 0;
    }
    this._disconnectAfObserver();
    this.callbacks.onClose?.();
  }

  _getCurrentSet() {
    return this.sets[this.setIndex] || null;
  }

  _isSingleImageMode(dupSet = null) {
    const s = dupSet || this._getCurrentSet();
    if (this._forceCompareMode && s?.metas && s.metas.length >= 2) {
      return false;
    }
    return Boolean(
      this.singleImageMode ||
      s?.is_highlights ||
      s?.is_all_photos ||
      s?.is_keyword_search ||
      s?.is_reverse ||
      (s?.metas && s.metas.length <= 1)
    );
  }

  _getBestIndex(dupSet) {
    const metas = dupSet?.metas || [];
    if (!metas.length) return 0;
    if (typeof dupSet.best_index === "number" && dupSet.best_index >= 0 && dupSet.best_index < metas.length) {
      return dupSet.best_index;
    }
    const idx = metas.findIndex((m) => m.is_best);
    return idx >= 0 ? idx : 0;
  }

  _resetCompForCurrentSet(initialCompare = null) {
    const dupSet = this._getCurrentSet();
    if (!dupSet || !dupSet.metas.length) {
      this.leftIdx = 0;
      this.rightIdx = 0;
      return;
    }
    if (this._isSingleImageMode(dupSet)) {
      let startPhotoIdx = 0;
      if (this.initialFocusedPath) {
        const focusedIdx = dupSet.metas.findIndex((m) => m.path === this.initialFocusedPath);
        if (focusedIdx >= 0) startPhotoIdx = focusedIdx;
        this.initialFocusedPath = null;
      } else if (initialCompare && String(initialCompare.setId) === String(dupSet.id)) {
        const idxA = dupSet.metas.findIndex((m) => m.path === initialCompare.pathA);
        if (idxA >= 0) startPhotoIdx = idxA;
      }
      this.leftIdx = startPhotoIdx;
      this.rightIdx = startPhotoIdx;
      this.markedPaths.clear();
      this.zoom = 1;
      this.panX = 0;
      this.panY = 0;
      this.isOneToOne = false;
      this.eyeJumpIdx = 0;
      return;
    }
    if (dupSet.metas.length < 2) {
      this.leftIdx = 0;
      this.rightIdx = 0;
      return;
    }
    const bestIdx = this._getBestIndex(dupSet);
    let leftIdx = bestIdx;
    let rightIdx = bestIdx === 0 ? 1 : 0;

    if (initialCompare && String(initialCompare.setId) === String(dupSet.id)) {
      const idxA = dupSet.metas.findIndex((m) => m.path === initialCompare.pathA);
      const idxB = dupSet.metas.findIndex((m) => m.path === initialCompare.pathB);
      if (idxA >= 0) leftIdx = idxA;
      if (idxB >= 0 && idxB !== leftIdx) rightIdx = idxB;
      else if (leftIdx === rightIdx) rightIdx = leftIdx === 0 ? 1 : 0;
    }

    this.leftIdx = leftIdx;
    this.rightIdx = rightIdx;
    this.markedPaths.clear();
    this.zoom = 1;
    this.panX = 0;
    this.panY = 0;
    this.isOneToOne = false;
    this.eyeJumpIdx = 0;
  }

  swapAB() {
    const dupSet = this._getCurrentSet();
    if (!dupSet || dupSet.metas.length < 2) return;
    const prevLeft = this.leftIdx;
    this.leftIdx = this.rightIdx;
    this.rightIdx = prevLeft;
    this.eyeJumpIdx = 0;
    this.render();
  }

  setCompareIndex(role, idx) {
    const dupSet = this._getCurrentSet();
    if (!dupSet || idx < 0 || idx >= dupSet.metas.length) return;
    if (role === "A") {
      if (idx === this.rightIdx && dupSet.metas.length >= 2) {
        this.rightIdx = this.leftIdx;
      }
      this.leftIdx = idx;
    } else {
      if (idx === this.leftIdx && dupSet.metas.length >= 2) {
        this.leftIdx = this.rightIdx;
      }
      this.rightIdx = idx;
    }
    this.eyeJumpIdx = 0;
    this.render();
  }

  setZoom(nextZoom, keepOneToOne = false) {
    this.zoom = Math.max(1, Math.min(8, Math.round(nextZoom * 100) / 100));
    if (!keepOneToOne) {
      this.isOneToOne = false;
    }
    if (this.zoom <= 1) {
      this.panX = 0;
      this.panY = 0;
      if (!keepOneToOne) this.isOneToOne = false;
    }
    this._syncFaceButtons(this._hasAnyFaces());
    this._applyZoomTransform();
  }

  _getFacesForMeta(meta) {
    return Array.isArray(meta?.faces) ? meta.faces.filter((f) => f && typeof f === "object") : [];
  }

  _hasAnyFaces() {
    return this._getFacesForMeta(this.metaA).length > 0 || this._getFacesForMeta(this.metaB).length > 0;
  }

  _getActiveFaces() {
    const facesB = this._getFacesForMeta(this.metaB);
    if (facesB.length > 0) {
      return {
        faces: facesB,
        role: this.metaA && this.metaB && this.metaA.path !== this.metaB.path ? "B" : "A",
      };
    }
    const facesA = this._getFacesForMeta(this.metaA);
    if (facesA.length > 0) {
      return { faces: facesA, role: "A" };
    }
    return { faces: [], role: "A" };
  }

  _syncFaceButtons(enabled) {
    const hasFaces = Boolean(enabled);
    const eyeBtn = this.overlayEl.querySelector("#btn-review-eye-jump");
    const faceBtn = this.overlayEl.querySelector("#btn-review-face-overlay");
    if (eyeBtn) {
      eyeBtn.disabled = !hasFaces;
      const eyeActive = hasFaces && this.isOneToOne;
      eyeBtn.classList.toggle("active", eyeActive);
      eyeBtn.setAttribute("aria-pressed", String(eyeActive));
    }
    if (faceBtn) {
      faceBtn.disabled = !hasFaces;
      const faceActive = hasFaces && this.showFaceOverlay;
      faceBtn.classList.toggle("active", faceActive);
      faceBtn.setAttribute("aria-pressed", String(faceActive));
    }
  }

  jumpToEyeFocus() {
    if (!this.isOpen) return;
    const { faces, role } = this._getActiveFaces();
    if (!faces.length) return;

    const idx = this.eyeJumpIdx % faces.length;
    const face = faces[idx];
    this.eyeJumpIdx = (idx + 1) % faces.length;

    const { cx, cy } = computeEyeFocusPoint(face);
    const imgs = [...this.overlayEl.querySelectorAll("img.zoomable-img")];
    const targetImg =
      imgs.find((img) => img.dataset.reviewRole === role && img.naturalWidth > 0 && img.clientWidth > 0) ||
      imgs.find((img) => img.naturalWidth > 0 && img.clientWidth > 0);

    const applyJump = (img) => {
      if (!img || !img.naturalWidth || !img.naturalHeight || !img.clientWidth || !img.clientHeight) return;
      const boxW = img.clientWidth;
      const boxH = img.clientHeight;
      const fitScale = Math.min(boxW / img.naturalWidth, boxH / img.naturalHeight);
      const drawW = img.naturalWidth * fitScale;
      const drawH = img.naturalHeight * fitScale;
      if (drawW <= 0 || drawH <= 0) return;

      const factor = img.naturalWidth / drawW;
      const targetZoom = Math.max(1.5, Math.min(8, Math.round(factor * 100) / 100));
      this.isOneToOne = true;
      this.panX = Math.round((0.5 - cx) * drawW * targetZoom);
      this.panY = Math.round((0.5 - cy) * drawH * targetZoom);
      this.setZoom(targetZoom, true);
    };

    if (targetImg) {
      applyJump(targetImg);
      return;
    }

    const pendingImg = imgs.find((img) => img.dataset.reviewRole === role) || imgs[0];
    if (pendingImg) {
      const token = this._renderToken;
      pendingImg.addEventListener(
        "load",
        () => {
          if (this._renderToken !== token) return;
          applyJump(pendingImg);
        },
        { once: true }
      );
    }
  }

  toggleFaceOverlay() {
    if (!this.isOpen || !this._hasAnyFaces()) return;
    this.showFaceOverlay = !this.showFaceOverlay;
    this._syncFaceButtons(true);
    this.overlayEl.querySelectorAll(".face-overlay").forEach((canvas) => {
      canvas.classList.toggle("hidden", !this.showFaceOverlay);
    });
    if (this.showFaceOverlay) {
      this._scheduleFaceOverlays(this._renderToken);
    }
  }

  toggleInfoPanel() {
    if (!this.isOpen) return;
    this.showInfoPanel = !this.showInfoPanel;
    this.render();
  }

  toggleBlinkies() {
    if (!this.isOpen) return false;
    this.showBlinkies = !this.showBlinkies;
    const btn =
      this.overlayEl?.querySelector("#btn-review-blinkies") ||
      document.getElementById("btn-review-blinkies");
    if (btn) {
      btn.classList.toggle("active", this.showBlinkies);
      btn.setAttribute("aria-pressed", String(this.showBlinkies));
    }
    this.overlayEl?.querySelectorAll(".clipping-overlay").forEach((canvas) => {
      canvas.classList.toggle("hidden", !this.showBlinkies);
    });
    if (this.showBlinkies) {
      this._scheduleBlinkiesOverlays(this._renderToken);
    }
    return this.showBlinkies;
  }

  togglePeaking(cycleColor = false) {
    if (!this.isOpen) return false;
    if (cycleColor && this.showPeaking) {
      const colors = Object.keys(PEAKING_COLOR_PALETTE);
      const idx = colors.indexOf(this.peakingColor);
      this.peakingColor = colors[(idx + 1) % colors.length];
      this._peakingDrawnRoles.clear();
      this._schedulePeakingOverlays(this._renderToken);
      return true;
    }
    this.showPeaking = !this.showPeaking;
    const btn =
      this.overlayEl?.querySelector("#btn-review-peaking") ||
      document.getElementById("btn-review-peaking");
    if (btn) {
      btn.classList.toggle("active", this.showPeaking);
      btn.setAttribute("aria-pressed", String(this.showPeaking));
    }
    this.overlayEl?.querySelectorAll(".peaking-overlay").forEach((canvas) => {
      canvas.classList.toggle("hidden", !this.showPeaking);
    });
    if (this.showPeaking) {
      this._schedulePeakingOverlays(this._renderToken);
    }
    return this.showPeaking;
  }

  cycleCompositionGrid() {
    if (!this.isOpen) return "off";
    const idx = COMPOSITION_MODES.indexOf(this.compositionMode);
    this.compositionMode = COMPOSITION_MODES[(idx + 1) % COMPOSITION_MODES.length];
    const active = this.compositionMode !== "off";
    const btn =
      this.overlayEl?.querySelector("#btn-review-grid") ||
      document.getElementById("btn-review-grid");
    if (btn) {
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", String(active));
      btn.textContent = COMPOSITION_LABELS[this.compositionMode] || "Grid";
    }
    this._renderCompositionOverlays();
    return this.compositionMode;
  }

  _renderCompositionOverlays() {
    this.overlayEl?.querySelectorAll("svg.composition-overlay").forEach((svg) => {
      renderCompositionGrid(svg, this.compositionMode);
    });
  }

  _schedulePeakingOverlays(token) {
    if (this._renderToken !== token || !this.showPeaking || !this.overlayEl) return;
    const imgs = this.overlayEl.querySelectorAll("img[data-review-role]");
    imgs.forEach((img) => {
      const role = img.dataset.reviewRole;
      if (!role || this._peakingDrawnRoles.has(role)) return;
      const draw = () => {
        if (this._renderToken !== token || !this.showPeaking) return;
        this._drawReviewPeaking(role, img, token);
      };
      if (img.complete && img.naturalWidth > 0) {
        draw();
      } else {
        img.addEventListener("load", draw, { once: true });
      }
    });
  }

  _drawReviewPeaking(role, img, token) {
    if (this._renderToken !== token || !img || !img.naturalWidth || !img.naturalHeight) return;
    const canvas = this.overlayEl?.querySelector(`canvas.peaking-overlay[data-peaking-role="${role}"]`);
    if (!canvas) return;
    const maxDim = 640;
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
    const [pkR, pkG, pkB] = PEAKING_COLOR_PALETTE[this.peakingColor] || PEAKING_COLOR_PALETTE.green;
    for (let y = 1; y < h - 1; y++) {
      const rowPrev = (y - 1) * w;
      const rowCurr = y * w;
      const rowNext = (y + 1) * w;
      for (let x = 1; x < w - 1; x++) {
        const gx =
          -gray[rowPrev + x - 1] + gray[rowPrev + x + 1]
          - 2 * gray[rowCurr + x - 1] + 2 * gray[rowCurr + x + 1]
          - gray[rowNext + x - 1] + gray[rowNext + x + 1];
        const gy =
          -gray[rowPrev + x - 1] - 2 * gray[rowPrev + x] - gray[rowPrev + x + 1]
          + gray[rowNext + x - 1] + 2 * gray[rowNext + x] + gray[rowNext + x + 1];
        const mag = Math.abs(gx) + Math.abs(gy);
        if (mag > threshold) {
          const idx = (rowCurr + x) * 4;
          out[idx] = pkR;
          out[idx + 1] = pkG;
          out[idx + 2] = pkB;
          out[idx + 3] = Math.min(245, 130 + ((mag - threshold) >> 1));
        }
      }
    }
    ctx.putImageData(outImg, 0, 0);
    this._peakingDrawnRoles.add(role);
  }

  _scheduleBlinkiesOverlays(token) {
    if (this._renderToken !== token || !this.showBlinkies || !this.overlayEl) return;
    const imgs = this.overlayEl.querySelectorAll("img[data-review-role]");
    imgs.forEach((img) => {
      const role = img.dataset.reviewRole;
      if (!role || this._blinkiesDrawnRoles.has(role)) return;
      const draw = () => {
        if (this._renderToken !== token || !this.showBlinkies) return;
        const canvas = this.overlayEl?.querySelector(`canvas.clipping-overlay[data-clipping-role="${role}"]`);
        if (!canvas) return;
        renderClippingBlinkies(img, canvas);
        this._blinkiesDrawnRoles.add(role);
      };
      if (img.complete && img.naturalWidth > 0) {
        draw();
      } else {
        img.addEventListener("load", draw, { once: true });
      }
    });
  }

  _disconnectAfObserver() {
    if (this._afResizeObserver) {
      this._afResizeObserver.disconnect();
      this._afResizeObserver = null;
    }
  }

  _setAfPointsCache(path, exif) {
    if (!path || !exif || typeof exif !== "object") return;
    const entry = {
      af_camera_brand: exif.af_camera_brand ?? null,
      af_mode: exif.af_mode ?? null,
      af_points: Array.isArray(exif.af_points) ? exif.af_points : [],
    };
    if (this._afPointsCache.has(path)) {
      this._afPointsCache.delete(path);
    } else if (this._afPointsCache.size >= 200) {
      const oldest = this._afPointsCache.keys().next().value;
      if (oldest !== undefined) this._afPointsCache.delete(oldest);
    }
    this._afPointsCache.set(path, entry);
  }

  async _fetchAfData(path) {
    if (!path) return null;
    if (this._afPointsCache.has(path)) return this._afPointsCache.get(path);
    const cachedExif = this._exifCache.get(path);
    if (cachedExif) {
      this._setAfPointsCache(path, cachedExif);
      return this._afPointsCache.get(path);
    }
    try {
      const resp = await fetch(`/api/exif?path=${encodeURIComponent(path)}`);
      if (!resp.ok) return null;
      const exif = await resp.json();
      if (this._exifCache.size >= 200) {
        const firstKey = this._exifCache.keys().next().value;
        if (firstKey !== undefined) this._exifCache.delete(firstKey);
      }
      this._exifCache.set(path, exif);
      this._setAfPointsCache(path, exif);
      return this._afPointsCache.get(path);
    } catch {
      return null;
    }
  }

  _getCurrentAfMeta() {
    const afA = this.metaA?.path ? this._afPointsCache.get(this.metaA.path) || null : null;
    const afB = this.metaB?.path ? this._afPointsCache.get(this.metaB.path) || null : null;
    const hasA = Array.isArray(afA?.af_points) && afA.af_points.length > 0;
    const hasB = Array.isArray(afB?.af_points) && afB.af_points.length > 0;
    const known = Boolean(afA || (!this.metaA?.path && afB));
    const brand = formatAfBrandLabel(afA?.af_camera_brand || afB?.af_camera_brand || "");
    return { hasAny: hasA || hasB, known, brand };
  }

  _syncAfButton() {
    const btn = this.overlayEl?.querySelector("#btn-review-af-points") || document.getElementById("btn-review-af-points");
    if (!btn) return;
    const { hasAny, known, brand } = this._getCurrentAfMeta();
    const disabled = known && !hasAny;
    btn.disabled = disabled;
    const active = !disabled && this.afPointsVisible;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
    if (disabled) {
      btn.title = "No Camera AF Points available in EXIF";
    } else if (hasAny && brand) {
      btn.title = `AF (${brand}) — Toggle Camera AF Points (A) · Shift+A to jump 1:1`;
    } else {
      btn.title = "Toggle Camera AF Points (A) · Shift+A to jump 1:1";
    }
  }

  toggleAfPoints() {
    if (!this.isOpen) return;
    const { hasAny, known } = this._getCurrentAfMeta();
    if (known && !hasAny) return;
    this.afPointsVisible = !this.afPointsVisible;
    this._syncAfButton();
    if (this.afPointsVisible) {
      this._scheduleAfOverlays(this._renderToken);
    } else {
      this._disconnectAfObserver();
      this.overlayEl?.querySelectorAll(".af-point-overlay").forEach((el) => {
        el.classList.add("hidden");
        el.replaceChildren();
      });
    }
  }

  async _prefetchCurrentAfState(token) {
    const paths = [];
    if (this.metaA?.path) paths.push(this.metaA.path);
    if (this.metaB?.path && this.metaB.path !== this.metaA?.path) paths.push(this.metaB.path);
    if (!paths.length) return;
    await Promise.all(paths.map((p) => this._fetchAfData(p)));
    if (this._renderToken !== token || !this.isOpen) return;
    this._syncAfButton();
  }

  _repositionAfOverlays() {
    if (!this.isOpen || !this.afPointsVisible || !this.overlayEl) return;
    const imgs = this.overlayEl.querySelectorAll("img[data-review-role]");
    imgs.forEach((img) => {
      const role = img.dataset.reviewRole;
      if (!role || !img.complete || !img.naturalWidth) return;
      const meta = role === "B" ? this.metaB : this.metaA;
      const afData = meta?.path ? this._afPointsCache.get(meta.path) : null;
      const overlayEl = this.overlayEl.querySelector(`.af-point-overlay[data-af-role="${role}"]`);
      if (overlayEl) {
        renderAfPointOverlay(overlayEl, img, afData, this.afPointsVisible);
      }
    });
    this._applyZoomTransform();
  }

  _scheduleAfOverlays(token) {
    if (this._renderToken !== token || !this.afPointsVisible || !this.overlayEl) return;
    this._disconnectAfObserver();
    const imgs = this.overlayEl.querySelectorAll("img[data-review-role]");
    if (typeof ResizeObserver !== "undefined") {
      this._afResizeObserver = new ResizeObserver(() => {
        if (this._renderToken !== token || !this.isOpen || !this.afPointsVisible) return;
        this._repositionAfOverlays();
      });
    }
    imgs.forEach((img) => {
      const role = img.dataset.reviewRole;
      if (!role) return;
      const stage = img.closest(".rev-img-stage, .wipe-layer");
      if (this._afResizeObserver && stage) {
        this._afResizeObserver.observe(stage);
      }
      const meta = role === "B" ? this.metaB : this.metaA;
      if (!meta?.path) return;
      const renderNow = async () => {
        const afData = await this._fetchAfData(meta.path);
        if (this._renderToken !== token || !this.afPointsVisible) return;
        this._syncAfButton();
        const overlayEl = this.overlayEl.querySelector(`.af-point-overlay[data-af-role="${role}"]`);
        if (!overlayEl) return;
        if (img.complete && img.naturalWidth > 0) {
          renderAfPointOverlay(overlayEl, img, afData, this.afPointsVisible);
          this._applyZoomTransform();
        } else {
          img.addEventListener(
            "load",
            () => {
              if (this._renderToken !== token || !this.afPointsVisible) return;
              renderAfPointOverlay(overlayEl, img, afData, this.afPointsVisible);
              this._applyZoomTransform();
            },
            { once: true }
          );
        }
      };
      renderNow();
    });
  }

  async zoomToAfPoint() {
    if (!this.isOpen || !this.metaA?.path) return;
    const token = this._renderToken;
    const afData = await this._fetchAfData(this.metaA.path);
    if (this._renderToken !== token || !this.isOpen) return;
    const points = Array.isArray(afData?.af_points) ? afData.af_points.filter((p) => p && typeof p === "object") : [];
    if (!points.length) return;

    const pt = points.find((p) => p.selected) || points[0];
    const pw = Number.isFinite(Number(pt.w)) && Number(pt.w) > 0 ? Number(pt.w) : 0;
    const ph = Number.isFinite(Number(pt.h)) && Number(pt.h) > 0 ? Number(pt.h) : 0;
    const cx = Math.max(0, Math.min(1, (Number(pt.x) || 0) + pw * 0.5));
    const cy = Math.max(0, Math.min(1, (Number(pt.y) || 0) + ph * 0.5));

    const imgs = [...this.overlayEl.querySelectorAll("img.zoomable-img")];
    const targetImg =
      imgs.find((img) => img.dataset.reviewRole === "A" && img.naturalWidth > 0 && img.clientWidth > 0) ||
      imgs.find((img) => img.naturalWidth > 0 && img.clientWidth > 0);

    const applyJump = (img) => {
      if (!img || !img.naturalWidth || !img.naturalHeight || !img.clientWidth || !img.clientHeight) return;
      const boxW = img.clientWidth;
      const boxH = img.clientHeight;
      const fitScale = Math.min(boxW / img.naturalWidth, boxH / img.naturalHeight);
      const drawW = img.naturalWidth * fitScale;
      const drawH = img.naturalHeight * fitScale;
      if (drawW <= 0 || drawH <= 0) return;

      const factor = img.naturalWidth / drawW;
      const targetZoom = Math.max(2, Math.min(8, Math.round(factor * 100) / 100));
      this.isOneToOne = true;
      this.panX = Math.round((0.5 - cx) * drawW * targetZoom);
      this.panY = Math.round((0.5 - cy) * drawH * targetZoom);
      this.setZoom(targetZoom, true);
    };

    if (targetImg) {
      applyJump(targetImg);
      return;
    }

    const pendingImg = imgs.find((img) => img.dataset.reviewRole === "A") || imgs[0];
    if (pendingImg) {
      pendingImg.addEventListener(
        "load",
        () => {
          if (this._renderToken !== token) return;
          applyJump(pendingImg);
        },
        { once: true }
      );
    }
  }

  _scheduleReviewHistograms(token) {
    if (this._renderToken !== token || !this.showInfoPanel) return;
    const imgs = this.overlayEl.querySelectorAll("img[data-review-role]");
    imgs.forEach((img) => {
      const role = img.dataset.reviewRole;
      if (!role) return;
      const roleLower = role.toLowerCase();
      const draw = () => {
        if (this._renderToken !== token || !this.showInfoPanel) return;
        const canvas = this.overlayEl.querySelector(`#rev-hist-canvas-${roleLower}`);
        const badge = this.overlayEl.querySelector(`#rev-hist-badge-${roleLower}`);
        if (canvas) renderProHistogram(img, canvas, badge);
      };
      if (img.complete && img.naturalWidth > 0) {
        draw();
      } else {
        img.addEventListener("load", draw, { once: true });
      }
    });
  }

  async _loadReviewExif(meta, token) {
    if (!meta?.path || !this.showInfoPanel) return;
    const targetEl = this.overlayEl.querySelector("#rev-info-exif");
    if (!targetEl) return;

    let exif = this._exifCache.get(meta.path);
    if (!exif) {
      try {
        const resp = await fetch(`/api/exif?path=${encodeURIComponent(meta.path)}`);
        if (resp.ok) {
          exif = await resp.json();
          if (this._exifCache.size > 120) {
            const firstKey = this._exifCache.keys().next().value;
            if (firstKey !== undefined) this._exifCache.delete(firstKey);
          }
          this._exifCache.set(meta.path, exif);
          this._setAfPointsCache(meta.path, exif);
        }
      } catch {
        exif = null;
      }
    }
    if (this._renderToken !== token || !this.showInfoPanel) return;
    const liveEl = this.overlayEl.querySelector("#rev-info-exif");
    if (!liveEl) return;

    if (!exif || !exif.has_exif) {
      liveEl.innerHTML = `<div class="rev-info-empty">No EXIF camera metadata</div>`;
      return;
    }

    const rows = [];
    if (exif.camera) rows.push(["Camera", exif.camera]);
    if (exif.lens_model) rows.push(["Lens", exif.lens_model]);
    const optic = [exif.focal_length, exif.fnumber, exif.exposure, exif.iso ? `ISO ${exif.iso}` : null]
      .filter(Boolean)
      .join(" · ");
    if (optic) rows.push(["Exposure", optic]);
    if (exif.date_taken || exif.datetime) rows.push(["Captured", exif.date_taken || exif.datetime]);
    if (exif.gps_place) rows.push(["Location", exif.gps_place]);
    else if (exif.gps_text) rows.push(["GPS", exif.gps_text]);

    if (!rows.length) {
      liveEl.innerHTML = `<div class="rev-info-empty">No EXIF camera metadata</div>`;
      return;
    }
    liveEl.innerHTML = rows
      .map(
        ([k, v]) =>
          `<div class="rev-info-row"><span class="rev-info-k">${escapeHtml(k)}</span><span class="rev-info-v" title="${escapeHtml(String(v))}">${escapeHtml(String(v))}</span></div>`
      )
      .join("");
  }

  _buildInfoPanelHtml(leftMeta, rightMeta, isSingle) {
    if (!this.showInfoPanel || !leftMeta) return "";
    const histSection = isSingle
      ? `
        <div class="rev-info-section">
          <div class="rev-info-head">
            <span>RGB &amp; Luminance</span>
            <span class="exposure-badge" id="rev-hist-badge-a">&hellip;</span>
          </div>
          <canvas class="histogram-canvas rev-hist-canvas" id="rev-hist-canvas-a" width="256" height="88"></canvas>
        </div>
      `
      : `
        <div class="rev-info-section">
          <div class="rev-info-head">
            <span>Histogram A</span>
            <span class="exposure-badge" id="rev-hist-badge-a">&hellip;</span>
          </div>
          <canvas class="histogram-canvas rev-hist-canvas-sm" id="rev-hist-canvas-a" width="256" height="64"></canvas>
          <div class="rev-info-head" style="margin-top:8px;">
            <span>Histogram B</span>
            <span class="exposure-badge" id="rev-hist-badge-b">&hellip;</span>
          </div>
          <canvas class="histogram-canvas rev-hist-canvas-sm" id="rev-hist-canvas-b" width="256" height="64"></canvas>
        </div>
      `;

    const metricRows = [];
    if (typeof leftMeta.quality_score === "number") {
      metricRows.push(["Quality", `Q${Math.round(leftMeta.quality_score)} / 100`]);
    }
    if (typeof leftMeta.aesthetic_score === "number" && Number.isFinite(leftMeta.aesthetic_score)) {
      metricRows.push(["Aesthetic", `${Math.round(leftMeta.aesthetic_score)}/100`]);
    }
    if (typeof leftMeta.sharpness === "number" && leftMeta.sharpness > 0) {
      metricRows.push(["Sharpness", String(Math.round(leftMeta.sharpness))]);
    }
    if (typeof leftMeta.primary_eye_sharpness === "number" && leftMeta.primary_eye_sharpness > 0) {
      metricRows.push(["Eye Focus", String(Math.round(leftMeta.primary_eye_sharpness))]);
    }
    if (Array.isArray(leftMeta.people) && leftMeta.people.length) {
      const seenP = new Set();
      const pNames = [];
      for (const p of leftMeta.people) {
        const nm = String(p?.name || "").trim();
        if (!nm || seenP.has(nm.toLowerCase())) continue;
        seenP.add(nm.toLowerCase());
        pNames.push(p?.is_priority ? `★ ${nm}` : nm);
      }
      if (pNames.length) metricRows.push(["People", pNames.join(", ")]);
    }
    const _REVIEW_NOISE_TAG_TOKENS = new Set([
      "darktable",
      "format",
      "dupfinder",
      "auto",
      "ai",
      "scene",
      "subject",
      "person",
      "changed",
      "exported",
      "skipped",
      "style",
      "raw",
      "arw",
      "cr2",
      "cr3",
      "nef",
      "dng",
      "raf",
      "orf",
      "rw2",
      "pef",
      "jpg",
      "jpeg",
      "heic",
    ]);
    const cleanXmpTags = [];
    if (Array.isArray(leftMeta.xmp_tags) && leftMeta.xmp_tags.length) {
      const seenT = new Set();
      for (const raw of leftMeta.xmp_tags) {
        const full = String(raw || "").trim();
        if (!full) continue;
        const lowFull = full.toLowerCase();
        if (lowFull.startsWith("darktable|") || lowFull.startsWith("darktable/")) continue;
        const parts = full.split(/[|/]/).map((p) => p.trim()).filter(Boolean);
        const leaf = parts.length ? parts[parts.length - 1] : full;
        const lowLeaf = leaf.toLowerCase();
        if (!leaf || _REVIEW_NOISE_TAG_TOKENS.has(lowFull) || _REVIEW_NOISE_TAG_TOKENS.has(lowLeaf)) continue;
        if (seenT.has(lowLeaf)) continue;
        seenT.add(lowLeaf);
        cleanXmpTags.push({ leaf, full });
      }
      if (cleanXmpTags.length) {
        metricRows.push(["XMP Tags", cleanXmpTags.slice(0, 6).map((t) => `#${t.leaf}`).join(" ")]);
      }
    }
    {
      const gazeParts = [];
      if (leftMeta.any_looking_at_camera) gazeParts.push("Eye Contact");
      else if (leftMeta.any_looking_away) gazeParts.push("Looking Away");
      const poseMap = { frontal: "Frontal", angled: "Angled", profile: "Profile" };
      const poseLbl = poseMap[String(leftMeta.head_pose || "").toLowerCase()];
      if (poseLbl) gazeParts.push(poseLbl);
      const portraitMap = { closeup: "Closeup", single: "Single", group: "Group" };
      const portLbl = portraitMap[String(leftMeta.portrait_type || "").toLowerCase()];
      if (portLbl) gazeParts.push(`Portrait: ${portLbl}`);
      if (gazeParts.length) metricRows.push(["Gaze / Pose", gazeParts.join(" · ")]);
    }
    if (leftMeta.any_smiling || leftMeta.any_mouth_open || leftMeta.any_wink || leftMeta.any_eyes_closed) {
      const expr = [];
      if (leftMeta.any_smiling) expr.push("Smile");
      if (leftMeta.any_mouth_open) expr.push("Mouth Open");
      if (leftMeta.any_wink) expr.push("Wink");
      if (leftMeta.any_eyes_closed) expr.push("Eyes Closed");
      metricRows.push(["Expression", expr.join(" · ")]);
    }
    {
      const expMap = {
        balanced: "Balanced",
        overexposed: "Overexposed",
        underexposed: "Underexposed",
        backlit: "Backlit",
      };
      const expLbl = expMap[String(leftMeta.exposure_status || "").toLowerCase()];
      if (expLbl) metricRows.push(["Exposure", expLbl]);
    }
    if (leftMeta.is_tilted_horizon === true) {
      const deg = Math.abs(Number(leftMeta.horizon_tilt_deg || 0));
      metricRows.push(["Horizon", `Tilted ${deg.toFixed(1)}°`]);
    }
    if (String(leftMeta.clutter_type || "").trim()) {
      const rawClutter = String(leftMeta.clutter_type).trim().toLowerCase();
      const clutterMap = {
        screenshot: "Screenshot",
        document: "Document",
        meme: "Meme",
        pocket_shot: "Pocket Shot",
        motion_blur: "Motion Blur",
      };
      const clutterLbl =
        clutterMap[rawClutter] || rawClutter.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
      const conf = Number(leftMeta.clutter_confidence);
      const clutterText =
        Number.isFinite(conf) && conf > 0 ? `${clutterLbl} (${Math.round(conf * 100)}%)` : clutterLbl;
      metricRows.push(["Clutter (AI)", clutterText]);
    }
    metricRows.push(["Resolution", formatRes(leftMeta.resolution)]);
    metricRows.push(["File Size", formatBytes(leftMeta.size)]);
    if (typeof leftMeta.lr_rating === "number" && leftMeta.lr_rating > 0) {
      metricRows.push(["Catalog", `${"★".repeat(Math.min(5, leftMeta.lr_rating))}${leftMeta.lr_pick === 1 ? " · Pick" : ""}`]);
    } else if (leftMeta.lr_pick === 1) {
      metricRows.push(["Catalog", "Picked"]);
    }
    if (leftMeta.pick_reason) {
      metricRows.push(["Reason", leftMeta.pick_reason]);
    } else if (leftMeta.best_reason) {
      metricRows.push(["Ranking", leftMeta.best_reason]);
    }

    const metricsHtml = metricRows
      .map(
        ([k, v]) =>
          `<div class="rev-info-row"><span class="rev-info-k">${escapeHtml(k)}</span><span class="rev-info-v" title="${escapeHtml(String(v))}">${escapeHtml(String(v))}</span></div>`
      )
      .join("");

    const tags = cleanXmpTags.slice(0, 12);
    const tagsHtml = tags.length
      ? `
        <div class="rev-info-section">
          <div class="rev-info-head"><span>XMP Tags (${tags.length})</span></div>
          <div class="rev-info-tags">${tags.map((t) => `<span class="xmp-tag-pill" title="${escapeHtml(t.full)}">#${escapeHtml(t.leaf)}</span>`).join("")}</div>
        </div>
      `
      : "";

    return `
      <aside class="rev-info-panel" id="rev-info-panel" aria-label="Histogram &amp; Metadata">
        ${histSection}
        <div class="rev-info-section">
          <div class="rev-info-head"><span>EXIF &amp; Camera${isSingle ? "" : " (A)"}</span></div>
          <div class="rev-info-rows" id="rev-info-exif"><div class="rev-info-empty">Loading EXIF&hellip;</div></div>
        </div>
        <div class="rev-info-section">
          <div class="rev-info-head"><span>Quality &amp; Culling${isSingle ? "" : " (A)"}</span></div>
          <div class="rev-info-rows">${metricsHtml}</div>
        </div>
        ${tagsHtml}
      </aside>
    `;
  }

  _scheduleFaceOverlays(token) {
    if (this._renderToken !== token || !this.showFaceOverlay) return;
    const imgs = this.overlayEl.querySelectorAll("img[data-review-role]");
    imgs.forEach((img) => {
      const role = img.dataset.reviewRole;
      if (!role || this._faceDrawnRoles.has(role)) return;
      const draw = () => {
        if (this._renderToken !== token || !this.showFaceOverlay) return;
        this._renderFaceOverlayFromImage(role, img, token);
      };
      if (img.complete && img.naturalWidth > 0) {
        draw();
      } else {
        img.addEventListener("load", draw, { once: true });
      }
    });
  }

  _renderFaceOverlayFromImage(role, img, token) {
    if (this._renderToken !== token || !img || !img.naturalWidth || !img.naturalHeight) return;
    const canvas = this.overlayEl.querySelector(`canvas.face-overlay[data-face-role="${role}"]`);
    if (!canvas) return;
    const meta = role === "B" ? this.metaB : this.metaA;
    const faces = this._getFacesForMeta(meta);
    drawFaceOverlayOnCanvas(canvas, img, faces);
    this._faceDrawnRoles.add(role);
  }

  _applyZoomTransform() {
    const readout = this.overlayEl.querySelector("#rev-zoom-text");
    if (readout) readout.textContent = `${Math.round(this.zoom * 100)}%`;
    const transform = `translate3d(${this.panX}px, ${this.panY}px, 0) scale(${this.zoom})`;
    this.overlayEl.querySelectorAll(".zoomable-img, .peaking-overlay, .clipping-overlay, .composition-overlay, .face-overlay, .af-point-overlay").forEach((elNode) => {
      elNode.style.transform = transform;
    });
    const zoomed = this.zoom > 1;
    this.overlayEl.querySelectorAll(".rev-img-stage, .rev-wipe-stage").forEach((s) => {
      s.classList.toggle("zoomed", zoomed);
    });
  }

  markKeep(side) {
    const dupSet = this._getCurrentSet();
    if (!dupSet || dupSet.metas.length < 2) return;
    const keepIdx = side === "left" ? this.leftIdx : this.rightIdx;
    this.markedPaths.clear();
    dupSet.metas.forEach((m, idx) => {
      if (idx !== keepIdx && !m.is_protected) this.markedPaths.add(m.path);
    });
    this.render();
  }

  toggleMarkCurrent() {
    const dupSet = this._getCurrentSet();
    if (!dupSet || !dupSet.metas.length) return;
    const meta = dupSet.metas[this.leftIdx] || dupSet.metas[0];
    if (!meta || meta.is_protected) return;
    if (this.markedPaths.has(meta.path)) {
      this.markedPaths.delete(meta.path);
    } else {
      this.markedPaths.add(meta.path);
    }
    this.render();
  }

  rejectSlot(role) {
    const dupSet = this._getCurrentSet();
    if (!dupSet || !Array.isArray(dupSet.metas) || dupSet.metas.length < 2) return;
    const isLeft = role === "left";
    const targetIdx = isLeft ? this.leftIdx : this.rightIdx;
    const otherIdx = isLeft ? this.rightIdx : this.leftIdx;
    const targetMeta = dupSet.metas[targetIdx];
    if (!targetMeta || !targetMeta.path || targetMeta.is_protected) return;

    const rejPath = targetMeta.path;
    this.rejectedPaths.add(rejPath);
    this.markedPaths.add(rejPath);
    this.rejectHistory.push({ path: rejPath, role: isLeft ? "left" : "right", idx: targetIdx });

    // Slide the next non-rejected photo from the stack into the vacated slot
    const n = dupSet.metas.length;
    const startSearch = (Math.max(this.leftIdx, this.rightIdx) + 1) % n;
    let nextIdx = -1;
    for (let step = 0; step < n; step++) {
      const cand = (startSearch + step) % n;
      if (cand === otherIdx) continue;
      const m = dupSet.metas[cand];
      if (m && m.path && !this.rejectedPaths.has(m.path)) {
        nextIdx = cand;
        break;
      }
    }

    if (nextIdx >= 0) {
      if (isLeft) this.leftIdx = nextIdx;
      else this.rightIdx = nextIdx;
      this.eyeJumpIdx = 0;
    }

    const activeRemaining = dupSet.metas.filter((m) => m && m.path && !this.rejectedPaths.has(m.path));
    const soleWinnerPath = activeRemaining.length === 1 ? activeRemaining[0].path : null;
    this.callbacks?.onRejectPhoto?.(rejPath, soleWinnerPath);
    this.render();
  }

  undoLastReject() {
    if (!this.rejectHistory.length) return;
    const last = this.rejectHistory.pop();
    if (!last || !last.path) return;
    this.rejectedPaths.delete(last.path);
    this.markedPaths.delete(last.path);
    const dupSet = this._getCurrentSet();
    if (dupSet && Array.isArray(dupSet.metas) && last.idx >= 0 && last.idx < dupSet.metas.length) {
      if (last.role === "left" && last.idx !== this.rightIdx) this.leftIdx = last.idx;
      else if (last.role === "right" && last.idx !== this.leftIdx) this.rightIdx = last.idx;
    }
    this.callbacks?.onUnrejectPhoto?.(last.path);
    this.render();
  }

  async cleanupCurrentAndAdvance() {
    if (this.busy) return;
    const dupSet = this._getCurrentSet();
    if (!dupSet || !dupSet.metas.length) return;

    const isSingle = this._isSingleImageMode(dupSet);
    if (!isSingle && dupSet.metas.length < 2) return;

    const bestIdx = this._getBestIndex(dupSet);
    let toProcess = [...this.markedPaths].filter((p) =>
      dupSet.metas.some((m) => m.path === p && !m.is_protected)
    );
    if (!toProcess.length && !isSingle) {
      toProcess = dupSet.metas.filter((m, idx) => idx !== bestIdx && !m.is_protected).map((m) => m.path);
    }
    if (!toProcess.length) return;

    const actionMode = this._getCleanupAction();
    this.busy = true;
    this._updateBusyUI(true, actionMode);
    try {
      const handler = this.callbacks.onCleanupPaths || this.callbacks.onTrashPaths;
      const ok = await handler?.(toProcess, actionMode);
      if (ok !== false) {
        if (isSingle) {
          const removedSet = new Set(toProcess);
          dupSet.metas = dupSet.metas.filter((m) => !removedSet.has(m.path));
          toProcess.forEach((p) => this.markedPaths.delete(p));
          if (!dupSet.metas.length) {
            this.sets.splice(this.setIndex, 1);
            if (!this.sets.length) {
              this.close();
              return;
            }
            if (this.setIndex >= this.sets.length) {
              this.setIndex = this.sets.length - 1;
            }
            this._resetCompForCurrentSet();
          } else {
            this.leftIdx = Math.max(0, Math.min(dupSet.metas.length - 1, this.leftIdx));
            this.rightIdx = this.leftIdx;
            this.zoom = 1;
            this.panX = 0;
            this.panY = 0;
            this.isOneToOne = false;
            this.eyeJumpIdx = 0;
          }
        } else {
          this.sets.splice(this.setIndex, 1);
          if (!this.sets.length) {
            this.close();
            return;
          }
          if (this.setIndex >= this.sets.length) {
            this.setIndex = this.sets.length - 1;
          }
          this._resetCompForCurrentSet();
        }
      }
    } finally {
      this.busy = false;
      if (this.isOpen) this.render();
    }
  }

  async trashCurrentAndAdvance() {
    return this.cleanupCurrentAndAdvance();
  }

  async ignoreCurrentSet() {
    if (this.busy) return;
    const dupSet = this._getCurrentSet();
    if (!dupSet) return;
    const paths = (dupSet.metas || []).map((m) => m.path).filter(Boolean);
    if (!paths.length) return;

    this.busy = true;
    this._updateBusyUI(true, "ignore");
    try {
      const ok = await this.callbacks.onIgnoreSet?.(paths, dupSet);
      if (ok !== false) {
        this.sets.splice(this.setIndex, 1);
        if (!this.sets.length) {
          this.close();
          return;
        }
        if (this.setIndex >= this.sets.length) {
          this.setIndex = this.sets.length - 1;
        }
        this._resetCompForCurrentSet();
      }
    } finally {
      this.busy = false;
      if (this.isOpen) this.render();
    }
  }

  nextSet() {
    const dupSet = this._getCurrentSet();
    if (this._isSingleImageMode(dupSet) && dupSet && this.leftIdx < dupSet.metas.length - 1) {
      this.leftIdx++;
      this.rightIdx = this.leftIdx;
      this.zoom = 1;
      this.panX = 0;
      this.panY = 0;
      this.isOneToOne = false;
      this.eyeJumpIdx = 0;
      this.render();
      return;
    }
    if (this.setIndex < this.sets.length - 1) {
      this.setIndex++;
      this._resetCompForCurrentSet();
      this.render();
    }
  }

  prevSet() {
    const dupSet = this._getCurrentSet();
    if (this._isSingleImageMode(dupSet) && dupSet && this.leftIdx > 0) {
      this.leftIdx--;
      this.rightIdx = this.leftIdx;
      this.zoom = 1;
      this.panX = 0;
      this.panY = 0;
      this.isOneToOne = false;
      this.eyeJumpIdx = 0;
      this.render();
      return;
    }
    if (this.setIndex > 0) {
      this.setIndex--;
      this._resetCompForCurrentSet();
      this.render();
    }
  }

  _canAdvanceSingle() {
    const dupSet = this._getCurrentSet();
    if (!this._isSingleImageMode(dupSet) || !dupSet) return false;
    return this.leftIdx < dupSet.metas.length - 1 || this.setIndex < this.sets.length - 1;
  }

  setAutoAdvance(enabled, { notify = true } = {}) {
    this.autoAdvance = Boolean(enabled);
    if (notify) {
      this.callbacks?.onSetAutoAdvance?.(this.autoAdvance);
    }
    const btn = this.overlayEl.querySelector("#rev-btn-auto-advance");
    if (btn) {
      btn.classList.toggle("active", this.autoAdvance);
      btn.setAttribute("aria-pressed", this.autoAdvance ? "true" : "false");
      btn.textContent = this.autoAdvance ? "Auto-Advance: On" : "Auto-Advance";
    }
  }

  togglePickCurrent() {
    const target = this.metaA;
    if (!target?.path) return;
    const path = target.path;
    const isNowWinner = !this.winnerPaths.has(path);
    if (isNowWinner) {
      this.winnerPaths.add(path);
      this.rejectedPaths.delete(path);
      this.markedPaths.delete(path);
    } else {
      this.winnerPaths.delete(path);
    }
    this.callbacks?.onToggleWinner?.(path);
    if (isNowWinner && this.autoAdvance && this._canAdvanceSingle()) {
      this.nextSet();
    } else {
      this.render();
    }
  }

  toggleRejectCurrent() {
    const target = this.metaA;
    if (!target?.path) return;
    const path = target.path;
    const isNowRejected = !this.rejectedPaths.has(path);
    if (isNowRejected) {
      this.rejectedPaths.add(path);
      this.winnerPaths.delete(path);
    } else {
      this.rejectedPaths.delete(path);
    }
    this.callbacks?.onToggleLoser?.(path);
    if (isNowRejected && this.autoAdvance && this._canAdvanceSingle()) {
      this.nextSet();
    } else {
      this.render();
    }
  }

  unflagCurrent() {
    const target = this.metaA;
    if (!target?.path) return;
    const path = target.path;
    const hadWinner = this.winnerPaths.delete(path);
    const hadRejected = this.rejectedPaths.delete(path);
    if (hadWinner || hadRejected) {
      this.callbacks?.onUnflagPhoto?.(path);
      this.render();
    }
  }

  _preloadUpcomingSinglePhotos(metas, currentIdx) {
    if (!Array.isArray(metas) || metas.length <= 1) return;
    for (const offset of [1, 2, 3, -1]) {
      const idx = currentIdx + offset;
      if (idx < 0 || idx >= metas.length) continue;
      const m = metas[idx];
      if (!m?.path) continue;
      const url = this._withPreviewRev(`/api/image?path=${encodeURIComponent(m.path)}&max_dim=1600`);
      if (this._preloadRing.has(url)) continue;
      if (this._preloadRing.size >= 8) {
        const oldestKey = this._preloadRing.keys().next().value;
        if (oldestKey) this._preloadRing.delete(oldestKey);
      }
      const pre = new Image();
      pre.decoding = "async";
      pre.src = url;
      this._preloadRing.set(url, pre);
    }
  }

  _updateBusyUI(isBusy, kind = null) {
    const actionMode = this._getCleanupAction();
    const defaultLabel = actionMode === "vault" ? "Vault Marked (D)" : "Trash Marked (D)";
    const trashBtn = this.overlayEl.querySelector("#rev-btn-trash");
    const ignoreBtn = this.overlayEl.querySelector("#rev-btn-ignore");
    if (trashBtn) {
      trashBtn.disabled = isBusy;
      if (isBusy && kind !== "ignore") {
        trashBtn.textContent = actionMode === "vault" ? "Moving to Vault..." : "Moving to Trash...";
      } else {
        trashBtn.textContent = defaultLabel;
      }
    }
    if (ignoreBtn) {
      ignoreBtn.disabled = isBusy;
      if (isBusy && kind === "ignore") {
        ignoreBtn.textContent = "Ignoring...";
      }
    }
  }

  _handleKeyDown(e) {
    if (!this.isOpen) return;
    const tag = (e.target?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable) {
      return;
    }
    if (document.querySelector(".modal-backdrop:not(.hidden)")) {
      return;
    }
    const key = e.key;
    if ((key === "\\" || e.code === "Backslash") && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      if (!e.repeat) this.setRawPreviewHeld(true);
      return;
    }
    const isSingle = this._isSingleImageMode();
    if (key === "Escape") {
      const ctxMenu =
        document.querySelector(".context-menu:not(.hidden)") ||
        document.getElementById("context-menu");
      if (ctxMenu && !ctxMenu.classList.contains("hidden")) {
        e.preventDefault();
        e.stopPropagation();
        ctxMenu.classList.add("hidden");
        return;
      }
      e.preventDefault();
      e.stopPropagation();
      this.close();
    } else if (key === "1" && !isSingle) {
      e.preventDefault();
      e.stopPropagation();
      this.markKeep("left");
    } else if (key === "2" && !isSingle) {
      e.preventDefault();
      e.stopPropagation();
      this.markKeep("right");
    } else if (isSingle && key >= "1" && key <= "5" && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      const target = this.metaA;
      if (target?.path) {
        const starVal = Number(key);
        const nextRating = Number(target.xmp_rating || 0) === starVal ? 0 : starVal;
        this._applyQuickXmp(target, { rating: nextRating }, { advanceIfPositive: nextRating > 0 });
      }
    } else if (isSingle && key >= "6" && key <= "9" && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      const target = this.metaA;
      const colorMap = { "6": "Red", "7": "Yellow", "8": "Green", "9": "Blue" };
      const chosen = colorMap[key];
      if (target?.path && chosen) {
        const cur = String(target.xmp_label || "").trim().toLowerCase();
        const nextLabel = cur === chosen.toLowerCase() ? "" : chosen;
        this._applyQuickXmp(target, { label: nextLabel }, { advanceIfPositive: Boolean(nextLabel) });
      }
    } else if ((key === "p" || key === "P") && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      if (e.shiftKey) {
        this.togglePeaking();
      } else if (isSingle) {
        this.togglePickCurrent();
      }
    } else if (isSingle && (key === "u" || key === "U") && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      this.unflagCurrent();
    } else if ((key === "a" || key === "A") && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      if (e.shiftKey) {
        this.zoomToAfPoint();
      } else {
        this.toggleAfPoints();
      }
    } else if (isSingle && (key === "m" || key === "M") && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      this.toggleMarkCurrent();
    } else if (isSingle && (key === "t" || key === "T") && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      if (this.metaA?.path) {
        this.callbacks?.onEditXmp?.(this.metaA.path);
      }
    } else if ((key === "x" || key === "X") && isSingle && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      if (e.shiftKey) {
        this.toggleMarkCurrent();
      } else {
        this.toggleRejectCurrent();
      }
    } else if ((key === "x" || key === "X") && !isSingle && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      this.rejectSlot("right");
    } else if ((key === "u" || key === "U") && !isSingle && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      this.undoLastReject();
    } else if (key === "d" || key === "D" || key === "Delete") {
      e.preventDefault();
      e.stopPropagation();
      this.cleanupCurrentAndAdvance();
    } else if ((key === "i" || key === "I") && !isSingle) {
      e.preventDefault();
      e.stopPropagation();
      this.ignoreCurrentSet();
    } else if ((key === "w" || key === "W") && !isSingle) {
      e.preventDefault();
      e.stopPropagation();
      this.mode = this.mode === "wipe" ? "side-by-side" : "wipe";
      this.render();
    } else if (key === "e" || key === "E") {
      e.preventDefault();
      e.stopPropagation();
      this.reviewCompare.jumpToEyeFocus();
    } else if ((key === "h" || key === "H") && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      if (e.shiftKey) {
        this.toggleBlinkies();
      } else {
        this.toggleInfoPanel();
      }
    } else if ((key === "g" || key === "G") && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      this.cycleCompositionGrid();
    } else if (key === "s" || key === "S" || key === "ArrowRight" || key === "Enter") {
      e.preventDefault();
      e.stopPropagation();
      this.nextSet();
    } else if (key === "ArrowLeft") {
      e.preventDefault();
      e.stopPropagation();
      this.prevSet();
    } else if (key === "+" || key === "=") {
      e.preventDefault();
      this.setZoom(this.zoom + 0.5);
    } else if (key === "-") {
      e.preventDefault();
      this.setZoom(this.zoom - 0.5);
    } else if (key === "0") {
      e.preventDefault();
      this.setZoom(1);
    }
  }

  render() {
    const dupSet = this._getCurrentSet();
    if (!dupSet) {
      this.close();
      return;
    }

    const metas = dupSet.metas;
    const isSingle = this._isSingleImageMode(dupSet);
    const bestIdx = this._getBestIndex(dupSet);
    const safeLeftIdx = this.leftIdx >= 0 && this.leftIdx < metas.length ? this.leftIdx : (isSingle ? 0 : bestIdx);
    const safeRightIdx = isSingle
      ? safeLeftIdx
      : (this.rightIdx >= 0 && this.rightIdx < metas.length
          ? this.rightIdx
          : safeLeftIdx === 0 && metas.length > 1
            ? 1
            : 0);
    this.leftIdx = safeLeftIdx;
    this.rightIdx = safeRightIdx;

    const leftMeta = metas[safeLeftIdx] || metas[0];
    const rightMeta = isSingle ? leftMeta : (metas[safeRightIdx] || metas[safeLeftIdx === 0 ? 1 : 0] || leftMeta);
    this.metaA = leftMeta;
    this.metaB = isSingle ? null : rightMeta;

    const prevStrip = this.overlayEl.querySelector("#rev-filmstrip");
    if (prevStrip) {
      this._lastFilmScrollLeft = prevStrip.scrollLeft;
    }
    if (this._filmObserver) {
      this._filmObserver.disconnect();
      this._filmObserver = null;
    }

    const token = ++this._renderToken;
    this._faceDrawnRoles.clear();
    const hasFaces = this._hasAnyFaces();
    const faceOverlayVisible = hasFaces && this.showFaceOverlay;

    const leftCurationPills = renderCurationPillsHtml(leftMeta);
    const rightCurationPills = renderCurationPillsHtml(rightMeta);

    const actionMode = this._getCleanupAction();
    const isVaultMode = actionMode === "vault";
    const markedPillText = isVaultMode ? "MARKED FOR VAULT" : "MARKED FOR TRASH";
    const leftMarked = !leftMeta.is_protected && this.markedPaths.has(leftMeta.path);
    const rightMarked = !rightMeta.is_protected && this.markedPaths.has(rightMeta.path);
    const markedCount = [...this.markedPaths].filter((p) =>
      metas.some((m) => m.path === p && !m.is_protected)
    ).length;
    const defaultTrashCount = isSingle ? 0 : metas.filter((m, idx) => idx !== bestIdx && !m.is_protected).length;
    const trashCount = markedCount > 0 ? markedCount : defaultTrashCount;
    const trashLabel = trashCount > 0
      ? (isVaultMode
          ? (isSingle ? `Vault Marked (${trashCount}) (D)` : "Vault Marked (D)")
          : (isSingle ? `Trash Marked (${trashCount}) (D)` : "Trash Marked (D)"))
      : (isSingle ? (isVaultMode ? "Vault Marked (D)" : "Trash Marked (D)") : "All Protected");
    const trashTooltip = trashCount > 0
      ? `${isVaultMode ? "Move" : "Trash"} ${trashCount} file(s) (${markedCount > 0 ? "marked" : "non-best"})`
      : (isSingle ? "Mark photos with X first to Trash/Vault" : "All files in this set are protected");
    const actionBtnCls = isVaultMode ? "btn-primary" : "btn-danger";

    const leftUrl = this._buildImageUrl(leftMeta.path, this.rawPreviewHeld);
    const rightUrl = this._buildImageUrl(rightMeta.path, this.rawPreviewHeld);

    const leftQ = typeof leftMeta.quality_score === "number" ? ` · Q${Math.round(leftMeta.quality_score)}` : "";
    const rightQ = typeof rightMeta.quality_score === "number" ? ` · Q${Math.round(rightMeta.quality_score)}` : "";
    const leftSim = typeof leftMeta.similarity === "number" ? ` · ${leftMeta.similarity.toFixed(1)}%` : "";
    const rightSim = typeof rightMeta.similarity === "number" ? ` · ${rightMeta.similarity.toFixed(1)}%` : "";
    const leftDur = typeof leftMeta.duration === "number" ? ` · ${formatDuration(leftMeta.duration)}` : "";
    const rightDur = typeof rightMeta.duration === "number" ? ` · ${formatDuration(rightMeta.duration)}` : "";

    let stageHtml = "";
    const leftWinner = this.winnerPaths.has(leftMeta.path);
    const leftRejected = this.rejectedPaths.has(leftMeta.path);
    if (isSingle) {
      const rankPillText = `#${safeLeftIdx + 1}${leftMeta.is_best ? " · BEST" : ""}${leftQ}${leftSim}`;
      const pickReasonPill = leftMeta.pick_reason
        ? `<span class="pill pill-meta" title="${escapeHtml(leftMeta.pick_reason)}">${escapeHtml(leftMeta.pick_reason)}</span>`
        : "";
      stageHtml = `
        <div class="rev-sbs-grid is-single">
          <div class="rev-pane rev-pane-a ${leftMarked ? "marked-trash" : ""}">
            <div class="rev-pane-head">
              <div class="rev-pane-pills">
                <span class="pill ${leftMeta.is_best ? "pill-best" : "pill-meta"}"${leftMeta.is_best ? ` title="${escapeHtml(leftMeta.best_reason || "Top pick")}"` : ""}>${escapeHtml(rankPillText)}</span>
                ${leftWinner ? `<span class="pill pill-best">&#9733; WINNER</span>` : ""}
                ${leftRejected ? `<span class="pill pill-trash">REJECTED</span>` : ""}
                ${pickReasonPill}
                ${leftMeta.is_protected ? `<span class="pill pill-protected">PROTECTED</span>` : ""}
                ${leftCurationPills}
                ${leftMarked ? `<span class="pill pill-trash">${markedPillText}</span>` : ""}
              </div>
              <span class="rev-pane-meta">${escapeHtml(formatRes(leftMeta.resolution))}${escapeHtml(leftDur)} &middot; ${escapeHtml(formatBytes(leftMeta.size))}</span>
            </div>
            <div class="rev-img-stage">
              <img class="zoomable-img" data-review-role="A" src="${leftUrl}" alt="${escapeHtml(leftMeta.name)}" />
              <span class="raw-preview-pill ${this.rawPreviewHeld ? "" : "hidden"}" id="single-photo-raw-pill" aria-live="polite">ORIGINAL / RAW</span>
              <canvas class="peaking-overlay zoomable-img ${this.showPeaking ? "" : "hidden"}" data-peaking-role="A" aria-hidden="true"></canvas>
              <canvas class="clipping-overlay zoomable-img ${this.showBlinkies ? "" : "hidden"}" data-clipping-role="A" aria-hidden="true"></canvas>
              <svg class="composition-overlay zoomable-img ${this.compositionMode === "off" ? "hidden" : ""}" data-grid-role="A" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"></svg>
              <canvas class="face-overlay zoomable-img ${faceOverlayVisible ? "" : "hidden"}" data-face-role="A" aria-hidden="true"></canvas>
              <div class="af-point-overlay hidden" data-af-role="A" aria-hidden="true"></div>
            </div>
            <div class="rev-pane-foot" title="${escapeHtml(leftMeta.path)}">${escapeHtml(leftMeta.path)}</div>
          </div>
        </div>
      `;
    } else if (this.mode === "wipe") {
      stageHtml = `
        <div class="rev-wipe-stage" id="rev-wipe-stage">
          <span class="raw-preview-pill ${this.rawPreviewHeld ? "" : "hidden"}" id="single-photo-raw-pill" aria-live="polite">ORIGINAL / RAW</span>
          <div class="wipe-layer">
            <img class="zoomable-img" data-review-role="B" src="${rightUrl}" alt="${escapeHtml(rightMeta.name)}" />
            <canvas class="peaking-overlay zoomable-img ${this.showPeaking ? "" : "hidden"}" data-peaking-role="B" aria-hidden="true"></canvas>
            <canvas class="clipping-overlay zoomable-img ${this.showBlinkies ? "" : "hidden"}" data-clipping-role="B" aria-hidden="true"></canvas>
            <svg class="composition-overlay zoomable-img ${this.compositionMode === "off" ? "hidden" : ""}" data-grid-role="B" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"></svg>
            <canvas class="face-overlay zoomable-img ${faceOverlayVisible ? "" : "hidden"}" data-face-role="B" aria-hidden="true"></canvas>
            <div class="af-point-overlay hidden" data-af-role="B" aria-hidden="true"></div>
          </div>
          <div class="wipe-layer" id="rev-wipe-top" style="clip-path: inset(0 ${100 - this.wipePercent}% 0 0);">
            <img class="zoomable-img" data-review-role="A" src="${leftUrl}" alt="${escapeHtml(leftMeta.name)}" />
            <canvas class="peaking-overlay zoomable-img ${this.showPeaking ? "" : "hidden"}" data-peaking-role="A" aria-hidden="true"></canvas>
            <canvas class="clipping-overlay zoomable-img ${this.showBlinkies ? "" : "hidden"}" data-clipping-role="A" aria-hidden="true"></canvas>
            <svg class="composition-overlay zoomable-img ${this.compositionMode === "off" ? "hidden" : ""}" data-grid-role="A" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"></svg>
            <canvas class="face-overlay zoomable-img ${faceOverlayVisible ? "" : "hidden"}" data-face-role="A" aria-hidden="true"></canvas>
            <div class="af-point-overlay hidden" data-af-role="A" aria-hidden="true"></div>
          </div>
          <div class="wipe-divider" id="rev-wipe-divider" style="left: ${this.wipePercent}%;">
            <div class="wipe-handle" id="rev-wipe-handle">&harr;</div>
          </div>
          <span class="wipe-label wipe-label-a"${leftMeta.is_best ? ` title="${escapeHtml(leftMeta.best_reason || "Recommended keeper")}"` : ""}>
            <span>1 · A${leftMeta.is_best ? " (BEST)" : ""}${leftQ} (${escapeHtml(formatRes(leftMeta.resolution))}, ${escapeHtml(formatBytes(leftMeta.size))})</span>
            ${leftCurationPills ? `<span class="rev-wipe-pills">${leftCurationPills}</span>` : ""}
          </span>
          <span class="wipe-label wipe-label-b"${rightMeta.is_best ? ` title="${escapeHtml(rightMeta.best_reason || "Recommended keeper")}"` : ""}>
            <span>2 · B${rightMeta.is_best ? " (BEST)" : ""}${rightQ}${rightSim} (${escapeHtml(formatRes(rightMeta.resolution))}, ${escapeHtml(formatBytes(rightMeta.size))})</span>
            ${rightCurationPills ? `<span class="rev-wipe-pills">${rightCurationPills}</span>` : ""}
          </span>
        </div>
      `;
    } else {
      stageHtml = `
        <div class="rev-sbs-grid">
          <div class="rev-pane rev-pane-a ${leftMarked ? "marked-trash" : ""}">
            <div class="rev-pane-head">
              <div class="rev-pane-pills">
                <span class="compare-badge compare-badge-a">A</span>
                <span class="pill ${leftMeta.is_best ? "pill-best" : "pill-meta"}"${leftMeta.is_best ? ` title="${escapeHtml(leftMeta.best_reason || "Recommended keeper")}"` : ""}>1${leftMeta.is_best ? " · BEST" : ""}${leftQ}</span>
                ${leftMeta.is_protected ? `<span class="pill pill-protected">PROTECTED</span>` : ""}
                ${leftCurationPills}
                ${leftMarked ? `<span class="pill pill-trash">${markedPillText}</span>` : ""}
              </div>
              <span class="rev-pane-meta">${escapeHtml(formatRes(leftMeta.resolution))}${escapeHtml(leftDur)} &middot; ${escapeHtml(formatBytes(leftMeta.size))}</span>
            </div>
            <div class="rev-img-stage">
              <img class="zoomable-img" data-review-role="A" src="${leftUrl}" alt="${escapeHtml(leftMeta.name)}" />
              <span class="raw-preview-pill ${this.rawPreviewHeld ? "" : "hidden"}" id="single-photo-raw-pill" aria-live="polite">ORIGINAL / RAW</span>
              <canvas class="peaking-overlay zoomable-img ${this.showPeaking ? "" : "hidden"}" data-peaking-role="A" aria-hidden="true"></canvas>
              <canvas class="clipping-overlay zoomable-img ${this.showBlinkies ? "" : "hidden"}" data-clipping-role="A" aria-hidden="true"></canvas>
              <svg class="composition-overlay zoomable-img ${this.compositionMode === "off" ? "hidden" : ""}" data-grid-role="A" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"></svg>
              <canvas class="face-overlay zoomable-img ${faceOverlayVisible ? "" : "hidden"}" data-face-role="A" aria-hidden="true"></canvas>
              <div class="af-point-overlay hidden" data-af-role="A" aria-hidden="true"></div>
            </div>
            <div class="rev-pane-foot" title="${escapeHtml(leftMeta.path)}">${escapeHtml(leftMeta.path)}</div>
          </div>

          <div class="rev-pane rev-pane-b ${rightMarked ? "marked-trash" : ""}">
            <div class="rev-pane-head">
              <div class="rev-pane-pills">
                <span class="compare-badge compare-badge-b">B</span>
                <span class="pill ${rightMeta.is_best ? "pill-best" : "pill-sim"}"${rightMeta.is_best ? ` title="${escapeHtml(rightMeta.best_reason || "Recommended keeper")}"` : ""}>2${rightMeta.is_best ? " · BEST" : ""}${rightQ}${rightSim}</span>
                ${rightMeta.is_protected ? `<span class="pill pill-protected">PROTECTED</span>` : ""}
                ${rightCurationPills}
                ${rightMarked ? `<span class="pill pill-trash">${markedPillText}</span>` : ""}
              </div>
              <span class="rev-pane-meta">${escapeHtml(formatRes(rightMeta.resolution))}${escapeHtml(rightDur)} &middot; ${escapeHtml(formatBytes(rightMeta.size))}</span>
            </div>
            <div class="rev-img-stage">
              <img class="zoomable-img" data-review-role="B" src="${rightUrl}" alt="${escapeHtml(rightMeta.name)}" />
              <canvas class="peaking-overlay zoomable-img ${this.showPeaking ? "" : "hidden"}" data-peaking-role="B" aria-hidden="true"></canvas>
              <canvas class="clipping-overlay zoomable-img ${this.showBlinkies ? "" : "hidden"}" data-clipping-role="B" aria-hidden="true"></canvas>
              <svg class="composition-overlay zoomable-img ${this.compositionMode === "off" ? "hidden" : ""}" data-grid-role="B" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"></svg>
              <canvas class="face-overlay zoomable-img ${faceOverlayVisible ? "" : "hidden"}" data-face-role="B" aria-hidden="true"></canvas>
              <div class="af-point-overlay hidden" data-af-role="B" aria-hidden="true"></div>
            </div>
            <div class="rev-pane-foot" title="${escapeHtml(rightMeta.path)}">${escapeHtml(rightMeta.path)}</div>
          </div>
        </div>
      `;
    }

    let filmstripHtml = "";
    const blankGif = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
    if (isSingle ? metas.length > 1 : metas.length > 2) {
      const thumbs = metas
        .map((m, idx) => {
          const isBest = idx === bestIdx;
          const isA = idx === safeLeftIdx;
          const isB = !isSingle && idx === safeRightIdx && !isA;
          const isMarked = this.markedPaths.has(m.path);
          const thumbUrl = this._withPreviewRev(`/api/thumbnail?path=${encodeURIComponent(m.path)}&size=96`);
          const eagerLoad = !isSingle || Math.abs(idx - safeLeftIdx) <= 20 || this._loadedFilmThumbs.has(thumbUrl);
          const abBadge = isSingle
            ? (isA ? `<span class="rev-film-active-dot" aria-hidden="true"></span>` : "")
            : isA
              ? `<span class="rev-film-ab rev-film-ab-a">A</span>`
              : isB
                ? `<span class="rev-film-ab rev-film-ab-b">B</span>`
                : "";
          const pinABtn = !isSingle && !isA
            ? `<span class="rev-film-pin-a" data-film-pin-a="${idx}" title="Pin as A (or Shift+Click)">Pin A</span>`
            : "";
          const titleText = isSingle
            ? `#${idx + 1} · ${m.name} — Click to jump here`
            : `${m.name} — Click for B, Shift+Click to pin A`;
          const isRejected = this.rejectedPaths.has(m.path);
          const isWinner = this.winnerPaths.has(m.path);
          const imgAttrs = eagerLoad
            ? `src="${thumbUrl}" data-thumb-url="${thumbUrl}"`
            : `src="${blankGif}" data-thumb-src="${thumbUrl}" data-thumb-url="${thumbUrl}"`;
          return `
            <button type="button" class="rev-film-item ${isBest && !isSingle ? "is-best" : ""} ${isSingle && isA ? "is-active-single" : ""} ${!isSingle && isA ? "is-compare-a" : ""} ${isB ? "is-compare-b" : ""} ${isMarked ? "is-marked" : ""} ${isWinner ? "is-winner" : ""} ${isRejected ? "is-rejected" : ""}"
                    data-film-idx="${idx}" aria-current="${isA ? "true" : "false"}" title="${escapeHtml(titleText)}">
              <img ${imgAttrs} alt="${escapeHtml(m.name)}" />
              ${abBadge}
              ${pinABtn}
              <span class="rev-film-tag"${isBest ? ` title="${escapeHtml(m.best_reason || "Recommended keeper")}"` : ""}>${isRejected ? "REJ" : (isWinner ? "★ WIN" : (isSingle ? `#${idx + 1}` : (isBest ? "BEST" : `#${idx + 1}`)))}</span>
            </button>
          `;
        })
        .join("");
      filmstripHtml = isSingle
        ? `
          <div class="rev-filmstrip-shell">
            <div class="rev-filmstrip-playhead" aria-hidden="true"></div>
            <div class="rev-filmstrip is-centered-track" id="rev-filmstrip">${thumbs}</div>
          </div>
        `
        : `<div class="rev-filmstrip" id="rev-filmstrip">${thumbs}</div>`;
    }

    const canPrev = isSingle ? (safeLeftIdx > 0 || this.setIndex > 0) : this.setIndex > 0;
    const canNext = isSingle ? (safeLeftIdx < metas.length - 1 || this.setIndex < this.sets.length - 1) : this.setIndex < this.sets.length - 1;
    const headerTitleHtml = isSingle
      ? `
          <strong>Photo Review</strong>
          <span class="rev-counter">Photo ${safeLeftIdx + 1} of ${metas.length}</span>
        `
      : `
          <strong>Smart Review</strong>
          <span class="rev-counter">Set ${this.setIndex + 1} of ${this.sets.length}</span>
          <span class="savings-badge">Save ${escapeHtml(formatBytes(dupSet.wasted_space))}</span>
        `;
    const compareControlsHtml = isSingle
      ? `
          <button class="btn btn-ghost btn-xs btn-auto-advance ${this.autoAdvance ? "active" : ""}" id="rev-btn-auto-advance" type="button" aria-pressed="${this.autoAdvance ? "true" : "false"}" title="Auto-advance to next photo after Pick (P), Reject (X), 1–5★, or 6–9 Color Label (A)">${this.autoAdvance ? "Auto-Advance: On" : "Auto-Advance"}</button>
        `
      : `
          <button class="btn btn-secondary btn-xs" id="rev-btn-swap" type="button" title="Swap A and B" ${metas.length < 2 ? "disabled" : ""}>&#8644; Swap</button>
          <div class="segmented-control segmented-sm" id="rev-mode-control">
            <button class="seg-btn ${this.mode === "side-by-side" ? "active" : ""}" data-rev-mode="side-by-side" type="button" title="Compare Image A and Image B side by side">Side-by-Side</button>
            <button class="seg-btn ${this.mode === "wipe" ? "active" : ""}" data-rev-mode="wipe" type="button" title="Compare Image A and Image B with a draggable split wipe slider">Wipe Slider</button>
          </div>
        `;
    const footerRightHtml = isSingle
      ? `
          <button class="btn btn-secondary btn-sm ${leftWinner ? "btn-pick-active" : ""}" id="rev-btn-single-pick" type="button" title="Mark as ★ Winner (P) — auto-advances when Auto-Advance is On"><kbd>P</kbd> &#9733; ${leftWinner ? "Winner" : "Pick"}</button>
          <button class="btn btn-danger-soft btn-sm ${leftRejected ? "btn-reject-active" : ""}" id="rev-btn-single-reject" type="button" title="Mark as Rejected (X) — auto-advances when Auto-Advance is On"><kbd>X</kbd> &times; ${leftRejected ? "Rejected" : "Reject"}</button>
          <button class="btn btn-ghost btn-sm" id="rev-btn-toggle-mark" type="button" ${leftMeta.is_protected ? "disabled" : ""} title="Mark or unmark current photo for ${isVaultMode ? "Vault" : "Trash"} (M)"><kbd>M</kbd> ${leftMarked ? "Unmark" : "Mark"}</button>
          <button class="btn ${actionBtnCls} btn-sm" id="rev-btn-trash" title="${escapeHtml(trashTooltip)}" ${trashCount === 0 ? "disabled" : ""}>${escapeHtml(trashLabel)}</button>
        `
      : `
          <button class="btn btn-danger-soft btn-sm" id="rev-btn-reject-left" type="button" ${leftMeta?.is_protected ? "disabled" : ""} title="Knock out / Reject A and load next photo from stack (A)"><kbd>A</kbd> &times; Reject A</button>
          <button class="btn btn-danger-soft btn-sm" id="rev-btn-reject-right" type="button" ${rightMeta?.is_protected ? "disabled" : ""} title="Knock out / Reject B and load next photo from stack (X)"><kbd>X</kbd> &times; Reject B</button>
          ${this.rejectHistory.length > 0 ? `<button class="btn btn-ghost btn-sm" id="rev-btn-undo-reject" type="button" title="Restore last rejected photo (U)"><kbd>U</kbd> Undo</button>` : ""}
          <button class="btn btn-secondary btn-sm" id="rev-btn-keep-left" title="Keep Image A and mark Image B for cleanup (1)"><kbd>1</kbd> Keep A</button>
          <button class="btn btn-secondary btn-sm" id="rev-btn-keep-right" title="Keep Image B and mark Image A for cleanup (2)"><kbd>2</kbd> Keep B</button>
          <button class="btn ${actionBtnCls} btn-sm" id="rev-btn-trash" title="${escapeHtml(trashTooltip)}" ${trashCount === 0 ? "disabled" : ""}>${escapeHtml(trashLabel)}</button>
        `;

    const hasTwoTargets = !isSingle && Boolean(leftMeta?.path && rightMeta?.path);
    const activeTarget = hasTwoTargets && this.xmpTarget === "B" ? "B" : "A";
    const xmpMeta = activeTarget === "B" ? rightMeta : leftMeta;
    const xmpTargetName = xmpMeta?.name || (xmpMeta?.path ? String(xmpMeta.path).split(/[\\/]/).pop() : "");
    const revRating = Number(xmpMeta?.xmp_rating || 0);
    const revLabel = String(xmpMeta?.xmp_label || "").trim().toLowerCase();
    const revStarsHtml = [1, 2, 3, 4, 5]
      .map(
        (s) =>
          `<button type="button" class="rev-q-star ${revRating >= s ? "is-on" : ""}" data-rev-star="${s}" title="Set ${s}★ on ${hasTwoTargets ? `Image ${activeTarget} (${escapeHtml(xmpTargetName)})` : escapeHtml(xmpTargetName)}">&#9733;</button>`
      )
      .join("");
    const revDotsHtml = ["Red", "Yellow", "Green", "Blue", "Purple"]
      .map(
        (lbl) =>
          `<button type="button" class="lib-q-dot lib-q-dot-${lbl.toLowerCase()} ${revLabel === lbl.toLowerCase() ? "is-on" : ""}" data-rev-label="${lbl}" title="Color Label ${lbl} on ${hasTwoTargets ? `Image ${activeTarget} (${escapeHtml(xmpTargetName)})` : escapeHtml(xmpTargetName)}" aria-label="${lbl} label"></button>`
      )
      .join("");
    const xmpTargetSwitchHtml = hasTwoTargets
      ? `
          <span class="rev-xmp-target-switch" role="group" aria-label="Target photo for rating, label &amp; XMP">
            <button type="button" class="rev-xmp-target-btn is-a ${activeTarget === "A" ? "active" : ""}" data-rev-xmp-target="A" title="Edit Image A: ${escapeHtml(leftMeta.name || "")}">A</button>
            <button type="button" class="rev-xmp-target-btn is-b ${activeTarget === "B" ? "active" : ""}" data-rev-xmp-target="B" title="Edit Image B: ${escapeHtml(rightMeta.name || "")}">B</button>
          </span>
        `
      : "";
    const editXmpBtnLabel = hasTwoTargets ? `Edit ${activeTarget} XMP&hellip;` : "Edit Tags / XMP&hellip;";
    const quickXmpBarHtml = xmpMeta?.path
      ? `
        <div class="rev-quick-xmp-bar ${hasTwoTargets ? (activeTarget === "B" ? "is-target-b" : "is-target-a") : ""}" aria-label="Quick Rating, Color Label &amp; XMP Tags" title="${escapeHtml(hasTwoTargets ? `Editing Image ${activeTarget}: ${xmpTargetName}` : xmpTargetName)}">
          ${xmpTargetSwitchHtml}
          <span class="rev-q-stars">${revStarsHtml}</span>
          <span class="rev-q-dots">${revDotsHtml}</span>
          <button type="button" class="btn btn-secondary btn-xs" id="rev-btn-edit-xmp" title="Edit XMP Rating, Label, Title, Caption &amp; AI Tags for ${escapeHtml(hasTwoTargets ? `Image ${activeTarget} (${xmpTargetName})` : xmpTargetName)}">${editXmpBtnLabel}</button>
        </div>
      `
      : "";

    const peakingActive = Boolean(this.showPeaking);
    const blinkiesActive = Boolean(this.showBlinkies);
    const compMode = String(this.compositionMode || "off");
    const compActive = compMode !== "off";
    const compLabel = COMPOSITION_LABELS[compMode] || "Grid";

    const canCompare = metas.length >= 2;
    const canSurvey = metas.length >= 2 && typeof this.callbacks?.onSwitchToSurvey === "function";
    const modeSwitcherHtml = `
      <div class="viewer-mode-switcher" role="group" aria-label="Viewer Mode">
        <button type="button" class="viewer-mode-btn ${isSingle ? "active" : ""}" data-viewer-mode="loupe" title="Single-Photo Loupe (1 large photo + filmstrip)">Loupe</button>
        <button type="button" class="viewer-mode-btn ${!isSingle ? "active" : ""}" data-viewer-mode="compare" ${canCompare ? "" : "disabled"} title="Compare A/B (Side-by-Side / Wipe Slider)">Compare A/B</button>
        <button type="button" class="viewer-mode-btn" data-viewer-mode="survey" ${canSurvey ? "" : "disabled"} title="Knockout Survey Grid (${metas.length} photos side-by-side)">Survey Grid${metas.length >= 2 ? ` (${metas.length})` : ""}</button>
      </div>
    `;

    this.overlayEl.innerHTML = `
      <div class="rev-topbar">
        <div class="rev-title">
          ${headerTitleHtml}
          ${modeSwitcherHtml}
        </div>

        <div class="rev-controls">
          ${compareControlsHtml}
          <div class="zoom-btn-group">
            <button class="btn btn-ghost btn-xs" id="rev-zoom-out" title="Zoom Out (-)">&minus;</button>
            <span class="zoom-readout" id="rev-zoom-text">${Math.round(this.zoom * 100)}%</span>
            <button class="btn btn-ghost btn-xs" id="rev-zoom-in" title="Zoom In (+)">+</button>
            <button class="btn btn-ghost btn-xs" id="rev-zoom-reset" title="Reset Zoom (0)">Reset</button>
            <button class="btn btn-ghost btn-xs ${hasFaces && this.isOneToOne ? "active" : ""}" id="btn-review-eye-jump" type="button" aria-pressed="${hasFaces && this.isOneToOne ? "true" : "false"}" ${hasFaces ? "" : "disabled"} title="Jump to 1:1 Eye Focus (E) — click again to cycle faces">Eye 1:1</button>
            <button class="btn btn-ghost btn-xs ${faceOverlayVisible ? "active" : ""}" id="btn-review-face-overlay" type="button" aria-pressed="${faceOverlayVisible ? "true" : "false"}" ${hasFaces ? "" : "disabled"} title="Toggle Face &amp; Eye overlay">Faces</button>
            <button class="btn btn-ghost btn-xs ${this.afPointsVisible ? "active" : ""}" id="btn-review-af-points" type="button" aria-pressed="${this.afPointsVisible ? "true" : "false"}" title="Toggle Camera AF Points (A) · Shift+A to zoom to AF point">AF Points</button>
            <button class="btn btn-ghost btn-xs ${peakingActive ? "active" : ""}" id="btn-review-peaking" type="button" aria-pressed="${peakingActive ? "true" : "false"}" title="Toggle Focus Peaking (Shift+P) · Shift+Click to cycle color (Green / Red / Yellow / Cyan)">Peaking</button>
            <button class="btn btn-ghost btn-xs ${blinkiesActive ? "active" : ""}" id="btn-review-blinkies" type="button" aria-pressed="${blinkiesActive ? "true" : "false"}" title="Toggle Highlight/Shadow Clipping Blinkies (Shift+H)">Blinkies</button>
            <button class="btn btn-ghost btn-xs ${compActive ? "active" : ""}" id="btn-review-grid" type="button" aria-pressed="${compActive ? "true" : "false"}" title="Cycle Composition Guide: 3×3 / Golden Ratio / Crosshair (G)">${compLabel}</button>
            <button class="btn btn-ghost btn-xs ${this.showInfoPanel ? "active" : ""}" id="btn-review-info-panel" type="button" aria-pressed="${this.showInfoPanel ? "true" : "false"}" title="Toggle Histogram &amp; EXIF Info Panel (H)">Info &middot; Hist</button>
            <button class="btn btn-ghost btn-xs btn-raw-hold ${this.rawPreviewHeld ? "active" : ""}" id="rev-btn-raw-hold" type="button" aria-pressed="${this.rawPreviewHeld ? "true" : "false"}" title="Hold \ (or press &amp; hold) to compare Original / RAW vs. Edited preview">&#92; Original</button>
          </div>
          <button class="btn btn-secondary btn-sm" id="rev-close-btn" title="Close Review Mode (Esc)">Esc &middot; Close</button>
        </div>
      </div>

      <div class="rev-stage-body">
        <div class="rev-stage-wrap">
          ${stageHtml}
          ${filmstripHtml}
        </div>
        ${this._buildInfoPanelHtml(leftMeta, rightMeta, isSingle)}
      </div>

      <div class="rev-footer">
        <div class="toolbar-group">
          <button class="btn btn-secondary btn-sm" id="rev-btn-prev" ${!canPrev ? "disabled" : ""} title="Previous photo / set (←)">&larr; Prev</button>
          <button class="btn btn-secondary btn-sm" id="rev-btn-next" ${!canNext ? "disabled" : ""} title="Next photo / set (→)">${isSingle ? "Next &rarr;" : "Skip / Next &rarr;"}</button>
          ${isSingle ? "" : `<button class="btn btn-ghost btn-sm" id="rev-btn-ignore" type="button" title="Not a duplicate — hide this set in future scans (I)"><kbd>I</kbd> Ignore Set</button>`}
        </div>
        ${quickXmpBarHtml}
        <div class="toolbar-group">
          ${footerRightHtml}
        </div>
      </div>
    `;

    this._syncFaceButtons(hasFaces);
    this._syncAfButton();
    this._applyZoomTransform();
    this._wireOverlayEvents();
    this._setupFilmstripTrack(isSingle, safeLeftIdx);
    if (isSingle) {
      this._preloadUpcomingSinglePhotos(metas, safeLeftIdx);
      if (leftMeta?.path) {
        this.callbacks?.onFocusSinglePhoto?.(leftMeta.path);
      }
    }
    this._peakingDrawnRoles.clear();
    this._blinkiesDrawnRoles.clear();
    if (faceOverlayVisible) {
      this._scheduleFaceOverlays(token);
    }
    if (this.showPeaking) {
      this._schedulePeakingOverlays(token);
    }
    if (this.showBlinkies) {
      this._scheduleBlinkiesOverlays(token);
    }
    if (this.compositionMode !== "off") {
      this._renderCompositionOverlays();
    }
    if (this.afPointsVisible) {
      this._scheduleAfOverlays(token);
    }
    this._prefetchCurrentAfState(token);
    if (this.showInfoPanel) {
      this._scheduleReviewHistograms(token);
      this._loadReviewExif(leftMeta, token);
    }
  }

  async _applyQuickXmp(meta, patch, { advanceIfPositive = false } = {}) {
    if (!meta?.path || !this.callbacks?.onQuickXmp) return;
    const prevRating = meta.xmp_rating;
    const prevLabel = meta.xmp_label;
    if ("rating" in patch) meta.xmp_rating = patch.rating;
    if ("label" in patch) meta.xmp_label = patch.label;

    const shouldStep =
      Boolean(advanceIfPositive) &&
      this._isSingleImageMode() &&
      this.autoAdvance &&
      this._canAdvanceSingle();

    if (shouldStep) {
      this.nextSet();
    } else {
      this.render();
    }

    const ok = await this.callbacks.onQuickXmp(meta.path, patch);
    if (ok === false) {
      if ("rating" in patch) meta.xmp_rating = prevRating;
      if ("label" in patch) meta.xmp_label = prevLabel;
      if (this.isOpen) this.render();
    }
  }

  updatePhotoPeople(path, peopleList) {
    const raw = String(path || "").trim();
    if (!raw) return;
    const norm = raw.toLowerCase();
    const nextPeople = Array.isArray(peopleList) ? peopleList : [];
    const matchesPath = (m) => {
      const mp = String(m?.path || "").trim();
      return Boolean(mp) && (mp === raw || mp.toLowerCase() === norm);
    };
    let visibleHit = false;
    if (Array.isArray(this.sets)) {
      for (const dupSet of this.sets) {
        if (!Array.isArray(dupSet?.metas)) continue;
        for (const m of dupSet.metas) {
          if (matchesPath(m)) {
            m.people = nextPeople;
          }
        }
      }
    }
    if (matchesPath(this.metaA)) {
      this.metaA.people = nextPeople;
      visibleHit = true;
    }
    if (matchesPath(this.metaB)) {
      this.metaB.people = nextPeople;
      visibleHit = true;
    }
    if (this.isOpen && visibleHit) {
      this.render();
    }
  }

  _setupFilmstripTrack(isSingle, activeIdx) {
    const strip = this.overlayEl.querySelector("#rev-filmstrip");
    if (!strip) return;

    const rememberLoaded = (imgEl) => {
      const u = imgEl?.dataset?.thumbUrl;
      if (u) {
        if (this._loadedFilmThumbs.size > 1500) {
          const oldest = this._loadedFilmThumbs.values().next().value;
          if (oldest) this._loadedFilmThumbs.delete(oldest);
        }
        this._loadedFilmThumbs.add(u);
      }
    };

    strip.querySelectorAll("img[data-thumb-url]").forEach((imgEl) => {
      if (!imgEl.dataset.thumbSrc) {
        if (imgEl.complete && imgEl.naturalWidth > 0) {
          rememberLoaded(imgEl);
        } else {
          imgEl.addEventListener("load", () => rememberLoaded(imgEl), { once: true });
        }
      }
    });

    const hydrateThumb = (imgEl) => {
      const deferred = imgEl?.dataset?.thumbSrc;
      if (!deferred) return;
      delete imgEl.dataset.thumbSrc;
      imgEl.addEventListener("load", () => rememberLoaded(imgEl), { once: true });
      imgEl.src = deferred;
    };

    if (typeof IntersectionObserver !== "undefined") {
      this._filmObserver = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            if (entry.isIntersecting) {
              const imgEl = entry.target.querySelector("img[data-thumb-src]");
              if (imgEl) hydrateThumb(imgEl);
              this._filmObserver?.unobserve(entry.target);
            }
          }
        },
        { root: strip, rootMargin: "0px 420px 0px 420px", threshold: 0.01 }
      );
      strip.querySelectorAll(".rev-film-item").forEach((btn) => {
        if (btn.querySelector("img[data-thumb-src]")) {
          this._filmObserver.observe(btn);
        }
      });
    } else {
      strip.querySelectorAll("img[data-thumb-src]").forEach(hydrateThumb);
    }

    // Allow vertical mouse wheel to glide horizontally along the filmstrip
    strip.addEventListener(
      "wheel",
      (e) => {
        if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
          e.preventDefault();
          strip.scrollLeft += e.deltaY;
        }
      },
      { passive: false }
    );

    // Center active thumbnail directly underneath the playhead marker
    const activeBtn = strip.querySelector(`[data-film-idx="${activeIdx}"]`);
    if (activeBtn) {
      const prevLeft = this._lastFilmScrollLeft;
      const centerActive = (smooth) => {
        const targetLeft = Math.max(
          0,
          activeBtn.offsetLeft - strip.clientWidth / 2 + activeBtn.offsetWidth / 2
        );
        if (smooth && prevLeft !== null && Math.abs(targetLeft - prevLeft) < 900) {
          strip.scrollLeft = prevLeft;
          strip.scrollTo({ left: targetLeft, behavior: "smooth" });
        } else {
          strip.scrollLeft = targetLeft;
        }
        this._lastFilmScrollLeft = targetLeft;
      };
      if (isSingle) {
        centerActive(prevLeft !== null);
      } else if (prevLeft !== null) {
        strip.scrollLeft = prevLeft;
      }
    }
  }

  _getActiveXmpMeta() {
    if (!this._isSingleImageMode() && this.xmpTarget === "B" && this.metaB?.path) {
      return this.metaB;
    }
    return this.metaA;
  }

  _wireOverlayEvents() {
    const rawHoldBtn = this.overlayEl.querySelector("#rev-btn-raw-hold");
    if (rawHoldBtn) {
      rawHoldBtn.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        this.setRawPreviewHeld(true);
      });
      ["pointerup", "pointerleave", "pointercancel"].forEach((evName) => {
        rawHoldBtn.addEventListener(evName, () => {
          if (this.rawPreviewHeld) this.setRawPreviewHeld(false);
        });
      });
    }
    this.overlayEl.querySelectorAll("[data-rev-xmp-target]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.revXmpTarget === "B" ? "B" : "A";
        if (this.xmpTarget !== next) {
          this.xmpTarget = next;
          this.render();
        }
      });
    });
    this.overlayEl.querySelector("#rev-btn-edit-xmp")?.addEventListener("click", () => {
      const target = this._getActiveXmpMeta();
      if (target?.path) this.callbacks?.onEditXmp?.(target.path);
    });
    this.overlayEl.querySelectorAll("[data-rev-star]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = this._getActiveXmpMeta();
        if (!target?.path) return;
        const val = Number(btn.dataset.revStar || 0);
        const nextRating = Number(target.xmp_rating || 0) === val ? 0 : val;
        this._applyQuickXmp(target, { rating: nextRating }, { advanceIfPositive: nextRating > 0 });
      });
    });
    this.overlayEl.querySelectorAll("[data-rev-label]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = this._getActiveXmpMeta();
        if (!target?.path) return;
        const val = String(btn.dataset.revLabel || "");
        const cur = String(target.xmp_label || "").trim().toLowerCase();
        const nextLabel = cur === val.toLowerCase() ? "" : val;
        this._applyQuickXmp(target, { label: nextLabel }, { advanceIfPositive: Boolean(nextLabel) });
      });
    });
    this.overlayEl.querySelector("#rev-btn-auto-advance")?.addEventListener("click", () => {
      this.setAutoAdvance(!this.autoAdvance);
    });
    this.overlayEl.querySelector("#rev-btn-single-pick")?.addEventListener("click", () => {
      this.togglePickCurrent();
    });
    this.overlayEl.querySelector("#rev-btn-single-reject")?.addEventListener("click", () => {
      this.toggleRejectCurrent();
    });
    this.overlayEl.querySelectorAll("[data-viewer-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetMode = btn.dataset.viewerMode;
        const dupSet = this._getCurrentSet();
        const metas = dupSet?.metas || [];
        if (targetMode === "loupe") {
          if (!this._isSingleImageMode(dupSet)) {
            this.singleImageMode = true;
            this._forceCompareMode = false;
            this.render();
          }
        } else if (targetMode === "compare") {
          if (metas.length >= 2 && this._isSingleImageMode(dupSet)) {
            this.singleImageMode = false;
            this._forceCompareMode = true;
            this.callbacks?.onPreferredCompareModeChange?.("compare");
            const curPath = this.metaA?.path || metas[0]?.path || null;
            const idxA = Math.max(0, metas.findIndex((m) => m.path === curPath));
            const idxB = idxA + 1 < metas.length ? idxA + 1 : (idxA > 0 ? idxA - 1 : 0);
            this.metaA = metas[idxA] || metas[0];
            this.metaB = metas[idxB] || metas[Math.min(1, metas.length - 1)];
            this.render();
          }
        } else if (targetMode === "survey") {
          if (metas.length >= 2 && typeof this.callbacks?.onSwitchToSurvey === "function") {
            const paths = metas.map((m) => m?.path).filter(Boolean);
            const title = `Survey (${paths.length} photos)`;
            this.callbacks?.onPreferredCompareModeChange?.("survey");
            this.close();
            this.callbacks.onSwitchToSurvey(paths, title);
          }
        }
      });
    });
    this.overlayEl.querySelector("#rev-close-btn")?.addEventListener("click", () => this.close());
    this.overlayEl.querySelector("#rev-btn-swap")?.addEventListener("click", () => this.swapAB());
    this.overlayEl.querySelector("#rev-btn-prev")?.addEventListener("click", () => this.prevSet());
    this.overlayEl.querySelector("#rev-btn-next")?.addEventListener("click", () => this.nextSet());
    this.overlayEl.querySelector("#rev-btn-ignore")?.addEventListener("click", () => this.ignoreCurrentSet());
    this.overlayEl.querySelector("#rev-btn-toggle-mark")?.addEventListener("click", () => this.toggleMarkCurrent());
    this.overlayEl.querySelector("#rev-btn-reject-left")?.addEventListener("click", () => this.rejectSlot("left"));
    this.overlayEl.querySelector("#rev-btn-reject-right")?.addEventListener("click", () => this.rejectSlot("right"));
    this.overlayEl.querySelector("#rev-btn-undo-reject")?.addEventListener("click", () => this.undoLastReject());
    this.overlayEl.querySelector("#rev-btn-keep-left")?.addEventListener("click", () => this.markKeep("left"));
    this.overlayEl.querySelector("#rev-btn-keep-right")?.addEventListener("click", () => this.markKeep("right"));
    this.overlayEl.querySelector("#rev-btn-trash")?.addEventListener("click", () => this.cleanupCurrentAndAdvance());

    this.overlayEl.querySelector("#rev-zoom-in")?.addEventListener("click", () => this.setZoom(this.zoom + 0.5));
    this.overlayEl.querySelector("#rev-zoom-out")?.addEventListener("click", () => this.setZoom(this.zoom - 0.5));
    this.overlayEl.querySelector("#rev-zoom-reset")?.addEventListener("click", () => this.setZoom(1));
    this.overlayEl.querySelector("#btn-review-eye-jump")?.addEventListener("click", () => this.reviewCompare.jumpToEyeFocus());
    this.overlayEl.querySelector("#btn-review-face-overlay")?.addEventListener("click", () => this.reviewCompare.toggleFaceOverlay());
    (this.overlayEl.querySelector("#btn-review-af-points") || document.getElementById("btn-review-af-points"))?.addEventListener("click", () => this.toggleAfPoints());
    (this.overlayEl.querySelector("#btn-review-peaking") || document.getElementById("btn-review-peaking"))?.addEventListener("click", (e) => this.togglePeaking(Boolean(e.shiftKey)));
    (this.overlayEl.querySelector("#btn-review-blinkies") || document.getElementById("btn-review-blinkies"))?.addEventListener("click", () => this.toggleBlinkies());
    (this.overlayEl.querySelector("#btn-review-grid") || document.getElementById("btn-review-grid"))?.addEventListener("click", () => this.cycleCompositionGrid());
    this.overlayEl.querySelector("#btn-review-info-panel")?.addEventListener("click", () => this.toggleInfoPanel());

    this.overlayEl.querySelector("#rev-mode-control")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-rev-mode]");
      if (!btn) return;
      this.mode = btn.dataset.revMode;
      this.render();
    });

    this.overlayEl.querySelectorAll("[data-film-idx]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        const idx = Number(btn.dataset.filmIdx);
        if (this._isSingleImageMode()) {
          this.leftIdx = idx;
          this.rightIdx = idx;
          this.zoom = 1;
          this.panX = 0;
          this.panY = 0;
          this.isOneToOne = false;
          this.eyeJumpIdx = 0;
          this.render();
          return;
        }
        const pinEl = e.target.closest("[data-film-pin-a]");
        if (pinEl) {
          e.stopPropagation();
          this.setCompareIndex("A", Number(pinEl.dataset.filmPinA));
          return;
        }
        if (e.shiftKey) {
          this.setCompareIndex("A", idx);
        } else {
          this.setCompareIndex("B", idx);
        }
      });
    });

    // Synchronized Wheel Zoom + Pan / Wipe
    const wipeStage = this.overlayEl.querySelector("#rev-wipe-stage");
    if (wipeStage) {
      this._bindWipeStage(wipeStage);
    } else {
      this.overlayEl.querySelectorAll(".rev-img-stage").forEach((stage) => this._bindPanStage(stage));
    }
  }

  _bindPanStage(stage) {
    stage.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
        this.setZoom(this.zoom * factor);
      },
      { passive: false }
    );
    let dragging = false;
    let lastX = 0;
    let lastY = 0;
    stage.addEventListener("pointerdown", (e) => {
      if (this.zoom <= 1) return;
      dragging = true;
      lastX = e.clientX;
      lastY = e.clientY;
      stage.classList.add("panning");
      stage.setPointerCapture(e.pointerId);
    });
    stage.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      this.panX += e.clientX - lastX;
      this.panY += e.clientY - lastY;
      lastX = e.clientX;
      lastY = e.clientY;
      this._applyZoomTransform();
    });
    stage.addEventListener("pointerup", () => {
      dragging = false;
      stage.classList.remove("panning");
    });
  }

  _bindWipeStage(stage) {
    stage.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
        this.setZoom(this.zoom * factor);
      },
      { passive: false }
    );
    const topLayer = stage.querySelector("#rev-wipe-top");
    const divider = stage.querySelector("#rev-wipe-divider");
    const handle = stage.querySelector("#rev-wipe-handle");
    let mode = null;
    let lastX = 0;
    let lastY = 0;

    const updateWipe = (clientX) => {
      const rect = stage.getBoundingClientRect();
      if (rect.width <= 0) return;
      const pct = Math.max(2, Math.min(98, ((clientX - rect.left) / rect.width) * 100));
      this.wipePercent = pct;
      topLayer.style.clipPath = `inset(0 ${100 - pct}% 0 0)`;
      divider.style.left = `${pct}%`;
    };

    stage.addEventListener("pointerdown", (e) => {
      const hitHandle = e.target === handle || handle?.contains(e.target);
      if (this.zoom > 1 && !hitHandle) {
        mode = "pan";
        lastX = e.clientX;
        lastY = e.clientY;
        stage.classList.add("panning");
      } else {
        mode = "wipe";
        updateWipe(e.clientX);
      }
      stage.setPointerCapture(e.pointerId);
    });
    stage.addEventListener("pointermove", (e) => {
      if (!mode || !stage.hasPointerCapture(e.pointerId)) return;
      if (mode === "wipe") updateWipe(e.clientX);
      else {
        this.panX += e.clientX - lastX;
        this.panY += e.clientY - lastY;
        lastX = e.clientX;
        lastY = e.clientY;
        this._applyZoomTransform();
      }
    });
    stage.addEventListener("pointerup", () => {
      mode = null;
      stage.classList.remove("panning");
    });
  }
}
