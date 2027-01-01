/**
 * GlassBox Photo — Knockout Survey View (Adaptive 1–9 Tile Grid + Eye-Jump + Focus Peaking + Pop-Out)
 * Zero-Build Vanilla ES Module — Strict CSP compliant (zero inline event handlers, zero window.alert/confirm/prompt).
 */
import { resolveDevelopInfo } from "./compare.js";

const PAGE_SIZE = 9;

function escHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function clamp(val, min, max) {
  return Math.max(min, Math.min(max, val));
}

function getBasename(p) {
  const s = String(p || "");
  const idx = Math.max(s.lastIndexOf("/"), s.lastIndexOf("\\"));
  return idx >= 0 ? s.slice(idx + 1) : s;
}

async function defaultApiFetch(url, options = {}) {
  const opts = {
    method: options.method || "GET",
    headers: { ...(options.headers || {}) },
  };
  if (options.body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = typeof options.body === "string" ? options.body : JSON.stringify(options.body);
  }
  const resp = await fetch(url, opts);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data?.detail || data?.error || `HTTP ${resp.status}`);
  }
  return data;
}

function getItemDimensions(item) {
  if (Array.isArray(item?.resolution) && item.resolution.length === 2) {
    const rw = Number(item.resolution[0]);
    const rh = Number(item.resolution[1]);
    if (rw > 0 && rh > 0) return [rw, rh];
  }
  const w = Number(item?.width || 0);
  const h = Number(item?.height || 0);
  return w > 0 && h > 0 ? [w, h] : [0, 0];
}

function computeEyeJumpCrop(item) {
  const [imgW, imgH] = getItemDimensions(item);

  // 1. Prefer primary_eye_center [cx, cy]
  if (Array.isArray(item?.primary_eye_center) && item.primary_eye_center.length === 2) {
    let cx = Number(item.primary_eye_center[0]);
    let cy = Number(item.primary_eye_center[1]);
    if (Number.isFinite(cx) && Number.isFinite(cy)) {
      if ((cx > 1 || cy > 1) && imgW > 0 && imgH > 0) {
        cx /= imgW;
        cy /= imgH;
      }
      if (cx >= 0 && cx <= 1 && cy >= 0 && cy <= 1) {
        const box = 0.28;
        const x = clamp(cx - box / 2, 0, 1 - box);
        const y = clamp(cy - box / 2, 0, 1 - box);
        return [x, y, box, box];
      }
    }
  }

  // 2. Fallback to primary face bbox [fx, fy, fw, fh]
  if (Array.isArray(item?.faces) && item.faces.length > 0) {
    const face = item.faces[0];
    const bbox = face?.bbox;
    if (Array.isArray(bbox) && bbox.length === 4) {
      let [fx, fy, fw, fh] = bbox.map(Number);
      if ([fx, fy, fw, fh].every(Number.isFinite) && fw > 0 && fh > 0) {
        if ((fx > 1 || fy > 1 || fw > 1 || fh > 1) && imgW > 0 && imgH > 0) {
          fx /= imgW;
          fy /= imgH;
          fw /= imgW;
          fh /= imgH;
        }
        if (fw > 0 && fh > 0 && fx <= 1 && fy <= 1) {
          const cx = fx + fw * 0.5;
          const cy = fy + fh * 0.38;
          const side = clamp(Math.max(fw * 1.45, fh * 1.35), 0.22, 0.72);
          const x = clamp(cx - side / 2, 0, 1 - side);
          const y = clamp(cy - side / 2, 0, 1 - side);
          return [x, y, side, side];
        }
      }
    }
  }

  // 3. Center crop fallback
  return [0.25, 0.25, 0.5, 0.5];
}

function buildTileUrl(item, { eyeJump = false, activeCount = 4 } = {}) {
  const path = String(item?.path || "");
  if (!path) return "";
  const size = eyeJump ? 640 : activeCount <= 2 ? 900 : 640;
  let url = `/api/survey/tile?path=${encodeURIComponent(path)}&size=${size}`;
  if (eyeJump) {
    const [x, y, w, h] = computeEyeJumpCrop(item);
    url += `&crop=${x.toFixed(4)},${y.toFixed(4)},${w.toFixed(4)},${h.toFixed(4)}`;
  }
  return url;
}

function renderSobelPeaking(imgEl, canvasEl) {
  if (!imgEl || !canvasEl || !imgEl.complete || !imgEl.naturalWidth || !imgEl.naturalHeight) return;
  const maxW = 360;
  const scale = Math.min(1, maxW / imgEl.naturalWidth);
  const w = Math.max(8, Math.round(imgEl.naturalWidth * scale));
  const h = Math.max(8, Math.round(imgEl.naturalHeight * scale));

  const off = document.createElement("canvas");
  off.width = w;
  off.height = h;
  const offCtx = off.getContext("2d", { willReadFrequently: true });
  if (!offCtx) return;
  try {
    offCtx.drawImage(imgEl, 0, 0, w, h);
  } catch {
    return;
  }
  const src = offCtx.getImageData(0, 0, w, h).data;
  const gray = new Float32Array(w * h);
  for (let i = 0, p = 0; i < gray.length; i++, p += 4) {
    gray[i] = 0.299 * src[p] + 0.587 * src[p + 1] + 0.114 * src[p + 2];
  }

  canvasEl.width = w;
  canvasEl.height = h;
  const ctx = canvasEl.getContext("2d");
  if (!ctx) return;
  const out = ctx.createImageData(w, h);
  const od = out.data;

  const threshold = 95;
  const strongThreshold = 185;
  for (let y = 1; y < h - 1; y++) {
    const row = y * w;
    for (let x = 1; x < w - 1; x++) {
      const idx = row + x;
      const gx =
        -gray[idx - w - 1] +
        gray[idx - w + 1] -
        2 * gray[idx - 1] +
        2 * gray[idx + 1] -
        gray[idx + w - 1] +
        gray[idx + w + 1];
      const gy =
        -gray[idx - w - 1] -
        2 * gray[idx - w] -
        gray[idx - w + 1] +
        gray[idx + w - 1] +
        2 * gray[idx + w] +
        gray[idx + w + 1];
      const mag = Math.abs(gx) + Math.abs(gy);
      if (mag > threshold) {
        const p = idx * 4;
        if (mag > strongThreshold) {
          od[p] = 16;
          od[p + 1] = 245;
          od[p + 2] = 160;
          od[p + 3] = 225;
        } else {
          od[p] = 34;
          od[p + 1] = 211;
          od[p + 2] = 238;
          od[p + 3] = 165;
        }
      }
    }
  }
  ctx.putImageData(out, 0, 0);
}

function getNamedPeople(item) {
  const names = [];
  const seen = new Set();
  if (Array.isArray(item?.people_names)) {
    for (const raw of item.people_names) {
      const nm = String(raw || "").trim();
      if (nm && !seen.has(nm.toLowerCase())) {
        seen.add(nm.toLowerCase());
        names.push(nm);
      }
    }
  }
  if (Array.isArray(item?.people)) {
    for (const p of item.people) {
      const nm = String(p?.name || "").trim();
      if (!nm) continue;
      if (p?.is_named === false && !p?.is_priority) continue;
      if (!seen.has(nm.toLowerCase())) {
        seen.add(nm.toLowerCase());
        names.push(nm);
      }
    }
  }
  return names;
}

function buildBadgesHtml(item, exif = null) {
  const pills = [];
  const baseMeta = item?.meta && typeof item.meta === "object" ? { ...item.meta, ...item } : item;
  const exifObj = exif || (item?.exif && typeof item.exif === "object" ? item.exif : null);
  const devInfo = resolveDevelopInfo(baseMeta, exifObj);
  if (devInfo.isEdited) {
    pills.push(
      `<span class="survey-pill ${escHtml(devInfo.variantClass)}" title="${escHtml(devInfo.editSource)}">${escHtml(devInfo.label)}</span>`
    );
  }
  const rawRating = item?.xmp_rating ?? item?.lr_rating ?? exifObj?.xmp_rating ?? exifObj?.lr_rating;
  if (typeof rawRating === "number" && Number.isFinite(rawRating)) {
    if (rawRating < 0) {
      pills.push(`<span class="survey-pill survey-pill-reject" title="XMP Rejected">Rej</span>`);
    } else if (rawRating >= 1) {
      const rStars = Math.min(5, Math.round(rawRating));
      pills.push(`<span class="survey-pill survey-pill-rating" title="Rating: ${rStars}★">&#9733;${rStars}</span>`);
    }
  }
  const lblRaw = String(item?.xmp_label || exifObj?.xmp_label || "").trim();
  const lblLow = lblRaw.toLowerCase();
  if (["red", "yellow", "green", "blue", "purple"].includes(lblLow)) {
    pills.push(
      `<span class="survey-pill survey-pill-label" title="Color Label: ${escHtml(lblRaw)}"><span class="lib-color-dot is-${lblLow}"></span>${escHtml(lblRaw)}</span>`
    );
  }
  const sharpVal = Number(item?.sharpness);
  if (Number.isFinite(sharpVal) && sharpVal > 0) {
    pills.push(`<span class="survey-pill survey-pill-sharp" title="Sharpness">S:${Math.round(sharpVal)}</span>`);
  }
  const qualVal = Number(item?.quality_score);
  if (Number.isFinite(qualVal) && qualVal > 0) {
    pills.push(`<span class="survey-pill survey-pill-quality" title="Visual Quality Score">Q${Math.round(qualVal)}</span>`);
  }
  const aesVal = Number(item?.aesthetic_score);
  if (Number.isFinite(aesVal) && aesVal > 0) {
    const aes = Math.round(aesVal);
    pills.push(`<span class="survey-pill is-aesthetic-pill" title="Glass-Box Aesthetic Score: ${aes}/100">A${aes}</span>`);
  }
  const tasteVal = Number(item?.taste_score);
  if (Number.isFinite(tasteVal) && tasteVal > 0) {
    const tScore = Math.round(tasteVal);
    pills.push(`<span class="survey-pill is-taste-pill" title="Personal Taste Match: ${tScore}/100">T${tScore}</span>`);
  }
  const expLow = String(item?.exposure_status || "").trim().toLowerCase();
  if (expLow === "overexposed") {
    pills.push(`<span class="survey-pill survey-pill-exp" title="Exposure: Overexposed">Over</span>`);
  } else if (expLow === "underexposed") {
    pills.push(`<span class="survey-pill survey-pill-exp" title="Exposure: Underexposed">Under</span>`);
  } else if (expLow === "backlit") {
    pills.push(`<span class="survey-pill survey-pill-exp" title="Exposure: Backlit">Backlit</span>`);
  }
  if (item?.any_eye_contact === true || item?.any_looking_at_camera === true) {
    pills.push(`<span class="survey-pill survey-pill-eye" title="Direct eye contact">Eye Contact</span>`);
  }
  if (item?.any_smile === true || item?.any_smiling === true) {
    pills.push(`<span class="survey-pill survey-pill-smile" title="Smile detected">Smile</span>`);
  }
  if (item?.is_blink === true || item?.any_eyes_closed === true) {
    pills.push(`<span class="survey-pill survey-pill-blink" title="Eyes closed / blink">Eyes Closed</span>`);
  }
  if (item?.is_blurry === true) {
    pills.push(`<span class="survey-pill survey-pill-blurry" title="Soft / blurry">Soft</span>`);
  }
  const people = getNamedPeople(item).slice(0, 2);
  for (const personName of people) {
    pills.push(`<span class="survey-pill survey-pill-person" title="Person: ${escHtml(personName)}">&#9733; ${escHtml(personName)}</span>`);
  }
  const rawTags = Array.isArray(item?.xmp_tags) ? item.xmp_tags : Array.isArray(item?.tags) ? item.tags : [];
  const cleanTags = rawTags
    .map((t) => String(t || "").trim())
    .filter((t) => t && !/^darktable\|/i.test(t) && !/^changed$/i.test(t))
    .slice(0, 2);
  for (const t of cleanTags) {
    const leaf = t.includes("|") ? t.split("|").pop() : t;
    pills.push(`<span class="survey-pill" title="Tag: ${escHtml(t)}">#${escHtml(leaf)}</span>`);
  }
  return pills.join("");
}

function getGridLayoutMeta(count) {
  if (count <= 1) return { cls: "survey-grid-1", cols: 1 };
  if (count === 2) return { cls: "survey-grid-2", cols: 2 };
  if (count === 3) return { cls: "survey-grid-3", cols: 3 };
  if (count === 4) return { cls: "survey-grid-4", cols: 2 };
  if (count <= 6) return { cls: "survey-grid-6", cols: 3 };
  return { cls: "survey-grid-9", cols: 3 };
}

export class SurveyOverlay {
  constructor(rootEl, options = {}) {
    this.rootEl = rootEl;
    this.standalone = Boolean(options.standalone);
    this.apiFetch = options.apiFetch || defaultApiFetch;
    this.showToast = options.showToast || ((msg, type) => this._showInlineToast(msg, type));
    this.onKnockoutChange = options.onKnockoutChange || null;
    this.onWinnerChange = options.onWinnerChange || null;
    this.onXmpOutcomeSaved = options.onXmpOutcomeSaved || null;
    this.onPopOutOpened = options.onPopOutOpened || null;
    this.onAskVlm = options.onAskVlm || null;
    this.onEditXmp = options.onEditXmp || null;
    this.onSwitchToViewer = options.onSwitchToViewer || null;
    this.onRefreshRequested = options.onRefreshRequested || null;
    this.onClose = options.onClose || null;

    this.isOpen = false;
    this.title = "Knockout Survey";
    this.allItems = [];
    this.knockedOutSet = new Set();
    this.knockoutStack = [];
    this.activeIdx = 0;
    this.page = 0;
    this.eyeJump = false;
    this.focusPeaking = false;
    this.busyPopOut = false;
    this.busySaveXmp = false;
    this.savedXmpWinnerPath = null;
    this.exifCache = options.exifCache || new Map();
    this._renderToken = 0;
    this._ctxMenuEl = null;

    this._onKeyDownBound = (e) => this._onKeyDown(e);
    this._onDocClickCtxBound = (e) => {
      if (this._ctxMenuEl && !this._ctxMenuEl.contains(e.target)) {
        this._hideTileContextMenu();
      }
    };
  }

  _hideTileContextMenu() {
    if (this._ctxMenuEl) {
      this._ctxMenuEl.classList.add("hidden");
    }
    document.removeEventListener("click", this._onDocClickCtxBound);
  }

  _showTileContextMenu(x, y, item, idx) {
    if (!item?.path) return;
    if (!this._ctxMenuEl) {
      const el = document.createElement("div");
      el.className = "context-menu hidden";
      el.setAttribute("role", "menu");
      document.body.appendChild(el);
      this._ctxMenuEl = el;
    }
    const { pageItems } = this.getPageItems();
    const isSoleWinner = pageItems.length === 1 && pageItems[0]?.path === item.path;
    const actions = [
      {
        id: "make-winner",
        label: isSoleWinner ? "Save ★ Winner to .xmp" : "★ Make Sole Winner (Batch)",
        run: () => {
          if (isSoleWinner) {
            this.saveOutcomeToXmp(item.path);
            return;
          }
          const others = pageItems.filter((it) => it?.path && it.path !== item.path);
          for (const other of others) {
            this.knockoutPath(other.path);
          }
        },
      },
      {
        id: "knockout",
        label: "Knock Out (X)",
        run: () => this.knockoutPath(item.path),
      },
      {
        id: "eye-jump",
        label: this.eyeJump ? "Disable Eye-Jump 1:1 (Z)" : "Eye-Jump 1:1 (Z)",
        run: () => {
          this.activeIdx = idx;
          this.eyeJump = !this.eyeJump;
          this.render();
        },
      },
    ];
    if (this.onEditXmp) {
      actions.push({
        id: "edit-xmp",
        label: "Edit XMP / Tags…",
        run: () => this.onEditXmp(item.path),
      });
    }
    actions.push(
      { sep: true },
      {
        id: "open-folder",
        label: "Open in Folder",
        run: async () => {
          try {
            await this.apiFetch("/api/actions/open", {
              method: "POST",
              body: { path: item.path, target: "folder" },
            });
          } catch (err) {
            this.showToast(`Open folder failed: ${err.message}`, "error");
          }
        },
      },
      {
        id: "copy-path",
        label: "Copy Path",
        run: async () => {
          try {
            await navigator.clipboard.writeText(item.path);
            this.showToast("Path copied to clipboard.", "info");
          } catch {
            this.showToast("Could not copy path.", "error");
          }
        },
      }
    );

    const menu = this._ctxMenuEl;
    menu.innerHTML = "";
    for (const act of actions) {
      if (act.sep) {
        const sep = document.createElement("div");
        sep.className = "ctx-sep";
        menu.appendChild(sep);
        continue;
      }
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "ctx-item";
      btn.setAttribute("role", "menuitem");
      btn.textContent = act.label;
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this._hideTileContextMenu();
        act.run();
      });
      menu.appendChild(btn);
    }

    menu.classList.remove("hidden");
    const rect = menu.getBoundingClientRect();
    const left = Math.min(x, window.innerWidth - rect.width - 8);
    const top = Math.min(y, window.innerHeight - rect.height - 8);
    menu.style.left = `${Math.max(8, left)}px`;
    menu.style.top = `${Math.max(8, top)}px`;
    setTimeout(() => document.addEventListener("click", this._onDocClickCtxBound), 0);
  }

  _showInlineToast(message, type = "info") {
    const container = document.getElementById("survey-toast-container") || document.getElementById("toast-container");
    if (!container) return;
    const toast = document.createElement("div");
    toast.className = `toast toast-${type}`;
    toast.textContent = String(message || "");
    container.appendChild(toast);
    setTimeout(() => {
      toast.remove();
    }, 3400);
  }

  getActiveItems() {
    return this.allItems.filter((item) => item?.path && !this.knockedOutSet.has(item.path));
  }

  getPageItems() {
    const totalPages = Math.max(1, Math.ceil(this.allItems.length / PAGE_SIZE));
    if (this.page >= totalPages) this.page = totalPages - 1;
    if (this.page < 0) this.page = 0;
    const start = this.page * PAGE_SIZE;
    const batchItems = this.allItems.slice(start, start + PAGE_SIZE);
    const pageItems = batchItems.filter((item) => item?.path && !this.knockedOutSet.has(item.path));
    return {
      batchItems,
      pageItems,
      totalPages,
      start,
    };
  }

  open(items, { title = "Knockout Survey", knockedOutPaths = [] } = {}) {
    if (!this.rootEl) return;
    this.title = String(title || "Knockout Survey");
    this.allItems = Array.isArray(items) ? items.filter((it) => it && it.path) : [];
    this.knockedOutSet = new Set(
      Array.isArray(knockedOutPaths) ? knockedOutPaths.map((p) => String(p || "")).filter(Boolean) : []
    );
    this.knockoutStack = [...this.knockedOutSet];
    this.activeIdx = 0;
    this.page = 0;
    this.busySaveXmp = false;
    this.savedXmpWinnerPath = null;
    this.isOpen = true;
    this.rootEl.classList.remove("hidden");
    document.removeEventListener("keydown", this._onKeyDownBound);
    document.addEventListener("keydown", this._onKeyDownBound);
    this.render();
  }

  close() {
    if (!this.isOpen) return;
    this._hideTileContextMenu();
    this.isOpen = false;
    document.removeEventListener("keydown", this._onKeyDownBound);
    if (!this.standalone && this.rootEl) {
      this.rootEl.classList.add("hidden");
      this.rootEl.innerHTML = "";
    }
    this.onClose?.();
  }

  async knockoutPath(path) {
    if (!path || this.knockedOutSet.has(path)) return;
    const item = this.allItems.find((it) => it.path === path);
    if (item?.is_protected) {
      this.showToast("Protected photo cannot be knocked out.", "warning");
      return;
    }
    this.knockedOutSet.add(path);
    this.knockoutStack.push(path);
    this.savedXmpWinnerPath = null;
    this.onKnockoutChange?.(path, true);
    this._notifyWinnerState();

    // Auto-advance to the next 9-photo batch if every photo in the current batch was rejected
    const { pageItems: remInBatch, totalPages } = this.getPageItems();
    if (remInBatch.length === 0 && this.page < totalPages - 1) {
      this.page += 1;
      this.activeIdx = 0;
      this.showToast(`All photos in batch rejected — loaded Batch ${this.page + 1}/${totalPages}.`, "info");
    }
    this.render();

    try {
      await this.apiFetch("/api/survey/knockout", {
        method: "POST",
        body: { path, knocked_out: true },
      });
    } catch (err) {
      this.showToast(`Failed to sync knockout: ${err.message}`, "error");
    }
  }

  async undoLastKnockout() {
    if (!this.knockoutStack.length) return;
    let restoredPath = null;
    while (this.knockoutStack.length > 0) {
      const candidate = this.knockoutStack.pop();
      if (this.knockedOutSet.has(candidate)) {
        restoredPath = candidate;
        break;
      }
    }
    if (!restoredPath) return;

    this.knockedOutSet.delete(restoredPath);
    this.savedXmpWinnerPath = null;
    this.onKnockoutChange?.(restoredPath, false);
    this._notifyWinnerState();

    // Focus the restored tile in its original 9-photo batch
    const origIdx = this.allItems.findIndex((it) => it.path === restoredPath);
    if (origIdx >= 0) {
      this.page = Math.floor(origIdx / PAGE_SIZE);
      const { pageItems } = this.getPageItems();
      const inPageIdx = pageItems.findIndex((it) => it.path === restoredPath);
      this.activeIdx = inPageIdx >= 0 ? inPageIdx : 0;
    }
    this.render();

    try {
      await this.apiFetch("/api/survey/knockout", {
        method: "POST",
        body: { path: restoredPath, knocked_out: false },
      });
    } catch (err) {
      this.showToast(`Failed to sync undo: ${err.message}`, "error");
    }
  }

  _notifyWinnerState() {
    const { batchItems, pageItems } = this.getPageItems();
    const winnerPath = pageItems.length === 1 && batchItems.length >= 2 ? pageItems[0].path : null;
    const batchPaths = batchItems.map((it) => it.path).filter(Boolean);
    const batchKnocked = batchPaths.filter((p) => this.knockedOutSet.has(p));
    this.onWinnerChange?.(winnerPath, batchPaths, batchKnocked);
  }

  async saveOutcomeToXmp(winnerPath) {
    if (!winnerPath || this.busySaveXmp) return;
    this.busySaveXmp = true;
    this.render();

    const { batchItems } = this.getPageItems();
    const batchPathSet = new Set(batchItems.map((it) => it.path).filter(Boolean));
    const knockedPaths = [...this.knockedOutSet].filter(
      (p) => p && p !== winnerPath && batchPathSet.has(p)
    );
    let winnerSaved = false;
    let rejectedSaved = 0;
    let lastRes = null;
    const notices = [];

    try {
      try {
        const resWin = await this.apiFetch("/api/xmp/metadata", {
          method: "POST",
          body: { paths: [winnerPath], rating: 5, label: "Green" },
        });
        winnerSaved = true;
        lastRes = resWin;
      } catch (err) {
        notices.push(`Winner: ${err.message || "failed"}`);
      }

      if (knockedPaths.length > 0) {
        try {
          const resRej = await this.apiFetch("/api/xmp/metadata", {
            method: "POST",
            body: { paths: knockedPaths, rating: -1, label: "Red" },
          });
          rejectedSaved = Number(resRej?.updated || knockedPaths.length);
          lastRes = resRej;
        } catch (err) {
          notices.push(`Rejects: ${err.message || "failed"}`);
        }
      }

      if (winnerSaved || rejectedSaved > 0) {
        this.savedXmpWinnerPath = winnerPath;
        this.onXmpOutcomeSaved?.({ winnerPath, knockedPaths, winnerSaved, rejectedSaved, lastRes });
        if (notices.length === 0) {
          const rejPart = rejectedSaved > 0 ? ` & ${rejectedSaved} Reject${rejectedSaved === 1 ? "" : "s"} (Red)` : "";
          this.showToast(`Saved Winner (5★ Green)${rejPart} to .xmp — Ctrl+Z to undo.`, "success");
        } else {
          this.showToast(`Saved partial .xmp (${notices.join("; ")}).`, "warning");
        }
      } else {
        this.showToast(`Could not save .xmp: ${notices.join("; ") || "unknown error"}`, "error");
      }
    } finally {
      this.busySaveXmp = false;
      this.render();
    }
  }

  toggleEyeJump() {
    this.eyeJump = !this.eyeJump;
    this.render();
  }

  toggleFocusPeaking() {
    this.focusPeaking = !this.focusPeaking;
    this.render();
  }

  async popOutToBrowser() {
    if (this.standalone || this.busyPopOut || !this.allItems.length) return;
    this.busyPopOut = true;
    this.render();
    try {
      const res = await this.apiFetch("/api/window/survey", {
        method: "POST",
        body: {
          paths: this.allItems.map((it) => it.path).slice(0, 2000),
          title: this.title,
          selected_paths: [...this.knockedOutSet].slice(0, 2000),
        },
      });
      this.onPopOutOpened?.(res?.url || "/survey.html");
      if (res?.opened) {
        this.showToast("Opened Knockout Survey in browser window (dual-monitor ready).", "success");
      } else {
        this.showToast(`Survey pop-out ready at ${res?.url || "/survey.html"}`, "info");
      }
    } catch (err) {
      this.showToast(`Pop-out failed: ${err.message}`, "error");
    } finally {
      this.busyPopOut = false;
      if (this.isOpen) this.render();
    }
  }

  _onKeyDown(e) {
    if (!this.isOpen) return;
    if (document.querySelector(".modal-backdrop:not(.hidden), .cmd-palette-backdrop:not(.hidden)")) {
      return;
    }
    const tag = (e.target?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable) {
      return;
    }

    if (e.key === "Escape") {
      if (!this.standalone) {
        e.preventDefault();
        e.stopPropagation();
        this.close();
      }
      return;
    }

    const active = this.getActiveItems();
    const { pageItems, totalPages } = this.getPageItems(active);
    const count = pageItems.length;
    const { cols } = getGridLayoutMeta(count);

    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
      e.preventDefault();
      e.stopPropagation();
      this.undoLastKnockout();
      return;
    }

    if (e.ctrlKey || e.metaKey || e.altKey) return;

    if (totalPages > 1 && (e.key === "PageDown" || e.key === "]")) {
      e.preventDefault();
      e.stopPropagation();
      if (this.page < totalPages - 1) {
        this.page += 1;
        this.activeIdx = 0;
        this.render();
      }
      return;
    }
    if (totalPages > 1 && (e.key === "PageUp" || e.key === "[")) {
      e.preventDefault();
      e.stopPropagation();
      if (this.page > 0) {
        this.page -= 1;
        this.activeIdx = 0;
        this.render();
      }
      return;
    }

    const key = e.key.toLowerCase();
    if (key === "x") {
      e.preventDefault();
      e.stopPropagation();
      const target = pageItems[this.activeIdx];
      if (target) this.knockoutPath(target.path);
      return;
    }
    if (key === "u") {
      e.preventDefault();
      e.stopPropagation();
      this.undoLastKnockout();
      return;
    }
    if (key === "z") {
      e.preventDefault();
      e.stopPropagation();
      this.toggleEyeJump();
      return;
    }
    if (key === "p") {
      e.preventDefault();
      e.stopPropagation();
      this.toggleFocusPeaking();
      return;
    }

    if (count > 0) {
      if (e.key >= "1" && e.key <= "9") {
        const idx = Number(e.key) - 1;
        if (idx < count) {
          e.preventDefault();
          e.stopPropagation();
          this.activeIdx = idx;
          this._updateFocusDom();
        }
        return;
      }
      if (e.key === "ArrowRight") {
        e.preventDefault();
        e.stopPropagation();
        if (this.activeIdx < count - 1) {
          this.activeIdx += 1;
          this._updateFocusDom();
        } else if (totalPages > 1 && this.page < totalPages - 1) {
          this.page += 1;
          this.activeIdx = 0;
          this.render();
        } else {
          this.activeIdx = 0;
          this._updateFocusDom();
        }
        return;
      }
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        e.stopPropagation();
        if (this.activeIdx > 0) {
          this.activeIdx -= 1;
          this._updateFocusDom();
        } else if (totalPages > 1 && this.page > 0) {
          this.page -= 1;
          this.activeIdx = PAGE_SIZE - 1;
          this.render();
        } else {
          this.activeIdx = count - 1;
          this._updateFocusDom();
        }
        return;
      }
      if (e.key === "ArrowDown") {
        e.preventDefault();
        e.stopPropagation();
        this.activeIdx = Math.min(count - 1, this.activeIdx + cols);
        this._updateFocusDom();
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        e.stopPropagation();
        this.activeIdx = Math.max(0, this.activeIdx - cols);
        this._updateFocusDom();
        return;
      }
    }
  }

  _updateFocusDom() {
    if (!this.rootEl) return;
    this.rootEl.querySelectorAll(".survey-tile").forEach((tileEl, idx) => {
      tileEl.classList.toggle("is-focused", idx === this.activeIdx);
    });
  }

  render() {
    if (!this.rootEl) return;
    const token = ++this._renderToken;
    const active = this.getActiveItems();
    const { batchItems, pageItems, totalPages } = this.getPageItems();
    if (this.activeIdx >= pageItems.length) {
      this.activeIdx = Math.max(0, pageItems.length - 1);
    }

    const knockedCount = this.knockedOutSet.size;
    const isWinnerState = pageItems.length === 1 && batchItems.length >= 2;
    const { cls: gridCls } = getGridLayoutMeta(pageItems.length);

    const pageStart = this.page * PAGE_SIZE + 1;
    const pageEnd = Math.min(this.allItems.length, pageStart + batchItems.length - 1);
    const paginationHtml =
      totalPages > 1
        ? `
          <div class="survey-pagination">
            <button type="button" class="btn btn-ghost btn-xs" id="btn-survey-prev-page" ${this.page <= 0 ? "disabled" : ""} title="Previous batch of 9 photos (PageUp / [)">&larr; Prev 9</button>
            <span class="survey-page-label">Batch ${this.page + 1}/${totalPages} (${pageStart}&ndash;${pageEnd} of ${this.allItems.length})</span>
            <button type="button" class="btn btn-ghost btn-xs" id="btn-survey-next-page" ${this.page >= totalPages - 1 ? "disabled" : ""} title="Next batch of 9 photos (PageDown / ])">Next 9 &rarr;</button>
          </div>
        `
        : "";

    const popOutBtnHtml = this.standalone
      ? `<button type="button" class="btn btn-secondary btn-xs" id="btn-survey-refresh" title="Reload latest Survey session from GlassBox Photo">&#8635; Refresh</button>`
      : `<button type="button" class="btn btn-secondary btn-xs" id="btn-survey-popout" ${this.busyPopOut || !this.allItems.length ? "disabled" : ""} title="Open in a separate browser window for dual-monitor culling">Pop Out &#8599;</button>`;

    const closeBtnHtml = this.standalone
      ? ""
      : `<button type="button" class="btn btn-ghost btn-xs" id="btn-survey-close" title="Close Survey View (Esc)">Close (Esc)</button>`;

    let stageHtml = "";
    if (!this.allItems.length) {
      stageHtml = `
        <div class="empty-state survey-empty">
          <h3>No Photos in Survey Session</h3>
          <p>Select 2 or more photos in GlassBox Photo and click <strong>Survey</strong> to compare them here.</p>
        </div>
      `;
    } else if (!pageItems.length) {
      stageHtml = `
        <div class="empty-state survey-empty">
          <h3>All Photos in This Batch Knocked Out</h3>
          <p>Press <kbd>U</kbd> to undo, or switch to another batch of 9 photos.</p>
          <div class="quickstart-actions">
            <button type="button" class="btn btn-primary btn-sm" id="btn-survey-empty-undo" title="Restore the last knocked-out photo (U)">Undo Last Knockout (U)</button>
            ${this.page < totalPages - 1 ? `<button type="button" class="btn btn-secondary btn-sm" id="btn-survey-empty-next" title="Advance to the next batch of 9 photos">Next 9 Photos &rarr;</button>` : ""}
          </div>
        </div>
      `;
    } else {
      const tilesHtml = pageItems
        .map((item, idx) => {
          const isFocused = idx === this.activeIdx;
          const tileUrl = buildTileUrl(item, { eyeJump: this.eyeJump, activeCount: pageItems.length });
          const name = item.name || getBasename(item.path);
          const cachedExif = this.exifCache.get(item.path) || null;
          const badges = buildBadgesHtml(item, cachedExif);
          const isSavedXmp = this.savedXmpWinnerPath === item.path;
          const xmpBtnLabel = this.busySaveXmp
            ? "Saving to .xmp\u2026"
            : isSavedXmp
              ? "Saved to .xmp \u2713"
              : "Save to .xmp (5\u2605 / Reject)";
          const nextBatchWinBtn =
            this.page < totalPages - 1
              ? `<button type="button" class="btn btn-primary btn-xs" id="btn-survey-winner-next-batch" title="Move to next batch of 9 photos">Next 9 &rarr;</button>`
              : "";
          const winnerBanner = isWinnerState
            ? `<div class="survey-winner-banner" role="status">
                 <span class="survey-winner-banner-text">&#9733; WINNER &mdash; Batch ${this.page + 1}/${totalPages}</span>
                 <button type="button" class="btn btn-accent-soft btn-xs survey-winner-xmp-btn" id="btn-survey-save-xmp" data-winner-path="${escHtml(item.path)}" ${this.busySaveXmp ? "disabled" : ""} title="Write 5★ Green to Winner and Reject (-1) Red to knocked-out photos (.xmp sidecars only; Ctrl+Z to undo)">${escHtml(xmpBtnLabel)}</button>
                 ${nextBatchWinBtn}
               </div>`
            : "";
          const knockoutBtnHtml = item.is_protected
            ? `<span class="survey-pill survey-pill-protected" title="Protected folder — cannot be knocked out">&#128274;</span>`
            : `<button type="button" class="survey-knockout-btn" data-survey-knockout="${escHtml(item.path)}" title="Knock out this photo (X)" aria-label="Knock out ${escHtml(name)}">&times;</button>`;

          return `
            <article class="survey-tile ${isFocused ? "is-focused" : ""} ${isWinnerState ? "is-winner" : ""}"
                     data-survey-idx="${idx}"
                     data-survey-path="${escHtml(item.path)}">
              ${winnerBanner}
              <div class="survey-tile-stage">
                <span class="survey-tile-num">${idx + 1}</span>
                ${knockoutBtnHtml}
                <img class="survey-tile-img" src="${escHtml(tileUrl)}" alt="${escHtml(name)}" decoding="async" />
                <canvas class="survey-peaking-canvas ${this.focusPeaking ? "" : "hidden"}" aria-hidden="true"></canvas>
                <span class="survey-tile-fallback hidden">NO PREVIEW</span>
              </div>
              <div class="survey-tile-foot">
                <span class="survey-tile-name" title="${escHtml(item.path)}">${escHtml(name)}</span>
                <div class="survey-badges">${badges}</div>
              </div>
            </article>
          `;
        })
        .join("");

      stageHtml = `<div class="survey-grid ${gridCls}">${tilesHtml}</div>`;
    }

    const askVlmBtnHtml =
      !this.standalone && this.onAskVlm && active.length >= 2
        ? `<button type="button" class="btn btn-accent-soft btn-xs" id="btn-survey-ask-vlm" title="Compare active photos with Local VLM Co-Pilot (127.0.0.1)">Ask VLM</button>`
        : "";

    const viewerSwitcherHtml =
      !this.standalone && typeof this.onSwitchToViewer === "function"
        ? `
          <div class="viewer-mode-switcher" role="group" aria-label="Viewer Mode">
            <button type="button" class="viewer-mode-btn" data-survey-viewer-mode="loupe" ${active.length < 1 ? "disabled" : ""} title="Switch to Single-Photo Loupe">Loupe</button>
            <button type="button" class="viewer-mode-btn" data-survey-viewer-mode="compare" ${active.length < 2 ? "disabled" : ""} title="Switch to Compare A/B (Side-by-Side / Wipe)">Compare A/B</button>
            <button type="button" class="viewer-mode-btn active" data-survey-viewer-mode="survey" title="Knockout Survey Grid">Survey Grid (${active.length})</button>
          </div>
        `
        : "";

    this.rootEl.innerHTML = `
      <header class="survey-topbar">
        <div class="survey-topbar-left">
          <strong class="survey-title">${escHtml(this.title)}</strong>
          ${viewerSwitcherHtml}
          <span class="survey-counter">${active.length} active &middot; ${knockedCount} knocked out</span>
          ${paginationHtml}
        </div>
        <div class="survey-topbar-controls">
          <button type="button" class="btn ${this.eyeJump ? "btn-primary" : "btn-secondary"} btn-xs" id="btn-survey-eyejump" aria-pressed="${this.eyeJump ? "true" : "false"}" title="Toggle synchronized 1:1 Eye-Jump crop (Z)">Eye-Jump 1:1 (Z)</button>
          <button type="button" class="btn ${this.focusPeaking ? "btn-primary" : "btn-secondary"} btn-xs" id="btn-survey-peaking" aria-pressed="${this.focusPeaking ? "true" : "false"}" title="Toggle Focus Peaking edge highlight (P)">Focus Peaking (P)</button>
          <button type="button" class="btn btn-secondary btn-xs" id="btn-survey-undo" ${knockedCount === 0 ? "disabled" : ""} title="Restore last knocked-out photo (U / Ctrl+Z)">Undo (U)</button>
          ${askVlmBtnHtml}
          ${popOutBtnHtml}
          ${closeBtnHtml}
        </div>
      </header>
      <div class="survey-body">
        ${stageHtml}
      </div>
      <footer class="survey-footer">
        <span><kbd>&larr;</kbd><kbd>&rarr;</kbd><kbd>&uarr;</kbd><kbd>&darr;</kbd> or <kbd>1</kbd>&ndash;<kbd>9</kbd> Focus</span>
        <span><kbd>X</kbd> Knock Out</span>
        <span><kbd>U</kbd> / <kbd>Ctrl+Z</kbd> Undo</span>
        <span><kbd>Z</kbd> Eye-Jump 1:1</span>
        <span><kbd>P</kbd> Focus Peaking</span>
      </footer>
    `;

    this._bindDomEvents();
    this._hydrateVisibleExif(pageItems, token);
  }

  async _hydrateVisibleExif(pageItems, token) {
    if (!this.isOpen || !this.rootEl || typeof this.apiFetch !== "function") return;
    const missing = (Array.isArray(pageItems) ? pageItems : []).filter(
      (it) => it?.path && !this.exifCache.has(it.path)
    );
    if (!missing.length) return;
    await Promise.all(
      missing.map(async (item) => {
        const path = item.path;
        let exif = null;
        try {
          exif = await this.apiFetch(`/api/exif?path=${encodeURIComponent(path)}`);
        } catch {
          exif = null;
        }
        if (this.exifCache.size > 250) {
          const firstKey = this.exifCache.keys().next().value;
          if (firstKey) this.exifCache.delete(firstKey);
        }
        this.exifCache.set(path, exif || {});
        if (!this.isOpen || this._renderToken !== token || !this.rootEl || !exif) return;
        const devInfo = resolveDevelopInfo(item, exif);
        if (!devInfo.isEdited) return;
        const tiles = this.rootEl.querySelectorAll(".survey-tile");
        for (const tileEl of tiles) {
          if (tileEl.dataset.surveyPath === path) {
            const badgesEl = tileEl.querySelector(".survey-badges");
            if (badgesEl) {
              badgesEl.innerHTML = buildBadgesHtml(item, exif);
            }
          }
        }
      })
    );
  }

  _bindDomEvents() {
    if (!this.rootEl) return;

    this.rootEl.querySelector("#btn-survey-close")?.addEventListener("click", () => this.close());
    this.rootEl.querySelectorAll("[data-survey-viewer-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.surveyViewerMode;
        if (mode !== "loupe" && mode !== "compare") return;
        if (typeof this.onSwitchToViewer !== "function") return;
        const activeList = this.allItems.filter((it) => it?.path && !this.knockedOutSet.has(it.path));
        const pool = activeList.length ? activeList : this.allItems;
        const paths = pool.map((it) => it?.path).filter(Boolean);
        if (!paths.length || (mode === "compare" && paths.length < 2)) return;
        const focusedItem = pool[Math.max(0, Math.min(this.activeIdx, pool.length - 1))] || pool[0];
        const focusedPath = focusedItem?.path || paths[0];
        this.close();
        this.onSwitchToViewer(mode, paths, focusedPath);
      });
    });
    this.rootEl.querySelector("#btn-survey-eyejump")?.addEventListener("click", () => this.toggleEyeJump());
    this.rootEl.querySelector("#btn-survey-peaking")?.addEventListener("click", () => this.toggleFocusPeaking());
    this.rootEl.querySelector("#btn-survey-undo")?.addEventListener("click", () => this.undoLastKnockout());
    this.rootEl.querySelector("#btn-survey-empty-undo")?.addEventListener("click", () => this.undoLastKnockout());
    const goNextBatch = () => {
      const totalPages = Math.max(1, Math.ceil(this.allItems.length / PAGE_SIZE));
      if (this.page < totalPages - 1) {
        this.page += 1;
        this.activeIdx = 0;
        this.savedXmpWinnerPath = null;
        this.render();
      }
    };
    this.rootEl.querySelector("#btn-survey-empty-next")?.addEventListener("click", goNextBatch);
    this.rootEl.querySelector("#btn-survey-winner-next-batch")?.addEventListener("click", goNextBatch);
    this.rootEl.querySelector("#btn-survey-popout")?.addEventListener("click", () => this.popOutToBrowser());
    this.rootEl.querySelector("#btn-survey-ask-vlm")?.addEventListener("click", () => {
      const activeNow = this.getActiveItems();
      const paths = activeNow.slice(0, 8).map((it) => it.path);
      if (paths.length < 2) return;
      this.onAskVlm?.(paths, (winnerPath) => {
        const curActive = this.getActiveItems();
        const winIdx = curActive.findIndex((it) => it.path === winnerPath);
        if (winIdx >= 0) {
          this.page = Math.floor(winIdx / PAGE_SIZE);
          this.activeIdx = winIdx % PAGE_SIZE;
          this.render();
        }
      });
    });
    this.rootEl.querySelector("#btn-survey-refresh")?.addEventListener("click", () => {
      this.onRefreshRequested?.();
    });
    this.rootEl.querySelector("#btn-survey-prev-page")?.addEventListener("click", () => {
      this.page = Math.max(0, this.page - 1);
      this.activeIdx = 0;
      this.render();
    });
    this.rootEl.querySelector("#btn-survey-next-page")?.addEventListener("click", () => {
      this.page += 1;
      this.activeIdx = 0;
      this.render();
    });

    this.rootEl.querySelector("#btn-survey-save-xmp")?.addEventListener("click", (e) => {
      e.stopPropagation();
      const wp = e.currentTarget?.dataset?.winnerPath;
      if (wp) this.saveOutcomeToXmp(wp);
    });

    this.rootEl.querySelectorAll(".survey-tile").forEach((tileEl) => {
      const idx = Number(tileEl.dataset.surveyIdx);
      tileEl.addEventListener("click", (e) => {
        const koBtn = e.target.closest("[data-survey-knockout]");
        if (koBtn) {
          e.stopPropagation();
          this.knockoutPath(koBtn.dataset.surveyKnockout);
          return;
        }
        if (Number.isFinite(idx)) {
          this.activeIdx = idx;
          this._updateFocusDom();
        }
      });
      tileEl.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (Number.isFinite(idx)) {
          this.activeIdx = idx;
          this._updateFocusDom();
          const tileItem = pageItems[idx];
          if (tileItem) this._showTileContextMenu(e.clientX, e.clientY, tileItem, idx);
        }
      });

      const imgEl = tileEl.querySelector(".survey-tile-img");
      const canvasEl = tileEl.querySelector(".survey-peaking-canvas");
      const fallbackEl = tileEl.querySelector(".survey-tile-fallback");

      if (imgEl) {
        imgEl.addEventListener("error", () => {
          imgEl.style.display = "none";
          if (fallbackEl) fallbackEl.classList.remove("hidden");
        });
        if (this.focusPeaking && canvasEl) {
          const draw = () => renderSobelPeaking(imgEl, canvasEl);
          if (imgEl.complete && imgEl.naturalWidth > 0) {
            draw();
          } else {
            imgEl.addEventListener("load", draw, { once: true });
          }
        }
      }
    });
  }
}

export async function initStandaloneSurvey() {
  const savedTheme = localStorage.getItem("dupfinder_theme") || "dark";
  document.documentElement.setAttribute("data-theme", savedTheme === "light" ? "light" : "dark");

  const rootEl = document.getElementById("survey-standalone-root");
  if (!rootEl) return null;

  let overlay = null;
  const loadSession = async (silent = false) => {
    try {
      const data = await defaultApiFetch("/api/survey/session");
      const items = Array.isArray(data?.items) ? data.items : [];
      const knocked = Array.isArray(data?.knocked_out) ? data.knocked_out : [];
      const title = String(data?.title || "Knockout Survey");
      overlay.open(items, { title, knockedOutPaths: knocked });
      if (!silent) {
        overlay.showToast(`Loaded ${items.length} photo(s) from Survey session.`, "info");
      }
    } catch (err) {
      overlay.open([], { title: "Knockout Survey", knockedOutPaths: [] });
      overlay.showToast(`Could not load Survey session: ${err.message}`, "error");
    }
  };

  const persistStandaloneOutcome = async (winnerPath, sessionPaths, knockedOutPaths) => {
    // Merge into the authoritative server-side marks (library.db) so the main window
    // and future app launches see the pop-out result. localStorage is only a cache.
    let wSet = new Set();
    let lSet = new Set();
    try {
      const server = await defaultApiFetch("/api/survey/marks");
      wSet = new Set(Array.isArray(server?.winners) ? server.winners : []);
      lSet = new Set(Array.isArray(server?.losers) ? server.losers : []);
    } catch {
      try {
        const raw = localStorage.getItem("dupfinder_survey_outcomes_v1");
        const parsed = raw ? JSON.parse(raw) : {};
        wSet = new Set(Array.isArray(parsed?.winners) ? parsed.winners : []);
        lSet = new Set(Array.isArray(parsed?.losers) ? parsed.losers : []);
      } catch {
        // ignore
      }
    }
    const knockedSet = new Set(Array.isArray(knockedOutPaths) ? knockedOutPaths : []);
    for (const p of Array.isArray(sessionPaths) ? sessionPaths : []) {
      if (!p) continue;
      if (winnerPath && p === winnerPath) {
        wSet.add(p);
        lSet.delete(p);
      } else {
        if (wSet.has(p) && p !== winnerPath) wSet.delete(p);
        if (knockedSet.has(p)) lSet.add(p);
        else lSet.delete(p);
      }
    }
    const payload = { winners: [...wSet].slice(-5000), losers: [...lSet].slice(-5000) };
    try {
      localStorage.setItem("dupfinder_survey_outcomes_v1", JSON.stringify(payload));
    } catch {
      // Ignore storage errors
    }
    try {
      await defaultApiFetch("/api/survey/marks", { method: "PUT", body: payload });
    } catch {
      // Server unreachable — local cache still holds the result for this session
    }
  };

  overlay = new SurveyOverlay(rootEl, {
    standalone: true,
    apiFetch: defaultApiFetch,
    onWinnerChange: (winnerPath, sessionPaths, knockedOutPaths) =>
      persistStandaloneOutcome(winnerPath, sessionPaths, knockedOutPaths),
    onRefreshRequested: () => loadSession(false),
  });

  await loadSession(true);
  return overlay;
}
